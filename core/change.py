"""A change of a part of an encoding: the rules DEBUG and GROUND name are taken out and the new ones of WRITE take their
place; the rest stays as it is, to the letter."""
from clingo import ast

SKIPPED = ("Program", "Comment")  # what the parser gives that is no statement of the encoding


def statements(code: str) -> list[tuple[str, int, int]]:
    """The statements of the code, each as its text in one form (however it was spaced) and where it begins and ends (bytes); [] when it does
    not parse."""
    starts, found, raw = [0], [], code.encode()
    for line in raw.split(b"\n"):
        starts.append(starts[-1] + len(line) + 1)

    def add(statement) -> None:
        if statement.ast_type.name not in SKIPPED:
            begin, end = statement.location.begin, statement.location.end
            a, b, text = starts[begin.line - 1] + begin.column - 1, starts[end.line - 1] + end.column - 1, str(statement)
            if statement.ast_type.name == "Minimize" and raw[a:a + 2] != b":~":  # one for each element of a #minimize: the whole directive
                a, b = raw.rfind(b"#m", 0, a), raw.find(b".", raw.find(b"}", b)) + 1
                if found and found[-1][1] == a:
                    text = found.pop()[0] + " " + text
            found.append((text, a, b))
    try:
        ast.parse_string(code, add, logger=lambda *_: None)
    except RuntimeError:
        return []
    return found


def named(rules: list[str], code: str) -> tuple[set[str], list[str]]:
    """The statements of the code that rules copies, and the texts of rules that are none of them."""
    there, keys, unknown = {s for s, _, _ in statements(code)}, set(), []
    for text in rules:
        mine = {s for s, _, _ in statements(text.strip() if text.strip().endswith((".", "]")) else text.strip() + ".")}
        if mine and mine <= there:
            keys |= mine
        elif text.strip():
            unknown.append(text.strip())
    return keys, unknown


def text_of(code: str, keys: set[str]) -> str:
    """The statements keys of the code, as they are written in it."""
    raw = code.encode()
    return "\n".join(raw[a:b].decode() for s, a, b in statements(code) if s in keys)


def replaced(code: str, keys: set[str], new: str) -> str:
    """The code with new where the first of its statements keys is, and without them (new at the end when keys is empty). A statement of new
    that the rest already has is not written twice."""
    raw, spans = code.encode(), [(a, b) for s, a, b in statements(code) if s in keys]
    rest = {s for s, _, _ in statements(code)} - keys
    mine = new.encode()
    for s, a, b in reversed(statements(new)):
        if s in rest:
            mine = mine[:a] + mine[b:]
    new = mine.decode().strip()
    if not spans:
        return code.rstrip() + ("\n" + new if new else "") + "\n"
    out = raw
    for a, b in reversed(spans):
        out = out[:a] + (new.encode() if (a, b) == spans[0] else b"") + out[b:]
    return "\n".join(line for line in out.decode().splitlines() if line.strip()) + "\n"
