"""Decomposer: the LLM splits the problem into independent subtasks, each with goal, description, in and visible (never
how to write it: its writer decides, and its "how" is saved with the subtask), and, with templates, names the
templates of the library that implement each one (one or more). It writes no tests: a subtask gets those of its
template (core/library/tests.yaml, from dumbo-asp), else the template designer writes them (core/template_designer.py).

The answer (format in core/prompts/decomposer/system.md) also gives the output predicates to show and, if the
problem has one, the example with its expected output. It is asked again, with the reason, only when
it cannot be read. With templates (system_prompt) the same prompt gets core/prompts/decomposer/templates.md, and the
decomposer works with the tool search_templates (core/template_search.py: keywords in, the closest templates of the
library out, found by embeddings): it searches the library and may name, for each subtask, the templates that
implement it; the catalogue is never in its prompt. A subtask with the same pattern as another one is
a reuse of it ("reuse": "S1").

The decomposer works in one conversation (core/conversation.py converse: the earlier turns sent as messages), kept with
the decomposition (conversation). When its program fails, the next round decomposes again only the subtasks that
failed (redecompose): each one as a problem of its own, in a new conversation with the same system prompt; its new
subtasks take its place, on its interface, and the other subtasks are kept with their code. Only when no subtask is
named (the wiring failed) the conversation is continued with the errors (core/prompts/decomposer/again.md).

Checker: then the decomposition is checked, in rounds (DECOMPOSER_REVIEWS at most; 0: no check), by a conversation of
its own (converse: its first message and its last turn are kept, conversation.kept):
1. each subtask alone (core/prompts/decomposer_checker/system.md): a call with only the problem and that subtask, no other text, so
   that nothing else influences it; it answers OK or the issues of that subtask;
2. the whole (core/prompts/decomposer_checker/whole.md), its message headed by those evaluations (each subtask and what
   the checker said of it alone): it first reconsiders each one with
   the whole decomposition in view (an issue may be handled by another subtask; the whole may show what the single
   subtasks hide: coverage, interface), then decides: OK, or the whole corrected decomposition, which replaces the
   previous one (kept when it cannot be read) and is checked again in the next round.
The final call uses the decomposer's system prompt, so a correction keeps its format (and the template search).
"""

import json
from functools import partial
import re
from dataclasses import dataclass, field, replace

from core.asp import analyze, bullets, non_ascii, run_limited, strip_think, to_ascii
from core import progress
from core.llm import LLM, call, prompt
from core.conversation import converse
from core.template_search import DESCRIPTION as SEARCH, Search

LAST = "You reached the limit of tool calls: answer now with the whole decomposition, in the required format."
EMPTY = ("Your answer was empty: everything stayed in your reasoning. Answer now with the whole decomposition, in the "
         "required format.")

TOO_BIG_TRIES = 2  # measurements of a subtask too big (grounding or search) before it goes back to the decomposer
_SIGNATURE = re.compile(r"([a-z_][A-Za-z0-9_']*)\s*/\s*(\d+)")
_NAME = re.compile(r"[a-z][A-Za-z0-9_']*")  # a predicate name, what "rename" maps onto


@dataclass
class Subtask:
    """One subtask: what the decomposer wrote, then what the agent produced and its checks found."""

    id: str
    goal: str
    description: str = ""
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    templates: list[str] = field(default_factory=list)  # the library templates the decomposer named for it
    source: str = ""
    how: str = ""  # how its writer says its code works (its answer's <how>), saved for debugging
    code: str = ""
    applied: str = ""  # the writer's code, before dumbo-asp expands it
    made: str = ""  # the template made of its code (core/templater.py), saved in templates/<id>.lp
    tests: list[dict] = field(default_factory=list)  # its tests (core/validate.py read_test): those of its library
    # template, on the template's predicates ("template" key), else written by the template designer on its in/visible
    test_result: str = ""  # the last run of the tests: passed, no test, or what went wrong
    rename: dict[str, str] = field(default_factory=dict)  # each neutral in/visible name -> the problem's predicate it is applied
    # on (the template is applied with this renaming); {} for a subtask written on the problem's own predicates
    adapters: str = ""  # rules that reshape an input of the instance for an "in" of a different form (only when needed)
    reuse: str = ""  # the id of the subtask whose template this one applies again, with its own rename and adapters:
    # it has no code of its own (no writer); goal, in, visible and code are those of that subtask (share())
    attempts: int = 0
    errors: list[str] = field(default_factory=list)
    exchanges: list[dict] = field(default_factory=list)
    specific: str = ""  # why it was written again for this problem only, on the problem's predicates (its code grounded
    # too much: core/agent.py go_specific); "" for a neutral, reusable subtask
    too_big: int = 0  # how many times clingo measured its code grounding too much or solving too slowly (stuck)

    @property
    def ok(self) -> bool:
        """The subtask has code and its checks found no error."""
        return bool(self.code) and not self.errors

    @property
    def stuck(self) -> bool:
        """Its code was measured too big TOO_BIG_TRIES times: its writer is not asked again to make it smaller, the
        decomposer rethinks the subtask (a new round)."""
        return self.too_big >= TOO_BIG_TRIES


@dataclass
class Decomposition:
    """The subtasks of a problem, its output predicates and its example."""

    subtasks: list[Subtask] = field(default_factory=list)
    output: list[str] = field(default_factory=list)
    facts: str = ""
    expected: str = ""
    examples: list[tuple[str, str]] = field(default_factory=list)  # (facts, expected) on which the code is run: the test instance, then the example of the problem
    exchanges: list[dict] = field(default_factory=list)
    reviews: list[str] = field(default_factory=list)  # outcome of each review round: OK, corrected, or why it was kept
    conversation: list[dict] = field(default_factory=list)  # the decomposer's messages, continued when its program fails

    def inputs(self) -> list[str]:
        """Instance inputs: the problem's predicates read by some subtask (its "in" under its renaming) or adapter,
        and defined by none (no subtask's "visible" is renamed onto them, no adapter defines them)."""
        read, defined = [], set()
        for t in self.subtasks:
            read += [target(t, s) for s in t.inputs]
            defined |= {target(t, s) for s in t.outputs}
            if t.adapters and not (info := analyze(t.adapters)).error:
                read += sorted(info.used)
                defined |= info.heads
        return list(dict.fromkeys(s for s in read if s not in defined))


def target(subtask: Subtask, signature: str) -> str:
    """The problem's predicate an in/visible of a subtask is applied on: its renaming, same arity."""
    name, arity = signature.rsplit("/", 1)
    return f"{subtask.rename.get(name, name)}/{arity}"


def system_prompt(templates: list | None = None) -> str:
    """The decomposer's system prompt (core/prompts/decomposer/system.md); with templates, core/prompts/decomposer/templates.md,
    which tells it to find them with search_templates."""
    return prompt("decomposer", templates=bool(templates))


def decompose(ask, problem: str, retries: int = 1, system: str = "", reviews: int = 3,
              failed: tuple[Decomposition, list[str]] | None = None, tools: LLM | None = None,
              templates: list | None = None) -> Decomposition:
    """The decomposition, asked again with the reason while it cannot be read, then checked against the problem by the
    checker (at most reviews rounds). system: the system prompt (system_prompt(); default core/prompts/decomposer/system.md).
    failed: (an earlier decomposition, the errors of its assembled program): a new one is asked that avoids them
    (core/prompts/decomposer/again.md): in the same conversation (failed[0].conversation), the errors only.
    tools: the LLM, with which every turn is sent with the earlier ones as messages; with templates the decomposer (and
    the checker's correction of the whole) has the tool search_templates over them. Without tools it answers in one
    call (the earlier turns written in the message) and names no template."""
    chat = {"ask": ask, "llm": tools, "system": system or system_prompt(), "history": [], "exchanges": []}
    if tools and templates:
        chat["local"] = {"search_templates": (SEARCH, Search(templates, tools), "keywords")}
    text = f"Problem:\n\n{problem}"
    if failed and failed[0].conversation:  # the same conversation: what failed, and the decomposition used if the checker changed it
        chat["history"] = [dict(m) for m in failed[0].conversation]
        used = f"\n\nThe decomposition used, as the review corrected it:\n\n{render(failed[0])}" if "corrected" in " ".join(failed[0].reviews) else ""
        text = prompt("decomposer", "again", errors=bullets(failed[1])) + used
    elif failed:  # no conversation kept: the problem first, then what failed
        text += "\n\nA decomposition of it was written:\n\n" + render(failed[0]) + "\n\n" + prompt("decomposer", "again", errors=bullets(failed[1]))
    progress.step("activity", "decomposer: asking for the subtasks" + (" again, avoiding the errors of the last program" if failed else ""))
    decomposition = first_answer(chat, text, retries)
    progress.step("result", f"decomposer: {len(decomposition.subtasks)} subtasks: " + "; ".join(f"{s.id} {s.goal}" for s in decomposition.subtasks))
    if decomposition.subtasks:
        checker = chat | {"history": []}  # its own conversation; same LLM, system prompt and record of the exchanges
        decomposition = checked(checker, problem, decomposition, reviews)
    if not copied(decomposition.facts, problem):  # an example made up by the LLM is dropped, with its expected output
        decomposition = replace(decomposition, facts="", expected="")
    return replace(decomposition, exchanges=chat["exchanges"], conversation=chat["history"])


def redecompose(ask, decomposition: Decomposition, failing: dict[str, list[str]], retries: int = 1, system: str = "",
                reviews: int = 3, tools: LLM | None = None, templates: list | None = None) -> Decomposition:
    """The next round after a failed program, on the failing subtasks only (failing: id -> its problems; a reuse of a
    failing subtask fails with it): each one is decomposed as a problem of its own (subproblem()), by decompose() in a
    new conversation with the same system prompt and checker, and its new subtasks take its place (placed(); when it
    cannot be decomposed it is kept, to be written again). The other subtasks are kept as they are, with their code."""
    failing = failing | {s.id: failing[s.reuse] for s in decomposition.subtasks if s.reuse in failing}
    taken = {n for s in decomposition.subtasks for n in used_names(s)} | set(names_of(decomposition.output))
    first = max(int(s.id[1:]) for s in decomposition.subtasks) + 1
    subtasks, exchanges, reviews_of = [], [], []
    for parent in decomposition.subtasks:
        if parent.id not in failing:
            subtasks.append(parent)
            continue
        progress.step("activity", f"decomposer: {parent.id} again, as a problem of its own ({parent.goal})")
        part = decompose(ask, subproblem(parent, failing[parent.id]), retries, system, reviews, tools=tools, templates=templates)
        new = placed(parent, part, first, taken) if part.subtasks else [again(parent, f"S{first}")]
        progress.step("result", f"decomposer: {parent.id} -> " + "; ".join(f"{s.id} {s.goal}" for s in new))
        exchanges += part.exchanges
        reviews_of.append(f"{parent.id} -> {', '.join(s.id for s in new)}" + (f" ({' -> '.join(part.reviews)})" if part.reviews else ""))
        taken |= {n for s in new for n in used_names(s)}
        first += len(new)
        subtasks += new
    merged = replace(decomposition, subtasks=subtasks, exchanges=exchanges, reviews=reviews_of)
    share(merged)
    return merged


def subproblem(subtask: Subtask, why: list[str]) -> str:
    """A failing subtask as a problem of its own (core/prompts/decomposer/subproblem.md): its goal and description, its in
    given as facts, its visible to define, and why the program written for it failed."""
    return prompt("decomposer", "subproblem", goal=subtask.goal, description=subtask.description,
                  inputs=", ".join(subtask.inputs) or "none", outputs=", ".join(subtask.outputs), failed=bool(why), errors=bullets(why))


def placed(parent: Subtask, part: Decomposition, first: int, taken: set[str]) -> list[Subtask]:
    """The subtasks of the decomposition of a failing subtask, in its place: ids from S<first>; what they rename onto its
    in/visible is renamed onto what it was renamed onto; a predicate they define among themselves keeps its name unless
    the rest of the program uses it (then name_<parent id>); the adapters of the parent go with the first one."""
    ids = {s.id: f"S{first + k}" for k, s in enumerate(part.subtasks)}
    own = set(names_of(parent.inputs + parent.outputs))
    inner = {n for s in part.subtasks for n in defined_names(s)} - own
    names = {n: parent.rename.get(n, n) for n in own} | {n: free(n, parent.id, taken) for n in sorted(inner)}
    return [replace(s, id=ids[s.id], reuse=ids.get(s.reuse, ""), rename={a: names.get(b, b) for a, b in s.rename.items()},
                    adapters="\n".join(filter(None, [parent.adapters if k == 0 else "", renamed(s.adapters, names)])))
            for k, s in enumerate(part.subtasks)]


def again(parent: Subtask, new_id: str) -> Subtask:
    """A failing subtask that could not be decomposed: the same subtask, without its code, to be written again."""
    return Subtask(new_id, parent.goal, parent.description, list(parent.inputs), list(parent.outputs), list(parent.templates),
                   rename=dict(parent.rename), adapters=parent.adapters)


def defined_names(subtask: Subtask) -> set[str]:
    """The names of the predicates a subtask defines: its visible, renamed, and the heads of its adapters."""
    heads = analyze(subtask.adapters).heads if subtask.adapters else set()
    return {target(subtask, o).rsplit("/", 1)[0] for o in subtask.outputs} | {h.rsplit("/", 1)[0] for h in heads}


def used_names(subtask: Subtask) -> set[str]:
    """The names of the predicates a subtask reads or defines (renamed), with those of its adapters."""
    info = analyze(subtask.adapters) if subtask.adapters else None
    adapted = {h.rsplit("/", 1)[0] for h in (info.heads | info.used)} if info else set()
    return {target(subtask, x).rsplit("/", 1)[0] for x in subtask.inputs + subtask.outputs} | adapted


def free(name: str, owner: str, taken: set[str]) -> str:
    """name, or name_<owner> (then with a number) when the rest of the program already uses it."""
    found, k = name, 1
    while found in taken:
        found, k = f"{name}_{owner.lower()}" + (f"_{k}" if k > 1 else ""), k + 1
    return found


def renamed(code: str, names: dict[str, str]) -> str:
    """Code with the predicates named in names renamed (a name followed by its arguments)."""
    return re.sub(r"\b([a-z]\w*)(?=\s*\()", lambda m: names.get(m.group(1), m.group(1)), code)


def copied(facts: str, problem: str) -> bool:
    """Every fact of the example is written in the problem text (spaces apart)."""
    text = re.sub(r"\s+", "", problem)
    return all(f + "." in text for f in re.sub(r"\s+", "", facts).split(".") if f)


def talk(chat: dict, text: str) -> tuple[Decomposition, dict]:
    """One turn of the decomposer's conversation (the history of the earlier turns sent with it): the decomposition
    read in its answer, and the exchange, recorded."""
    decomposition, exchange = ask_once(chat, text)
    chat["exchanges"].append(exchange)
    return decomposition, exchange


def first_answer(chat: dict, text: str, retries: int) -> Decomposition:
    """The first decomposition (asked with text), asked again with the reason while it cannot be read (without
    reasoning after an empty answer)."""
    for _ in range(retries + 1):
        decomposition, exchange = talk(chat, text)
        if exchange["result"] == ["ok"]:
            break
        text = f"Your previous answer could not be used:\n{bullets(exchange['result'])}\n\nAnswer again in the required format."
        if not exchange["answer"].strip():  # it reasoned until it solved the problem and wrote nothing: ask without reasoning
            chat = chat | {"ask": partial(chat["ask"], think="false")}
    return decomposition


def checked(checker: dict, problem: str, decomposition: Decomposition, rounds: int) -> Decomposition:
    """The decomposition after the checker: each subtask alone, then the whole with the history of those evaluations;
    the same when it answers OK or when its correction cannot be read, else the corrected one (checked again, up to
    rounds). When the decomposition still has problems of its own (problems(): the decomposer's retries did not fix
    them), the whole is sent with them (core/prompts/decomposer_checker/issues.md), and a correction with fewer
    problems replaces it, even if not all are gone."""
    outcomes = []
    for _ in range(rounds):
        alone = []
        for subtask in (s for s in decomposition.subtasks if not s.reuse):  # a reuse is checked in the whole
            progress.step("activity", f"checker: {subtask.id} alone ({subtask.goal})")
            alone.append(check_alone(checker, problem, subtask))
        progress.step("activity", f"checker: the whole decomposition ({len(decomposition.subtasks)} subtasks)")
        own = problems(decomposition)
        whole = "\n\n".join(alone + [prompt("decomposer_checker", "whole", problem=problem, decomposition=render(decomposition))])
        if own:
            whole = whole.rstrip() + "\n" + prompt("decomposer_checker", "issues", problems=bullets(own))
        corrected, exchange = talk(checker, whole)
        outcomes.append(review_outcome(exchange, own, corrected))
        exchange["result"] = [outcomes[-1]]
        if not outcomes[-1].startswith("corrected"):
            break
        decomposition = corrected
    return replace(decomposition, reviews=outcomes)


def check_alone(checker: dict, problem: str, subtask: Subtask) -> str:
    """The checker's evaluation of one subtask, seen alone with the problem (no history, no other subtask): the
    subtask and the evaluation, as the message of the check of the whole shows them above its text."""
    text = f"Problem:\n\n{problem}\n\nThe subtask to check:\n{subtask_text(subtask)}"
    answer, exchange = call(checker["ask"], prompt("decomposer_checker"), text)
    verdict = "OK" if strip_think(answer).strip().upper().startswith("OK") else "issues"
    checker["exchanges"].append(exchange | {"result": [f"check {subtask.id}: {verdict}"]})
    return f"Subtask {subtask.id}, checked alone:\n{subtask_text(subtask)}\nYour evaluation: {strip_think(answer).strip()}"


def review_outcome(exchange: dict, own: list[str] | None = None, corrected: Decomposition | None = None) -> str:
    """OK, corrected, or why the correction was not used. own: the problems of the decomposition checked; a
    correction with fewer problems (and some subtasks) is used even when it still has some."""
    own = own or []
    if strip_think(exchange["answer"]).strip().upper().startswith("OK"):
        return "OK" + (f" (but it still has these problems: {'; '.join(own)})" if own else "")
    if exchange["result"] == ["ok"]:
        return "corrected"
    if own and corrected is not None and corrected.subtasks and len(exchange["result"]) < len(own):
        return "corrected, with fewer problems: " + "; ".join(exchange["result"])
    kept = f" (it has its own problems: {'; '.join(own)})" if own else ""
    return f"the correction cannot be used, the previous decomposition is kept{kept}: " + "; ".join(exchange["result"])


def ask_once(chat: dict, message: str) -> tuple[Decomposition, dict]:
    """One turn of the decomposer's conversation (with search_templates when it has it): the decomposition read, and
    the exchange with why it cannot be used."""
    answer, exchange = converse(chat["ask"], chat.get("llm"), chat["system"], chat["history"], message, chat.get("local"), LAST, EMPTY)
    decomposition = parse(answer)
    issues = json_errors(answer) or problems(decomposition)
    return decomposition, exchange | {"result": issues or ["ok"]}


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
    """The decomposition written in an answer (empty parts when missing)."""
    answer = strip_think(answer)
    blocks = [read_json(block) for block in subtask_blocks(answer)]
    subtasks = [subtask_of(obj, k) for k, obj in enumerate((o for o in blocks if o.get("goal") or o.get("reuse")), 1)]
    decomposition = Decomposition(subtasks, signatures(tag(answer, "output")), example_facts(answer), tag(answer, "expected"))
    share(decomposition)
    return decomposition


def reused(decomposition: Decomposition, subtask: Subtask) -> Subtask | None:
    """The subtask whose template a reuse applies (None when it names no subtask that is written)."""
    return next((s for s in decomposition.subtasks if s.id == subtask.reuse and not s.reuse), None)


def share(decomposition: Decomposition) -> None:
    """Each reuse takes from the subtask it reuses what it does not write: goal, description, in, visible, tests and
    the code with its how (its rename and adapters stay its own). Called again after the code of a subtask changes."""
    for s in decomposition.subtasks:
        if s.reuse and (original := reused(decomposition, s)):
            for name in ("goal", "description", "how", "inputs", "outputs", "tests", "templates",
                         "source", "code", "applied", "made", "test_result", "errors"):
                setattr(s, name, getattr(original, name))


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
    """Subtask S<k> from its json; "templates" is written only with the templates (a name outside the catalogue
    is dropped by the pipeline). A text field written as a list (gpt-oss) is read as its lines."""
    return Subtask(f"S{k}", text_of(obj.get("goal")), text_of(obj.get("description")),
                   signatures(text_of(obj.get("in"))), signatures(text_of(obj.get("visible", obj.get("out")))),
                   templates=templates_of(obj),
                   rename=renaming_of(obj.get("rename")), adapters=to_ascii(text_of(obj.get("adapters"))).strip(),
                   reuse=str(obj.get("reuse") or "").strip().upper())


def templates_of(obj: dict) -> list[str]:
    """The template names of a subtask's json: "templates" (a list, or one name), or "template" (one name)."""
    given = obj.get("templates") or obj.get("template") or []
    given = given if isinstance(given, list) else [given]
    return list(dict.fromkeys(str(t).strip().removeprefix("@dumbo/") for t in given if str(t).strip()))


def renaming_of(value) -> dict[str, str]:
    """The renaming of a subtask from its json: {neutral name: problem's name}; name/arity is read as its name."""
    if not isinstance(value, dict):
        return {}
    return {str(k).split("/")[0].strip().lstrip("_"): str(v).split("/")[0].strip() for k, v in value.items() if str(v).strip()}


def text_of(value) -> str:
    """A json value as text: a list becomes its lines."""
    return "\n".join(map(str, value)) if isinstance(value, list) else str(value or "")


def example_facts(answer: str) -> str:
    """The facts of the example in an answer ("" when missing, or when clingo cannot read them)."""
    facts = to_ascii(tag(answer, "example"))
    return "" if not facts or non_ascii(facts) or run_limited(facts)["error"] else facts


def tag(text: str, name: str) -> str:
    """Content of the first <name>...</name> block ("" if missing)."""
    match = re.search(rf"<{name}>(.*?)</{name}>", text, re.S | re.I)
    return match.group(1).strip().strip("`").strip() if match else ""


def signatures(text: str) -> list[str]:
    """The name/arity predicates written in a text, in order, without repetitions. Interface predicates are never
    local: leading underscores are dropped (__a/3 becomes a/3), since __ names are renamed when composed."""
    return list(dict.fromkeys(f"{n.lstrip('_')}/{a}" for n, a in _SIGNATURE.findall(text or "")))


def connection_issues(decomposition: Decomposition) -> list[str]:
    """Why the subtasks cannot be connected by renaming: every in/visible of a subtask must be renamed onto a predicate of
    the problem; every "in" must be an input of the instance or the "visible" of another subtask (or what an adapter
    defines); no two subtasks may define the same predicate; every output of the problem is defined by one subtask;
    adapters must parse and must not define what a subtask defines."""
    issues, defined_by = [], {}
    for s in decomposition.subtasks:
        issues += [f"{s.id}: rename its {n} onto a predicate of the problem" for n in names_of(s.inputs + s.outputs) if n not in s.rename]
        issues += [f'{s.id}: "rename" maps {k} onto "{v}", which is not a predicate name: rename onto a name only, and write in '
                   f'"adapters" the rules that give it from the input when the form differs'
                   for k, v in s.rename.items() if not _NAME.fullmatch(v)]
        for out in s.outputs:
            t = target(s, out)
            issues += [f"{s.id} and {defined_by[t]} both define {t}: rename one of them onto another predicate"] if t in defined_by else []
            defined_by.setdefault(t, s.id)
        issues += [f"{s.id}: its in {i} is renamed onto {target(s, i)}, which it defines itself" for i in s.inputs if target(s, i) in {target(s, o) for o in s.outputs}]
    issues += [f"{s.id}: it reuses {s.reuse}, which is not a subtask written in this decomposition (reuse a subtask that has its own goal)"
               for s in decomposition.subtasks if s.reuse and not reused(decomposition, s)]
    for s in decomposition.subtasks:
        if s.adapters:
            info = analyze(s.adapters)
            issues += [f"{s.id}: its adapters do not parse: {info.error}"] if info.error else []
            issues += [f"{s.id}: its adapters define {h}, which {defined_by[h]} defines" for h in sorted(info.heads) if h in defined_by]
            ran = run_limited(s.adapters, timeout=2) if not info.error else {"status": "SAT"}
            issues += [f"{s.id}: its adapters do not run in clingo: {' '.join(ran['error'].split())[:300]}"] if ran["status"] == "ERROR" else []
    issues += [f"no subtask defines the output {o}: rename the visible of the subtask that gives it onto {o.split('/')[0]}"
               for o in decomposition.output if o not in defined_by]
    arities: dict[str, set[str]] = {}
    for s in decomposition.subtasks:
        for sig in s.inputs + s.outputs:
            arities.setdefault(target(s, sig).rsplit("/", 1)[0], set()).add(f"{s.id} {sig} -> {target(s, sig)}")
    issues += [f"{name} is used with different arities: {'; '.join(sorted(uses))}: rename onto predicates of the same form"
               for name, uses in arities.items() if len({u.rsplit('/', 1)[1] for u in uses}) > 1]
    return issues


def names_of(signatures: list[str]) -> list[str]:
    """The names of name/arity signatures, in order."""
    return list(dict.fromkeys(s.rsplit("/", 1)[0] for s in signatures))


def problems(decomposition: Decomposition) -> list[str]:
    """Why the decomposition cannot be used (empty if it can)."""
    issues = []
    if not decomposition.subtasks:
        issues.append("missing subtasks")
    if not decomposition.output:
        issues.append("write the output predicates to show in <output>, as name/arity")
    issues += connection_issues(decomposition) if decomposition.subtasks else []
    return issues


def render(decomposition: Decomposition) -> str:
    """Output of the decomposer: output predicates, example and subtasks."""
    lines = [f"output: {', '.join(decomposition.output) or '-'}", f"example facts: {decomposition.facts or '-'}",
             f"expected: {decomposition.expected or '-'}", f"instance inputs: {', '.join(decomposition.inputs()) or '-'}"]
    lines += [f"test instance: {f}\nits expected output: {e or '-'}" for f, e in decomposition.examples if f != decomposition.facts]
    lines += [f"review: {' -> '.join(decomposition.reviews)}"] if decomposition.reviews else []
    lines.append("")
    for s in decomposition.subtasks:
        lines += [subtask_text(s), ""]
    return "\n".join(lines)


def subtask_text(s: Subtask) -> str:
    """One subtask as decomposer.txt and the checker show it."""
    if s.reuse:
        lines = [f"{s.id} reuse: {s.reuse} (its template applied again: {s.goal or '?'})",
                 f"   in: {', '.join(s.inputs) or '-'}   visible: {', '.join(s.outputs) or '-'}"]
        lines += [f"   rename: {', '.join(f'{k} -> {v}' for k, v in s.rename.items())}"] if s.rename else []
        lines += [f"   adapters: {' '.join(s.adapters.split())}"] if s.adapters else []
        return "\n".join(lines)
    lines = [f"{s.id} goal: {s.goal}", f"   description: {s.description}"]
    lines += [f"   in: {', '.join(s.inputs) or '-'}   visible: {', '.join(s.outputs) or '-'}"]
    lines += [f"   rename: {', '.join(f'{k} -> {v}' for k, v in s.rename.items())}"] if s.rename else []
    lines += [f"   adapters: {' '.join(s.adapters.split())}"] if s.adapters else []
    lines += [f"   templates: {', '.join(s.templates)}"] if s.templates else []
    return "\n".join(lines)
