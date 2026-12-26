"""dumbo-asp's test blocks, `__test__("name"). ... __end_test__.`, both ways.

Written: the blocks in a solution.lp are tests of the program, run by `tiger check` with the program's rules (dumbo-asp's
program tests); they are taken out of the program clingo runs (`strip`), so their facts never mix with an input.

Exported: the examples of a node, as test blocks of its template (`template_tests`) or of its program
(`program_tests`), for a file that dumbo-asp tests on its own (`Template.test_program`). An example's expectations go
to dumbo-asp's: `sat` to `__expect__`, `models` to `__expect_models__`, `optimum` to `__expect_cost__`, `contains` and
the answer sets of `all` to `__expect_answer_set__`, `rejects` to `__expect_no_answer_set__`, `cautious` to
`__expect_true__`, `never` to `__expect_false__`, `brave` to `__expect_possible__`, `timeout` to `__timeout__`. A large
input is read with `__input_file__`, its path relative to the node's folder. A judge is left out, with a comment saying
so. Holdout instances are never exported."""

import math
import os
import re
from dataclasses import dataclass

from tiger import asp
from tiger.node import Example, Node

BLOCK = re.compile(r'__test__\s*(?:\(\s*"((?:[^"\\]|\\.)*)"\s*\))?\s*\.(.*?)__end_test__\s*\.', re.DOTALL)
MAX_INPUT = 20_000  # characters of an input put in a test block: a larger one is read from its file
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
    tests that template alone, as dumbo-asp runs it: run_template)."""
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
    Template = templates.Template  # with tiger's generated templates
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


def run_template(node: Node, code: str, name: str, timeout: float | None = None) -> list:
    """The outcomes of the test blocks inside the template name of code (a template of the program), each run as
    dumbo-asp runs a template's tests: the template applied alone to the test's facts, with the other templates of
    code and those they apply known. A template that is not in code: no outcome."""
    from dumbo_asp.primitives.programs import SymbolicProgram
    from tiger import checks, templates
    from tiger.templates import OWN_TEMPLATE
    code = templates.current_names(code)
    own = [m for m in OWN_TEMPLATE.finditer(code)]
    block = next((m for m in own if m.group(2) == name), None)
    if block is None:
        return []
    tests = list(BLOCK.finditer(block.group(3)))
    if not tests:
        return []
    names = [m.group(1) or f"#{i}" for i, m in enumerate(tests, start=1)]
    definitions = "\n".join(templates.localized(m.group(0)) for m in own)
    try:
        library = templates.definitions(node, strip(definitions)) if templates.APPLY in definitions else ""
        program = library + "\n" + definitions
        if said := asp.outside_said(program):  # a test block reads no file, as the program's
            return [checks.Outcome(f"test {n}", checks.ERROR, said) for n in names]
        with asp._STARTING, asp._no_main():  # dumbo-asp's workers are spawned: see asp._no_main
            results = templates.Template.test_program(SymbolicProgram.parse(program), lint=False,
                                                      timeout=timeout or asp.TIMEOUT, base_path=node.path,
                                                      jobs=min(JOBS, len(tests)))
    except Exception as e:  # a template that does not parse, a library template that does not expand
        reason = (str(e) or type(e).__name__).splitlines()[0]
        return [checks.Outcome(f"test {n}", checks.ERROR, reason) for n in names]
    return [_outcome(r) for r in results if r.template == name and r.test != "example"]


# ------------------------------------------------------------------------------------------------- exporting
def _atoms(atoms) -> str:
    return ", ".join(a.strip().rstrip(".") for a in atoms)


def _indent(text: str, by: str) -> str:
    return "\n".join(by + line if line.strip() else "" for line in text.strip().splitlines())


def _whole(expectation: str, atoms) -> str:
    return f"{expectation}({_atoms(atoms)})." if atoms else f"{expectation}."


def blocks_of(node: Node, example: Example, apply: str | None, inline: int | None = None,
              judged: str = "") -> tuple[list[str], str]:
    """The test block of one example (apply: the template the test applies, None for a test of the program), and why
    it is left out ('' when it is not). An input of more than inline characters (MAX_INPUT) is read from its file. An
    example a script judges is left out, unless judged says what to write of it (a comment in its block, which
    expects an answer set: a judge rejects a program with none)."""
    from tiger import checks
    try:
        spec = checks.spec_of(example)
    except ValueError as e:
        return [], f"its expectations are not well formed: {e}"
    if spec.judge is not None and not judged:
        return [], "a script judges it"
    facts = example.input.read_text()
    big = len(facts) > (MAX_INPUT if inline is None else inline)
    return block_text(example.name, facts, spec, apply, node.outputs, judged,
                      example.input.relative_to(node.path).as_posix() if big else "")


def block_text(name: str, facts: str, spec, apply: str | None, outputs: list[str], judged: str = "",
               input_file: str = "") -> tuple[list[str], str]:
    """The test block named name of an input (facts, or input_file: its path, read with `__input_file__`) and its
    expectations (a checks.Spec): applying apply (None: a test of the program), projected on outputs (signatures);
    and why there is none ('' when there is one): see blocks_of."""
    if input_file:
        head = f'    __input_file__("{input_file}").\n'
    else:
        head = _indent(facts, "    ") + ("\n" if facts.strip() else "")
    if apply:
        head += f'    __apply_template__("{apply}").\n'
    names = sorted({asp.signature(o)[0] for o in outputs})
    if names:
        head += f"    __project__({', '.join(names)}).\n"
    if spec.timeout != asp.TIMEOUT:
        head += f"    __timeout__({math.ceil(spec.timeout)}).\n"
    main: list[str] = []
    if spec.judge is not None:
        main += [f"% {judged}"] + ([] if spec.sat is not None else ["__expect__(sat)."])
    if spec.sat is not None:
        main.append(f"__expect__({'sat' if spec.sat else 'unsat'}).")
    if spec.models is not None:
        low, high = spec.models
        main.append(f"__expect_models__({low})." if low == high else
                    f"__expect_models__({low}, {high if high is not None else '#sup'}).")
    if spec.optimum is not None:
        main.append(f"__expect_cost__({', '.join(map(str, spec.optimum))}).")
    if spec.all is not None:
        distinct = sorted({tuple(sorted(o)) for o in spec.all})
        if len(distinct) == 1:
            main.append(_whole("__expect_model__", distinct[0]))
        else:
            if spec.models is None:
                main.append(f"__expect_models__({len(distinct)}).")
            main += [_whole("__expect_answer_set__", o) for o in distinct]
    main += [_whole("__expect_answer_set__", o) for o in spec.contains]
    main += [_whole("__expect_no_answer_set__", o) for o in spec.rejects]
    if spec.cautious:
        main.append(f"__expect_true__({_atoms(spec.cautious)}).")
    if spec.never and spec.sat is not False:
        main.append(f"__expect_false__({_atoms(spec.never)}).")
    if spec.brave:
        main.append(f"__expect_possible__({_atoms(spec.brave)}).")
    if not main:
        return [], "it has no expectation"
    return [f'__test__("{name}").\n{head}' + "".join(f"    {m}\n" for m in main) + "__end_test__."], ""


def exported(node: Node, apply: str | None, inline: int | None = None, judged: str = "") -> str:
    """The examples of node as test blocks (apply, inline, judged: see blocks_of), with a comment for each one left
    out."""
    parts = []
    for example in node.examples:
        blocks, left = blocks_of(node, example, apply, inline, judged)
        if left:
            parts.append(f"% the example {example.name} is not a test: {left}")
        parts += blocks
    return "\n".join(parts)


def template_tests(node: Node) -> str:
    """The examples of node as test blocks of its template, each applying it; with the blocks node's solution.lp has
    (tests of its program there) made to apply it too."""
    own = [f'__test__("{"written " * w.name.startswith("#")}{w.name}").\n'
           f'    __apply_template__("{node.template_name}").\n{_indent(w.text, "    ")}\n__end_test__.'
           for w in written(node.solution)]
    return "\n".join(filter(None, [exported(node, node.template_name), *own]))


def program_tests(node: Node) -> str:
    """The examples of node as test blocks of its program (run with its rules, nothing applied)."""
    return exported(node, None)
