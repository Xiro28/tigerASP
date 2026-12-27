"""problem.md as an answer set program: problem.lp, the template that the program is (tiger bench's kilo-template).

    % Hashi
    __template__("Hashi").
        __doc__("the problem's opening text").
        __input__(island, 3, "island(R,C,B): cell (R,C) is an island ...").
        __output__(bridge, 5, "bridge(R1,C1,R2,C2,N): ...").
        % the problem's sections (formats, constraints, evaluation), as comments
        __include_file__("solution.lp").
    __end__.

    __test__("example").                one block per example (one a script judges: __expect__(sat) and a comment)
        __input_file__("examples/example.in.lp").
        __apply_template__("Hashi").
        __project__(bridge).
        __expect_...
    __end_test__.

The program is solution.lp, the body of the template: the agent writes it alone (tiger's tools), and tiger checks it
as it checks any solution.lp, on the examples (the test blocks say the same), its line numbers and predicates its
own. `compose` puts solution.lp where __include_file__ is (and each example's facts where its __input_file__ is):
problem.lp then runs as it is in dumbo-asp, its tests the template's. problem.md keeps its front matter (the
interface tiger reads) and points to problem.lp."""

import re
from pathlib import Path

from tiger import asp, testblocks
from tiger.node import PROBLEM, Node

FILE = "problem.lp"
SOLUTION = "solution.lp"
INCLUDE = f'__include_file__("{SOLUTION}").'
POINTER = f"The problem is stated in {FILE}, as the template that the program is: {SOLUTION} is its body.\n"


def _string(text: str) -> str:
    """text as one line in an ASP string."""
    return " ".join(text.split()).replace("\\", "\\\\").replace('"', '\\"')


def _comment(text: str) -> str:
    """text as ASP comments, runs of blank lines as one."""
    text = re.sub(r"\n\s*\n(\s*\n)+", "\n\n", text.strip())
    return "\n".join(f"% {line}".rstrip() for line in text.splitlines())


def parts(description: str) -> tuple[str, str]:
    """The opening of problem.md's text (its title left out), and its sections (from the first ## heading on)."""
    body = re.sub(r"\A\s*# [^\n]*\n", "", description)
    at = re.search(r"^## ", body, re.MULTILINE)
    return (body[:at.start()], body[at.start():]) if at else (body, "")


def described(description: str, signature: str) -> str:
    """What problem.md's text says of a predicate: the line that starts with it (`name(X,Y)`: words, the quotes
    optional), else ''."""
    name, arity = asp.signature(signature)
    head = rf"`?{re.escape(name)}`?" if arity == 0 else rf"`?{re.escape(name)}\([^`()]*\)`?"
    for line in description.splitlines():
        if m := re.match(rf"\s*(?:[-*]\s*)?({head})\s*:\s*(.+)", line):
            return f"{m.group(1).strip('`')}: {m.group(2)}"
    return ""


JUDGED = "and the problem's checker accepts each answer set (tiger's results run it)"


def text(node: Node) -> str:
    """problem.lp of node: its problem.md's text and its interface as a template whose body is solution.lp, and its
    examples as the template's test blocks (each reading its input from its file)."""
    opening, sections = parts(node.description)
    name = _string(node.title)
    lines = [f"% {node.title}", "", f'__template__("{name}").', f'    __doc__("{_string(opening)}").']
    for kind, signatures in (("input", node.inputs), ("output", node.outputs)):
        for s in signatures:
            predicate, arity = asp.signature(s)
            words = described(node.description, s) or f"{s}, as the comments below say"
            lines.append(f'    __{kind}__({predicate}, {arity}, "{_string(words)}").')
    if sections.strip():
        lines += ["", "\n".join(f"    {line}" for line in _comment(sections).splitlines()), ""]
    lines += [f"    {INCLUDE}", "__end__.", "",
              "% The examples (examples/), as tests of the template: tiger's tools run them on every change.",
              testblocks.exported(node, name, inline=0, judged=JUDGED), ""]
    return "\n".join(lines)


def compose(problem: str, code: str, node: Node) -> str:
    """problem.lp with code (node's solution.lp), its templates expanded (dumbo-asp applies none inside a template),
    in place of its __include_file__, and the facts of each __input_file__ (a path in node's folder) in its place: one
    program, which dumbo-asp runs as it is (tiger runs no program that reads files)."""
    from tiger import templates
    body = templates.expand(node, testblocks.strip(code))
    indented = "\n".join(f"    {line}" if line.strip() else "" for line in body.strip().splitlines())
    text = problem.replace(f"    {INCLUDE}", indented, 1)
    return re.sub(r'^(\s*)__input_file__\("([^"]+)"\)\.$',
                  lambda m: "\n".join(m.group(1) + line for line in (node.path / m.group(2)).read_text().splitlines()),
                  text, flags=re.MULTILINE)


def place(work: Path) -> None:
    """problem.lp in the folder work (a node), and its problem.md cut to its front matter and a pointer to it."""
    node = Node(work)
    (work / FILE).write_text(text(node))
    whole = (work / PROBLEM).read_text()
    front = whole.split("---", 2)[1] if whole.startswith("---") else ""
    (work / PROBLEM).write_text(f"---{front}---\n{POINTER}")


GUIDE_FROM = ("This folder is an ASP problem: write `solution.lp`, a program for clingo 5.8 that solves the problem of\n"
              "`problem.md` and passes its examples. Its front matter gives the interface: the input predicates (facts "
              "given by\neach instance) and the output predicates (the program defines them).")
GUIDE_TO = ("This folder is an ASP problem, stated in `problem.lp` as a template: its `__doc__` and comments are the "
            "problem,\nits `__input__` and `__output__` the interface (the facts each instance gives, the predicates "
            "the program\ndefines), its test blocks the examples. Its body is `solution.lp` (`__include_file__`): "
            "write it, a program\nfor clingo 5.8 that solves the problem and passes the examples.")
KEEP_FROM, KEEP_TO = "Do not change `problem.md` or the examples.", "Do not change `problem.lp`, `problem.md` or the examples."
PROMPT = """Write solution.lp, an answer set program for clingo 5.8: the body of the template in problem.lp, which states \
the problem, its interface and its examples as tests. AGENTS.md says how to work: read it and problem.lp first.

Go step by step: for each step of the program look for a template and apply it; write what no template does as rules, or \
as a template of your own with tests when it is used twice or easy to get wrong. Change solution.lp only with tiger's \
tools: each change answers with the results on every example.

The program is scored on other instances, which you do not see and which may be larger: follow the text, not only the \
examples, and keep it fast. Stop when every example passes and inputs of your own, one of them larger, come out right."""
INSTRUCTIONS_FROM = "problem.md (the text and its interface)"
INSTRUCTIONS_TO = "problem.lp (the problem as a template whose body is solution.lp: its text, interface and examples)"


def guide(text: str) -> str:
    """tiger's guide (claude_code.guide) for a folder with problem.lp."""
    for old, new in ((GUIDE_FROM, GUIDE_TO), (KEEP_FROM, KEEP_TO)):
        if old not in text:
            raise ValueError(f"the guide no longer says: {old[:60]}...")
        text = text.replace(old, new)
    return text


def instructions(text: str, folder: Path) -> str:
    """tiger's MCP server's instructions, for a folder with problem.lp."""
    return text.replace(INSTRUCTIONS_FROM, INSTRUCTIONS_TO) if (folder / FILE).exists() else text
