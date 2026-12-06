"""Template designer: writes the tests of a subtask whose template has none (no template of the library, or one that
dumbo-asp does not test), before its writer (core/prompts/template_designer/system.md). The code of every subtask becomes a
template, and its tests are kept with it, as dumbo-asp keeps the tests made with its templates: a few made-up facts of
its in and ALL the answer sets its code must have on them, shown on its out (answers: [] for none; the optimal ones
when it optimizes): the code's answer sets are enumerated and compared with them.

Its answer is asked again, with the reason, while some test cannot be used (RETRIES); the usable tests are kept.
"""

import json

from core.asp import analyze, atoms_of, bullets, names, run_limited, strip_think, symbol_of
from core.decomposer import Subtask, tag
from core.llm import prompt
from core.conversation import converse
from core.validate import expected_atoms, read_test

RETRIES = 1
DESIGNER = "template designer"  # the role of its exchanges, kept with those of the writer in subtask.exchanges


def design(ask, subtask: Subtask, llm=None) -> list[dict]:
    """The tests of a subtask written by the LLM (only the usable ones); its exchanges go to subtask.exchanges. An
    answer that cannot be used is asked again in the same conversation (as messages with llm: converse)."""
    history, text, tests = [], task(subtask), []
    for _ in range(RETRIES + 1):
        answer, exchange = converse(ask, llm, prompt("template_designer"), history, text)
        tests, issues = read_answer(answer, subtask)
        subtask.exchanges.append(exchange | {"role": DESIGNER, "result": issues or [f"template designer: {len(tests)} tests"]})
        if not issues:
            break
        text = f"Your previous answer could not be used:\n{bullets(issues)}\n\nAnswer again in the required format."
    return tests


def task(subtask: Subtask) -> str:
    """The subtask as the template designer gets it."""
    lines = [f"Subtask: {subtask.goal}", f"Description: {subtask.description}"]
    return "\n".join(lines + [f"In: {', '.join(subtask.inputs) or 'nothing'}", f"Visible: {', '.join(subtask.outputs) or 'nothing (a constraint)'}"])


def read_answer(answer: str, subtask: Subtask) -> tuple[list[dict], list[str]]:
    """The usable tests of an answer, and why the others (or the answer) cannot be used."""
    try:
        found = json.loads(tag(strip_think(answer), "tests") or "null")
    except json.JSONDecodeError as e:
        return [], [f"the json in <tests> is not valid ({e}): write a valid json list"]
    if not isinstance(found, list) or not found:
        return [], ["write the tests as a json list in <tests> ... </tests>"]
    tests, issues = [], []
    for k, obj in enumerate(found, 1):
        try:
            test = read_test(obj) if isinstance(obj, dict) else None
        except ValueError as e:
            issues.append(f"test {k}: {e}")
            continue
        wrong = test_issues(test, subtask) if test else ["it is not a json object"]
        issues += [f"test {k}: {w}" for w in wrong]
        tests += [] if wrong else [test]
    return tests, issues


def test_issues(test: dict, subtask: Subtask) -> list[str]:
    """Why a test cannot be used on the subtask: no list of all its answer sets, facts that clingo cannot read, that
    repeat an atom (clingo reads it once: val(3). val(3). cannot sum to 6) or of predicates outside its In, expected
    atoms outside its Visible."""
    if "answers" not in test or any(k in test for k in ("exactly", "contains", "count", "unsat")):
        return ['give "answers": the list of ALL its answer sets on the facts ([] when there is none), and nothing else to check']
    info = analyze(test["facts"]) if test["facts"] else None
    if info and (error := info.error or run_limited(test["facts"], timeout=2)["error"]):
        return [f"its facts cannot be read by clingo: {' '.join(error.split())[:300]}"]
    if repeated := repeated_facts(test["facts"]):
        return [f"its facts give {', '.join(repeated)} more than once: a fact written twice is one fact (clingo reads the facts "
                "as a set), so the code sees it once. Write facts that differ (two elements with the same value are two "
                "different atoms), or leave the case out when the In cannot tell them apart"]
    issues = [f"its facts give {s}, which is not an In ({', '.join(subtask.inputs) or 'none'})" for s in sorted(info.heads - set(subtask.inputs))] if info else []
    signatures = {f"{s.name}/{len(s.arguments)}" for s in map(symbol_of, expected_atoms(test))}
    issues += [f"it expects atoms of {s}, which is not a Visible ({', '.join(subtask.outputs) or 'none'})" for s in sorted(signatures - set(subtask.outputs))]
    return issues + [f"it counts {p}, which is not a Visible" for p in test.get("count", {}) if p not in names(subtask.outputs)]


def repeated_facts(facts: str) -> list[str]:
    """The atoms written more than once in the facts of a test (none when the facts are not plain atoms, as a range)."""
    try:
        atoms = atoms_of(facts)
    except ValueError:
        return []
    return sorted({a for a in atoms if atoms.count(a) > 1})
