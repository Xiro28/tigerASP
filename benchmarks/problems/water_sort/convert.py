"""Water Sort (LPCP 2021, problem 5): the contest's input as facts, and an answer set as the contest's output."""

import re


def facts(text: str) -> str:
    """bottles(F,E) and one water(B,P,X) per slot of the full bottles 1..F."""
    numbers = iter(text.split())
    full, empty = int(next(numbers)), int(next(numbers))
    slots = [f"water({b},{p},{next(numbers)})." for b in range(1, full + 1) for p in range(1, 5)]
    return f"bottles({full},{empty}).\n" + " ".join(slots) + "\n"


def answer(atoms: list[str], given: str) -> str:
    """The number of pours and their bottles from the pour(K,FROM,TO) atoms; the pours must be numbered 1..N,
    once each."""
    steps = {}
    for a in atoms:
        if m := re.fullmatch(r"pour\((\d+),(\d+),(\d+)\)", a):
            k, source, target = m.groups()
            if int(k) in steps:
                raise ValueError(f"two pours numbered {k}")
            steps[int(k)] = f"{source} {target}"
    if sorted(steps) != list(range(1, len(steps) + 1)):
        raise ValueError(f"the pours are not numbered 1..{len(steps)}")
    return "\n".join([str(len(steps))] + [steps[k] for k in range(1, len(steps) + 1)]) + "\n"
