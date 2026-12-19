"""The memory of a tree, as Claude Code's CLAUDE.md: memory.md at the root, in git, read into every session of every
node of the tree. A human writes there what holds for the whole problem (how to read the text, conventions, what to
avoid); the model adds a note with the remember tool when it learns something the next sessions need, and that
neither the text nor the examples say. `tiger memory PATH` shows it, `--add` writes a note.

    # Memory
    - Rows and columns are numbered from 1 in every predicate. (by the user)
    - A count over pairs grounds too much here: count per row. (session on tiger, 2026-12-16)
"""

import datetime
from pathlib import Path

from tiger.node import MEMORY, Node

FILE = MEMORY
SHOWN = 4000  # characters of the memory in a prompt, at most: the last notes, when it is longer


def path(node: Node):
    return node.root.path / FILE


def text(node: Node) -> str:
    file = path(node)
    return file.read_text().strip() if file.exists() else ""


def add(node: Node, note: str, by: str) -> str:
    """Append a note (one line) and say what was written."""
    note = " ".join(str(note).split())
    if not note:
        raise ValueError("an empty note")
    file = path(node)
    head = "" if file.exists() else "# Memory\n\nNotes that hold for every node of this tree.\n\n"
    line = f"- {note} ({by}, {datetime.date.today().isoformat()})"
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a") as f:
        f.write(head + line + "\n")
    return line


def visible(node: Node, found: str) -> str:
    """The notes a session on node reads: all of them at the root; in a subproblem, isolated as a subagent, the
    human's and those of sessions on it or below it (not the notes of the rest of the tree, about the larger
    problem)."""
    if node.parent is None:
        return found
    own = node.template_name
    keep = [line for line in found.splitlines()
            if not line.startswith("- ") or "(session on " not in line
            or any(line.rsplit("(session on ", 1)[1].startswith(p) for p in (own + ",", own + "/"))]
    return "\n".join(keep).strip()


def section(node: Node) -> str:
    """The memory for a session prompt ('' when there is none)."""
    found = visible(node, text(node))
    if not found:
        return ""
    if len(found) > SHOWN:
        found = "... (earlier notes left out)\n" + found[-SHOWN:].split("\n", 1)[-1]
    return f"## Memory of this tree ({Path(FILE).name}: notes from the user and from earlier sessions)\n\n{found}\n"
