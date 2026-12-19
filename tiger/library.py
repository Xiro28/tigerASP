"""The shared library: templates solved in one tree, applied in any other, each with the examples that test it.

    $TIGER_LIBRARY/<name>/template.lp       the definition, __template__("lib/<name>") ... __end__.
    $TIGER_LIBRARY/<name>/problem.md        the text and the interface of the node it was solved in
    $TIGER_LIBRARY/<name>/examples/         that node's examples: the template must still pass them
    $TIGER_LIBRARY/<name>/origin.yaml       where it comes from (tree, node, attempt, time)

The library is a folder named by TIGER_LIBRARY, none when it is not set. Every node may apply a shared template as
"lib/<name>", and the prompts show those whose text best matches the node's (search). A subproblem that is solved
and reviewed is added to it by `tiger solve` (tree.share), when it applies no template of its own tree: a template
of the library must not need another tree.
"""

import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml

from tiger.node import EXAMPLES, PROBLEM, Node

ENV = "TIGER_LIBRARY"
TEMPLATE = "template.lp"
WORD = re.compile(r"[a-z][a-z0-9]+")
STOP = set("""a an and are as at be by each every for from given has have if in into is it its may must no not of on
one or that the their them then there these this to two which with without what when where who""".split())


@dataclass(frozen=True)
class Entry:
    path: Path

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def template_name(self) -> str:
        return f"lib/{self.name}"

    @property
    def definition(self) -> str:
        return (self.path / TEMPLATE).read_text()

    @property
    def node(self) -> Node:
        """The entry as a node (its text, interface and examples): the template applied is its solution."""
        return Node(self.path)

    def summary(self) -> str:
        n = self.node
        return f"{n.title}  (input {', '.join(n.inputs) or '-'}; output {', '.join(n.outputs) or '-'})"


def folder() -> Path | None:
    value = os.environ.get(ENV, "").strip()
    return Path(value).expanduser() if value else None


def entries() -> list[Entry]:
    root = folder()
    if root is None or not root.is_dir():
        return []
    return [Entry(d) for d in sorted(root.iterdir()) if (d / TEMPLATE).exists() and (d / PROBLEM).exists()]


def definitions() -> dict[str, str]:
    """lib/<name> -> definition, of every shared template."""
    return {e.template_name: e.definition for e in entries()}


def words(text: str) -> set[str]:
    return {w for w in WORD.findall(text.lower()) if w not in STOP}


def search(text: str, limit: int = 5) -> list[Entry]:
    """The entries whose text shares the most words with text (by the share of the entry's words), best first."""
    wanted = words(text)
    scored = []
    for e in entries():
        n = e.node
        have = words(f"{n.title} {n.description} {' '.join(n.inputs + n.outputs)}")
        if have and (common := len(wanted & have)):
            scored.append((common / len(have) ** 0.5, e.name, e))
    return [e for _, _, e in sorted(scored, key=lambda t: (-t[0], t[1]))[:limit]]


def shareable(node: Node) -> str:
    """'' when node's template can be shared, else why not."""
    from tiger import templates
    code = node.solution
    if code is None:
        return "it has no solution"
    shared = {e.template_name for e in entries()}
    for name in templates.CALLED.findall(code):
        if name.startswith("@dumbo/") or name in shared:
            continue
        return f'it applies "{name}", a template of its own tree'
    return ""


def add(node: Node, name: str | None = None) -> Entry:
    """Put node's template in the shared library, with its text and examples (ValueError when it cannot be). The
    same template under the same name is not added twice; another one under a taken name gets a number."""
    from tiger import attempts, templates
    root = folder()
    if root is None:
        raise ValueError(f"no shared library: set {ENV} to its folder")
    if why := shareable(node):
        raise ValueError(f"{node.template_name} cannot be shared: {why}")
    base = re.sub(r"[^a-z0-9_]", "_", (name or node.path.name).lower()).strip("_") or "template"
    body = templates.template_body(node, node.solution)
    for n in range(1, 100):
        candidate = base if n == 1 else f"{base}_{n}"
        path = root / candidate
        if not path.exists():
            break
        if (path / TEMPLATE).exists() and _body(path / TEMPLATE) == _body_text(body):
            return Entry(path)  # already there
        if _origin(path) == (str(node.root.path), node.template_name):  # an older version from this node: replaced
            shutil.rmtree(path)
            break
    else:
        raise ValueError(f"too many templates named {base}")
    path.mkdir(parents=True)
    doc = " ".join(node.title.split()).replace('"', "'")
    indented = "\n".join("    " + line if line.strip() else line for line in body.splitlines())
    from tiger import testblocks  # the examples travel with the template, as dumbo-asp's tests (applied by name)
    blocks = testblocks.template_tests(node).replace(f'__apply_template__("{node.template_name}")',
                                                     f'__apply_template__("lib/{candidate}")')
    tested = "".join(f"\n    {line}" if line.strip() else "\n" for line in blocks.splitlines())
    (path / TEMPLATE).write_text(f'__template__("lib/{candidate}").\n    __doc__("{doc}").\n{indented}{tested}\n__end__.\n')
    shutil.copy(node.path / PROBLEM, path / PROBLEM)
    (path / EXAMPLES).mkdir()
    for e in node.examples:
        shutil.copy(e.input, path / EXAMPLES / e.input.name)
        if e.expect is not None:
            shutil.copy(e.expect, path / EXAMPLES / e.expect.name)
    now = attempts.current(node)
    origin = {"tree": str(node.root.path), "node": node.template_name, "attempt": now.number if now else None,
              "time": datetime.now().isoformat(timespec="seconds")}
    (path / "origin.yaml").write_text(yaml.safe_dump(origin, sort_keys=False))
    return Entry(path)


def _origin(path: Path) -> tuple[str, str] | None:
    file = path / "origin.yaml"
    if not file.exists():
        return None
    data = yaml.safe_load(file.read_text()) or {}
    return str(data.get("tree")), str(data.get("node"))


def _body_text(text: str) -> str:
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def _body(file: Path) -> str:
    from tiger import testblocks
    lines = [line for line in testblocks.strip(file.read_text()).splitlines()
             if not line.strip().startswith(("__template__(", "__doc__(", "__end__"))]
    return _body_text("\n".join(lines))


def check(entry: Entry) -> list:
    """The template of entry on its own examples, applied as a program would apply it."""
    from tiger import checks
    with_template = f'__apply_template__("{entry.template_name}").\n'
    return checks.check_all(entry.node, code=with_template)
