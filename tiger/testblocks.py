"""dumbo-asp's test blocks, `__test__("name"). ... __end_test__.`: the blocks in a solution.lp are tests of the program, run by `tiger check` with the program's rules (dumbo-asp's
program tests); they are taken out of the program clingo runs (`strip`), so their facts never mix with an input."""

import os
import re
from dataclasses import dataclass

from tiger import asp
from tiger.node import Node

BLOCK = re.compile(r'__test__\s*(?:\(\s*"((?:[^"\\]|\\.)*)"\s*\))?\s*\.(.*?)__end_test__\s*\.', re.DOTALL)
JOBS = max(1, min(4, (os.cpu_count() or 2) // 2))  # test blocks run in parallel, in dumbo-asp's worker processes


@dataclass
class Written:
    name: str
    text: str  # the rules and expectations between __test__ and __end_test__


def strip(code: str) -> str:
    """code without its test blocks, each replaced by as many empty lines (clingo's line numbers stay right)."""
    return BLOCK.sub(lambda m: "\n" * m.group(0).count("\n"), code) if "__test__" in code else code


def program_blocks(code: str | None) -> list[re.Match]:
    """The test blocks of code that test the program: those outside a template of the program (a block inside one
    tests that template alone)."""
    from tiger.templates import OWN_TEMPLATE
    code = code or ""
    spans = [m.span() for m in OWN_TEMPLATE.finditer(code)] if "__template__" in code else []
    return [m for m in BLOCK.finditer(code) if not any(a <= m.start() < b for a, b in spans)]


def written(code: str | None) -> list[Written]:
    """The test blocks of the program in code, named as dumbo-asp names them (#1, #2, ... when unnamed)."""
    return [Written(m.group(1) or f"#{i}", m.group(2)) for i, m in enumerate(program_blocks(code), start=1)]


# ------------------------------------------------------------------------------------------------- running them
def _status(kind: str) -> str:
    from tiger import checks
    if kind == "__timeout__":
        return checks.TIMEOUT
    return checks.ERROR if kind in ("error", "malformed", "__input_file__") else checks.FAIL


def run_written(node: Node, code: str | None = None, timeout: float | None = None) -> list:
    """The outcomes of the test blocks of node's solution (or of code), each named `test NAME`, each run with the
    program (dumbo-asp stops a test after timeout seconds, unless it says its own `__timeout__`); `__input_file__`
    paths are relative to node's folder."""
    from dumbo_asp.primitives.programs import SymbolicProgram
    from tiger import checks, templates
    Template = templates.Template
    code = node.solution if code is None else code
    blocks = written(code)
    if not blocks:
        return []
    try:
        program = templates.expand(node, code)
        tests = "\n".join(m.group(0) for m in program_blocks(code))
        if said := asp.outside_said(program + "\n" + tests):  # a test block reads no file: the judge's instances are on the same disk
            return [checks.Outcome(f"test {b.name}", checks.ERROR, said) for b in blocks]
        with asp._STARTING, asp._no_main():  # dumbo-asp's workers are spawned: see asp._no_main
            results = Template.test_program(SymbolicProgram.parse(program + "\n" + tests), lint=False,
                                            timeout=timeout or asp.TIMEOUT, base_path=node.path,
                                            jobs=min(JOBS, len(blocks)))
    except Exception as e:  # a template that does not expand, a syntax error
        reason = (str(e) or type(e).__name__).splitlines()[0]
        return [checks.Outcome(f"test {b.name}", checks.ERROR, reason) for b in blocks]
    return [_outcome(r) for r in results if not r.template]


def _outcome(r):
    """A test's outcome in dumbo-asp (its TestOutcome) as one of tiger's, named `test NAME`."""
    from tiger import checks
    lines = [line for line in r.failure.split("--- program ---")[0].splitlines() if line.strip()]
    reason = lines[0].split(": ", 1)[-1] if lines else ""
    return checks.Outcome(f"test {r.test}", checks.PASS if r.passed else _status(r.kind), reason, lines[1:])
