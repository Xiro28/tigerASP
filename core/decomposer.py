"""Decomposer: splits the problem into independent subtasks, as the decomposer of tigerASP v1, and the agent decides
what to do with them (core/decomposition.py).

Each subtask has goal, description, in and visible (the predicates it reads and defines, with neutral names), and,
with the library, the templates of the library that implement it (found with the tool search_templates,
core/template_search.py). As in v1, the decomposer also wires the subtasks, before any code: "rename" maps each in and
visible onto a predicate of the problem, "adapters" are rules that give an in from the instance (another form, a pair,
a step more) or connect two subtasks (the next state onto the state); a subtask with the pattern of another one is
written {"reuse": "S1", "rename": ..., "adapters": ...}: S1's template applied again with its own wiring. The wiring
is checked in code (connection_issues: every in and visible renamed, every in given by the instance, a subtask or an
adapter, one arity per predicate, adapters that run, every output defined) and an answer with issues is asked again;
the final encoding starts with this wiring (core/decomposition.py wiring). On 2026-12-10 (v3n) the final encodings
wrote the adaptation themselves, after the templates: robeep passed pos/3 to a template of pos/2 and never connected
its next_pos, UNSAT on every instance, while v1, wired by the decomposer, was 10/10.

The answer (format in core/prompts/decomposer/system.md) also gives the output predicates to show. It is asked again,
with the reason, when it cannot be read. Then a checker reviews it in rounds (DECOMPOSER_REVIEWS at most; 0: no
check), in a conversation of its own:
1. each subtask alone (core/prompts/decomposer_checker/system.md): only the problem and that subtask, OK or its issues;
2. the whole (core/prompts/decomposer_checker/whole.md), headed by those evaluations: OK, or the whole corrected
   decomposition, which replaces the previous one (kept when it cannot be read) and is checked again.
The correction is asked with the decomposer's system prompt, so it keeps its format (and the template search).
"""

import json
import re
from dataclasses import dataclass, field, replace
from functools import partial

from support import progress
from core.asp import analyze, bullets, run_limited, strip_think
from core.conversation import converse
from core.llm import LLM, call, prompt
from core.template_search import DESCRIPTION as SEARCH, Search

LAST = "You reached the limit of tool calls: answer now with the whole decomposition, in the required format."
EMPTY = ("Your answer was empty: everything stayed in your reasoning. Answer now with the whole decomposition, in the "
         "required format.")
_SIGNATURE = re.compile(r"([a-z_][A-Za-z0-9_']*)\s*/\s*(\d+)")
_NAME = re.compile(r"[a-z][A-Za-z0-9_']*")


@dataclass
class Subtask:
    """One subtask: what the decomposer wrote, then the code the agent wrote for it and its tests."""

    id: str
    goal: str
    description: str = ""
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    templates: list[str] = field(default_factory=list)  # the library templates the decomposer named for it
    rename: dict[str, str] = field(default_factory=dict)  # each in/visible name -> the problem's predicate it is applied on
    adapters: str = ""  # rules giving an in from the instance or from another subtask, when the form differs
    reuse: str = ""  # the id of the subtask whose template this one applies again, with its own rename and adapters
    code: str = ""  # the agent's code (library templates expanded)
    applied: str = ""  # the agent's code as written (__apply_template__ calls not expanded)
    tests: list[dict] = field(default_factory=list)  # its tests (core/validate.py read_test)


@dataclass
class Decomposition:
    """The subtasks of a problem and its output predicates."""

    subtasks: list[Subtask] = field(default_factory=list)
    output: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)  # connection issues left after the retries (connection_issues)
    exchanges: list[dict] = field(default_factory=list)
    reviews: list[str] = field(default_factory=list)  # outcome of each review round: OK, corrected, or why it was kept


def system_prompt(templates: list | None = None) -> str:
    """The decomposer's system prompt; with templates, core/prompts/decomposer/templates.md (search_templates)."""
    return prompt("decomposer", templates=bool(templates))


def decompose(ask, problem: str, retries: int = 1, reviews: int = 3, tools: LLM | None = None,
              templates: list | None = None, instance: list[str] | None = None) -> Decomposition:
    """The decomposition, asked again with the reason while it cannot be read or its wiring does not connect, then
    checked by the checker (at most reviews rounds). tools: the LLM, with which the turns are sent as messages; with
    templates the decomposer (and the checker's correction) has the tool search_templates over them; instance: the
    predicates the instances give (name/arity), for the check of the wiring."""
    chat = {"ask": ask, "llm": tools, "system": system_prompt(templates if tools else None), "history": [], "exchanges": [],
            "instance": instance}
    if tools and templates:
        chat["local"] = {"search_templates": (SEARCH, Search(templates, tools), "keywords")}
    progress.step("activity", "decomposer: asking for the subtasks")
    decomposition = first_answer(chat, f"Problem:\n\n{problem}", retries)
    progress.step("result", f"decomposer: {len(decomposition.subtasks)} subtasks: " + "; ".join(f"{s.id} {s.goal}" for s in decomposition.subtasks))
    if decomposition.subtasks:
        decomposition = checked(chat | {"history": []}, problem, decomposition, reviews)
    return replace(decomposition, exchanges=chat["exchanges"], issues=connection_issues(decomposition, instance) if decomposition.subtasks else [])


def talk(chat: dict, text: str) -> tuple[Decomposition, dict]:
    """One turn of the decomposer's conversation: the decomposition read in its answer, and the exchange, recorded."""
    answer, exchange = converse(chat["ask"], chat.get("llm"), chat["system"], chat["history"], text, chat.get("local"), LAST, EMPTY)
    decomposition = parse(answer)
    exchange["result"] = json_errors(answer) or problems(decomposition, chat.get("instance")) or ["ok"]
    chat["exchanges"].append(exchange)
    return decomposition, exchange


def first_answer(chat: dict, text: str, retries: int) -> Decomposition:
    """The first decomposition, asked again with the reason while it cannot be read (without reasoning after an empty
    answer)."""
    for _ in range(retries + 1):
        decomposition, exchange = talk(chat, text)
        if exchange["result"] == ["ok"]:
            break
        text = f"Your previous answer could not be used:\n{bullets(exchange['result'])}\n\nAnswer again in the required format."
        if not exchange["answer"].strip():
            chat = chat | {"ask": partial(chat["ask"], think="false")}
    return decomposition


def checked(checker: dict, problem: str, decomposition: Decomposition, rounds: int) -> Decomposition:
    """The decomposition after the checker: each subtask alone, then the whole with those evaluations; the same when
    it answers OK or when its correction cannot be read, else the corrected one (checked again, up to rounds)."""
    outcomes = []
    for _ in range(rounds):
        alone = [check_alone(checker, problem, s) for s in decomposition.subtasks]
        progress.step("activity", f"checker: the whole decomposition ({len(decomposition.subtasks)} subtasks)")
        whole = "\n\n".join(alone + [prompt("decomposer_checker", "whole", problem=problem, decomposition=render(decomposition))])
        corrected, exchange = talk(checker, whole)
        outcomes.append(review_outcome(exchange))
        exchange["result"] = [outcomes[-1]]
        if outcomes[-1] != "corrected":
            break
        decomposition = corrected
    return replace(decomposition, reviews=outcomes)


def check_alone(checker: dict, problem: str, subtask: Subtask) -> str:
    """The checker's evaluation of one subtask, seen alone with the problem, as the message of the whole shows it."""
    progress.step("activity", f"checker: {subtask.id} alone ({subtask.goal})")
    text = f"Problem:\n\n{problem}\n\nThe subtask to check:\n{subtask_text(subtask)}"
    answer, exchange = call(checker["ask"], prompt("decomposer_checker"), text)
    verdict = "OK" if strip_think(answer).strip().upper().startswith("OK") else "issues"
    checker["exchanges"].append(exchange | {"result": [f"check {subtask.id}: {verdict}"]})
    return f"Subtask {subtask.id}, checked alone:\n{subtask_text(subtask)}\nYour evaluation: {strip_think(answer).strip()}"


def review_outcome(exchange: dict) -> str:
    """OK, corrected, or why the correction was not used."""
    if strip_think(exchange["answer"]).strip().upper().startswith("OK"):
        return "OK"
    if exchange["result"] == ["ok"]:
        return "corrected"
    return "the correction cannot be used, the previous decomposition is kept: " + "; ".join(exchange["result"])


def json_errors(answer: str) -> list[str]:
    """Why the json of some <subtask> blocks cannot be read (empty when every block is valid json)."""
    errors = []
    for k, block in enumerate(subtask_blocks(answer), 1):
        try:
            json.loads(block)
        except json.JSONDecodeError as e:
            errors.append(f"the json of <subtask> block {k} is not valid ({e}): write valid json")
    return errors


def parse(answer: str) -> Decomposition:
    """The decomposition written in an answer (empty parts when missing). A subtask that reuses another one takes its
    goal, description, interface and templates."""
    answer = strip_think(answer)
    blocks = [read_json(block) for block in subtask_blocks(answer)]
    subtasks = [subtask_of(obj, k) for k, obj in enumerate((o for o in blocks if o.get("goal") or o.get("reuse")), 1)]
    written = {s.id: s for s in subtasks if not s.reuse}
    for s in subtasks:
        if (original := written.get(s.reuse)):
            s.goal, s.description = original.goal, original.description
            s.inputs, s.outputs, s.templates = list(original.inputs), list(original.outputs), list(original.templates)
    return Decomposition(subtasks, signatures(tag(answer, "output")))


def subtask_blocks(answer: str) -> list[str]:
    """The content of the <subtask> blocks of an answer."""
    return re.findall(r"<subtask>(.*?)</subtask>", strip_think(answer), re.S | re.I)


def read_json(block: str) -> dict:
    """The json object of a block ({} when it is not valid json: json_errors says why)."""
    try:
        found = json.loads(block)
    except json.JSONDecodeError:
        return {}
    return found if isinstance(found, dict) else {}


def subtask_of(obj: dict, k: int) -> Subtask:
    """Subtask S<k> from its json. A text field written as a list (gpt-oss) is read as its lines."""
    rename = obj.get("rename") if isinstance(obj.get("rename"), dict) else {}
    return Subtask(f"S{k}", text_of(obj.get("goal")), text_of(obj.get("description")),
                   signatures(text_of(obj.get("in"))), signatures(text_of(obj.get("visible", obj.get("out")))),
                   templates=templates_of(obj), rename={str(k).strip(): str(v).strip() for k, v in rename.items()},
                   adapters=text_of(obj.get("adapters")).strip(), reuse=str(obj.get("reuse") or "").strip())


def templates_of(obj: dict) -> list[str]:
    """The template names of a subtask's json: "templates" (a list, or one name), or "template" (one name)."""
    given = obj.get("templates") or obj.get("template") or []
    given = given if isinstance(given, list) else [given]
    return list(dict.fromkeys(str(t).strip().removeprefix("@dumbo/") for t in given if str(t).strip()))


def text_of(value) -> str:
    """A json value as text: a list becomes its lines."""
    return "\n".join(map(str, value)) if isinstance(value, list) else str(value or "")


def tag(text: str, name: str) -> str:
    """Content of the first <name>...</name> block ("" if missing)."""
    match = re.search(rf"<{name}>(.*?)</{name}>", text, re.S | re.I)
    return match.group(1).strip().strip("`").strip() if match else ""


def signatures(text: str) -> list[str]:
    """The name/arity predicates written in a text, in order, without repetitions (leading underscores dropped)."""
    return list(dict.fromkeys(f"{n.lstrip('_')}/{a}" for n, a in _SIGNATURE.findall(text or "")))


def problems(decomposition: Decomposition, instance: list[str] | None = None) -> list[str]:
    """Why the decomposition cannot be used (empty if it can): its parts, then its wiring (connection_issues)."""
    issues = [] if decomposition.subtasks else ["missing subtasks"]
    issues += [] if decomposition.output else ["write the output predicates to show in <output>, as name/arity"]
    issues += [f"{s.id}: its in and visible share {', '.join(sorted(set(s.inputs) & set(s.outputs)))}: a subtask never "
               "defines what it reads. Give what it defines other names: a state read at one step as state/3 and its "
               "next value defined as next/3; an adapter connects them" for s in decomposition.subtasks if set(s.inputs) & set(s.outputs)]
    return issues + (connection_issues(decomposition, instance) if decomposition.subtasks else [])


def target(s: Subtask, signature: str) -> str:
    """The problem's predicate a subtask's in/visible is applied on (name/arity): its renaming, with the same arity."""
    name, arity = signature.rsplit("/", 1)
    return f"{s.rename.get(name, name)}/{arity}"


def names_of(signatures: list[str]) -> list[str]:
    """The names of name/arity signatures, in order."""
    return list(dict.fromkeys(s.rsplit("/", 1)[0] for s in signatures))


def connection_issues(decomposition: Decomposition, instance: list[str] | None = None) -> list[str]:
    """Why the subtasks do not connect (empty when they do), checked in code as in v1: every in/visible renamed onto a
    predicate name; no two subtasks define the same predicate, none reads what it defines; a reuse names a subtask
    written here; adapters parse, run and never define what a subtask defines or the instance gives; every in is given
    by the instance, by a subtask or by an adapter (instance: the predicates the instances give; not checked without);
    every output of the problem is defined by a subtask or an adapter; each predicate has one arity everywhere (the
    instance, the renamed in/visible, the adapters)."""
    issues, defined_by, written = [], {}, {s.id for s in decomposition.subtasks if not s.reuse}
    for s in decomposition.subtasks:
        issues += [f'{s.id}: "rename" has no {n}: rename every in and visible onto the predicate of the problem it is applied on'
                   for n in names_of(s.inputs + s.outputs) if n not in s.rename]
        issues += [f'{s.id}: "rename" maps {k} onto "{v}", which is not a predicate name: rename onto a name only, and write '
                   'in "adapters" the rules that give it when the form differs' for k, v in s.rename.items() if not _NAME.fullmatch(v)]
        for out in s.outputs:
            t = target(s, out)
            issues += [f"{s.id} and {defined_by[t]} both define {t}: rename one of them onto another predicate"] if t in defined_by else []
            defined_by.setdefault(t, s.id)
        issues += [f"{s.id}: its in {i} is renamed onto {target(s, i)}, which it defines itself" for i in s.inputs
                   if target(s, i) in {target(s, o) for o in s.outputs}]
        issues += [f"{s.id}: it reuses {s.reuse}, which is not a subtask written in this decomposition (reuse a subtask "
                   "that has its own goal)"] if s.reuse and s.reuse not in written else []
    given, adapted, arities = set(instance or []), set(), {}
    for sig in given:
        arities.setdefault(sig.rsplit("/", 1)[0], set()).add(f"the instance {sig}")
    for s in decomposition.subtasks:
        for sig in s.inputs + s.outputs:
            arities.setdefault(target(s, sig).rsplit("/", 1)[0], set()).add(f"{s.id} {sig} -> {target(s, sig)}")
        if not s.adapters:
            continue
        info = analyze(s.adapters)
        if info.error:
            issues.append(f"{s.id}: its adapters do not parse: {info.error}")
            continue
        ran = run_limited(s.adapters, timeout=2)
        issues += [f"{s.id}: its adapters do not run in clingo: {' '.join(ran['error'].split())[:300]}"] if ran["status"] == "ERROR" else []
        issues += [f"{s.id}: its adapters define {h}, which {defined_by[h]} defines" for h in sorted(info.heads) if h in defined_by]
        issues += [f"{s.id}: its adapters define {h}, which the instance gives" for h in sorted(info.heads & given)]
        adapted |= info.heads
        for sig in info.heads | info.used:
            arities.setdefault(sig.rsplit("/", 1)[0], set()).add(f"{s.id} adapters {sig}")
    if instance is not None:
        sources = given | set(defined_by) | adapted
        for s in decomposition.subtasks:
            issues += [f"{s.id}: its in {i} is renamed onto {target(s, i)}, which nothing gives: not the instance "
                       f"({', '.join(sorted(given)) or 'none'}), no subtask, no adapter. Rename it onto one of them, or "
                       "write the adapter that gives it" for i in s.inputs if target(s, i) not in sources]
    issues += [f"no subtask defines the output {o}: rename the visible of the subtask that gives it onto {o.split('/')[0]}, "
               "or write the adapter that gives it" for o in decomposition.output if o not in set(defined_by) | adapted]
    issues += [f"{name} is used with different arities: {'; '.join(sorted(uses))}: rename onto predicates of the same form, "
               "or write adapters that reshape them" for name, uses in arities.items() if len({u.rsplit('/', 1)[1] for u in uses}) > 1]
    return list(dict.fromkeys(issues))


def render(decomposition: Decomposition) -> str:
    """The decomposition as text: output predicates, reviews and subtasks."""
    lines = [f"output: {', '.join(decomposition.output) or '-'}"]
    lines += [f"review: {' -> '.join(decomposition.reviews)}"] if decomposition.reviews else []
    return "\n".join(lines + [""] + [subtask_text(s) + "\n" for s in decomposition.subtasks])


def subtask_text(s: Subtask) -> str:
    """One subtask as text, with its wiring."""
    lines = [f"{s.id} reuses {s.reuse}: {s.goal}" if s.reuse else f"{s.id} goal: {s.goal}"]
    lines += [] if s.reuse else [f"   description: {s.description}"]
    lines += [f"   in: {', '.join(s.inputs) or '-'}   visible: {', '.join(s.outputs) or '-'}"]
    lines += [f"   templates: {', '.join(s.templates)}"] if s.templates and not s.reuse else []
    lines += [f"   rename: {', '.join(f'{k} -> {v}' for k, v in s.rename.items())}"] if s.rename else []
    return "\n".join(lines + ([f"   adapters: {' '.join(s.adapters.split())}"] if s.adapters else []))
