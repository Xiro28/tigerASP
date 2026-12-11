"""clingo helpers: run a program, read which predicates some code defines, uses and gives as facts, rename predicates."""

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

# What LLMs write in place of clingo's operators: typographic characters, and =< (Prolog) for <=
_ASCII = {"≠": "!=", "≤": "<=", "≥": ">=", "−": "-", "‑": "-", "–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "\u00a0": " ",
          "=<": "<="}
# Parse errors whose cause clingo does not say
_HINTS = {"unexpected EOF": "the code ends inside a rule: every rule must end with a period",
          "unexpected <": "less-or-equal is <= in clingo, never =<",
          "unexpected :": "inside { } an atom must come before the colon; to count, write #count{ X : ... }"}


def extract_code(answer: str) -> str:
    """Code of an LLM answer: the ``` blocks if any (the first line of each is the language), else the whole answer."""
    parts = strip_think(answer).split("```")
    blocks = [block.partition("\n")[2] for block in parts[1::2]]
    return to_ascii("\n".join(blocks) if blocks else parts[0]).strip()


def strip_think(text: str) -> str:
    """Text without the <think> block that reasoning models write before the answer."""
    return (text or "").split("</think>")[-1]


def to_ascii(code: str) -> str:
    """Code with the operators LLMs get wrong replaced by clingo's."""
    for wrong, right in _ASCII.items():
        code = code.replace(wrong, right)
    return code


def non_ascii_error(code: str) -> str:
    """Why clingo cannot be given the code ("" when it can)."""
    bad = non_ascii(code)
    return f"non-ASCII characters {' '.join(bad)} outside comments" if bad else ""


def non_ascii(code: str) -> list[str]:
    """Non-ASCII characters outside % comments.

    clingo rejects them, and its Python logger then crashes the whole process: never run such code.
    """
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


def bullets(items) -> str:
    """One "- item" line per item."""
    return "\n".join(f"- {i}" for i in items)


def names(signatures) -> set[str]:
    """The predicate names of some name/arity signatures."""
    return {s.split("/")[0] for s in signatures}


def shorten(answers: list[list[str]], atoms: int) -> str:
    """Answer sets one per line, each cut to its first atoms ("..." when longer)."""
    return "\n".join(" ".join(a[:atoms]) + (" ..." if len(a) > atoms else "") for a in answers)


def run(code: str, models: int = 1, timeout: float = 10.0, grounded=None, project: bool = False, options: tuple = ()) -> dict:
    """Ground and solve; status is SAT, UNSAT, UNKNOWN (timeout) or ERROR, answers are the shown atoms of each model
    (with #minimize or #maximize, of each optimal model only). The timeout stops the solving only: clingo cannot
    stop a grounding (run_limited does). grounded(), if given, is called when the grounding is over. project: answer sets
    that differ only in atoms not shown are enumerated once (clingo --project=show). options: more options of clingo
    (--enum-mode=brave: the last answer is the atoms true in some answer set)."""
    result = {"status": "ERROR", "answers": [], "costs": [], "messages": [], "error": non_ascii_error(code)}
    if result["error"]:
        return result
    try:
        result["status"] = _solve(code, models, timeout, result, grounded or (lambda: None), project, options)
    except RuntimeError as e:
        result["error"] = "\n".join(result["messages"]) or str(e)
    return result


EXAMPLE_GROUND = 30  # seconds of grounding of a program on an example (an instance) before it is stopped
SOLVE_EXAMPLE = 120  # seconds of solving of a program on an example before it is stopped
GROUND = 120  # seconds of grounding of any other run (a subtask, its test, the facts, the adapters) before it is stopped


def run_limited(code: str, models: int = 1, timeout: float = 10.0, ground_limit: float = GROUND, project: bool = False,
                options: tuple = ()) -> dict:
    """run() in a child process, killed when the grounding takes more than ground_limit seconds (status UNKNOWN):
    a grounding that blows up on a large instance would otherwise go on for hours, filling the memory."""
    context = multiprocessing.get_context("spawn")  # not fork: the caller has threads
    receive, send = context.Pipe(duplex=False)
    child = context.Process(target=_run_child, args=(code, models, timeout, send, project, options), daemon=True)
    child.start()
    try:
        first = _receive(receive, child, ground_limit)
        if first is None:
            return {"status": "UNKNOWN", "answers": [], "costs": [], "messages": [f"grounding over {ground_limit:.0f} s"], "error": "",
                    "times": {"ground": ground_limit}}
        if first != "grounded":  # it ended before grounding (an error), or the child died
            return first
        return _receive(receive, child, timeout + 60) or {"status": "UNKNOWN", "answers": [], "costs": [], "messages": ["no answer"], "error": ""}
    finally:
        child.kill()
        child.join()


GROUND_COUNT = 10  # seconds of grounding watched to count the ground rules of a program whose grounding is too long
_HEAD = re.compile(r"^\{?\s*(-?[a-z_][\w']*)")  # the predicate of a ground rule's head in clingo --text
_LOCAL = re.compile(r"(__[\w']+)\(")  # a local predicate (__name), in the body of a ground constraint


def ground_counts(code: str, seconds: float = GROUND_COUNT) -> Counter:
    """The ground rules clingo makes from the code in seconds, by the predicate of their head; constraints by ":-"
    and the first local predicate (__name) of their body, else the first predicate: which rules make a grounding too
    long. clingo --text prints the ground rules while it grounds, so it is read for seconds, then stopped."""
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


def _run_child(code: str, models: int, timeout: float, send, project: bool = False, options: tuple = ()) -> None:
    """The child process of run_limited: it says when the grounding is over, then sends the result."""
    send.send(run(code, models, timeout, lambda: send.send("grounded"), project, options))


def _solve(code: str, models: int, timeout: float, result: dict, grounded, project: bool = False, extra: tuple = ()) -> str:
    """Ground and solve, adding the models, clingo's messages and the seconds of grounding and solving (times) to
    result; the status."""
    options = [str(models), "--opt-mode=optN"] + (["--project=show"] if project else []) + list(extra)
    ctl = clingo.Control(options, logger=lambda _, message: result["messages"].append(message.strip()))
    start = time.time()
    ctl.add("base", [], code)
    ctl.ground([("base", [])])
    result["times"] = {"ground": round(time.time() - start, 3)}
    grounded()
    start = time.time()
    with ctl.solve(on_model=lambda model: _add_model(result, model), async_=True) as handle:
        if not handle.wait(timeout):
            handle.cancel()
        outcome = handle.get()
    result["times"]["solve"] = round(time.time() - start, 3)
    result["stats"] = stats_text(ctl.statistics)
    result["rules"] = ground_rules(ctl.statistics)
    return "SAT" if outcome.satisfiable else "UNSAT" if outcome.unsatisfiable else "UNKNOWN"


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
    """The first atom of each predicate of some code, as written: assign((Row,Col),Value) for assign/2."""
    atoms = _Atoms()
    for statement in statements(code)[0]:
        atoms(statement)
    return atoms.forms


def dropped_variables(code: str) -> list[tuple[str, list[str], list[str]]]:
    """The #sum elements and weak constraints (also #minimize/#maximize) whose condition has variables missing
    from the tuple, with their tuple and those variables: equal tuples count once, so elements that differ only
    there add once."""
    found = []
    for statement in statements(code)[0]:
        if statement.ast_type == ast.ASTType.Minimize:
            kept = variables(statement.weight, statement.priority, statement.terms)
            tuple_ = [f"{statement.weight}@{statement.priority}"] + [str(t) for t in statement.terms]
            found.append((str(statement), tuple_, sorted(variables(statement.body) - kept)))
        elif statement.ast_type == ast.ASTType.Rule:
            found += _dropped_in_sums(statement)
    return [(text, tuple_, names) for text, tuple_, names in found if names]


def _dropped_in_sums(rule) -> list[tuple[str, list[str], list[str]]]:
    """The elements of the #sum aggregates in the body of a rule with the variables of their condition that are
    neither in their tuple nor elsewhere in the rule."""
    found = []
    body = list(rule.body)
    for i, literal in enumerate(body):
        aggregate = getattr(literal, "atom", None)
        if aggregate is None or aggregate.ast_type != ast.ASTType.BodyAggregate:
            continue
        if aggregate.function not in (ast.AggregateFunction.Sum, ast.AggregateFunction.SumPlus):
            continue
        outside = variables(rule.head, body[:i] + body[i + 1:], aggregate.left_guard, aggregate.right_guard)
        for element in aggregate.elements:
            text = "#sum{ " + ",".join(map(str, element.terms)) + " : " + ", ".join(map(str, element.condition)) + " }"
            dropped = sorted(variables(element.condition) - outside - variables(element.terms))
            found.append((text, [str(t) for t in element.terms], dropped))
    return found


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


def rename(code: str, mapping: dict[str, str]) -> str:
    """The code with its predicates renamed (old name -> new name); comments are dropped."""
    statements: list = []
    ast.parse_string(code, statements.append)
    renamer = _Renamer(mapping)
    return "\n".join(str(renamer(s)) for s in statements if s.ast_type != ast.ASTType.Program)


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


def rename_atom(atom: str, mapping: dict[str, str]) -> str:
    """An atom with its predicate renamed (old name -> new name); its arguments unchanged."""
    s = symbol_of(atom)
    return str(clingo.Function(mapping.get(s.name, s.name), s.arguments, s.positive))


class _Renamer(ast.Transformer):
    """Renames the predicates of atoms, never function terms."""

    def __init__(self, mapping: dict[str, str]):
        """Old name -> new name."""
        self.mapping = mapping

    def visit_SymbolicAtom(self, atom):
        """Rename the predicate of an atom."""
        term = atom.symbol
        if term.ast_type == ast.ASTType.Function:
            return atom.update(symbol=term.update(name=self.mapping.get(term.name, term.name)))
        if term.ast_type == ast.ASTType.SymbolicTerm and term.symbol.type == clingo.SymbolType.Function:
            symbol = term.symbol
            name = self.mapping.get(symbol.name, symbol.name)
            return atom.update(symbol=term.update(symbol=clingo.Function(name, symbol.arguments, symbol.positive)))
        return atom
