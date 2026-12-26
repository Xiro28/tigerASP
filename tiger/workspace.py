"""The working files of a node's folder that are not its problem, examples or attempts: the draft an agent works on
and its to-do list, kept out of git (the scratch folder) so that a session stopped loses nothing and a later one goes
on from them. No agent code: tiger's agent (tiger/tools.py), its sessions, its TUI and its commands read and write
them here."""

import yaml

from tiger.node import CONVERSATIONS, Node

SCRATCH = CONVERSATIONS  # in a node's folder, out of git: the conversations and the draft
DRAFT = f"{SCRATCH}/draft.lp"  # the draft, saved at each change: a session stopped loses nothing
TODO = f"{SCRATCH}/todo.yaml"  # the to-do list, kept as the draft is (a later session sees it)
TODO_STATES = ("pending", "in_progress", "done")


def scratch(node: Node):
    """The node's folder for what is not to keep in git (made, with its .gitignore, when missing)."""
    folder = node.path / SCRATCH
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / ".gitignore").exists():
        (folder / ".gitignore").write_text("*\n")  # out of git, also outside this repository
    return folder


def todo_items(node: Node) -> list[dict]:
    file = node.path / TODO
    return (yaml.safe_load(file.read_text()) or []) if file.exists() else []


def todo_text(items: list[dict]) -> str:
    marks = {"pending": "[ ]", "in_progress": "[>]", "done": "[x]"}
    return "\n".join(f"{marks.get(i.get('status'), '[ ]')} {i.get('text', '')}" for i in items)


def saved_draft(node: Node) -> str:
    """The draft an earlier session left ('' when none)."""
    file = node.path / DRAFT
    return file.read_text() if file.exists() else ""


def save_draft(node: Node, code: str) -> None:
    """The draft, saved at each change (in the scratch folder)."""
    scratch(node)
    (node.path / DRAFT).write_text(code)


def save_todo(node: Node, items: list[dict]) -> None:
    """The to-do list, kept as the draft is."""
    scratch(node)
    (node.path / TODO).write_text(yaml.safe_dump(items, sort_keys=False, allow_unicode=True))
