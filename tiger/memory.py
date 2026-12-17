"""The memory of a tree, as Claude Code's CLAUDE.md: memory.md at the root, in git, read into every session of every
node of the tree. A human writes there what holds for the whole problem (how to read the text, conventions, what to
avoid); the model adds a note with the remember tool when it learns something the next sessions need, and that
neither the text nor the examples say. `tiger memory PATH` shows it, `--add` writes a note.

    # Memory
    - Rows and columns are numbered from 1 in every predicate. (by the user)
    - A count over pairs grounds too much here: count per row. (session on tiger, 2026-12-16)
"""

import datetime

from tiger.node import Node

FILE = "memory.md"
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
    with file.open("a") as f:
        f.write(head + line + "\n")
    return line


def section(node: Node) -> str:
    """The memory for a session prompt ('' when there is none)."""
    found = text(node)
    if not found:
        return ""
    if len(found) > SHOWN:
        found = "... (earlier notes left out)\n" + found[-SHOWN:].split("\n", 1)[-1]
    return f"## Memory of this tree ({FILE}: notes from the user and from earlier sessions)\n\n{found}\n"
