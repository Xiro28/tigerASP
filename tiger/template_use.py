"""How a run used templates, from its records (tiger bench: Run.templates, Run.template_tools): what its final programs
apply, define and apply again, and its calls of the template tools with their errors."""

import re
from collections import Counter

from tiger import templates, testblocks

DEFINED = re.compile(r'__template__\(\s*"([^"]+)"')
STEP_LINE = re.compile(r"^\s*%\s*step\b[^\n]*->", re.MULTILINE | re.IGNORECASE)  # "% step: what -> TEMPLATE"
TOOLS = ("find_templates", "template")
FAILED = "Error executing tool"  # how an MCP server says that a tool failed
MISSING = ("There is no template", "the template \"")  # no such name; a hidden one (templates.hidden_error)


def _code(program: str) -> str:
    """program without its test blocks and comments: a template named there is not applied."""
    kept = testblocks.strip(program)
    kept = re.sub(r"%\*.*?\*%", "", kept, flags=re.DOTALL)
    return "\n".join(re.sub(r'^((?:[^"%]|"(?:[^"\\]|\\.)*")*)%.*$', r"\1", line) for line in kept.splitlines())


def in_programs(programs: list[str]) -> dict:
    """What the programs of a run (its solution, those of its subproblems) do with templates: library (dumbo-asp's and
    the shared library's), own (defined in the program) and subproblems (@tiger/...): name -> times applied; defined:
    how many own templates; reused: the own ones applied twice or more in one program; step_lines: the `% step:`
    lines."""
    library, own, subproblems, reused = Counter(), Counter(), Counter(), []
    defined = steps = 0
    for program in programs:
        code = _code(program)
        names = set(DEFINED.findall(code))
        applied = Counter(templates.CALLED.findall(code))
        defined += len(names)
        steps += len(STEP_LINE.findall(program))
        for name, times in applied.items():
            if name in names:
                own[name] += times
                if times > 1:
                    reused.append(name)
            elif name.startswith("@tiger/"):
                subproblems[name] += times
            else:
                library[name] += times
    return {"library": dict(library), "own": dict(own), "subproblems": dict(subproblems), "defined": defined,
            "reused": sorted(reused), "step_lines": steps}


def count_call(counts: dict, tool: str, answer: str, failed: bool = False) -> None:
    """A call of a tool, counted in counts when it is a template tool (MCP clients prefix its name: tiger_template):
    calls by tool, errors (the tool failed) and missing (no template of that name, or a hidden one)."""
    name = next((t for t in TOOLS if tool == t or tool.endswith(f"_{t}") and "tiger" in tool), None)
    if name is None:
        return
    counts[name] = counts.get(name, 0) + 1
    if failed or answer.startswith(FAILED):
        counts["errors"] = counts.get("errors", 0) + 1
    elif name == "template" and answer.startswith(MISSING):
        counts["missing"] = counts.get("missing", 0) + 1


def in_conversation(counts: dict, saved: dict) -> None:
    """The template tool calls of a conversation tiger saved, with their answers."""
    parts = [p for m in saved.get("messages") or [] for p in m.get("parts") or []]
    answers = {p.get("tool_call_id"): p for p in parts if p.get("part_kind") in ("tool-return", "retry-prompt")}
    for part in parts:
        if part.get("part_kind") == "tool-call":
            answer = answers.get(part.get("tool_call_id")) or {}
            count_call(counts, str(part.get("tool_name", "")), str(answer.get("content", "")),
                       answer.get("part_kind") == "retry-prompt")


def in_shell(command: str) -> str | None:
    """The template tool that a shell command of tiger stands for (Claude Code: `tiger templates . --search WORDS`,
    `tiger templates . NAME`), or None."""
    if not re.search(r"\btiger templates\b", command):
        return None
    return "find_templates" if "--search" in command else "template"


def said(use: dict) -> str:
    """The cell of a run in the summary: library templates applied, own ones (those applied twice or more)."""
    if not use:
        return "-"
    return f"{len(use['library'])} / {len(use['own'])} ({len(use['reused'])})"


def total(uses: list[dict], tools: list[dict]) -> str:
    """The template use of an agent's runs, in a sentence."""
    known = [u for u in uses if u]
    calls = Counter()
    for t in tools:
        calls.update(t)
    return (f"Templates: a library one applied in {sum(bool(u['library']) for u in known)} of {len(known)} runs, an own "
            f"one in {sum(bool(u['own']) for u in known)}; {sum(len(u['reused']) for u in known)} of "
            f"{sum(u['defined'] for u in known)} own templates applied 2+ times; `% step:` lines in "
            f"{sum(bool(u['step_lines']) for u in known)} runs. Template tools: {calls['find_templates']} "
            f"find_templates, {calls['template']} template, {calls['errors']} failed, {calls['missing']} for a name "
            f"that does not exist or is hidden.")
