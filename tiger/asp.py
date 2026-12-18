"""Running clingo: in a child process, so that a time limit also stops a grounding that does not end."""

import contextlib
import multiprocessing
import sys
import threading
import time
from dataclasses import dataclass, field

import clingo

TIMEOUT = 20.0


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

        outcome = ctl.solve(on_model=on_model)
        conn.send(Result("SAT" if outcome.satisfiable else "UNSAT", found, messages))
    except Exception as e:  # clingo raises RuntimeError on syntax errors; the logger has the details
        conn.send(Result("ERROR", [], messages or [str(e)]))
    finally:
        conn.close()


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
    child = context.Process(target=_child, args=(program, [str(models), *options], send), daemon=True)
    with _STARTING, _no_main():
        child.start()
    send.close()
    deadline, grounded = time.monotonic() + timeout, None
    try:
        while receive.poll(max(deadline - time.monotonic(), 0)):
            message = receive.recv()
            if isinstance(message, tuple) and message[:1] == (GROUNDED,):
                grounded = message[1]
                continue
            return message
        return Result("TIMEOUT", [], [f"no answer within {timeout:g}s: " + (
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
