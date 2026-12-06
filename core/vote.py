"""Decision by vote (jev-like): a yes/no question asked VOTES times with a structured answer, a JSON schema holding one
boolean; the probability of "yes" is the fraction of true answers, and the answer is yes when most vote true (more
than half: 2 of 3).

The agent votes after a direct encoding ran with wrong results: {"continue_fixing": true} goes on fixing it,
false decomposes the problem. Each vote is a call of its own, with the seed of the LLM + its number, so that the
answers can differ (with a temperature above 0) and each one can be found again in the cache.
"""

import json
from dataclasses import is_dataclass, replace

from core.asp import strip_think

VOTES = 3  # how many times the question is asked (run.py and bench.py --votes)


def schema(field: str) -> dict:
    """The JSON schema of an answer holding one boolean."""
    return {"type": "object", "properties": {field: {"type": "boolean"}}, "required": [field]}


def vote(llm, system: str, question: str, field: str, votes: int = VOTES) -> dict:
    """The question asked votes times: the answers (True, False, or None when one cannot be read), the probability of
    True and the decision."""
    answers = [one_vote(llm, system, question, field, k) for k in range(votes)]
    p = sum(a is True for a in answers) / max(1, votes)
    return {"field": field, "question": question, "answers": answers, "p": round(p, 3), "decision": p > 0.5, "votes": votes}


def one_vote(llm, system: str, question: str, field: str, k: int):
    """One vote: the boolean of the answer (None when it cannot be read)."""
    voter = replace(llm, seed=llm.seed + k, tokens=0, calls=0, cached=0) if is_dataclass(llm) else llm
    answer = voter.ask(system, question, schema=schema(field))
    if voter is not llm:  # its tokens and calls count for the LLM of the agent
        llm.tokens, llm.calls, llm.cached = llm.tokens + voter.tokens, llm.calls + voter.calls, llm.cached + voter.cached
    return read_boolean(answer, field)


def read_boolean(answer: str, field: str):
    """The boolean field of a JSON answer (None when it cannot be read)."""
    text = strip_think(answer).strip().removeprefix("```json").strip("`").strip()
    try:
        value = json.loads(text).get(field)
    except (json.JSONDecodeError, AttributeError):
        return None
    return value if isinstance(value, bool) else None
