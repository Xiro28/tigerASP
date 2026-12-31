"""clingo helpers: run a program, read which predicates some code defines, uses and gives as facts, rename the predicate of an atom."""

import multiprocessing
import multiprocessing.connection
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

import clingo
from clingo import ast

from core import causes
from core.llm import env

# clingo cuts its messages by bytes: one that splits a character that is not ASCII cannot be decoded, and its callback then ends the process.
clingo.core._to_str = lambda text: clingo.core._ffi.string(text).decode(errors="replace")

HINTS = env("AST_HINTS", "on") != "off"  # what the parsed code says of an error, a wrong answer or a heavy grounding ("off", an ablation: only what clingo and the check of the answers say)

# What LLMs write in place of clingo's operators: typographic characters, and =< (Prolog) for <=
_ASCII = {"≠": "!=", "≤": "<=", "≥": ">=", "−": "-", "‑": "-", "–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "\u00a0": " ",
          "=<": "<="}
# Parse errors whose cause clingo does not say
_HINTS = {"unexpected EOF": "the code ends inside a rule: every rule must end with a period",
          "unexpected <": "less-or-equal is <= in clingo, never =<",
          "unexpected :": "inside { } an atom must come before the colon; to count, write #count{ X : ... }"}


DIRECTIVE = re.compile(r"#\s*(include|script|program)\b")  # what would read or run something outside the code, or split it into parts: never allowed


def directive_error(code: str) -> str:
    """Why code cannot run when it holds #include, #script or #program, outside its comments ("" when it holds none): the
    code is ASP alone, and an instance's facts come from the framework, so nothing outside the folder is ever read; it is
    one program, as only the part base is run, and the facts, written after the code, would be in its last part."""
    found = next((m.group(1) for line in code.splitlines() if (m := DIRECTIVE.search(line.split("%", 1)[0]))), "")
    if found == "program":
        return "#program is not allowed: the code is one program, all of it run at once; write its rules without parts"
    return (f"#{found} is not allowed: the code is ASP rules alone (the framework adds the facts of the instance); "
            "write the rules here instead") if found else ""


def strip_think(text: str) -> str:
    """Text without the <think> block that reasoning models write before the answer."""
    return (text or "").split("</think>")[-1]


def to_ascii(code: str) -> str:
    """Code with the operators LLMs get wrong replaced by clingo's."""
    for wrong, right in _ASCII.items():
        code = code.replace(wrong, right)
    return code


def without_prolog(code: str) -> str:
    """Code with != and <= where it has \\= and =<, their forms in Prolog: clingo never accepts these, so they can mean
    nothing else."""
    return code.replace("\\=", "!=").replace("=<", "<=")


def non_ascii_error(code: str) -> str:
    """Why clingo cannot be given the code ("" when it can)."""
    bad = non_ascii(code)
    return f"non-ASCII characters {' '.join(bad)} outside comments" if bad else ""


def non_ascii(code: str) -> list[str]:
    """Non-ASCII characters outside % comments (clingo rejects them and its logger crashes the process)."""
    return sorted({c for line in code.splitlines() for c in line.split("%")[0] if ord(c) > 127})


def parse_error(code: str, message: str) -> str:
    """clingo's parse error (<string>:line:column: error: ...) with the line it points to, and a hint when clingo
    does not say the cause."""
    place = message.split(":")
    lines = code.splitlines()
    row = int(place[1]) if len(place) > 2 and place[1].isdigit() else 0
    shown = f"\nline {row}: {lines[row - 1].strip()}" if 0 < row <= len(lines) else ""
    hints = [hint for key, hint in _HINTS.items() if any(line.endswith(key) for line in message.splitlines())]
    return message + shown + "".join(f"\nhint: {h}" for h in hints)


def names(signatures) -> set[str]:
    """The predicate names of some name/arity signatures."""
    return {s.split("/")[0] for s in signatures}


def shorten(answers: list[list[str]], atoms: int) -> str:
    """Answer sets one per line, each cut to its first atoms ("..." when longer); one without atoms says it is empty."""
    return "\n".join((" ".join(a[:atoms]) or "(empty: this answer set shows no atom)") + (" ..." if len(a) > atoms else "") for a in answers)


def run(code: str, models: int = 1, timeout: float = 10.0, grounded=None, project: bool = False, options: tuple = (),
        own: tuple[str, str] | None = None) -> dict:
    """Ground and solve: status (SAT, UNSAT, UNKNOWN on a timeout, ERROR) and the shown atoms of each model (optimal
    ones when optimizing). The timeout stops the solving only (run_limited stops a grounding). grounded() is called
    after grounding; project: answer sets differing only in hidden atoms count once; options: more clingo options; own: the encoding's
    own rules on their lines and the instance's facts, to say what in them is never true, doubtful or unsafe (causes)."""
    result = {"status": "ERROR", "answers": [], "costs": [], "messages": [], "causes": [], "error": non_ascii_error(code)}
    if result["error"]:
        return result
    try:
        result["status"] = _solve(code, models, timeout, result, grounded or (lambda: None), project, options, own)
    except RuntimeError as e:
        result["error"] = "\n".join(result["messages"]) or str(e)
        result["causes"] = refused_causes(own[0], own_start(code, own), result["messages"]) if own else []
    return result


def refused_causes(own: str, first: int, messages: list[str]) -> list[str]:
    """Why clingo does not run the encoding's own rules: their syntax (core/syntax.py), else their unsafe variables."""
    from core.syntax import refused
    return refused(own, first, messages) or causes.unsafe(own, first, messages)


# The limits of clingo on an instance, the same for the tool clingo, the runs of the encodings and the scoring of the bench
EXAMPLE_GROUND = 60  # seconds of grounding of a program on an example (an instance) before it is stopped
SOLVE_EXAMPLE = 120  # seconds of solving of a program on an example before it is stopped
THREADS = 4  # threads of the solving, in every run (grounding has one)
GROUND = 120  # seconds of grounding of any other run before it is stopped


def own_start(code: str, own: tuple[str, str]) -> int:
    """The line of a program where the encoding's own rules start: after the templates, before the facts."""
    return code[:code.index(own[0])].count("\n") + 1 if own[0] in code else 1


class Running:
    """run_limited(...) in the background: wait(seconds) its result (None while it goes on), where() it is, stop() it."""

    def __init__(self, code: str, **limits):
        self.result, self.child, self.start, self.grounded, self.stopped = None, None, time.time(), 0.0, False
        self.thread = threading.Thread(target=self._run, args=(code, limits), daemon=True)
        self.thread.start()

    def _run(self, code: str, limits: dict) -> None:
        try:
            self.result = run_limited(code, watch=self, **limits)
        except Exception as e:  # noqa: BLE001 - it is said as the result of the run
            self.result = {"status": "ERROR", "answers": [], "costs": [], "messages": [], "error": f"clingo could not run: {e!r}"}

    def wait(self, seconds: float) -> dict | None:
        self.thread.join(seconds)
        return None if self.thread.is_alive() else self.result

    def where(self) -> str:
        """Where the run is now."""
        now = time.time()
        if not self.grounded:
            return f"it is still grounding, after {now - self.start:.0f} s"
        return f"the grounding ended in {self.grounded - self.start:.1f} s, it has been solving for {now - self.grounded:.0f} s"

    def stop(self) -> None:
        """End the run now; its result says nothing."""
        self.stopped = True
        while self.thread.is_alive():
            if self.child:
                self.child.kill()
            self.thread.join(0.1)


def run_limited(code: str, models: int = 1, timeout: float = 10.0, ground_limit: float = GROUND, project: bool = False,
                options: tuple = (), own: tuple[str, str] | None = None, watch: Running | None = None) -> dict:
    """run() in a child process, killed when the grounding takes more than ground_limit seconds (status UNKNOWN):
    a grounding that blows up on a large instance would otherwise go on for hours, filling the memory. Its causes then are what
    nothing limits in the own rules, else what makes too many atoms (stopped_causes)."""
    own = own if HINTS else None
    context = multiprocessing.get_context("spawn")  # not fork: the caller has threads
    receive, send = context.Pipe(duplex=False)
    child = context.Process(target=_run_child, args=(code, models, timeout, send, project, options, own), daemon=True)
    child.start()
    if watch:
        watch.child = child
    try:
        first = _receive(receive, child, ground_limit)
        if first is None:
            return {"status": "UNKNOWN", "answers": [], "costs": [], "messages": [f"grounding over {ground_limit:.0f} s"], "error": "",
                    "causes": stopped_causes(code, own[0]) if own else [], "times": {"ground": ground_limit}}
        if first != "grounded":  # it ended before grounding (an error), or the child died
            return first
        if watch:
            watch.grounded = time.time()
        return _receive(receive, child, timeout + 60) or {"status": "UNKNOWN", "answers": [], "costs": [], "messages": ["no answer"], "error": ""}
    finally:
        child.kill()
        child.join()


def stopped_causes(code: str, own: str) -> list[str]:
    """Why a grounding was stopped: what nothing limits (core/endless.py), else what makes too many atoms (core/heavy.py)."""
    from core.endless import endless  # here: they import this file
    from core.heavy import heavy
    return endless(own) or heavy(own, code)


GROUND_COUNT = 10  # seconds of grounding watched to count the ground rules of a program whose grounding is too long
_HEAD = re.compile(r"^\{?\s*(-?[a-z_][\w']*)")  # the predicate of a ground rule's head in clingo --text
_LOCAL = re.compile(r"(__[\w']+)\(")  # a local predicate (__name), in the body of a ground constraint


def ground_counts(code: str, seconds: float = GROUND_COUNT) -> Counter:
    """The ground rules clingo makes from the code in seconds (clingo --text, stopped then), by the predicate of their
    head; constraints by ":-" and their first local, else first, predicate."""
    counts: Counter = Counter()
    process = subprocess.Popen([sys.executable, "-m", "clingo", "--text", "-"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

    def read() -> None:
        for line in process.stdout:
            if line.startswith(":-"):
                if found := _LOCAL.search(line) or _HEAD.match(line[2:]):
                    counts[":-" + found.group(1)] += 1
            elif found := _HEAD.match(line):
                counts[found.group(1)] += 1

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        process.stdin.write(code)
        process.stdin.close()
    except BrokenPipeError:
        pass
    reader.join(seconds)
    process.kill()
    process.wait()
    reader.join(1)
    return Counter(dict(counts))


def _receive(receive, child, seconds: float):
    """The next message of the child of run_limited; None after seconds; an ERROR result when the child died."""
    multiprocessing.connection.wait([receive, child.sentinel], seconds)
    if receive.poll():
        return receive.recv()
    if not child.is_alive():
        return {"status": "ERROR", "answers": [], "costs": [], "messages": [], "error": f"clingo process died (exit code {child.exitcode})"}
    return None


def _run_child(code: str, models: int, timeout: float, send, project: bool = False, options: tuple = (),
               own: tuple[str, str] | None = None) -> None:
    """The child process of run_limited: it says when the grounding is over, then sends the result."""
    send.send(run(code, models, timeout, lambda: send.send("grounded"), project, options, own))


def _solve(code: str, models: int, timeout: float, result: dict, grounded, project: bool = False, extra: tuple = (),
           own: tuple[str, str] | None = None) -> str:
    """Ground and solve, adding the models, clingo's messages and the seconds of grounding and solving (times) to
    result; the status."""
    options = [str(models), "--opt-mode=optN", f"--parallel-mode={THREADS}"] + (["--project=show"] if project else []) + list(extra)
    ctl = clingo.Control(options, logger=lambda _, message: result["messages"].append(message.strip()))
    start = time.time()
    ctl.add("base", [], code)
    ctl.ground([("base", [])])
    result["times"] = {"ground": round(time.time() - start, 3)}
    grounded()
    if own:
        given = set(own[2]) if len(own) > 2 else set()  # the predicates of the input: one that this instance has not is no wrong name
        result["causes"] = causes.never_true(own[0], ctl.symbolic_atoms, own[1], analyze(code[:code.index(own[0])] if own[0] in code else "").heads | given)
    from core.doubtful import doubtful, equal_once, tuples  # here: it imports this file
    cases, last = tuples(own[0]) if own else [], []  # last: all the atoms of the last model, when a tuple is to be looked at

    def on_model(model: clingo.Model) -> None:
        _add_model(result, model)
        if cases:
            last[:] = map(str, model.symbols(atoms=True))

    start = time.time()
    with ctl.solve(on_model=on_model, async_=True) as handle:
        if not handle.wait(timeout):
            handle.cancel()
        outcome = handle.get()
    result["times"]["solve"] = round(time.time() - start, 3)
    result["stats"] = stats_text(ctl.statistics)
    result["rules"] = ground_rules(ctl.statistics)
    status = "SAT" if outcome.satisfiable else "UNSAT" if outcome.unsatisfiable else "UNKNOWN"
    if own:
        result["causes"] += doubtful(own[0], status, result["answers"]) + equal_once(cases, last, own[0])
    return status


def stats_text(stats: dict) -> str:
    """clingo's statistics of a run in one line: the size of the ground program and of the solver's problem, and the
    work of the search (to tell a program too large from a search too hard when the solving is stopped)."""
    try:
        lp, gen, solver, times = stats["problem"]["lp"], stats["problem"]["generator"], stats["solving"]["solvers"], stats["summary"]["times"]
        return (f"ground program: {lp['rules']:.0f} rules ({lp['rules_choice']:.0f} choice), {lp['atoms']:.0f} atoms, "
                f"{lp['bodies']:.0f} bodies, {lp['sccs']:.0f} recursive components (non-tight, {lp['ufs_nodes']:.0f} unfounded-set "
                f"nodes); solver: {gen['vars']:.0f} variables, {gen['constraints']:.0f} constraints; search in {times['solve']:.1f} s: "
                f"{solver['choices']:.0f} choices, {solver['conflicts']:.0f} conflicts, {solver['restarts']:.0f} restarts")
    except (KeyError, RuntimeError):
        return ""


def ground_rules(stats: dict) -> int:
    """The rules of the ground program (0 when clingo does not say)."""
    try:
        return int(stats["problem"]["lp"]["rules"])
    except (KeyError, RuntimeError):
        return 0


def _add_model(result: dict, model: clingo.Model) -> None:
    """Add to result the shown atoms and the cost of a model, unless it is a model not yet proven optimal."""
    if model.cost and not model.optimality_proven:
        return
    result["answers"].append(sorted(str(s) for s in model.symbols(shown=True)))
    result["costs"].append(list(model.cost))


@dataclass
class CodeInfo:
    """Predicates (name/arity) of some code."""

    heads: set[str] = field(default_factory=set)
    used: set[str] = field(default_factory=set)
    facts: set[str] = field(default_factory=set)
    error: str = ""


def analyze(code: str) -> CodeInfo:
    """Predicates defined in rule heads, used in bodies and conditions, and given as facts."""
    found, error = statements(code)
    info, atoms = CodeInfo(error=error), _Atoms()
    for statement in found:
        if statement.ast_type == ast.ASTType.Rule:
            _add_rule(info, atoms, statement)
        elif statement.ast_type == ast.ASTType.Minimize:
            info.used |= atoms.collect(statement.body)
    return info


def _add_rule(info: CodeInfo, atoms: "_Atoms", rule) -> None:
    """Add to info the predicates a rule defines, uses and gives as facts."""
    _add_head(info, atoms, rule.head, fact=not rule.body)
    info.used |= atoms.collect(rule.body)


def _add_head(info: CodeInfo, atoms: "_Atoms", head, fact: bool) -> None:
    """Add to info the predicates of a rule head: defined (and facts), or used in a constraint's head."""
    if head.ast_type in (ast.ASTType.Aggregate, ast.ASTType.Disjunction):
        info.heads |= atoms.collect([e.literal for e in head.elements])
        info.used |= atoms.collect([c for e in head.elements for c in e.condition])
    elif head.ast_type == ast.ASTType.Literal:
        info.heads |= atoms.collect(head)
        info.facts |= atoms.collect(head) if fact else set()
    else:
        info.used |= atoms.collect(head)


def statements(code: str) -> tuple[list, str]:
    """The parsed statements of some code, and the parse error ("" when it parses)."""
    found, messages = [], []
    if error := non_ascii_error(code):
        return [], error + ": write !=, <=, >=, - instead"
    try:
        ast.parse_string(code, found.append, logger=lambda _, m: messages.append(m.strip()))
    except RuntimeError as e:
        return [], parse_error(code, "\n".join(messages) or str(e))
    return found, ""


class _Atoms(ast.Transformer):
    """Collects the signatures of the atoms of the visited nodes."""

    def __init__(self):
        """Start with no atoms."""
        self.found: set[str] = set()
        self.forms: dict[str, str] = {}  # the first atom of each signature, as written

    def visit_SymbolicAtom(self, atom):
        """Record the atom."""
        if sig := signature(atom.symbol):
            self.found.add(sig)
            self.forms.setdefault(sig, str(atom.symbol))
        return atom

    def collect(self, *nodes) -> set[str]:
        """Signatures of the atoms in the nodes (and sequences of nodes)."""
        self.found = set()
        for node in nodes:
            for item in [node] if hasattr(node, "ast_type") else node:
                self(item)
        return self.found


def forms(code: str) -> dict[str, str]:
    """The first atom of each predicate of some code, as written: p((X,Y),Z) for p/2."""
    atoms = _Atoms()
    for statement in statements(code)[0]:
        atoms(statement)
    return atoms.forms


class _Variables(ast.Transformer):
    """Collects the names of the variables of the visited nodes."""

    def __init__(self):
        """Start with no variables."""
        self.found: set[str] = set()

    def visit_Variable(self, variable):
        """Record the variable."""
        self.found.add(variable.name)
        return variable


def variables(*nodes) -> set[str]:
    """Names of the variables in the nodes (nodes, sequences of nodes, or None)."""
    collector = _Variables()
    for node in nodes:
        for item in [] if node is None else [node] if hasattr(node, "ast_type") else node:
            collector(item)
    return collector.found


def signature(term) -> str | None:
    """name/arity of an atom term, None for terms that are not atoms."""
    if term.ast_type == ast.ASTType.UnaryOperation:
        term = term.argument
    if term.ast_type == ast.ASTType.Function and term.name:
        return f"{term.name}/{len(term.arguments)}"
    if term.ast_type == ast.ASTType.SymbolicTerm and term.symbol.type == clingo.SymbolType.Function:
        return f"{term.symbol.name}/{len(term.symbol.arguments)}"
    return None


def atoms_of(text: str) -> list[str]:
    """The atoms written in a text (separated by spaces, commas or periods outside parentheses), as clingo writes
    them: p(a, (1,2)) gives p(a,(1,2)). ValueError for a piece that is not an atom."""
    pieces, depth, start = [], 0, 0
    for k, c in enumerate(text + " "):
        if c in "()":
            depth += 1 if c == "(" else -1
        elif depth == 0 and (c.isspace() or c in ",."):
            pieces.append(text[start:k])
            start = k + 1
    return [str(symbol_of(p)) for p in pieces if p.strip()]


def symbol_of(atom: str) -> clingo.Symbol:
    """An atom as a clingo symbol (ValueError when it is not one)."""
    try:
        symbol = clingo.parse_term(atom.strip(), logger=lambda *_: None)
    except RuntimeError as e:
        raise ValueError(f"{atom.strip()} is not an atom") from e
    if symbol.type != clingo.SymbolType.Function or not symbol.name:
        raise ValueError(f"{atom.strip()} is not an atom")
    return symbol


def predicate_of(atom: str) -> str:
    """The predicate name of an atom."""
    return symbol_of(atom).name
