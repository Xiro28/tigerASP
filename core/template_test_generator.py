"""Template test generator (template_designer in v1): the tests of a subtask without library tests, written before
its code: made-up facts of its in and ALL the answer sets on its out ([] for none; the optimal ones when it
optimizes). Asked again while a test cannot be used (RETRIES). recheck: a test the agent calls wrong is checked again,
and corrected or kept with the reason."""

import json

from core.asp import analyze, atoms_of, bullets, names, run_limited, strip_think, symbol_of
from core.decomposer import Subtask, tag
from core.llm import prompt
from core.conversation import converse
from core.validate import expected_atoms, read_test, test_text

RETRIES = 1


def generate(ask, subtask: Subtask, llm=None) -> tuple[list[dict], list[dict]]:
    """The tests of a subtask written by the LLM (only the usable ones) and its conversation (messages). An answer that
    cannot be used is asked again in the same conversation (as messages with llm: converse)."""
    history, text, tests = [], task(subtask), []
    for _ in range(RETRIES + 1):
        answer, exchange = converse(ask, llm, prompt("template_test_generator"), history, text)
        tests, issues = read_answer(answer, subtask)
        if not issues:
            break
        text = f"Your previous answer could not be used:\n{bullets(issues)}\n\nAnswer again in the required format."
    return tests, history


def recheck(ask, subtask: Subtask, objection: str, llm=None) -> tuple[list[dict], list[dict], str]:
    """The tests of a subtask checked again after the agent says one is wrong (objection): the tests (corrected, or the
    same list when kept), the conversation, and what the test generator said, as the agent reads it."""
    tests = "\n".join(f"- {test_text(t)}" for t in subtask.tests)
    history, text = [], f"{task(subtask)}\n\n" + prompt("template_test_generator", "recheck", tests=tests, objection=objection)
    for _ in range(RETRIES + 1):
        answer, _ = converse(ask, llm, prompt("template_test_generator"), history, text)
        if kept := tag(strip_think(answer), "keep"):
            return subtask.tests, history, f"the test generator checked it and keeps the tests: {kept}"
        found, issues = read_answer(answer, subtask)
        if not issues:
            return found, history, "the test generator checked it and corrected the tests (above, as they are now)"
        text = (f"Your previous answer could not be used:\n{bullets(issues)}\n\nAnswer again: all the tests, corrected, in the "
                "required format, or <keep>why the test is right</keep>.")
    return subtask.tests, history, "the test generator's correction could not be used: the tests are kept"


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
    """Why a test cannot be used: no list of its answer sets, facts clingo cannot read, a repeated atom, predicates
    outside its In, expected atoms outside its Visible."""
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
