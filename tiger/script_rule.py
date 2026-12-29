"""What a #script of a program may do: compute terms, for its @f(...) functions, and nothing else (no main, no Lua, no
files, nothing kept between calls). The rule of tiger's checks and scoring (asp.outside_said), and of the clingo command
of the agents that run isolated (isolated.py), which has a copy of this file and of dumbo-asp's scripts.py and nothing
else of the two: import only those here."""
import re

SCRIPT = re.compile(r'#\s*script\b')
SCRIPT_SAID = ("a #script (python) may only compute on numbers, strings and symbols, for the functions of @f(...) "
               "terms (imports `from M import name` of clingo, math, itertools, functools, fractions; common "
               "built-in functions; no name starting with _), and this one does not: ")


def unsafe_scripts(text: str) -> list[str]:
    """Why the scripts of text are not harmless, by dumbo-asp's check (an allow list of Python: no files, no
    imports but a few, no attribute but a few); empty if it has none, or they are."""
    if not SCRIPT.search(text):
        return []
    from dumbo_asp.primitives.scripts import unsafe_scripts as unsafe
    return unsafe(text)


IMPURE_SAID = ("an @f(...) function of a #script (python) must be a function of its arguments, to make a term: "
               "nothing kept between calls (at the top of the script only imports, functions and constants; no "
               "global or nonlocal, no default value but a constant, nothing set on a name of the script), so that "
               "the rules compute and the script does not collect the input to solve it; this one is not: ")


def impure_scripts(text: str) -> list[str]:
    """Why the Python scripts of text are not pure: state kept between the calls of its functions (in a full3r4
    centered_door, @add_entrance(A,B,L) = 0 filled a list that @cable() then read: the whole problem solved in
    Python, right only if clingo grounded the rules in that order)."""
    if not SCRIPT.search(text):
        return []
    import ast as python
    from dumbo_asp.primitives.scripts import scripts_of
    reasons: list[str] = []

    def constant(node) -> bool:
        if isinstance(node, python.Constant):
            return True
        if isinstance(node, python.UnaryOp) and isinstance(node.op, (python.USub, python.UAdd)):
            return constant(node.operand)
        return isinstance(node, python.Tuple) and all(constant(e) for e in node.elts)

    def root(node):
        while isinstance(node, (python.Attribute, python.Subscript, python.Starred)):
            node = node.value
        return node.id if isinstance(node, python.Name) else None

    for language, code in scripts_of(text):
        if language != "python":
            continue
        try:
            tree = python.parse(code)
        except SyntaxError:
            continue  # clingo says it
        names = set()
        for statement in tree.body:
            if isinstance(statement, (python.Import, python.ImportFrom)):
                names |= {a.asname or a.name.split(".")[0] for a in statement.names}
            elif isinstance(statement, python.FunctionDef):
                names.add(statement.name)
            elif isinstance(statement, python.Assign) and constant(statement.value) and all(
                    isinstance(t, python.Name) for t in statement.targets):
                names |= {t.id for t in statement.targets}
            elif isinstance(statement, python.Expr) and isinstance(statement.value, python.Constant):
                continue  # a docstring
            else:
                reasons.append(f"line {statement.lineno}: `{python.unparse(statement).splitlines()[0]}` at the top "
                               f"of the script (only imports, functions and constants)")
        for node in python.walk(tree):
            if isinstance(node, (python.Global, python.Nonlocal)):
                reasons.append(f"line {node.lineno}: {type(node).__name__.lower()} {', '.join(node.names)}")
            elif isinstance(node, (python.FunctionDef, python.Lambda)):
                defaults = node.args.defaults + [d for d in node.args.kw_defaults if d is not None]
                if any(not constant(d) for d in defaults):
                    reasons.append(f"line {node.lineno}: a default value that is not a constant (kept between calls)")
            elif isinstance(node, (python.Assign, python.AugAssign, python.AnnAssign, python.Delete)):
                targets = node.targets if isinstance(node, (python.Assign, python.Delete)) else [node.target]
                for target in targets:
                    for t in python.walk(target):
                        if isinstance(t, (python.Attribute, python.Subscript)) and root(t) in names:
                            reasons.append(f"line {node.lineno}: `{python.unparse(t)}` set: a name of the script")
            elif (isinstance(node, python.Call) and isinstance(node.func, python.Attribute)
                  and root(node.func.value) in names and node.func.attr in MUTATORS):
                reasons.append(f"line {node.lineno}: `{python.unparse(node.func)}` changes a name of the script")
    return list(dict.fromkeys(reasons))


MUTATORS = {"append", "extend", "insert", "add", "update", "pop", "popitem", "remove", "discard", "clear",
            "setdefault", "sort", "reverse", "__setitem__", "__setattr__"}


def scripts_said(text: str) -> str | None:
    """Why the scripts of text may not run: not harmless, or with functions that keep state between calls."""
    if reasons := unsafe_scripts(text):
        return SCRIPT_SAID + "; ".join(reasons)
    if reasons := impure_scripts(text):
        return IMPURE_SAID + "; ".join(reasons)
    return None
