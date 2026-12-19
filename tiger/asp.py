"""Running clingo: in a child process, so that a time limit also stops a grounding that does not end."""

import contextlib
import multiprocessing
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field

import clingo

TIMEOUT = 20.0

# clingo's options of a program: how clingo searches, never what the program means. From the least to the most
# specific, the later one of an option replacing the earlier: TIGER_CLINGO (the environment), `clingo:` in the front
# matter of problem.md (the node's, else the root's: templates.expand writes it as a directive), and the program's
# own lines `%! clingo: --opt-strategy=usc`. tiger's own options (--models, --opt-mode, --enum-mode, ...) come last.
CLINGO_ENV = "TIGER_CLINGO"
DIRECTIVE = re.compile(r"^[ \t]*%![ \t]*clingo:(.*)$", re.MULTILINE)
SEARCH_OPTIONS = frozenset({
    "--opt-strategy", "--opt-usc-shrink", "--opt-heuristic", "--configuration", "--heuristic", "--dom-mod",
    "--restarts", "--block-restarts", "--counter-restarts", "--local-restarts", "--reset-restarts",
    "--global-restarts", "--deletion", "--del-grow", "--del-cfl", "--del-init", "--del-estimate", "--del-max",
    "--del-glue", "--del-on-restart", "--sign-def", "--sign-def-disj", "--rand-freq", "--rand-prob", "--seed",
    "--sat-prepro", "--trans-ext", "--eq", "--eq-dfs", "--lookahead", "--init-watches", "--update-lbd",
    "--strengthen", "--otfs", "--reverse-arcs", "--contraction", "--loops", "--score-res", "--score-other",
    "--vsids-progress", "--save-progress", "--update-act", "--learn-explicit", "--no-gamma"})
REFUSED = "it changes what tiger checks (the answer sets, their number or the program), not how clingo searches"


def option_name(option: str) -> str:
    return option.split("=", 1)[0]


def parse_options(text: str) -> tuple[list[str], list[str]]:
    """The clingo options of text (written as on clingo's command line), and why the others are refused."""
    found, refused = [], []
    for option in str(text).split():
        name = option_name(option)
        if name in SEARCH_OPTIONS:
            found.append(option)
        elif name.startswith("--") and name[2:].replace("-", "").isalpha():
            refused.append(f"{option}: " + (REFUSED if name in KNOWN_OTHERS else "not a search option of clingo "
                                            "(these are: --opt-strategy=usc, --configuration=trendy, ...)"))
        else:
            refused.append(f"{option}: written as --name=value")
    return found, refused


KNOWN_OTHERS = frozenset({"--models", "--enum-mode", "--project", "--opt-mode", "--const", "--parallel-mode",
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
    """The search options program runs with: TIGER_CLINGO's, then its own directives'."""
    return merged(parse_options(os.environ.get(CLINGO_ENV, ""))[0], directives(program))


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
FOUND = "found"  # what the child sends with each answer set of a program that optimizes: on a timeout, the best
# one found so far is not lost (a judge accepts an answer set that is not proven optimal)


def _child(program: str, options: list[str], conn) -> None:
    messages: list[str] = []
    try:
        ctl = clingo.Control(options, logger=lambda code, text: messages.append(text.strip()))
        ctl.add("base", [], program)
        start = time.monotonic()
        ctl.ground([("base", [])])
        conn.send((GROUNDED, time.monotonic() - start))  # a timeout then says which of the two did not end
        found: list[Model] = []

        def on_model(m: clingo.Model) -> None:
            found.append(Model(sorted(str(s) for s in m.symbols(atoms=True)), list(m.cost), m.optimality_proven))
            if m.cost and not m.optimality_proven:
                conn.send((FOUND, found[-1]))

        outcome = ctl.solve(on_model=on_model)
        conn.send(Result("SAT" if outcome.satisfiable else "UNSAT", found, messages))
    except Exception as e:  # clingo raises RuntimeError on syntax errors; the logger has the details
        conn.send(Result("ERROR", [], messages or [str(e)]))
    finally:
        conn.close()


PROFILE_SECONDS = 20.0  # at most, for the profile of a grounding (after a timeout)
PROGRESS = "progress"  # what the profiling child sends now and then: the ground rules so far
SHOWN_PREDICATES = 5


class _Counting:
    """A clingo observer: the ground rules, the constraints, and the rules per head atom (a literal)."""

    def __init__(self, conn):
        self.conn, self.rules, self.constraints, self.heads = conn, 0, 0, {}
        self.start = time.monotonic()

    def _one(self, head) -> None:
        self.rules += 1
        if not head:
            self.constraints += 1
        for h in set(head):
            self.heads[h] = self.heads.get(h, 0) + 1
        if self.rules % 100000 == 0:
            self.conn.send((PROGRESS, self.rules, self.constraints, time.monotonic() - self.start))

    def rule(self, choice, head, body) -> None:
        self._one(head)

    def weight_rule(self, choice, head, lower_bound, body) -> None:
        self._one(head)


def _profile_child(program: str, conn) -> None:
    try:
        ctl = clingo.Control(logger=lambda code, text: None)
        counting = _Counting(conn)
        ctl.register_observer(counting)
        ctl.add("base", [], program)
        ctl.ground([("base", [])])
        named, atoms = {}, {}
        for a in ctl.symbolic_atoms:
            p = f"{a.symbol.name}/{len(a.symbol.arguments)}" if a.symbol.type == clingo.SymbolType.Function else "?"
            named[a.literal] = p
            atoms[p] = atoms.get(p, 0) + 1
        by_head: dict[str, int] = {}
        for literal, n in counting.heads.items():
            p = named.get(literal, "(aggregates and choices, tiger's names)")
            by_head[p] = by_head.get(p, 0) + n
        conn.send(Profile(True, time.monotonic() - counting.start, counting.rules, counting.constraints,
                          sorted(by_head.items(), key=lambda x: -x[1]), sorted(atoms.items(), key=lambda x: -x[1])))
    except Exception as e:
        conn.send(Profile(False, 0.0, 0, 0, [], [], str(e)))
    finally:
        conn.close()


@dataclass
class Profile:
    ended: bool  # grounding ended within the time given
    seconds: float
    rules: int  # ground rules (so far, when it did not end)
    constraints: int
    by_head: list = field(default_factory=list)  # (predicate, ground rules with it in the head), most first
    atoms: list = field(default_factory=list)  # (predicate, ground atoms), most first
    error: str = ""

    def lines(self) -> list[str]:
        """What the profile says, for the model."""
        if self.error:
            return []
        count = lambda n: f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e4 else str(n)
        if not self.ended:
            return [f"grounding profile: {count(self.rules)} ground rules ({count(self.constraints)} constraints) "
                    f"after {self.seconds:.0f}s and growing: the program grounds too much (a domain larger than "
                    f"needed, a rule that joins values independent of each other); `run` it on a smaller input "
                    f"to see which predicates grow, and the skill grounding"]
        atoms = dict(self.atoms)
        heads = ", ".join(f"{p} {count(n)} rules" + (f" for {count(atoms[p])} atoms" if p in atoms else "")
                          for p, n in self.by_head[:SHOWN_PREDICATES])
        return [f"grounding profile: {count(self.rules)} ground rules in {self.seconds:.0f}s "
                f"({count(self.constraints)} constraints); the most by head: {heads}. A predicate with many more "
                f"rules than atoms is derived by rules that join values independent of each other (both ends of "
                f"a relation, every count, every index): split such a rule through a helper on fewer variables, or "
                f"bound its domains; the skill grounding"]


def profile(program: str, seconds: float = PROFILE_SECONDS) -> Profile:
    """Where the grounding of program goes: its ground rules per head predicate, within seconds (the totals so far,
    when it does not end)."""
    receive, send = _CONTEXT.Pipe(duplex=False)
    child = _CONTEXT.Process(target=_profile_child, args=(program, send), daemon=True)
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


def solve(program: str, models: int = 1, timeout: float = TIMEOUT, options: tuple[str, ...] = ()) -> Result:
    """Ground and solve program: up to `models` answer sets (0: all), with clingo's options."""
    context = _CONTEXT
    receive, send = context.Pipe(duplex=False)
    mine = [o for o in requested(program) if option_name(o) not in {option_name(t) for t in options}]
    child = context.Process(target=_child, args=(program, [*mine, str(models), *options], send), daemon=True)
    with _STARTING, _no_main():
        child.start()
    send.close()
    deadline, grounded, found = time.monotonic() + timeout, None, []
    try:
        while receive.poll(max(deadline - time.monotonic(), 0)):
            message = receive.recv()
            if isinstance(message, tuple) and message[:1] == (GROUNDED,):
                grounded = message[1]
                continue
            if isinstance(message, tuple) and message[:1] == (FOUND,):
                found.append(message[1])
                continue
            return message
        return Result("TIMEOUT", found, [f"no answer within {timeout:g}s: " + (
            "grounding did not end (too many ground rules, or a recursion whose numbers grow without bound)"
            if grounded is None else f"grounding ended in {grounded:.1f}s, the search did not")])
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
    try:
        ctl.add("base", [], text)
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


def signature_of_atom(atom: str) -> tuple[str, int]:
    """'p(1,(2,3))' -> ('p', 2): the predicate of a ground atom, as parse_atoms gives it."""
    symbol = clingo.parse_term(atom)
    return symbol.name, len(symbol.arguments)
