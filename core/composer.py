"""Composer: assembles the subtasks into one program made only of templates, runs it on every example with clingo
(the deterministic validator), and its LLM analyzes it and fixes its wiring itself: the composer is one agent; the
problems in the code of a subtask go back to its writer; then again.

    Assemble (code) -> Run on the examples (clingo) -> Check (LLM) -> OK: done
        ^                    ^                           | its changed wirings: assembled and run again (rewire)
        |                    +---------------------------+
        +--------------------------------------------------+ problems in the code of a subtask: back to its writer

Every subtask is neutral: its code reads and defines its own in/visible (edge/2 -> reach/1) and knows nothing of the
problem. Assembly (by code, program_of): for every accepted subtask its template tiger/<id> (core/templater.py) and
the call that applies it with its in/visible renamed onto the problem's predicates (the renaming written by the
decomposer: dumbo-asp does it), then its adapters (rules that reshape an input of the instance where its form
differs); #defined for the instance inputs, #show for the output. The renaming and the adapters of a subtask are its
wiring. assemble() is that program expanded by dumbo-asp: what clingo runs.

The LLM of the composer (core/prompts/composer/system.md) is the same LLM as the other roles. It gets the
problem, the program of templates and its run on the examples (errors, answer sets): even when clingo finds no error
it checks that the program makes sense; it keeps its conversation across the rounds (what it said, what was done
for it). It fixes the wiring itself (until v52 two LLM roles: Validate checked, the shallow fixer rewired from its lines):
it writes the changed wirings (calls and adapters) in <wiring> blocks, with the tool rewire during its turn (the
program is assembled and run again at once, and it sees the new run) or in its answer. A changed wiring must connect
(decomposer.connection_issues) and change at most SMALL renamings and rules, else it is kept as before; a change
that breaks a program that passed the examples is undone. Its verdict: OK, the problems in the code of the
subtasks (each with the subtask where it is), or WRONG when the program is wrong beyond the wiring and small
mistakes. The problems in the code of a subtask go back to its writer, who continues its own conversation (it
remembers what it did) and fixes its code. A WRONG that names no subtask, or is still there at the last round,
makes the run fail. A reuse (decomposer: "reuse": "S1") applies the template of S1 again with its own wiring: it has
no writer, and the problems in its code go to the writer of S1. At most COMPOSER_ATTEMPTS rounds.
"""

import re

from clingo import ast
from core import progress
from core.asp import EXAMPLE_GROUND, GROUND_COUNT, SOLVE_EXAMPLE, analyze, bullets, extract_code, ground_counts, run_limited, shorten, statements, strip_think
from core.decomposer import TOO_BIG_TRIES, Decomposition, Subtask, connection_issues, names_of, share
from core.dumbo import SymbolicProgram, Template as DumboTemplate
from core.llm import prompt
from core.conversation import converse
from core.validate import check_program

SKIP = (ast.ASTType.Program, ast.ASTType.Comment)  # not rules
CALL = "__apply_template__("  # the head of the rule that applies a template
SMALL = 6  # renamings and adapter rules a fix may change in a wiring: beyond, it is a rewrite, rejected
WRONG = "WRONG"  # the composer's answer when the program is not fixable by small changes
RUN_CLINGO = ("Run any ASP code alone with clingo: the rules you want to check and the facts of a small case you choose. "
              "Gives the status, up to 3 answer sets (the shown atoms; all atoms when there is no #show) or clingo's errors.")
RUN_PROGRAM = ("Run the composed program (as clingo runs it, templates expanded) with the facts you give: input predicates "
               "of the problem, a small case you choose; add #show lines to see more predicates. Gives the status, up to "
               "3 answer sets or clingo's errors, and the ground rules counted when the grounding is too long.")
REWIRE = ("Change the wiring of some subtasks now: give the changed wirings, each in its <wiring id=\"S2\"> ... </wiring> "
          "block with its whole call and all its adapters. The program is assembled and run again on the examples; "
          "gives what was changed (or rejected, or undone) and the new run.")
LAST_CHECK = "You reached the limit of tool calls: answer now with your verdict, in the required format."
WIRING = re.compile(r'<wiring\s+id="?(S\d+)"?\s*>(.*?)</wiring>', re.S | re.I)  # a changed wiring, written by the composer
APPLY = re.compile(r'__apply_template__\(\s*"tiger/S\d+"(.*?)\)\s*\.', re.S)  # the call of a subtask's template
PAIR = re.compile(r"\(\s*([\w']+)\s*,\s*([\w']+)\s*\)")  # (old, new) in a call
LOCAL = re.compile(r"^(__\w+?)_[0-9a-f]{8}(?:_[0-9a-f]{4}){3}_[0-9a-f]{12}$")  # a local predicate, with the UUID dumbo gave it


class AssemblyError(Exception):
    """dumbo-asp cannot expand the program of templates."""


def compose(ask, decomposition: Decomposition, problem: str, attempts: int, refix=None, llm=None) -> dict:
    """Assemble, run and check the program; while the composer finds problems (at most attempts rounds) they are
    fixed and the program is assembled and run again: it changes the wirings itself (rewire), the problems in
    the code of a subtask go back to its writer (refix(subtask, problems), which continues the writer's
    conversation), even when it answers WRONG. A WRONG that names no subtask, or that is still there at the last
    round, is an error: the run fails. ask(system, user): the LLM of the composer; llm: the same LLM, with which it keeps
    its conversation as messages (core/conversation.py converse) and has its tools run_clingo, run_program and rewire
    (None: one call each turn, no tools; its changed wirings are read in its answer). Program (expanded), errors left,
    report of the last run on the examples, the exchanges with the LLM, and by_subtask: the problems left in each
    subtask (named by the composer, or measured by clingo: a grounding or a search too large), for the decomposer when the
    program fails."""
    state = {"exchanges": [],
             "left_out": [f"{s.id} left out, rejected by its checks: {'; '.join(s.errors)}" for s in decomposition.subtasks if not s.ok]}
    run_again(decomposition, state)
    last, round_ = attempts, -1
    while round_ < last:
        round_ += 1
        progress.step("activity", f"round {round_ + 1} of {last + 1}")
        problems, changed = validate(ask, decomposition, problem, state, llm)
        progress.step("result", f"composer: {'; '.join(problems) or 'OK'}{' (wiring changed)' if changed else ''}")
        if not problems and changed:
            continue  # it changed wirings and listed no problem: it checks the program again
        if not problems or not any(s.ok for s in decomposition.subtasks):
            break
        wrong = problems[0].startswith(WRONG)
        placed = sorted_out(problems, decomposition)
        measured = too_big(decomposition, state["report"].get("grounded")) | too_slow(decomposition, state["report"].get("slow"), placed)
        by_id = {s.id: s for s in decomposition.subtasks}
        for owner, line in measured.items():
            placed.setdefault(owner, []).append(line)  # too big or too slow, measured by clingo: never left to the LLM
            by_id[owner].too_big += 1
        state["by_subtask"] = {owner: list(lines) for owner, lines in placed.items()}
        stuck = [owner for owner in measured if by_id[owner].stuck]  # measured too big too often: for the decomposer
        for owner in stuck:
            placed[owner] = [line for line in placed[owner] if line != measured[owner]]
            if not placed[owner]:
                del placed[owner]
        placed = placed if refix else {}
        if round_ == last == attempts and refix and any(not by_id[o].specific and not by_id[o].stuck for o in measured):
            last += 1  # one more round: its writer writes it again for this problem only (core/agent.py fix, go_specific)
        if stuck and not placed and not changed:
            progress.step("activity", f"{', '.join(stuck)} measured too big {TOO_BIG_TRIES} times: back to the decomposer")
            break
        if round_ == last or (wrong and not placed and not changed):
            if wrong:
                state["errors"] = state["errors"] + [f"the program is wrong, not fixable by small changes: {problems[0].removeprefix(WRONG).lstrip(': ')}"]
            break
        if placed:
            back_to_writers(refix, decomposition, placed, state)
        elif not changed:
            break  # nothing was done for its problems (no subtask named, no wiring changed): asking again changes nothing
    measured = too_big(decomposition, state["report"].get("grounded")) | too_slow(decomposition, state["report"].get("slow"), {})
    if not problems:  # it answered OK: only what clingo measured on the last run is left
        state["by_subtask"] = {}
    for owner, line in measured.items():
        if line not in state.setdefault("by_subtask", {}).setdefault(owner, []):
            state["by_subtask"][owner].append(line)
    state["left_out"] = [f"{s.id} left out, rejected by its checks: {'; '.join(s.errors)}" for s in decomposition.subtasks if not s.ok]
    for key in ("validated", "validated_at"):
        state.pop(key, None)
    return state


def run_again(decomposition: Decomposition, state: dict) -> None:
    """Assemble the program and run it on the examples, into state (program, errors, report)."""
    share(decomposition)  # a reuse follows the code of the subtask it reuses, also after its writer fixed it
    progress.step("activity", "program assembled and run on the examples")
    try:
        state["program"] = assemble(decomposition)
        state["errors"], state["report"] = check(decomposition, state["program"])
    except AssemblyError as e:
        state["program"], state["errors"] = "", [str(e)]
        state["report"] = {"status": "ERROR", "answers": [], "match": None}


def sorted_out(problems: list[str], decomposition: Decomposition) -> dict[str, list[str]]:
    """The composer's problems in the code of the subtasks, line by line, by subtask (S1, S2, ...; a reuse's to the
    subtask whose code it is), for their writers. A line about a wiring ("S2 wiring") or naming no subtask goes to no
    writer: the composer fixes the wirings itself."""
    ids = {s.id for s in decomposition.subtasks if s.ok}
    owner = {s.id: s.reuse or s.id for s in decomposition.subtasks}
    placed: dict[str, list[str]] = {}
    for problem in problems:
        for line in (l.replace("**", "").strip().lstrip("-* ").strip() for l in problem.removeprefix(WRONG).lstrip(": ").splitlines()):
            named = [n for n in dict.fromkeys(re.findall(r"\bS\d+\b", line)) if n in ids]
            if not named or re.search(r"\bwiring\b", line, re.I):
                continue
            for n in named:
                said = line if owner[n] == n else f"(in {n}, your template applied again with another renaming) {line}"
                if said not in placed.setdefault(owner[n], []):
                    placed[owner[n]].append(said)
    return placed


def back_to_writers(refix, decomposition: Decomposition, placed: dict[str, list[str]], state: dict) -> None:
    """Each subtask with problems goes back to its writer; then the program is assembled and run again."""
    progress.step("activity", f"back to the writers: {', '.join(placed)}")
    result = [refix(s, placed[s.id]) for s in decomposition.subtasks if s.id in placed]
    run_again(decomposition, state)
    sent = "\n".join(f"{k}: {'; '.join(v)}" for k, v in placed.items())
    state["exchanges"].append({"system": "back to the writers", "sent": sent, "answer": "", "result": result + (state["errors"] or ["program: runs without errors"])})


def program_of(decomposition: Decomposition) -> str:
    """The program made only of templates: for every subtask that passed its checks its template and the call that
    applies it with its renaming, then its adapters; #defined for the instance inputs, #show for the output."""
    from core.templater import calls  # here: core.templater imports core.decomposer only, as we do
    parts = [f"#defined {s}." for s in decomposition.inputs()]
    for s in (t for t in decomposition.subtasks if t.ok):
        label = f"applies {', '.join(f'@dumbo/{t}' for t in s.templates)}" if s.source == "template" else s.source
        label = f"reuses the template of {s.reuse}" if s.reuse else label
        parts += [f"\n% ---- {s.id}: {s.goal} ({label})"] + ([] if s.reuse else [s.made.strip()]) + [calls(s)]
    parts.append("\n" + "\n".join(f"#show {s}." for s in decomposition.output))
    return "\n".join(parts) + "\n"


def assemble(decomposition: Decomposition) -> str:
    """The program clingo runs: program_of expanded by dumbo-asp (AssemblyError when it cannot)."""
    try:
        return expanded(program_of(decomposition))
    except Exception as e:
        raise AssemblyError(f"dumbo-asp cannot expand the program: {str(e).splitlines()[0][:300] if str(e) else type(e).__name__}") from e


def expanded(program: str) -> str:
    """The program with its __apply_template__ calls expanded by dumbo-asp, to run it with clingo; the comments
    dropped. A program without calls is returned as it is."""
    if CALL not in program:
        return program
    expansion = DumboTemplate.expand_program(SymbolicProgram.parse(program), register_templates=False)
    return "\n".join(str(r) for r in expansion if not str(r).startswith("__debug__(")) + "\n"


def rules_of(code: str) -> list[str]:
    """The rules of some code, comments and layout ignored (none when it does not parse)."""
    found: list = []
    try:
        ast.parse_string(code, lambda s: found.append(str(s)) if s.ast_type not in SKIP else None)
    except RuntimeError:
        return []
    return found


def check(decomposition: Decomposition, program: str) -> tuple[list[str], dict]:
    """Errors of a program on every example of the decomposition (test instance, example of the problem), and the
    report of the run: the first one with errors, else the first; matched when no expected output is missed and one is met."""
    runs = [check_program(program, f, e, decomposition.output) for f, e in decomposition.examples or [(decomposition.facts, decomposition.expected)]]
    errors = [f"example {k}: {e}" if len(runs) > 1 else e for k, (found, _) in enumerate(runs, 1) for e in found]
    matches = [r["match"] for _, r in runs]
    report = next((r for found, r in runs if found), runs[0][1])
    grounded = max((r.get("grounded") or {} for _, r in runs), key=lambda c: sum(c.values()))
    slow = next((r["slow"] for _, r in runs if r.get("slow")), "")
    return errors, report | {"match": False if False in matches else True if True in matches else None, "grounded": grounded, "slow": slow}


def too_big(decomposition: Decomposition, counts: dict | None) -> dict[str, str]:
    """For each subtask whose rules ground too much on an example, the line for its writer (grounded_by)."""
    return {owner: (f"on an example of the problem the grounding takes more than {EXAMPLE_GROUND} s and is stopped (the "
                    f"instances are large): in {GROUND_COUNT} s clingo made these ground rules of your code, by the predicate "
                    f"of their head (constraints by a predicate of your code in their body): {', '.join(items)}. Rewrite the rules "
                    "of the largest ones so that they make far fewer ground rules.") for owner, items in grounded_by(decomposition, counts).items()}


def too_slow(decomposition: Decomposition, stats: str | None, placed: dict[str, list[str]]) -> dict[str, str]:
    """When the solving on an example was stopped (stats: clingo's statistics of that run), the line for the writers
    of the subtasks whose guesses make the search: those with a choice rule that the composer named, else every one with a
    choice rule, else those the composer named."""
    if not stats:
        return {}
    written = [s for s in decomposition.subtasks if s.ok and not s.reuse]
    guessing = [s.id for s in written if guesses(s.made or s.code)]
    owners = [i for i in guessing if i in placed] or guessing or [s.id for s in written if s.id in placed]
    return {owner: (f"on an example of the problem the solving takes more than {SOLVE_EXAMPLE} s and is stopped: the search "
                    f"of the program is too large (clingo's statistics: {stats}). Rewrite your guess so that the search is "
                    "far smaller: fewer and tighter choices, and constraints that cut the wrong choices early.") for owner in owners}


def guesses(code: str) -> bool:
    """The code has a choice rule or a disjunction (it makes the search)."""
    return any(st.ast_type == ast.ASTType.Rule and st.head.ast_type in (ast.ASTType.Aggregate, ast.ASTType.Disjunction)
               for st in statements(code)[0])


def grounded_by(decomposition: Decomposition, counts: dict | None, shown: int = 5) -> dict[str, list[str]]:
    """The subtasks whose rules ground too much on an example (a count at least a tenth of the largest), each with
    the ground rules clingo made in GROUND_COUNT seconds, by the predicate of their head, with the names of its own code."""
    found: dict[str, list[str]] = {}
    top = max((counts or {0: 0}).values())  # a subtask gets the line when one of its counts is at least a tenth of it
    for name, count in sorted((counts or {}).items(), key=lambda item: -item[1]):
        constraint = name.startswith(":-")
        owner, own = whose(decomposition, name.removeprefix(":-"), counts)
        if constraint and not LOCAL.match(name[2:]):
            continue  # a constraint on the problem's predicates only: whose it is cannot be told
        if owner and len(found.setdefault(owner, [])) < shown and (found[owner] or count * 10 >= top):
            found[owner].append(f"{'constraints on ' if constraint else ''}{own}: {count}")
    return {owner: items for owner, items in found.items() if items}


def whose(decomposition: Decomposition, name: str, counts: dict) -> tuple[str, str]:
    """The subtask whose code defines a predicate of the program (a reuse gives the subtask it reuses), and the
    predicate's name in that code; ("", "") for an instance input or an adapter's predicate."""
    written = [s for s in decomposition.subtasks if s.ok and not s.reuse]
    local = LOCAL.match(name)
    if local:  # __name_<uuid>: the subtask whose code defines __name and the other locals with the same UUID
        uuid = name[len(local.group(1)):]
        same = {n.removeprefix(":-")[:-len(uuid)] for n in counts if n.endswith(uuid)}
        heads = {s.id: {h.rsplit("/", 1)[0] for h in analyze(s.made).heads} for s in written}
        owners = [s.id for s in written if same <= heads[s.id]] or [s.id for s in written if local.group(1) in heads[s.id]]
        return (owners[0], local.group(1).removeprefix("__")) if owners else ("", "")
    for s in decomposition.subtasks:
        for out in names_of(s.outputs):
            if s.ok and s.rename.get(out, out) == name:
                return s.reuse or s.id, out
    return "", ""


def validate(ask, decomposition: Decomposition, problem: str, state: dict, llm=None) -> tuple[list[str], bool]:
    """The problems the composer finds in the program and its run ([] when it answers OK; the errors of the run always
    count), and whether it wrote wirings in its answer (applied after it: it has not seen what they did yet). It
    keeps its conversation across the rounds (state["validated"], as messages with llm): from the second round it is
    told what was done for its last answer and gets the program again. With llm it checks its hypotheses with clingo
    (run_clingo, run_program) before it reports them, and changes wirings with rewire, seeing the new run at once."""
    counted = grounded_by(decomposition, state["report"].get("grounded"))
    shown = f"Program composed from the subtasks:\n{program_of(decomposition)}\n\n{summary(state['errors'], state['report'], counted)}"
    history = state.setdefault("validated", [])
    if history:
        done = [r for e in state["exchanges"][state["validated_at"]:] for r in e["result"]]
        text = f"What was done for your last answer:\n{bullets(done)}\n\nThe program now:\n\n{shown}"
    else:
        text = f"Problem:\n\n{problem}\n\n{shown}"
    system = prompt("composer", tools=llm is not None)
    answer, exchange = converse(ask, llm, system, history, text, checks(decomposition, state) if llm is not None else None, LAST_CHECK)
    if llm is not None and not verdict(answer):  # no verdict in the format: asked for it, in the same conversation
        answer, _ = converse(ask, llm, system, history, LAST_CHECK)
        exchange["answer"] += f"\n<<< verdict asked again:\n{answer}"
    found, wired = problems_in(answer), read_wirings(answer)
    state["exchanges"].append(exchange | {"result": [f"composer: {p}" for p in found] or [f"composer: {'wirings written' if wired else 'OK'}"]})
    state["validated_at"] = len(state["exchanges"])
    if wired:  # applied now: what happened is told in its next round
        state["exchanges"].append({"system": "the wirings of the composer's answer", "sent": answer, "answer": "",
                                   "result": apply_wirings(decomposition, state, wired)})
    return found or list(state["errors"]), bool(wired)


def checks(decomposition: Decomposition, state: dict) -> dict:
    """The tools of the composer: {name: (description, function of a "code" string)}."""
    return {"run_clingo": (RUN_CLINGO, ran), "run_program": (RUN_PROGRAM, lambda facts: ran(state["program"] + "\n" + facts)),
            "rewire": (REWIRE, lambda text: rewired(decomposition, state, text))}


def rewired(decomposition: Decomposition, state: dict, text: str) -> str:
    """The composer's tool rewire: the wirings it gives put in their subtasks (each checked; undone when they break the
    program), the program assembled and run again on the examples; what was done and the new run."""
    wired = read_wirings(text)
    if not wired:
        return 'no wiring found: give each changed wiring in its <wiring id="S2"> ... </wiring> block'
    result = apply_wirings(decomposition, state, wired)
    state["exchanges"].append({"system": "rewire (a tool of the composer)", "sent": text, "answer": "", "result": result})
    return f"{bullets(result)}\n\n{summary(state['errors'], state['report'], grounded_by(decomposition, state['report'].get('grounded')))}"


def ran(code: str) -> str:
    """What clingo gives on code, for the composer: status, answer sets or errors; the ground rules counted when the
    grounding is stopped."""
    result = run_limited(code, models=3, timeout=10, ground_limit=EXAMPLE_GROUND)
    if result["error"]:
        return f"clingo error: {result['error']}"
    lines = [f"status: {result['status']}", *result["messages"][:5]]
    lines += [f"answer sets:\n{shorten(result['answers'], 60)}"] if result["answers"] else []
    lines += [f"clingo's statistics (solving stopped after 10 s): {result['stats']}"] if result["status"] == "UNKNOWN" and result.get("stats") else []
    if any("grounding over" in m for m in result["messages"]):
        counted = ground_counts(code).most_common(8)
        lines += [f"ground rules in {GROUND_COUNT} s, by the predicate of their head: " + ", ".join(f"{k}: {v}" for k, v in counted)]
    return "\n".join(lines)


def verdict(answer: str) -> bool:
    """The composer's answer is in the required format: OK, WRONG:, problem lines naming a subtask ("- S2: ...") or
    changed wirings."""
    answer = strip_think(answer).strip()
    return answer.upper().startswith(("OK", WRONG)) or bool(re.search(r"^\s*[-*]\s*S\d", answer, re.M)) or bool(WIRING.search(answer))


def problems_in(answer: str) -> list[str]:
    """The problems the composer lists ([] when it answers OK, or only changes wirings); its <wiring> blocks apart."""
    answer = WIRING.sub("", strip_think(answer)).strip()
    if not answer or answer.upper().startswith("OK"):
        return []
    if answer.upper().startswith(WRONG):
        return [WRONG + ": " + answer[len(WRONG):].lstrip(": ").strip()]
    found = [line.strip().lstrip("-* ").strip() for line in answer.splitlines() if line.strip().startswith(("-", "*"))]
    return found or [answer]


def read_wirings(answer: str) -> dict[str, str]:
    """The wirings written by the composer (its answer, or its tool rewire): {id: its call and adapters}."""
    return {k.upper(): extract_code(code) for k, code in WIRING.findall(strip_think(answer))}


def apply_wirings(decomposition: Decomposition, state: dict, changed: dict[str, str]) -> list[str]:
    """Put the changed wirings in their subtasks (each one checked), assemble and run again; the round is undone when
    the program breaks. What happened, for the log and the fixer."""
    if not changed:
        return ["no wiring changed"]
    saved = {s.id: (s.rename, s.adapters) for s in decomposition.subtasks}
    result = [rewire(decomposition, s, changed[s.id]) if s.ok else f"{s.id}: not a subtask of the program" for s in decomposition.subtasks if s.id in changed]
    before = dict(state)
    run_again(decomposition, state)
    if breaks(state["program"], before["errors"], state["errors"]):
        errors = state["errors"]
        for s in decomposition.subtasks:
            s.rename, s.adapters = saved[s.id]
        state.update(program=before["program"], errors=before["errors"], report=before["report"])
        return result + ["the changes break the program (it does not run, or fails an example it passed): undone", *errors]
    return result + (state["errors"] or ["program: runs without errors"])


def rewire(decomposition: Decomposition, subtask: Subtask, written: str) -> str:
    """Put a changed wiring (the call with its renaming, and the adapters) in its subtask when it connects and is a
    small change; kept as before otherwise."""
    call = APPLY.search(written)
    if not call:
        return f'{subtask.id}: rejected, kept as before: write the call __apply_template__("tiger/{subtask.reuse or subtask.id}", (old, new), ...).'
    rename = {old: new for old, new in PAIR.findall(call.group(1))}
    adapters = (written[:call.start()] + written[call.end():]).strip()
    changes = sum(rename.get(n, n) != subtask.rename.get(n, n) for n in set(rename) | set(subtask.rename)) + rewritten(subtask.adapters, adapters)
    if changes > SMALL:
        return f"{subtask.id}: rejected, kept as before: {changes} renamings and rules changed, at most {SMALL} (fix the wiring, do not rewrite it)"
    old, before = (subtask.rename, subtask.adapters), set(connection_issues(decomposition))
    subtask.rename, subtask.adapters = {**{n: n for n in old[0]}, **rename} if old[0] else rename, adapters
    if issues := [i for i in connection_issues(decomposition) if i not in before]:  # what the change breaks
        subtask.rename, subtask.adapters = old
        return f"{subtask.id}: rejected, kept as before: {'; '.join(issues)}"
    return f"{subtask.id}: wiring changed"


def rewritten(old: str, new: str) -> int:
    """Rules added or removed (the larger of the two) from old to new code, names, constants and numbers apart: a
    renaming or a constant written as a string changes none."""
    shape = lambda rule: re.sub(r'"[^"]*"|[A-Za-z_][\w\']*|\d+', lambda m: "p" if rule[m.end():m.end() + 1] == "(" else "t", rule)
    before, after = [shape(r) for r in rules_of(old)], [shape(r) for r in rules_of(new)]
    removed, added = list(before), []
    for r in after:
        removed.remove(r) if r in removed else added.append(r)
    return max(len(removed), len(added))


def summary(errors: list[str], report: dict, counted: dict[str, list[str]] | None = None) -> str:
    """The run of the program on the example, for the composer, with the ground rules clingo counted when the grounding
    was too long (counted: grounded_by)."""
    answers = shorten(report["answers"][-2:], 120)
    lines = [f"Run on the example: {report['status']}, expected output matched: {report['match']}"]
    lines += [f"Note: {report['note']}"] if report.get("note") else []
    lines += [f"Answer set:\n{answers}"] if answers else []
    lines += ["Errors:", *(f"- {e}" for e in errors)] if errors else []
    lines += [f"Ground rules clingo made in {GROUND_COUNT} s on the example whose grounding was stopped, by the predicate of "
              "their head (the rules that ground the most):", *(f"- {k}: {', '.join(v)}" for k, v in counted.items())] if counted else []
    return "\n".join(lines)


def breaks(fixed: str, errors: list[str], fixed_errors: list[str]) -> bool:
    """The change is empty, does not run while the program did, or fails the example the program passed."""
    ran = not (fixed_errors and fixed_errors[0].startswith("clingo error"))
    return not fixed or (not ran and not (errors and errors[0].startswith("clingo error"))) or bool(fixed_errors and not errors)
