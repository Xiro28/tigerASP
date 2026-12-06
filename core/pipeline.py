"""The pipeline: decomposer -> tests of each subtask (its library template's, else the template designer's) -> for each
subtask its writer and the checks -> composer (assembly, clingo, its LLM).

Each role writes its output in results/<problem>/:

    decomposer.txt   output predicates, example, outcome of its review, subtasks (goal, description, in, out, templates)
    template_designer.txt  the tests of each subtask: of its library template (dumbo-asp) or of the template designer
    agents.txt       per subtask: source of the code, templates, attempts, errors of the checks, test, how its writer
                     says its code works, code
    templates/<id>.lp  the stateless dumbo-asp template made of the code of each subtask (core/templater.py)
    templates/<id>.tests.yaml  its tests, on its in/visible, kept with it for when it is used again
    program.lp       the composed program, each applied template shown as its __apply_template__ call
    program_expanded.lp  the same program with the templates expanded by dumbo-asp (what clingo runs, what is scored)
    composer.txt     run on the example, errors left, subtasks left out (the composer's LLM: llm_calls.txt)
    llm_calls.txt    every message sent to the LLM and its raw answer, in order
"""

import contextvars
import os
import json
import logging
import re
import threading

import yaml
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, replace
from pathlib import Path

from core import agent, progress, template_designer
from core.conversation import talk
from core.asp import bullets
from core.asp import EXAMPLE_GROUND, GROUND_COUNT, ground_counts, run_limited
from core.composer import AssemblyError, assemble, compose, grounded_by, program_of
from core.decomposer import Decomposition, decompose, redecompose, render, share, system_prompt, target
from core.llm import LLM
from core.library import load_library
from core.validate import runnable_tests, test_text

ROOT = Path(__file__).resolve().parents[1]
WRITERS = int(os.getenv("WRITERS", "2"))  # writers at work at the same time, each on a subtask whose inputs are already written (writers_step)
log = logging.getLogger("tigerasp")


def solve(problem: str, ask: Callable[[str, str], str], templates: bool = True, decomposer_retries: int = 1,
          decomposer_reviews: int = 3, attempts: int = 3, composer_attempts: int = 2, decomposition: Decomposition | None = None,
          report: Callable | None = None, tools: LLM | None = None, mcp: bool = False,
          examples: list[tuple[str, str]] | None = None, rounds: int = 3, sized: bool = True, live: Path | None = None) -> dict:
    """Run every role on a problem text. ask(system, user) calls the LLM.
    templates (always, but in the scratch configuration of bench.py): the decomposer searches the templates of the
    library (core/library/templates.yaml) with the tool search_templates (core/template_search.py) and names those of
    each subtask (one or more); a subtask without any is written from nothing. Needs tools (the LLM): without them the
    decomposer names no template.
    tools: the LLM with which the writers run their code before answering, with the tool run_code (core/agent.py,
    core/conversation.py), and the composer checks its hypotheses with clingo; None: they answer in one call. mcp: the
    writers also get the tools of the MCP solver.
    The writers work alone, each in one conversation kept for the whole run (see core/agent.py).
    decomposer_reviews: rounds in which the decomposer checks its subtasks against the problem (core/decomposer.py).
    decomposition: reuse one instead of asking the decomposer (benchmarks compare configurations on the same
    decomposition). report(node, label, status, output, sent), if given, follows the roles.
    examples: (facts, expected output) of the instances on which the assembled program is run (composer), with the
    example of the problem (the decomposer's, kept only when copied from the problem text). The writers do not
    run them: each subtask is checked on its tests, those made in dumbo-asp with its library template, else those of
    the template designer (core/template_designer.py).
    rounds: when the composer ends with errors, the next round decomposes again only the failing subtasks (failing_of:
    those named by the composer or measured too big by clingo, and those left out), each as a problem of its own
    (decomposer.redecompose); the other subtasks are kept with their code, their writers' conversations and templates,
    and are not written again. When no subtask is named, the decomposer's conversation goes on with the errors and the
    whole is decomposed again. Up to rounds in all; the last round is the result, the outputs of the earlier ones are
    kept under round<k>/, their decompositions (with code, tests and errors) in earlier_rounds (live.json too).
    sized: once its test passes, a writer's code is also grounded on the largest example, with the subtasks written
    before it (size_check); when that takes too long the writer gets the ground rules of its code, counted by clingo.
    live: the folder of the run: while it runs, live.json there holds its decomposition so far (snapshot), so that the
    debugger shows a run going on as a finished one; save() removes it.
    """
    earlier, failures, before, past = {}, [], {}, []  # past: the decompositions of the failed rounds, kept for the debugger
    for k in range(1, rounds + 1):
        progress.step("round", f"round {k} of {rounds}", round=k)
        opts = {"ask": ask, "templates": templates, "attempts": attempts, "tools": tools, "mcp": mcp, "live": live,
                "outputs": {}, "histories": {}, "templates_of": {}, "kept": set(), "earlier_rounds": past}  # each writer's conversation and template, kept for the fixes asked by the composer
        opts["notify"] = notifier(report, lambda: snapshot(opts))
        failed = (decomposition, errors, failing) if k > 1 else None
        decomposition = decomposer_step(problem, decomposition if k == 1 else None, decomposer_retries, decomposer_reviews,
                                        opts, examples or [], failed)
        keep(opts, before, decomposition, failed)
        opts["decomposition"] = decomposition
        snapshot(opts)
        if sized:
            opts["size"] = size_check(decomposition)
        opts["specific"] = specific_of(problem, decomposition)
        templates = named_templates(decomposition, opts)
        designer_step(decomposition, templates, opts)
        writers_step(decomposition, templates, opts)
        composed = composer_step(problem, decomposition, composer_attempts, opts)
        result = result_of(decomposition, composed, opts)
        named = [f"{owner}: {line}" for owner, lines in sorted(composed.get("by_subtask", {}).items()) for line in lines]
        errors = [e[:800] for e in named + composed["errors"] + composed["left_out"]][:10] or ["no subtasks"]  # the subtasks to rethink first
        failing, before = failing_of(decomposition, composed), opts
        if result["outcome"] != "FAILED" or k == rounds:
            break
        log.info("round %d failed: %s", k, f"decomposing again {', '.join(failing)}" if failing else "asking the decomposer for a new decomposition")
        earlier |= {f"round{k}/{name}": text for name, text in result["outputs"].items()}
        failures.append(errors)
        past.append({"round": k, "decomposition": result["decomposition"], "errors": errors, "failing": sorted(failing),
                     "program": result["program"]})
    result["outputs"] |= earlier
    return result | {"rounds": k, "failed_rounds": failures, "earlier_rounds": past}


def failing_of(decomposition: Decomposition, composed: dict) -> dict[str, list[str]]:
    """The subtasks of a failed program and their problems: those the composer named or clingo measured too big
    (by_subtask), and those left out (their code never passed its checks)."""
    found = {i: list(lines) for i, lines in composed.get("by_subtask", {}).items() if any(s.id == i for s in decomposition.subtasks)}
    for s in decomposition.subtasks:
        if not s.ok and not s.reuse:
            found.setdefault(s.id, []).extend(s.errors or ["its code never passed its checks"])
    return found


def keep(opts: dict, before: dict, decomposition: Decomposition, failed: tuple | None) -> None:
    """The subtasks kept from the last round (only the failing ones were decomposed again): not written again; their
    writers' conversations and templates go on, for the fixes the composer asks."""
    if not failed or not failed[2]:
        return
    opts["kept"] = {s.id for s in decomposition.subtasks} & {s.id for s in failed[0].subtasks}
    for name in ("histories", "templates_of"):
        opts[name] |= {i: v for i, v in before.get(name, {}).items() if i in opts["kept"]}


BIG = 100_000  # ground rules of one predicate of a subtask, made in GROUND_COUNT seconds, for its writer to be told


def size_check(decomposition: Decomposition) -> Callable:
    """size(subtask): "" when the program made of this code of the subtask and of the subtasks it reads from (upstream), grounds
    within EXAMPLE_GROUND seconds on the largest example (by the length of its facts; also "" without examples, when it
    cannot be assembled, or when its code makes fewer than BIG ground rules of a predicate: what grounds too much is
    not its code), else what to tell its writer: the ground rules
    of its code that clingo made in GROUND_COUNT seconds. The writer sees only these counts, never the instance."""
    facts = max((f for f, _ in decomposition.examples), key=len, default="")
    before = upstream(decomposition)

    def size(subtask) -> str:
        if not facts:
            return ""
        trial = replace(decomposition, subtasks=[subtask if s.id == subtask.id else s for s in decomposition.subtasks
                                                 if s.id == subtask.id or s.id in before[subtask.id]])
        try:
            program = assemble(trial) + "\n" + facts
        except AssemblyError:
            return ""
        result = run_limited(program, models=1, timeout=1, ground_limit=EXAMPLE_GROUND)
        if not any("grounding over" in m for m in result["messages"]):
            return ""
        lines = grounded_by(trial, ground_counts(program)).get(subtask.id) or []
        if max((int(line.rsplit(": ", 1)[1]) for line in lines), default=0) < BIG:
            return ""  # its code makes few ground rules: what grounds too much is not its code
        return (f"on the largest instance of the problem, the program made of your code and of the subtasks that give its inputs "
                f"grounds for more than {EXAMPLE_GROUND} s and is stopped: in {GROUND_COUNT} s clingo made these ground rules "
                f"of your code, by the predicate of their head (constraints by a predicate of your code in their body): "
                f"{', '.join(lines)}. Rewrite the rules of the largest ones so that they make far fewer ground rules "
                "(a smaller representation, a local condition instead of one over all pairs).") if lines else ""
    return size


def needs(decomposition: Decomposition) -> dict[str, set[str]]:
    """For each subtask, the subtasks it reads from: those whose visible, renamed, is one of its in or a predicate its
    adapters read."""
    made = {target(s, o): s.id for s in decomposition.subtasks for o in s.outputs}
    by_name = {sig.rsplit("/", 1)[0]: i for sig, i in made.items()}
    return {s.id: ({made[t] for i in s.inputs if (t := target(s, i)) in made}
                   | {by_name[n] for n in re.findall(r"\b([a-z]\w*)\s*\(", s.adapters) if n in by_name}) - {s.id}
            for s in decomposition.subtasks}


def upstream(decomposition: Decomposition) -> dict[str, set[str]]:
    """For each subtask, every subtask its inputs come from, directly or through others (needs, closed)."""
    direct, every = needs(decomposition), {}
    for start in direct:
        seen, todo = set(), list(direct[start])
        while todo:
            if (j := todo.pop()) not in seen and j != start:
                seen.add(j)
                todo += direct.get(j, set())
        every[start] = seen
    return every


def specific_of(problem: str, decomposition: Decomposition) -> Callable:
    """specific(subtask, why) for the writers: when the code of a subtask grounds too much or solves too slowly, it is written again for
    this problem only (agent.made_specific): its message; "" for a subtask whose template another one applies again
    with its own renaming (reuse), which must stay neutral."""
    def specific(subtask, why: str) -> str:
        if any(s.reuse == subtask.id for s in decomposition.subtasks):
            log.info("%s grounds too much or solves too slowly, but %s apply its template again: it stays neutral", subtask.id,
                     ", ".join(s.id for s in decomposition.subtasks if s.reuse == subtask.id))
            return ""
        log.info("%s grounds too much or solves too slowly: its template is set aside, it is written again for this problem only", subtask.id)
        return agent.made_specific(subtask, problem, why)
    return specific


def notifier(report: Callable | None, changed: Callable | None = None) -> Callable:
    """notify(node, label, status, output, sent): report, when given, how a role is doing; changed() after it."""
    def notify(node: str, label: str, status: str, output: str = "", sent: str = "") -> None:
        progress.step("component", label, node=node, status=status)
        if report:
            report(node, label, status, output, sent)
        if changed:
            changed()
    return notify


SNAPSHOT = threading.Lock()  # the writers at work at the same time write live.json one at a time


def snapshot(opts: dict) -> None:
    """live.json in the folder of the run (opts["live"]) while it runs: the decomposition so far (subtasks, their
    tests, code, attempts, errors, LLM exchanges), as result.json has it at the end, with outcome RUNNING. A snapshot
    taken while another writer changes its subtask may fail: it is skipped, the next one follows."""
    folder, decomposition = opts.get("live"), opts.get("decomposition")
    if not folder or decomposition is None:
        return
    with SNAPSHOT:
        try:
            data = {"outcome": "RUNNING", "decomposition": asdict(decomposition), "instance_inputs": decomposition.inputs(),
                    "earlier_rounds": opts.get("earlier_rounds", [])}
        except RuntimeError:  # a list or dict changed while it was copied
            return
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "live.json.tmp").write_text(json.dumps(data, default=str), encoding="utf-8")
        (folder / "live.json.tmp").replace(folder / "live.json")


def decomposer_step(problem: str, decomposition: Decomposition | None, retries: int, reviews: int, opts: dict,
                    examples: list[tuple[str, str]], failed: tuple[Decomposition, list[str]] | None = None) -> Decomposition:
    """The decomposition (asked to the decomposer and reviewed by it, unless given), with the examples given, written to
    decomposer.txt. failed: an earlier decomposition, the errors of its program and its failing subtasks: those are
    decomposed again, each as a problem of its own (redecompose()); without failing subtasks the whole is decomposed
    again, avoiding the errors (decompose())."""
    opts["notify"]("decomposer", "Decomposer", "running", problem)
    found = library("templates") if opts["templates"] else None
    if not decomposition and failed and failed[2]:
        decomposition = redecompose(opts["ask"], failed[0], failed[2], retries, system_prompt(found), reviews, opts["tools"], found)
    decomposition = decomposition or decompose(opts["ask"], problem, retries, system_prompt(found), reviews, failed[:2] if failed else None,
                                               tools=opts["tools"], templates=found)
    decomposition.examples = [e for e in examples + [(decomposition.facts, decomposition.expected)] if e[0]]
    text = opts["outputs"]["decomposer.txt"] = render(decomposition)
    opts["notify"]("decomposer", "Decomposer", "passed" if decomposition.subtasks else "failed", text,
                   "\n\n".join(e["sent"] for e in decomposition.exchanges))
    log.info("decomposer: %d subtasks\n%s", len(decomposition.subtasks), text)
    return decomposition


def library(name: str) -> list:
    """The entries of core/library/<name>.yaml."""
    return load_library(ROOT / "core" / "library" / f"{name}.yaml")


def named_templates(decomposition: Decomposition, opts: dict) -> dict[str, list]:
    """The templates the decomposer named for each subtask (with templates; names outside the library are dropped)."""
    by_name = {t.name: t for t in library("templates")} if opts["templates"] else {}
    for subtask in decomposition.subtasks:
        subtask.templates = [n for n in subtask.templates if n in by_name]
    return {s.id: [by_name[n] for n in s.templates] for s in decomposition.subtasks if s.templates}


def designer_step(decomposition: Decomposition, templates: dict, opts: dict) -> None:
    """The tests of every subtask; template_designer.txt. A subtask that applies ONE library template gets its tests
    (core/library/tests.yaml), renamed as its writer's call renames the template (a test whose predicates the call does
    not rename onto the subtask's in/visible is not run: core/validate.py runnable_tests). The template designer writes
    the tests of every other subtask: one written from nothing, and one that combines several templates (new code: the
    tests of one template would fail where another one restricts its answer sets)."""
    opts["notify"]("designer", "Template designer", "running")
    for subtask in (s for s in decomposition.subtasks if not s.reuse and s.id not in opts.get("kept", ())):  # a reuse shares the tests of its subtask; a kept one has its own
        named = templates.get(subtask.id, [])
        if len(named) == 1 and named[0].tests:
            subtask.tests = [dict(t) for t in named[0].tests]
            continue
        progress.step("activity", f"template designer: the tests of {subtask.id} ({subtask.goal})", node="designer")
        subtask.tests = template_designer.design(opts["ask"], subtask, opts.get("tools"))
        log.info("%s: %d tests by the template designer", subtask.id, len(subtask.tests))
    text = opts["outputs"]["template_designer.txt"] = "\n\n".join(tests_text(s) for s in decomposition.subtasks if not s.reuse) + "\n"
    designed = [e["sent"] for s in decomposition.subtasks for e in s.exchanges]
    opts["notify"]("designer", "Template designer", "passed" if all(s.tests for s in decomposition.subtasks if not s.reuse) else "failed",
                   text, "\n\n".join(designed))


def tests_text(subtask) -> str:
    """The tests of one subtask in template_designer.txt, and where they come from."""
    source = f"the dumbo-asp tests of the template {', '.join(subtask.templates)}" if any(t.get("template") for t in subtask.tests) else "the template designer"
    return f"{subtask.id} {subtask.goal}\n  tests from {source}:\n" + ("\n".join(f"  - {test_text(t)}" for t in subtask.tests) or "  (none)")


def writers_step(decomposition: Decomposition, templates: dict, opts: dict) -> None:
    """The writer of every subtask, up to WRITERS at the same time: a subtask is written once the subtasks it reads
    from are (upstream; for a reuse, the subtask whose code it applies again), so that its code is measured with its
    inputs (size_check); agents.txt."""
    for subtask in decomposition.subtasks:
        kept = subtask.id in opts.get("kept", ())
        opts["notify"](subtask.id, f"{subtask.id} {subtask.goal}", "passed" if kept else "pending",
                       f"% kept from the last round\n{subtask.code}" if kept else "")
    owner = {s.id: s.reuse or s.id for s in decomposition.subtasks}
    before = upstream(decomposition)
    written = [s for s in decomposition.subtasks if not s.reuse and s.id not in opts.get("kept", ())]  # a reuse has no writer (share() below), a kept one is not written again
    after = {s.id: {owner[j] for j in before[s.id]} - {s.id} for s in written}
    in_parallel(written, after, lambda s: write_subtask(s, templates.get(s.id, []), opts), lambda: share(decomposition))
    share(decomposition)
    for subtask in (s for s in decomposition.subtasks if s.reuse):
        opts["notify"](subtask.id, f"{subtask.id} {subtask.goal}", "passed" if subtask.ok else "failed",
                       f"% reuses the template of {subtask.reuse}, renamed: {subtask.rename}\n{subtask.adapters}")
        log.info("%s | reuse of %s | %s", subtask.id, subtask.reuse, "ok" if subtask.ok else "FAILED")
    pieces_out(decomposition, opts)


def in_parallel(items: list, after: dict[str, set[str]], work: Callable, finished: Callable | None = None) -> None:
    """work(item) for every item (with an id), WRITERS at a time, each once the items it comes after (after[id]) are
    done; when none is ready and none is at work (a cycle), the first one left. finished() after each one, in this
    thread. The progress events and the logs of the workers belong to the run of this thread."""
    name, pending, running, done = threading.current_thread().name, list(items), {}, set()
    ids = {item.id for item in items}

    def named(item):  # in a copy of this thread's context: the lane is set there only, never in this thread
        threading.current_thread().name = name
        progress.bind()
        return work(item)
    with ThreadPoolExecutor(WRITERS) as pool:
        while pending or running:
            ready = [item for item in pending if not (after[item.id] & ids) - done] or ([] if running else pending[:1])
            for item in ready[:WRITERS - len(running)]:
                pending.remove(item)
                running[pool.submit(contextvars.copy_context().run, named, item)] = item
            for future in wait(running, return_when=FIRST_COMPLETED)[0]:
                done.add(running.pop(future).id)
                future.result()
                if finished:
                    finished()


def pieces_out(decomposition: Decomposition, opts: dict) -> None:
    """agents.txt, templates/<id>.lp and templates/<id>.tests.yaml: the pieces of the subtasks (written again after the
    composer changed some). The tests of a template are kept with it, as the library keeps those of its templates."""
    opts["outputs"]["agents.txt"] = "\n\n".join(agent_text(s) for s in decomposition.subtasks) + "\n"
    made = [s for s in decomposition.subtasks if s.ok and s.made and not s.reuse]
    opts["outputs"] |= {f"templates/{s.id}.lp": s.made for s in made}
    opts["outputs"] |= {f"templates/{s.id}.tests.yaml": text for s in made if (text := tests_yaml(s))}


def tests_yaml(subtask) -> str:
    """The tests of a subtask on its own in/visible (those of a library template renamed as its writer applied it), in the
    form of core/library/tests.yaml, for its template tiger/<id> ("" when it has none)."""
    tests = runnable_tests(subtask)[0]
    written = lambda k, v: (" ".join(v) if k in ("exactly", "contains") else [" ".join(a) for a in v] if k == "answers" else v)
    entries = [{"template": f"tiger/{subtask.id}", "source": "tigerASP"} | {k: written(k, v) for k, v in t.items() if k != "template"} for t in tests]
    return yaml.safe_dump(entries, sort_keys=False, allow_unicode=True, width=120) if entries else ""


def write_subtask(subtask, templates: list, opts: dict) -> None:
    """The writer of one subtask."""
    label = f"{subtask.id} {subtask.goal}"
    opts["notify"](subtask.id, label, "running", agent.message(subtask))
    opts["histories"][subtask.id], opts["templates_of"][subtask.id] = [], templates
    agent.solve(subtask, templates, opts["ask"], opts["attempts"], tools_of(opts["tools"], opts["mcp"]), opts["mcp"],
                opts["histories"][subtask.id], opts.get("size"), opts.get("specific"))
    errors = "".join(f"\n% validate: {e}" for e in subtask.errors)
    opts["notify"](subtask.id, label, "passed" if subtask.ok else "failed", f"% {subtask.source}\n{subtask.code}{errors}",
                   "\n\n".join(e["sent"] for e in subtask.exchanges) or "no LLM call")
    log.info("%s | %s | %s", subtask.id, subtask.source, "ok" if subtask.ok else "FAILED: " + "; ".join(subtask.errors))


def tools_of(llm: LLM | None, mcp: bool) -> Callable | None:
    """tools(system, text, local, history) of a writer: its conversation with its tools, with the MCP solver when
    mcp (None without an LLM for it). The model of the MCP solver starts empty: every subtask is neutral, it reads
    only its own in, which its test gives; it never sees the other subtasks nor the instances."""
    if llm is None:
        return None
    return lambda system, text, local, history=None: talk(llm, system, text, [], local, history, mcp, latest=True)  # a writer keeps less (conversation.written)


STATES = ("passed", "untested", "kept: tests fail", "kept: too big", "rejected")


def state_of(subtask) -> str:
    """What became of a subtask, in STATES: passed (its checks and its tests passed); untested (its checks passed, but
    no test was run on it); kept: tests fail, kept: too big (its code is in the program although it did not pass: the
    writer ran out of attempts, or clingo measured it too big too often); rejected (no code passed its checks: it is
    left out of the program, and the run fails)."""
    if not subtask.ok:
        return "rejected"
    if subtask.stuck or agent.grounds_too_much(subtask.test_result):
        return "kept: too big"
    if subtask.test_result == "passed":
        return "passed" if runnable_tests(subtask)[0] else "untested"
    return "untested" if subtask.test_result in ("", "no test") else "kept: tests fail"


def states_of(decomposition: Decomposition) -> dict[str, dict]:
    """For each subtask: its state, the tests run on it and those not run (and why), and whether it was written for
    this problem only (specific) instead of as a neutral, reusable piece."""
    found = {}
    for s in decomposition.subtasks:
        run, skipped = runnable_tests(s)
        found[s.id] = {"state": state_of(s), "tests_run": len(run), "tests_skipped": skipped, "specific": bool(s.specific)}
    return found


def agent_text(s) -> str:
    """One subtask in agents.txt: its state, source, templates, attempts, errors of the checks, test, its writer's how and code."""
    if s.reuse:
        return f"{s.id} {s.goal}\n  state: {state_of(s)}\n  reuses the template of {s.reuse}, renamed: {s.rename}\n{s.adapters}"
    how = "".join(f"\n  | {line}" for line in s.how.splitlines())
    templates = f"  templates: {', '.join(s.templates)}" if s.templates else ""
    run, skipped = runnable_tests(s)
    tests = f"  tests run: {len(run)}" + (f", not run: {len(skipped)}" if skipped else "")
    return (f"{s.id} {s.goal}\n  state: {state_of(s)}{tests}{'  specific: ' + s.specific[:120] if s.specific else ''}\n"
            f"  source: {s.source}{templates}  attempts: {s.attempts}\n"
            f"  validate: {'; '.join(s.errors) or 'ok'}  test: {s.test_result or '-'}\n"
            f"  how (its writer):{how or ' -'}\n{s.code}")


def composer_step(problem: str, decomposition: Decomposition, attempts: int, opts: dict) -> dict:
    """The composed program and its run on the example, to program.lp and composer.txt."""
    opts["notify"]("composer", "Composer", "running")
    composed = compose(opts["ask"], decomposition, problem, attempts, lambda s, problems: refix(s, problems, opts), opts["tools"])
    pieces_out(decomposition, opts)
    composed["folded"] = program_of(decomposition)
    program = opts["outputs"]["program.lp"] = composed["folded"]
    opts["outputs"]["program_expanded.lp"] = composed["program"]
    text = opts["outputs"]["composer.txt"] = composer_text(composed)
    opts["notify"]("composer", "Composer", "failed" if composed["errors"] else "passed", program + "\n" + text,
                   "\n\n".join(e["sent"] for e in composed["exchanges"]))
    log.info("composer: %s", text.strip())
    return composed


def refix(subtask, problems: list[str], opts: dict) -> str:
    """The writer of a subtask fixes it for the problems the composer found in the assembled program, in its conversation."""
    label = f"{subtask.id} {subtask.goal}"
    opts["notify"](subtask.id, label, "running", bullets(problems))
    result = agent.fix(subtask, problems, opts["ask"], opts["attempts"], opts["templates_of"].get(subtask.id, []),
                       tools_of(opts["tools"], opts["mcp"]), opts["mcp"], opts["histories"].setdefault(subtask.id, []),
                       opts.get("size"), opts.get("specific"))
    opts["notify"](subtask.id, label, "passed" if subtask.ok else "failed", f"% {subtask.source}\n{subtask.code}\n% {result}")
    log.info("%s", result)
    return result


def composer_text(composed: dict) -> str:
    """composer.txt: the run on the example, the errors left, the subtasks left out and the answers."""
    checked = composed["report"]
    return (f"example: {checked['status']}, expected output matched: {checked['match']}\n"
            + "".join(f"error: {e}\n" for e in composed["errors"] + composed["left_out"])
            + "answers:\n" + "\n".join(" ".join(a) for a in checked["answers"]) + "\n")


def result_of(decomposition: Decomposition, composed: dict, opts: dict) -> dict:
    """Everything a run produced, with its outcome on the example; llm_calls.txt."""
    calls = [("decomposer", e) for e in decomposition.exchanges] + [(s.id, e) for s in decomposition.subtasks for e in s.exchanges]
    opts["outputs"]["llm_calls.txt"] = render_calls(calls + [("composer", e) for e in composed["exchanges"]])
    failed = composed["errors"] or composed["left_out"] or not decomposition.subtasks  # a rejected subtask is missing from the program
    return {"outcome": "FAILED" if failed else "VERIFIED" if composed["report"]["match"] else "UNVERIFIED",
            "subtask_states": states_of(decomposition),
            "templates": opts["templates"], "mcp": opts["mcp"], "tools": opts["tools"] is not None, "decomposition": asdict(decomposition),
            "instance_inputs": decomposition.inputs(), "program": composed["program"], "program_templates": composed["folded"],
            "composer_errors": composed["errors"],
            "left_out": composed["left_out"], "composer_exchanges": composed["exchanges"], "example": composed["report"],
            "outputs": opts["outputs"]}


def render_calls(calls: list[tuple[str, dict]]) -> str:
    """Every call: who made it, system prompt, message sent, raw answer and what the code found in it."""
    return "\n\n".join(f"########## {who}\n===== system\n{e['system'].strip()}\n===== sent\n{e['sent'].strip()}\n"
                       f"===== answer\n{e['answer'].strip()}\n" + "\n".join(f"% {r}" for r in e["result"]) for who, e in calls) + "\n"


def save(result: dict, folder: Path) -> None:
    """One file per role, plus result.json with everything."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in result["outputs"].items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    (folder / "result.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    (folder / "live.json").unlink(missing_ok=True)
