"""Everything an agent reads, frozen while the code is reorganized (HANDOFF-refactoring.md, phase 2): the prompt files'
bytes, each tool's name, signature and description (tiger's own agent's Workbench and the MCP server's), and every
text constant of tiger's modules (the start prompts of tiger bench, the messages of the session and the tools). A
change of any of them fails here; the snapshot is agent_text_snapshot.json, beside this file.

    TIGER_FREEZE_TEXT=1 poetry run pytest tiger/tests/test_agent_text_frozen.py   writes the snapshot again (only
                                                                                 for a reviewed change of the text)
"""

import asyncio
import hashlib
import importlib
import inspect
import json
import os
import pkgutil
from pathlib import Path

import tiger

SNAPSHOT = Path(__file__).with_name("agent_text_snapshot.json")
PACKAGE = Path(tiger.__file__).parent
FOLDERS = ("prompts", "claude")  # every file an agent reads as it is


def _files() -> dict:
    return {str(f.relative_to(PACKAGE)): hashlib.sha256(f.read_bytes()).hexdigest()
            for folder in FOLDERS for f in sorted((PACKAGE / folder).rglob("*")) if f.is_file()
            and "__pycache__" not in f.parts}


def _texts(value) -> bool:
    """A string, or a list, tuple or dict of them (nested): text an agent may read."""
    if isinstance(value, str):
        return True
    if isinstance(value, (list, tuple)) and value:
        return all(_texts(v) for v in value)
    if isinstance(value, dict) and value:
        return all(isinstance(k, str) and _texts(v) for k, v in value.items())
    return False


def _constants() -> dict:
    """Each UPPER-case name of tiger's modules whose value is text: its values (the same name in two modules may
    hold two), by name and not by module, so that a constant moved to another module with its text is the same."""
    found: dict[str, set] = {}
    for info in pkgutil.iter_modules([str(PACKAGE)]):
        module = importlib.import_module(f"tiger.{info.name}")
        for name, value in vars(module).items():
            if name.isupper() and _texts(value):
                found.setdefault(name, set()).add(json.dumps(value, sort_keys=True, ensure_ascii=False))
    return {name: sorted(values) for name, values in sorted(found.items())}


def _workbench(root) -> dict:
    from tiger import tools
    from tiger.node import init
    sub = init(root.path / "sub" / "part", "Part", ["p/1"], ["q/1"])
    methods = {}
    for name, member in inspect.getmembers(tools.Workbench):
        if name.startswith("_") or not callable(member):
            continue
        methods[name] = {"signature": str(inspect.signature(member)), "doc": inspect.getdoc(member) or ""}
    return {"definitions_root": tools._definitions(root), "definitions_sub": tools._definitions(sub),
            "names": list(tools.TOOL_NAMES), "methods": methods}


def _mcp(root) -> dict:
    from tiger import mcp_server
    server = mcp_server.server(root.path)
    listed = asyncio.run(server.list_tools())
    return {"instructions": server.instructions, "INSTRUCTIONS": mcp_server.INSTRUCTIONS,
            "tools": [{"name": t.name, "description": t.description, "input": t.input_schema}
                      for t in sorted(listed, key=lambda t: t.name)]}


def _guides() -> dict:
    from tiger import claude_code
    return {"cli": claude_code.guide(None), "mcp": claude_code.guide(None, "mcp")}


def snapshot(tmp: Path) -> dict:
    from tiger.node import init
    root = init(tmp / "problem", "Problem", ["node/1", "edge/2"], ["color/2"], "Colour the nodes.")
    return {"files": _files(), "workbench": _workbench(root), "mcp": _mcp(root), "guides": _guides(),
            "constants": _constants()}


def test_what_agents_read_is_unchanged(tmp_path):
    now = json.loads(json.dumps(snapshot(tmp_path), sort_keys=True, ensure_ascii=False))
    if os.environ.get("TIGER_FREEZE_TEXT") == "1":
        SNAPSHOT.write_text(json.dumps(now, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    frozen = json.loads(SNAPSHOT.read_text())
    for part in ("files", "workbench", "mcp", "guides"):
        assert now[part] == frozen[part], part
    changed = sorted(n for n in set(now["constants"]) | set(frozen["constants"])
                     if now["constants"].get(n) != frozen["constants"].get(n))
    assert not changed, f"text constants changed: {changed}"
