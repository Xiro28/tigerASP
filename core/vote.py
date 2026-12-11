"""The votes (the best plan, the difficulty of a plan): a question asked VOTES times with a JSON schema of one number, 1..n; the most voted wins.
Each vote has the seed of the LLM + its number, and reasons at VOTE_THINK."""

import json
from dataclasses import is_dataclass, replace

from core.asp import strip_think
from core.llm import env

VOTES = 3  # how many times the question is asked (run.py and bench.py --votes)
VOTE_THINK = env("VOTE_THINK", "low")  # reasoning of a vote: low (gpt-oss cannot turn it off: low keeps it short), false: none


def choice_schema(field: str, options: int) -> dict:
    """The JSON schema of an answer holding one number, 1..options."""
    return {"type": "object", "properties": {field: {"type": "integer", "enum": list(range(1, options + 1))}}, "required": [field]}


def choose(llm, system: str, question: str, field: str, options: int, votes: int = VOTES) -> dict:
    """The question asked votes times, its answer one of 1..options: the answers (None when one cannot be read), the
    votes of each option and the decision, the option with the most votes (the first of them on a tie)."""
    answers = [read_choice(one_vote(llm, system, question, choice_schema(field, options), k), field, options) for k in range(votes)]
    counts = {n: answers.count(n) for n in range(1, options + 1)}
    best = max(counts, key=lambda n: (counts[n], -n))
    return {"field": field, "question": question, "answers": answers, "counts": counts, "decision": best, "votes": votes}


def one_vote(llm, system: str, question: str, form: dict, k: int) -> str:
    """One vote: the answer, under the schema form, with the seed of the LLM + k, reasoning at VOTE_THINK."""
    voter = replace(llm, seed=llm.seed + k, tokens=0, calls=0, cached=0) if is_dataclass(llm) else llm
    answer = voter.ask(system, question, think=VOTE_THINK, schema=form)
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
