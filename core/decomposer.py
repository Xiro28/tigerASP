"""Decomposer: splits the problem into independent subtasks, as the decomposer of tigerASP v1, and the agent decides
what to do with them (core/decomposition.py).

Each subtask has goal, description, in and visible (the predicates it reads and defines, with neutral names), and,
with the library, the templates of the library that implement it (found with the tool search_templates,
core/template_search.py). No renaming and no adapters: the agent applies each template in the encoding, renaming its
in/visible onto the problem's predicates, and adapts what must be adapted there.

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
from core.asp import bullets, strip_think
from core.conversation import converse
from core.llm import LLM, call, prompt
from core.template_search import DESCRIPTION as SEARCH, Search

LAST = "You reached the limit of tool calls: answer now with the whole decomposition, in the required format."
EMPTY = ("Your answer was empty: everything stayed in your reasoning. Answer now with the whole decomposition, in the "
         "required format.")
_SIGNATURE = re.compile(r"([a-z_][A-Za-z0-9_']*)\s*/\s*(\d+)")


@dataclass
class Subtask:
    """One subtask: what the decomposer wrote, then the code the agent wrote for it and its tests."""

    id: str
    goal: str
    description: str = ""
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    templates: list[str] = field(default_factory=list)  # the library templates the decomposer named for it
    code: str = ""  # the agent's code (library templates expanded)
    applied: str = ""  # the agent's code as written (__apply_template__ calls not expanded)
    tests: list[dict] = field(default_factory=list)  # its tests (core/validate.py read_test)


@dataclass
class Decomposition:
    """The subtasks of a problem and its output predicates."""

    subtasks: list[Subtask] = field(default_factory=list)
    output: list[str] = field(default_factory=list)
    exchanges: list[dict] = field(default_factory=list)
    reviews: list[str] = field(default_factory=list)  # outcome of each review round: OK, corrected, or why it was kept


def system_prompt(templates: list | None = None) -> str:
    """The decomposer's system prompt; with templates, core/prompts/decomposer/templates.md (search_templates)."""
    return prompt("decomposer", templates=bool(templates))


def decompose(ask, problem: str, retries: int = 1, reviews: int = 3, tools: LLM | None = None,
              templates: list | None = None) -> Decomposition:
    """The decomposition, asked again with the reason while it cannot be read, then checked by the checker (at most
    reviews rounds). tools: the LLM, with which the turns are sent as messages; with templates the decomposer (and the
    checker's correction) has the tool search_templates over them."""
    chat = {"ask": ask, "llm": tools, "system": system_prompt(templates if tools else None), "history": [], "exchanges": []}
    if tools and templates:
        chat["local"] = {"search_templates": (SEARCH, Search(templates, tools), "keywords")}
    progress.step("activity", "decomposer: asking for the subtasks")
    decomposition = first_answer(chat, f"Problem:\n\n{problem}", retries)
    progress.step("result", f"decomposer: {len(decomposition.subtasks)} subtasks: " + "; ".join(f"{s.id} {s.goal}" for s in decomposition.subtasks))
    if decomposition.subtasks:
        decomposition = checked(chat | {"history": []}, problem, decomposition, reviews)
    return replace(decomposition, exchanges=chat["exchanges"])


def talk(chat: dict, text: str) -> tuple[Decomposition, dict]:
    """One turn of the decomposer's conversation: the decomposition read in its answer, and the exchange, recorded."""
    answer, exchange = converse(chat["ask"], chat.get("llm"), chat["system"], chat["history"], text, chat.get("local"), LAST, EMPTY)
    decomposition = parse(answer)
    exchange["result"] = json_errors(answer) or problems(decomposition) or ["ok"]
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
    """The decomposition written in an answer (empty parts when missing)."""
    answer = strip_think(answer)
    blocks = [read_json(block) for block in subtask_blocks(answer)]
    subtasks = [subtask_of(obj, k) for k, obj in enumerate((o for o in blocks if o.get("goal")), 1)]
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
    return Subtask(f"S{k}", text_of(obj.get("goal")), text_of(obj.get("description")),
                   signatures(text_of(obj.get("in"))), signatures(text_of(obj.get("visible", obj.get("out")))),
                   templates=templates_of(obj))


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


def problems(decomposition: Decomposition) -> list[str]:
    """Why the decomposition cannot be used (empty if it can)."""
    issues = [] if decomposition.subtasks else ["missing subtasks"]
    issues += [] if decomposition.output else ["write the output predicates to show in <output>, as name/arity"]
    return issues + [f"{s.id}: its in and visible share {', '.join(sorted(set(s.inputs) & set(s.outputs)))}: a subtask never "
                     "defines what it reads. Give what it defines other names: a state read at one step as state/3 and its "
                     "next value defined as next/3; the final encoding connects them" for s in decomposition.subtasks if set(s.inputs) & set(s.outputs)]


def render(decomposition: Decomposition) -> str:
    """The decomposition as text: output predicates, reviews and subtasks."""
    lines = [f"output: {', '.join(decomposition.output) or '-'}"]
    lines += [f"review: {' -> '.join(decomposition.reviews)}"] if decomposition.reviews else []
    return "\n".join(lines + [""] + [subtask_text(s) + "\n" for s in decomposition.subtasks])


def subtask_text(s: Subtask) -> str:
    """One subtask as text."""
    lines = [f"{s.id} goal: {s.goal}", f"   description: {s.description}",
             f"   in: {', '.join(s.inputs) or '-'}   visible: {', '.join(s.outputs) or '-'}"]
    return "\n".join(lines + ([f"   templates: {', '.join(s.templates)}"] if s.templates else []))
