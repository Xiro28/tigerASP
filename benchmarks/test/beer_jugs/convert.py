"""Beer Jugs (LPCP 2022, problem 2): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """jugs(A,B), the capacities of the two jugs."""
    a, b = map(int, text.split()[:2])
    return f"jugs({a},{b}).\n"


def answer(atoms: list[str], given: str) -> str:
    """The number of actions and the actions in order from the action(T,X) atoms; the actions must be numbered 1..N,
    once each."""
    actions = {}
    for a in atoms:
        m = re.fullmatch(r"action\((\d+),(\w+)\)", a)
        if not m:
            raise ValueError(f"not an action of the sequence: {a}")
        if int(m[1]) in actions:
            raise ValueError(f"two actions numbered {m[1]}")
        actions[int(m[1])] = m[2]
    if sorted(actions) != list(range(1, len(actions) + 1)):
        raise ValueError(f"the actions are not numbered 1..{len(actions)}")
    return "\n".join([str(len(actions))] + [actions[t] for t in range(1, len(actions) + 1)]) + "\n"
