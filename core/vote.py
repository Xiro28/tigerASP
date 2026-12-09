"""Decision by vote (jev-like): a yes/no question asked VOTES times with a structured answer, a JSON schema holding one
boolean; the probability of "yes" is the fraction of true answers, and the answer is yes when most vote true (more
than half: 2 of 3).

The agent votes after a direct encoding ran with wrong results: {"continue_fixing": true} goes on fixing it,
false decomposes the problem. A choice among options (choose) is a vote too: the answer is a number, 1..n, and the
option with the most votes wins ({"best": 2}: the second of the plans of a piece of code). Each vote is a call of its own, with the seed of the LLM + its number, so that the
answers can differ (with a temperature above 0) and each one can be found again in the cache. A vote does not
reason (think false): on 2026-12-09 gemma4 reasoned 10 minutes on the vote between writing directly and decomposing,
two of its three answers were cut by MAX_TOKENS and came back empty, and the empty votes made it decompose.
"""

import json
from dataclasses import is_dataclass, replace

from core.asp import strip_think

VOTES = 3  # how many times the question is asked (run.py and bench.py --votes)


def schema(field: str) -> dict:
    """The JSON schema of an answer holding one boolean."""
    return {"type": "object", "properties": {field: {"type": "boolean"}}, "required": [field]}


def choice_schema(field: str, options: int) -> dict:
    """The JSON schema of an answer holding one number, 1..options."""
    return {"type": "object", "properties": {field: {"type": "integer", "enum": list(range(1, options + 1))}}, "required": [field]}


def vote(llm, system: str, question: str, field: str, votes: int = VOTES) -> dict:
    """The question asked votes times: the answers (True, False, or None when one cannot be read), the probability of
    True and the decision."""
    answers = [read_boolean(one_vote(llm, system, question, schema(field), k), field) for k in range(votes)]
    p = sum(a is True for a in answers) / max(1, votes)
    return {"field": field, "question": question, "answers": answers, "p": round(p, 3), "decision": p > 0.5, "votes": votes}


def choose(llm, system: str, question: str, field: str, options: int, votes: int = VOTES) -> dict:
    """The question asked votes times, its answer one of 1..options: the answers (None when one cannot be read), the
    votes of each option and the decision, the option with the most votes (the first of them on a tie)."""
    answers = [read_choice(one_vote(llm, system, question, choice_schema(field, options), k), field, options) for k in range(votes)]
    counts = {n: answers.count(n) for n in range(1, options + 1)}
    best = max(counts, key=lambda n: (counts[n], -n))
    return {"field": field, "question": question, "answers": answers, "counts": counts, "decision": best, "votes": votes}


def one_vote(llm, system: str, question: str, form: dict, k: int) -> str:
    """One vote: the answer, under the schema form, with the seed of the LLM + k, without reasoning."""
    voter = replace(llm, seed=llm.seed + k, tokens=0, calls=0, cached=0) if is_dataclass(llm) else llm
    answer = voter.ask(system, question, think="false", schema=form)
    if voter is not llm:  # its tokens and calls count for the LLM of the agent
        llm.tokens, llm.calls, llm.cached = llm.tokens + voter.tokens, llm.calls + voter.calls, llm.cached + voter.cached
    return answer


def read_choice(answer: str, field: str, options: int):
    """The number of a JSON answer, 1..options (None when it cannot be read)."""
    text = strip_think(answer).strip().removeprefix("```json").strip("`").strip()
    try:
        value = json.loads(text).get(field)
    except (json.JSONDecodeError, AttributeError):
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= options else None


def read_boolean(answer: str, field: str):
    """The boolean field of a JSON answer (None when it cannot be read)."""
    text = strip_think(answer).strip().removeprefix("```json").strip("`").strip()
    try:
        value = json.loads(text).get(field)
    except (json.JSONDecodeError, AttributeError):
        return None
    return value if isinstance(value, bool) else None
