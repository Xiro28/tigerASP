"""The heat of an encoding: how many times each part of it changed in the encodings before it (the debugger page).

The encodings of one phase (direct, final) are compared in order, through their AST: each rule belongs to the
predicates its head defines, a constraint to the predicates of its body, a call of a template to the template; a part
changed from one encoding to the next when its rules, written with their variables renamed in order (V1, V2, ...), are
not the same set. The heat of a line is the number of changes of the part of the rule written on it; the hottest parts
are those changed most.
"""

from clingo import ast

from support.runner import head_predicates, predicates

HOTTEST = 8  # parts listed, the hottest first


def parts(code: str) -> dict[str, dict]:
    """The rules of some code by part: {key: {"rules": set of rules as written with their variables renamed, "lines":
    the lines they are on}}; {} when the code does not parse."""
    found: dict[str, dict] = {}

    def add(statement) -> None:
        if statement.ast_type != ast.ASTType.Rule:
            return
        heads = head_predicates(statement.head)
        call = "__apply_template__" in heads
        key = f"template {str(statement.head).split(',')[0].split('(', 1)[-1].strip(chr(34))}" if call else \
            ", ".join(sorted(heads)) if heads else "constraint on " + ", ".join(sorted(predicates(statement.body)) or ["-"])
        part = found.setdefault(key, {"rules": set(), "lines": set()})
        part["rules"].add(renamed(statement))
        part["lines"] |= set(range(statement.location.begin.line, statement.location.end.line + 1))
    try:
        ast.parse_string(code, add, logger=lambda *_: None)
    except RuntimeError:
        return {}
    return found


def renamed(statement) -> str:
    """A rule as written, its variables renamed V1, V2, ... in the order they first appear (the anonymous _ stays)."""
    names: dict[str, str] = {}

    class Variables(ast.Transformer):
        def visit_Variable(self, variable):
            if variable.name == "_":
                return variable
            return variable.update(name=names.setdefault(variable.name, f"V{len(names) + 1}"))
    return " ".join(str(Variables()(statement)).split())


def heats(codes: list[str]) -> list[dict]:
    """The heat of each encoding of a phase (codes, in the order they were written): {"lines": {line: changes},
    "hottest": [{"part", "changes", "lines"}], "compared": the encodings before it}. A part changes when its rules
    differ from those of the encoding before (added, removed or rewritten); an encoding that does not parse is skipped."""
    changes: dict[str, int] = {}
    before: dict[str, dict] | None = None
    found = []
    for i, code in enumerate(codes):
        now = parts(code)
        if now and before is not None:
            for key in set(now) | set(before):
                if now.get(key, {}).get("rules") != before.get(key, {}).get("rules"):
                    changes[key] = changes.get(key, 0) + 1
        before = now or before
        lines = {line: changes[key] for key, part in now.items() if changes.get(key) for line in part["lines"]}
        hottest = sorted(((key, changes[key]) for key in now if changes.get(key)), key=lambda x: -x[1])[:HOTTEST]
        found.append({"lines": lines, "hottest": [{"part": key, "changes": n, "lines": sorted(now[key]["lines"])} for key, n in hottest],
                      "compared": i})
    return found


def folder_heats(folder) -> dict[int, dict]:
    """The heat of every encoding of a folder, each against the encodings of its phase before it."""
    by_phase: dict[str, list[int]] = {}
    for k in folder.encodings():
        by_phase.setdefault(folder.encoding_info(k).get("phase", "direct"), []).append(k)
    found = {}
    for ks in by_phase.values():
        found |= dict(zip(ks, heats([folder.encoding(k) for k in ks])))
    return found
