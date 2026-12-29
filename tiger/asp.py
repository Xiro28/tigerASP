"""Running clingo: in a child process, so that a time limit also stops a grounding that does not end."""

import contextlib
import multiprocessing
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

import clingo
from dumbo_asp.primitives.clingo_options import NEGATABLE as DUMBO_NEGATABLE
from dumbo_asp.primitives.clingo_options import SEARCH_OPTIONS as DUMBO_SEARCH_OPTIONS

TIMEOUT = 20.0

# clingo's options of a program: how clingo searches, never what the program means. From the least to the most
# specific, the later one of an option replacing the earlier: TIGER_CLINGO (the environment), `clingo:` in the front
# matter of problem.md (the node's, else the root's), and those the program and its templates suggest with dumbo-asp's
# `__clingo_option__("--opt-strategy", "usc")` (resolved by dumbo-asp; also the older `%! clingo: --opt-strategy=usc`
# lines): templates.expand writes them all as one directive. tiger's own options (--models, --enum-mode, ...) come last.
CLINGO_ENV = "TIGER_CLINGO"
# below them all, tiger's own default: clingo's parallel portfolio. In fortress, one thread stayed a wall above the
# optimum for minutes, where four threads proved it at once; and only the best answer scores
# (solve only: the effort of a search, conflicts and choices, stays on one thread, where it is the same from run to
# run; and so do preferred answer sets, domRec)
THREADS = ("--parallel-mode=4",)
DIRECTIVE = re.compile(r"^[ \t]*%![ \t]*clingo:(.*)$", re.MULTILINE)
# the options of clingo's search, as dumbo-asp has them (those `__clingo_option__` can suggest)
SEARCH_OPTIONS = frozenset(f"--{o}" for o in DUMBO_SEARCH_OPTIONS)
REFUSED = "it changes what tiger checks (the answer sets, their number or the program), not how clingo searches"


def option_name(option: str) -> str:
    return option.split("=", 1)[0]


def parse_options(text: str) -> tuple[list[str], list[str]]:
    """The clingo options of text (written as on clingo's command line), and why the others are refused."""
    found, refused = [], []
    for option in str(text).split():
        name = option_name(option)
        if name in SEARCH_OPTIONS or (name.startswith("--no-") and option == name
                                      and name[5:] in DUMBO_NEGATABLE):  # a flag switched off: --no-init-moms
            found.append(option)
        elif name.startswith("--") and name[2:].replace("-", "").isalpha():
            refused.append(f"{option}: " + (REFUSED if name in KNOWN_OTHERS else "not a search option of clingo "
                                            "(these are: --opt-strategy=usc, --configuration=trendy, ...)"))
        else:
            refused.append(f"{option}: written as --name=value")
    return found, refused


KNOWN_OTHERS = frozenset({"--models", "--enum-mode", "--project", "--opt-mode", "--const",
                          "--time-limit", "--solve-limit", "--opt-stop", "--supp-models", "--mode", "--outf",
                          "--output", "--text", "--warn", "--stats", "--verbose", "--quiet", "--pre", "--opt-bound"})


def directives(program: str) -> list[str]:
    """The clingo options the program's `%! clingo:` lines ask for (the refused ones left out: lint says them)."""
    return [o for line in DIRECTIVE.findall(program) for o in parse_options(line)[0]]


def directive(options) -> str:
    """The line that asks for options in a program ('' for none)."""
    text = " ".join(options) if isinstance(options, (list, tuple)) else str(options or "").strip()
    return f"%! clingo: {text}\n" if text else ""


def merged(*groups) -> list[str]:
    """The options of the groups, a later one of an option replacing an earlier one, in their first order."""
    chosen: dict[str, str] = {}
    for group in groups:
        for option in group:
            chosen.pop(option_name(option), None)
            chosen[option_name(option)] = option
    return list(chosen.values())


def requested(program: str) -> list[str]:
    """The options program runs with: TIGER_CLINGO's, then its own directives'; and, when it declares
    `__preferred__.`, the two that keep only its preferred answer sets."""
    return merged(parse_options(os.environ.get(CLINGO_ENV, ""))[0], directives(program),
                  PREFERRED_OPTIONS if preferred(program) else ())


# `__preferred__.` (as in dumbo-asp's tests): the answer sets of the program are its preferred ones by its #heuristic
# directives, those clingo gives with --heuristic=Domain --enum-mode=domRec (one per preferred assignment of the atoms
# in #heuristic); `#heuristic p(X). [1,false]` keeps those whose p atoms are subset-minimal. What the program means,
# so checks, runs and the holdout all solve it so.
PREFERRED = re.compile(r"^[ \t]*__preferred__[ \t]*\.", re.MULTILINE)
PREFERRED_OPTIONS = ("--heuristic=Domain", "--enum-mode=domRec")
CONSEQUENCES = ("--enum-mode=brave", "--enum-mode=cautious")


def preferred(program: str) -> bool:
    return bool(PREFERRED.search(program))


@dataclass
class Model:
    atoms: list[str]  # every atom of the answer set (or of the consequences, in brave/cautious mode)
    cost: list[int] = field(default_factory=list)  # one per priority level, highest first; [] without optimization
    proven: bool = False  # an optimal answer set (--opt-mode=optN)


@dataclass
class Result:
    status: str  # SAT, UNSAT, TIMEOUT, ERROR
    models: list[Model] = field(default_factory=list)  # in the order clingo found them
    messages: list[str] = field(default_factory=list)  # clingo's errors and warnings
    horizon: int | None = None  # of an incremental program: the first horizon with an answer set

    @property
    def error(self) -> str:
        return "\n".join(self.messages)

    @property
    def optimizing(self) -> bool:
        return any(m.cost for m in self.models)

    @property
    def optimal(self) -> list[Model]:
        """The answer sets that count: the optimal ones, when the program optimizes."""
        return [m for m in self.models if m.proven] if self.optimizing else self.models


GROUNDED = "grounded"  # what the child sends once grounding ends, before it solves
HORIZON = "horizon"  # what the child of an incremental program sends at each horizon it grounds
INCREMENTAL = re.compile(r"#program\s+(?:step|check)\s*\(")
PART = re.compile(r"#program\s+(\w+)")
MAX_STEPS_ENV = "TIGER_MAX_STEPS"
MAX_STEPS = 100  # the largest horizon of an incremental program (as dumbo-asp's tests have it)


def incremental(program: str) -> bool:
    """A program with `#program step(t).` or `#program check(t).` parts: solved as clingo's incmode does. Horizon 0
    grounds base and check(0), horizon n > 0 step(n) and check(n); the external query(n) is true at horizon n only;
    the answer sets are those of the first horizon that has one."""
    return bool(INCREMENTAL.search(program))


def closed(program: str) -> str:
    """An incremental program ended in its base part: what is added after it (an example's facts, tiger's checks)
    is in base, not in the last part the program opened."""
    if not incremental(program):
        return program
    parts = PART.findall(program)
    return program if parts and parts[-1] == "base" else program.rstrip("\n") + "\n#program base.\n"


def base_part(program: str) -> str:
    """The base part of a program (the whole of one that is not incremental): an incremental program's other parts
    are grounded once per horizon, with their parameter a number, so a rule from t-1 to t there is no recursion."""
    if not incremental(program):
        return program
    kept, base = [], True
    for line in program.splitlines():
        if m := PART.search(line.split("%")[0]):
            base = m[1] == "base"
            continue
        if base:
            kept.append(line)
    return "\n".join(kept) + "\n"


def max_steps() -> int:
    try:
        return max(0, int(os.environ.get(MAX_STEPS_ENV, "") or MAX_STEPS))
    except ValueError:
        return MAX_STEPS


def _horizons(ctl: clingo.Control, limit: int):
    """The horizons of an incremental program, each grounded (as incmode): yields the horizon, once grounded."""
    for step in range(limit + 1):
        if step == 0:
            ctl.ground([("base", []), ("check", [clingo.Number(0)])])
        else:
            ctl.release_external(clingo.Function("query", [clingo.Number(step - 1)]))
            ctl.ground([("step", [clingo.Number(step)]), ("check", [clingo.Number(step)])])
        ctl.assign_external(clingo.Function("query", [clingo.Number(step)]), True)
        yield step


def _ground(ctl: clingo.Control, program: str, steps: int, conn=None, horizon: int | None = None) -> int | None:
    """Grounds program; an incremental one up to its first horizon with an answer set (None: none up to steps,
    every horizon grounded), telling conn of each horizon. With horizon, an incremental program is grounded at that
    horizon at once: base, check(0), then step(n) and check(n) up to it, in one grounding, with query(horizon) true;
    so rules in base about later steps (tiger's checks of an answer set) see the atoms of those steps."""
    if not incremental(program):
        ctl.ground([("base", [])])
        return None
    if horizon is not None:
        ctl.ground([("base", []), ("check", [clingo.Number(0)])]
                   + [(part, [clingo.Number(n)]) for n in range(1, horizon + 1) for part in ("step", "check")])
        ctl.assign_external(clingo.Function("query", [clingo.Number(horizon)]), True)
        return horizon
    for step in _horizons(ctl, steps):
        if conn is not None:
            conn.send((HORIZON, step))
        if ctl.solve(on_model=lambda m: False).satisfiable:
            return step
    return None


def _query(symbol: clingo.Symbol) -> bool:
    return symbol.type == clingo.SymbolType.Function and symbol.name == "query" and len(symbol.arguments) == 1
FOUND = "found"  # what the child sends with each answer set of a program that optimizes: on a timeout, the best
# one found so far is not lost (a judge accepts an answer set that is not proven optimal)


OUTSIDE = re.compile(r'#\s*include\s*[<"]|__input_file\w*__\s*\(')  # what reads files: clingo would read any
# file of the machine (the judge's instances, a problem's official solutions) by an absolute path, and so would
# dumbo-asp's test blocks (__input_file__), which tiger check runs
OUTSIDE_SAID = ("#include and __input_file__ are not allowed: a program and its test blocks have their own rules and "
                "the facts tiger gives them, nothing read from files")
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


def outside_said(text: str) -> str | None:
    """Why text may not run: it reads files (#include, __input_file__), or has a script that is not harmless, or
    whose functions keep state between calls (not pure)."""
    if OUTSIDE.search(text):
        return OUTSIDE_SAID
    if reasons := unsafe_scripts(text):
        return SCRIPT_SAID + "; ".join(reasons)
    if reasons := impure_scripts(text):
        return IMPURE_SAID + "; ".join(reasons)
    return None


def outside(text: str) -> bool:
    return outside_said(text) is not None


def _sandboxed() -> None:
    """The Python scripts clingo runs in this process: in dumbo-asp's sandbox (a namespace of their own, with only
    the harmless built-in functions and imports), not in __main__ with every built-in, as clingo would."""
    from dumbo_asp.primitives.scripts import SandboxedPython
    SandboxedPython.install(trusted=False)


def _add(ctl: clingo.Control, program: str) -> None:
    if said := outside_said(program):
        raise RuntimeError(said)
    if SCRIPT.search(program):
        _sandboxed()
    ctl.add("base", [], program)


def _child(program: str, options: list[str], conn, steps: int = MAX_STEPS, at: int | None = None) -> None:
    messages: list[str] = []
    try:
        ctl = clingo.Control(options, logger=lambda code, text: messages.append(text.strip()))
        _add(ctl, program)
        start = time.monotonic()
        stepping = incremental(program)
        horizon = _ground(ctl, program, steps, conn, at)
        if stepping and horizon is None:
            conn.send(Result("UNSAT", [], messages + [f"no answer set up to horizon {steps} (an incremental "
                                                      f"program: {MAX_STEPS_ENV} sets the largest horizon)"]))
            return
        conn.send((GROUNDED, time.monotonic() - start))  # a timeout then says which of the two did not end
        found: list[Model] = []

        def on_model(m: clingo.Model) -> None:
            atoms = (s for s in m.symbols(atoms=True) if not (stepping and _query(s)))
            found.append(Model(sorted(str(s) for s in atoms), list(m.cost), m.optimality_proven))
            if m.cost and not m.optimality_proven:
                conn.send((FOUND, found[-1]))

        outcome = ctl.solve(on_model=on_model)
        conn.send(Result("SAT" if outcome.satisfiable else "UNSAT", found, messages, horizon))
    except Exception as e:  # clingo raises RuntimeError on syntax errors; the logger has the details
        conn.send(Result("ERROR", [], messages or [str(e)]))
    finally:
        conn.close()


PROFILE_SECONDS = 20.0  # at most, for the profile of a grounding (after a timeout)
TEXT_SECONDS = 10.0  # of clingo --text, to name what grows in a grounding that does not end
UNNAMED = "(an aggregate or a choice)"  # a literal of clingo's own, with no atom
LINES_SHOWN = 3  # rules of the program shown for a heavy predicate
PROGRESS = "progress"  # what the profiling child sends now and then: the ground rules so far
SHOWN_PREDICATES = 5


class _Counting:
    """A clingo observer: the ground rules, the constraints, and the rules per head atom (a literal)."""

    def __init__(self, conn):
        self.conn, self.rules, self.constraints, self.heads = conn, 0, 0, {}
        self.firsts: dict[int, int] = {}  # constraints by the first literal of their body
        self.start = time.monotonic()

    def _one(self, head, body) -> None:
        self.rules += 1
        if not head:
            self.constraints += 1
            first = abs(body[0]) if body else 0
            self.firsts[first] = self.firsts.get(first, 0) + 1
        for h in set(head):
            self.heads[h] = self.heads.get(h, 0) + 1
        if self.rules % 100000 == 0:
            self.conn.send((PROGRESS, self.rules, self.constraints, time.monotonic() - self.start))

    def rule(self, choice, head, body) -> None:
        self._one(head, body)

    def weight_rule(self, choice, head, lower_bound, body) -> None:
        self._one(head, [lit for lit, _ in body])


def _profile_child(program: str, conn, steps: int = MAX_STEPS) -> None:
    try:
        ctl = clingo.Control(logger=lambda code, text: None)
        counting = _Counting(conn)
        ctl.register_observer(counting)
        _add(ctl, program)
        if incremental(program):  # every horizon grounded, as far as the time given lets it
            for _ in _horizons(ctl, steps):
                pass
        else:
            ctl.ground([("base", [])])
        named, atoms = {}, {}
        for a in ctl.symbolic_atoms:
            p = f"{a.symbol.name}/{len(a.symbol.arguments)}" if a.symbol.type == clingo.SymbolType.Function else "?"
            named[a.literal] = p
            atoms[p] = atoms.get(p, 0) + 1
        by_head: dict[str, int] = {}
        for literal, n in counting.heads.items():
            p = named.get(literal, UNNAMED)
            by_head[p] = by_head.get(p, 0) + n
        for literal, n in counting.firsts.items():  # constraints, as ":- p/2" by the first atom of their body
            p = ":- " + named[literal] if literal in named else ":- " + UNNAMED
            by_head[p] = by_head.get(p, 0) + n
        conn.send(Profile(True, time.monotonic() - counting.start, counting.rules, counting.constraints,
                          sorted(by_head.items(), key=lambda x: -x[1]), sorted(atoms.items(), key=lambda x: -x[1])))
    except Exception as e:
        conn.send(Profile(False, 0.0, 0, 0, [], [], str(e)))
    finally:
        conn.close()


def _first_atom(text: str, start: int = 0) -> str:
    """The predicate (name/arity) of the first atom in text from start, skipping `not`, aggregates' functions and
    numbers; '' when there is none."""
    i = start
    while (m := _NAME.search(text, i)) is not None:
        name, i = m.group(1), m.end()
        if name in ("not",) or (m.start() > 0 and text[m.start() - 1] == "#"):
            continue
        if i < len(text) and text[i] == "(":
            depth, arity, j = 0, 1, i
            while j < len(text):
                ch = text[j]
                depth += ch in "(["
                depth -= ch in ")]"
                if ch == "," and depth == 1:
                    arity += 1
                if depth == 0:
                    break
                j += 1
            return f"{name}/{arity}"
        return f"{name}/0"
    return ""


_NAME = re.compile(r"(?<![\w'\"])(-?_*[a-z][\w']*)")


def _text_counts(program: str, seconds: float) -> tuple[list, int, int]:
    """The ground rules clingo --text writes for program within seconds (it is stopped then), by the predicate of
    their head, a constraint as ":- p/n" by the first atom of its body: what grows, also in a grounding that does
    not end. Also the rules and the constraints counted."""
    process = subprocess.Popen([sys.executable, "-m", "clingo", "--text", "-"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    counts: dict[str, int] = {}
    totals = [0, 0]

    def read() -> None:
        for line in process.stdout:
            if line.startswith(":~") or line.startswith("#"):
                continue
            totals[0] += 1
            if line.startswith(":-"):
                totals[1] += 1
                key = ":- " + (_first_atom(line, 2) or UNNAMED)
            else:
                key = _first_atom(line) or UNNAMED
            counts[key] = counts.get(key, 0) + 1

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        process.stdin.write(program)
        process.stdin.close()
    except BrokenPipeError:
        pass
    reader.join(seconds)
    process.kill()
    process.wait()
    reader.join(1)
    return sorted(counts.items(), key=lambda x: -x[1]), totals[0], totals[1]


def rule_lines(code: str, key: str) -> list[tuple[int, str]]:
    """The rules of code (line, text) behind a key of the profile: those with the predicate in their head, or for
    ":- p/n" the constraints with it in their body."""
    from clingo import ast
    constraint, wanted = key.startswith(":- "), key.removeprefix(":- ")
    found: list[tuple[int, str]] = []

    def predicates(node) -> set[str]:
        seen: set[str] = set()

        class Visit(ast.Transformer):
            def visit_SymbolicAtom(self, atom):
                term = atom.symbol
                if term.ast_type == ast.ASTType.Function:
                    seen.add(f"{term.name}/{len(term.arguments)}")
                elif term.ast_type == ast.ASTType.SymbolicTerm and term.symbol.type == clingo.SymbolType.Function:
                    seen.add(f"{term.symbol.name}/{len(term.symbol.arguments)}")
                return atom

        for n in node if isinstance(node, (list, tuple)) else [node]:
            Visit()(n)
        return seen

    def visit(statement) -> None:
        if statement.ast_type != ast.ASTType.Rule:
            return
        head = statement.head
        is_constraint = (head.ast_type == ast.ASTType.Literal and head.atom.ast_type == ast.ASTType.BooleanConstant
                         and not head.atom.value)
        if constraint and is_constraint and wanted in predicates(list(statement.body)):
            found.append((statement.location.begin.line, " ".join(str(statement).split())))
        elif not constraint and not is_constraint and wanted in predicates(head):
            found.append((statement.location.begin.line, " ".join(str(statement).split())))

    try:
        ast.parse_string(code, visit)
    except RuntimeError:
        return []
    return found


def _count(n: int) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e4 else str(n)


_APPLY = re.compile(r'__apply_template__\(\s*"([^"]+)"')
_APPLICATION = re.compile(r"_tiger\w*?_(\d+)(?:_|/|$)")  # the expansion's suffix: _<prefix>_<n>, n counted from 1


def _applied(code: str, key: str) -> str:
    """Whose a template's own predicate is: `a template's own: @dumbo/x, applied at line 4`, when the n-th application
    of code (in the order dumbo-asp numbers them) is known; else `a template's own`."""
    found = _APPLICATION.search(key)
    applications = [(number, m.group(1)) for number, line in enumerate(code.splitlines(), 1)
                    for m in _APPLY.finditer(line.split("%", 1)[0])]
    if not found or not 0 < int(found.group(1)) <= len(applications):
        return "a template's own"
    line, name = applications[int(found.group(1)) - 1]
    return f"a template's own: {name}, applied at line {line}"


@dataclass
class Profile:
    ended: bool  # grounding ended within the time given
    seconds: float
    rules: int  # ground rules (so far, when it did not end)
    constraints: int
    by_head: list = field(default_factory=list)  # (predicate, ground rules with it in the head; ":- p/n" for the
    # constraints whose body starts with it), most first; when the grounding did not end, from clingo --text
    atoms: list = field(default_factory=list)  # (predicate, ground atoms), most first
    error: str = ""
    code: str = ""  # the program as the model wrote it: the rules behind each predicate, with their lines
    program: str = ""  # the program profiled (expanded), and the lines of it that template calls add: line ->
    origins: dict = field(default_factory=dict)  # (the template, the line of its call in code)

    def _expanded(self, key: str, most: int) -> tuple[str, int]:
        """The rules behind a key that template calls add, as they are expanded, up to most: `expanded from @x,
        applied at line n: `rule`; `rule``; and how many there are."""
        if not self.origins or most <= 0:
            return "", 0
        found = [(self.origins[line], text) for line, text in rule_lines(self.program, key) if line in self.origins]
        by: dict = {}
        for origin, text in found[:most]:
            by.setdefault(origin, []).append(f"`{text if len(text) <= 100 else text[:97] + '...'}`")
        return "; ".join(f"expanded from {name}, applied at line {line}: " + "; ".join(texts)
                         for (name, line), texts in by.items()), len(found)

    def _described(self, key: str, n: int) -> str:
        atoms = dict(self.atoms)
        what = (f"constraints on {key[3:]} {_count(n)}" if key.startswith(":- ") else
                f"{key} {_count(n)} rules" + (f" for {_count(atoms[key])} atoms" if key in atoms else ""))
        if key.removeprefix(":- ").startswith("__"):
            expanded, many = self._expanded(key, LINES_SHOWN)
            return what + f" ({_applied(self.code, key)}" + (f"; {expanded}" if expanded else "") + (
                "; ...)" if many > LINES_SHOWN else ")")
        found = rule_lines(self.code, key) if self.code else []
        expanded, many = self._expanded(key, LINES_SHOWN - len(found))
        shown = "; ".join([f"line {line}: `{text if len(text) <= 100 else text[:97] + '...'}`"
                           for line, text in found[:LINES_SHOWN]] + ([expanded] if expanded else []))
        return what + (f" ({shown}{'; ...' if len(found) + many > LINES_SHOWN else ''})" if shown else "")

    def heavy(self, ratio: float, least: int) -> str:
        """The head predicates with at least least ground rules, and ratio times more rules than atoms, as text
        (`p/3 1.2M rules for 800 atoms (line 4: ...)`); '' when none is, or the grounding did not end."""
        if self.error or not self.ended:
            return ""
        atoms = dict(self.atoms)
        return ", ".join(self._described(p, n) for p, n in self.by_head
                         if n >= least and atoms.get(p) and n >= ratio * atoms[p])

    def lines(self) -> list[str]:
        """What the profile says, for the model."""
        if self.error:
            return []
        heads = ", ".join(self._described(p, n) for p, n in self.by_head[:SHOWN_PREDICATES])
        if not self.ended:
            return [f"grounding profile: {_count(self.rules)} ground rules ({_count(self.constraints)} constraints) "
                    f"after {self.seconds:.0f}s and growing: the program grounds too much (a domain larger than "
                    f"needed, a rule that joins values independent of each other)"
                    + (f"; grounded again for {TEXT_SECONDS:g}s and counted, the most: {heads}" if heads else "")
                    + ". Rewrite those rules first; `run` on a smaller input shows how they grow; the skill grounding"]
        return [f"grounding profile: {_count(self.rules)} ground rules in {self.seconds:.0f}s "
                f"({_count(self.constraints)} constraints); the most: {heads}. A predicate with many more "
                f"rules than atoms is derived by rules that join values independent of each other (both ends of "
                f"a relation, every count, every index): split such a rule through a helper on fewer variables, or "
                f"bound its domains; the skill grounding"]


def profile(program: str, seconds: float = PROFILE_SECONDS, code: str = "", origins: dict | None = None) -> Profile:
    """Where the grounding of program goes: its ground rules per head predicate, within seconds; when it does not
    end, the totals so far, and what grows by TEXT_SECONDS of clingo --text. code: the program as the model wrote it
    (before its templates are expanded), for the lines of the rules behind each predicate; origins: the lines of
    program that template calls add (templates.origins), for the rules a template adds, as they are expanded."""
    found = _profile(program, seconds)
    found.code, found.origins = code, origins or {}
    found.program = program if origins else ""
    if not found.ended and not found.error:
        found.by_head = _text_counts(program, TEXT_SECONDS)[0]
    return found


def _profile(program: str, seconds: float) -> Profile:
    receive, send = _CONTEXT.Pipe(duplex=False)
    child = _CONTEXT.Process(target=_profile_child, args=(program, send, max_steps()), daemon=True)
    with _STARTING, _no_main():
        child.start()
    send.close()
    deadline, last = time.monotonic() + seconds, Profile(False, 0.0, 0, 0)
    try:
        while receive.poll(max(deadline - time.monotonic(), 0)):
            message = receive.recv()
            if isinstance(message, tuple) and message[:1] == (PROGRESS,):
                last = Profile(False, message[3], message[1], message[2])
                continue
            return message
        last.seconds = max(last.seconds, seconds)
        return last
    except EOFError:
        return Profile(False, 0.0, 0, 0, error="clingo crashed")
    finally:
        if child.is_alive():
            child.kill()
        child.join()


# A child is forked by a server process that has no threads (forkserver), not by this process: the agent's
# commands run clingo while rich draws a spinner in a thread, and forking a process with threads can deadlock
# the child. The server is started once, with clingo and this module already imported.
_CONTEXT = multiprocessing.get_context("forkserver")
_CONTEXT.set_forkserver_preload(["clingo", "tiger.asp"])


_STARTING = threading.Lock()  # one child starts at a time: _no_main changes the main module for every thread


@contextlib.contextmanager
def _no_main():
    """A child of the forkserver imports the main program again (its file, or its module), as __mp_main__: a script
    with no `if __name__ == "__main__"` guard would then run again in every child, and a main program with no file
    (python -, a notebook) would make every child fail. The children need only this module, so the main program is
    hidden from them while one starts."""
    main = sys.modules.get("__main__")
    if main is None:
        yield
        return
    path, spec = main.__dict__.pop("__file__", None), getattr(main, "__spec__", None)
    main.__spec__ = None  # multiprocessing reads it: None, not missing
    try:
        yield
    finally:
        main.__spec__ = spec
        if path is not None:
            main.__file__ = path


def _effort_child(program: str, options: list[str], conn, steps: int = MAX_STEPS) -> None:
    try:
        ctl = clingo.Control(options, logger=lambda code, text: None)
        _add(ctl, program)
        _ground(ctl, program, steps)
        ctl.solve()
        solvers = ctl.statistics["solving"]["solvers"]
        conn.send(int(solvers["conflicts"] + solvers["choices"]))
    except Exception:  # a program that does not run: no effort to compare
        conn.send(None)
    finally:
        conn.close()


EFFORT_TIMEOUT = 10.0  # seconds for the whole search of an example, with or without a constraint


def effort(program: str, timeout: float = EFFORT_TIMEOUT, options: tuple[str, ...] = ()) -> int | float | None:
    """The size of the whole search of program (every answer set, every optimal one when it optimizes): clingo's
    conflicts and choices; inf when it does not end within timeout, None when the program does not run."""
    receive, send = _CONTEXT.Pipe(duplex=False)
    mine = [o for o in requested(program) if option_name(o) not in {option_name(t) for t in options}]
    child = _CONTEXT.Process(target=_effort_child, args=(program, [*mine, "0", *options], send, max_steps()), daemon=True)
    with _STARTING, _no_main():
        child.start()
    send.close()
    try:
        return receive.recv() if receive.poll(timeout) else float("inf")
    except EOFError:
        return None
    finally:
        if child.is_alive():
            child.kill()
        child.join()


def _consequences(result: Result, brave: bool) -> Result:
    """The brave (in some) or cautious (in all) atoms of the answer sets of result, as clingo gives them: one model
    (domRec, which keeps the preferred answer sets, cannot be combined with clingo's consequence modes)."""
    if result.status != "SAT" or not result.models:
        return result
    sets = [set(m.atoms) for m in result.models]
    atoms = set().union(*sets) if brave else set.intersection(*sets)
    return Result("SAT", [Model(sorted(atoms))], result.messages, result.horizon)


def solve(program: str, models: int = 1, timeout: float = TIMEOUT, options: tuple[str, ...] = (),
          horizon: int | None = None) -> Result:
    """Ground and solve program: up to `models` answer sets (0: all), with clingo's options. An incremental program
    is solved at its first horizon with an answer set, or at horizon, when given. A program that declares
    `__preferred__.`: its preferred answer sets (the brave or cautious consequences of those, when asked)."""
    if preferred(program) and (asked := [o for o in options if o in CONSEQUENCES]):
        return _consequences(solve(program, 0, timeout, tuple(o for o in options if o not in CONSEQUENCES), horizon),
                             asked[-1] == "--enum-mode=brave")
    context = _CONTEXT
    receive, send = context.Pipe(duplex=False)
    mine = [o for o in merged(() if preferred(program) else THREADS, requested(program))
            if option_name(o) not in {option_name(t) for t in options}]
    child = context.Process(target=_child, args=(program, [*mine, str(models), *options], send, max_steps(), horizon),
                            daemon=True)
    with _STARTING, _no_main():
        child.start()
    send.close()
    deadline, grounded, found, horizon = time.monotonic() + timeout, None, [], None
    try:
        while receive.poll(max(deadline - time.monotonic(), 0)):
            message = receive.recv()
            if isinstance(message, tuple) and message[:1] == (GROUNDED,):
                grounded = message[1]
                continue
            if isinstance(message, tuple) and message[:1] == (HORIZON,):
                horizon = message[1]
                continue
            if isinstance(message, tuple) and message[:1] == (FOUND,):
                found.append(message[1])
                continue
            return message
        if grounded is None and horizon is not None:  # an incremental program, still looking for its horizon
            return Result("TIMEOUT", found, [f"no answer within {timeout:g}s: an incremental program, at horizon "
                                             f"{horizon} with no answer set before it (each horizon grounded and "
                                             f"solved in turn)"])
        return Result("TIMEOUT", found, [f"no answer within {timeout:g}s: " + (
            "grounding did not end (too many ground rules, or a recursion whose numbers grow without bound)"
            if grounded is None else f"grounding ended in {grounded:.1f}s, the search did not")], horizon)
    except EOFError:
        return Result("ERROR", [], ["clingo crashed"])
    finally:
        if child.is_alive():
            child.kill()
        child.join()


def parse_atoms(text: str) -> list[str]:
    """The ground atoms of a text of facts (`a(1). b.`), via clingo itself; ValueError when it is not that."""
    messages: list[str] = []
    ctl = clingo.Control(logger=lambda code, msg: messages.append(msg.strip()))
    if SCRIPT.search(text):  # facts only; and no script runs in this process
        raise ValueError("a text of facts has no #script")
    try:
        _add(ctl, text)
        ctl.ground([("base", [])])
    except RuntimeError:
        raise ValueError("not a set of facts: " + " ".join(messages)) from None
    atoms = [s for s in ctl.symbolic_atoms]
    if any(not s.is_fact for s in atoms):
        raise ValueError(f"not a set of facts: {text.strip()[:80]}")
    return sorted(str(s.symbol) for s in atoms)


def signature(text: str) -> tuple[str, int]:
    """'move/3' -> ('move', 3); ValueError when it is not one."""
    name, slash, arity = text.strip().rpartition("/")
    if not slash or not arity.isdigit() or not name or not (name[0].islower() or name[0] == "_") \
            or not name.replace("_", "").replace("'", "").isalnum():
        raise ValueError(f"not a predicate signature (name/arity): {text!r}")
    return name, int(arity)


def predicate(atom: str) -> tuple[str, int]:
    """The predicate of a ground atom, as (name, arity)."""
    symbol = clingo.parse_term(atom)
    if symbol.type != clingo.SymbolType.Function or not symbol.name:
        return "", -1
    return symbol.name, len(symbol.arguments)


def project(atoms: list[str], signatures: list[str]) -> list[str]:
    """The atoms (as text) whose predicate is in signatures."""
    wanted = {signature(s) for s in signatures}
    return sorted(a for a in atoms if predicate(a) in wanted)


def shown_as_rules(code: str, signatures: list[str]) -> str:
    """code with every `#show p(X) : body.` that writes an output predicate (signatures) as the rule it stands for,
    `p(X) :- body.`: tiger reads the atoms of an answer set, and a term shown is no atom (29 Dec 2026: a right program
    written so was rejected on every instance, its answer read as empty). Only for a predicate that occurs nowhere else
    in code, else the rule could change the program. The lines keep their numbers; a code clingo cannot parse is left."""
    if "#show" not in code:
        return code
    from clingo import ast
    used, named, shows = set(), set(), []

    def look(node, template: bool = False) -> None:
        kind = getattr(node, "ast_type", None)
        if kind == ast.ASTType.SymbolicAtom:
            f = node.symbol
            while f.ast_type == ast.ASTType.UnaryOperation:
                f = f.argument
            if f.ast_type == ast.ASTType.Function:
                used.add((f.name, len(f.arguments)))
                template = template or f.name == "__apply_template__"
        elif kind == ast.ASTType.Function and template:
            named.add(node.name)  # a predicate given to a template: with no arity
        elif kind == ast.ASTType.SymbolicTerm and template:
            named.add(str(node.symbol))
        for key in (node.child_keys if kind is not None else ()):
            child = getattr(node, key)
            for c in (child if isinstance(child, ast.ASTSequence) else [child]):
                if c is not None:
                    look(c, template)

    def visit(statement) -> None:
        look(statement)
        if statement.ast_type == ast.ASTType.ShowTerm and statement.term.ast_type == ast.ASTType.Function:
            shows.append(statement)

    try:
        wanted = {signature(s) for s in signatures}
        ast.parse_string(code, visit, logger=lambda c, m: None)
    except (RuntimeError, ValueError):  # said where the program or the signatures are checked
        return code
    lines = code.encode().splitlines(keepends=True)  # clingo's columns count bytes
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    data = b"".join(lines)
    for s in reversed(shows):
        sig = (s.term.name, len(s.term.arguments))
        if sig not in wanted or sig in used or s.term.name in named:
            continue
        begin, end = (starts[at.line - 1] + at.column - 1 for at in (s.location.begin, s.location.end))
        body = "; ".join(map(str, s.body))
        rule = f"{s.term}{' :- ' if body else ''}{body}." + "\n" * data[begin:end].count(b"\n")
        data = data[:begin] + rule.encode() + data[end:]
    return data.decode()


def signature_of_atom(atom: str) -> tuple[str, int]:
    """'p(1,(2,3))' -> ('p', 2): the predicate of a ground atom, as parse_atoms gives it."""
    symbol = clingo.parse_term(atom)
    return symbol.name, len(symbol.arguments)
