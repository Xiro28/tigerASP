"""Runs the conversions written by the model (convert.py), in a process of its own: python -I conversion_run.py. stdin: {"code", "calls":
[[function, arguments]]}; stdout: [["ok", result] or ["error", why]]. The code may import only PURE and may not name what opens files, starts programs or
reaches the inside of Python: a barrier against mistakes, not against an attack."""

import ast
import json
import resource
import signal
import sys

PURE = {"re", "itertools", "collections", "math", "typing", "__future__"}
REFUSED = {"open", "exec", "eval", "compile", "input", "globals", "locals", "vars", "getattr", "setattr", "delattr", "breakpoint"}
SECONDS, MEMORY = 20, 2 << 30


def refused(tree: ast.AST) -> str:
    """Why the code is not run ("" when it is)."""
    for node in ast.walk(tree):
        modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or "."] if isinstance(node, ast.ImportFrom) else []
        if wrong := [m for m in modules if m.split(".")[0] not in PURE]:
            return f"import {wrong[0]} is not allowed"
        name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
        if name.startswith("__") or isinstance(node, ast.Name) and name in REFUSED:
            return f"{name} is not allowed"
    return ""


def main() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    given = json.load(sys.stdin)
    signal.alarm(given.get("seconds", SECONDS))
    sys.setrecursionlimit(20000)  # a search calls itself once for each choice
    PURE.update(given.get("modules", []))
    tree = ast.parse(given["code"])
    if why := refused(tree):
        sys.exit(why)
    space, results = {"__name__": "conversion"}, []
    exec(compile(tree, "conversion", "exec"), space)
    for name, arguments in given["calls"]:
        try:
            results.append(["ok", space[name](*arguments)])
        except Exception as e:  # noqa: BLE001 - told to the model
            results.append(["error", repr(e)[:300]])
    json.dump(results, sys.stdout)


if __name__ == "__main__":
    main()
