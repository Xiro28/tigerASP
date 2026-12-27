"""tiger for Claude Code: a plugin that lets Claude Code work on a problem folder as tiger's own agent does, with
tiger's checks. Claude Code brings the agent (its loop, tools, context, subagents); tiger brings what is computed
with clingo.

    tiger claude plugin DIR      the plugin, written to DIR (then `claude --plugin-dir DIR`)
    tiger claude guide NODE      CLAUDE.md for a problem folder (the rules of tiger's system prompt, for Claude Code)

The plugin has
- skills: tiger's (prompts/skills/NAME.md), as Claude Code skills (skills/NAME/SKILL.md);
- a PostToolUse hook (`tiger hook post-edit`): after each Write or Edit of a node's solution.lp, the results on every
  example come back to the model, as tiger's write and edit give them (errors with their fixes, failures with the
  constraints that reject an expected answer set, timeouts, template calls that read nothing, constraints no
  example tests once all pass, the skill a symptom calls for);
- a Stop hook (`tiger hook stop`): stopping is refused while an example fails (at most STOPS times in a session).

The hooks read Claude Code's event (JSON) on stdin and answer with JSON on stdout. What they remember in a session
(the skills pushed, the stops refused) is kept in a file of the system's temporary folder, by session id.
"""

import json
import re
import tempfile
from pathlib import Path

import yaml

from tiger import attempts, checks, context, mistakes, mutants, skills
from tiger.context import reminder
from tiger.mistakes import run_errors
from tiger.node import Node

PLUGIN = "tiger-asp"
STOPS = 5  # stops refused in a session, at most: then Claude Code may stop with examples failing
SOLUTION = "solution.lp"
GUIDE = Path(__file__).parent / "claude" / "CLAUDE.md"


# ---------------------------------------------------------------- the plugin
def hooks() -> dict:
    return {"hooks": {
        "PostToolUse": [{"matcher": "Write|Edit|MultiEdit",
                         "hooks": [{"type": "command", "command": "tiger hook post-edit", "timeout": 600}]}],
        "Stop": [{"hooks": [{"type": "command", "command": "tiger hook stop", "timeout": 600}]}],
    }}


def skill_text(skill: skills.Skill) -> str:
    """A tiger skill as a Claude Code SKILL.md: its name in the front matter, tiger's tool names said as commands."""
    front = {"name": skill.name, "description": skill.description}
    return "---\n" + yaml.safe_dump(front, sort_keys=False, allow_unicode=True, width=1000) + "---\n" + \
        as_commands(skill.text)


TOOL_WORDS = [  # tiger's tools, as they are named in its prompts, and what does the same in Claude Code
    (r"`run` the call alone \(`draft: false`, the call in `rules`\)",
     "run the call alone (`tiger run . FILE INPUT`, the call in FILE)"),
    (r"`run` it alone \(`draft: false`\)", "run it alone (`tiger run . FILE INPUT`)"),
    (r"\(`draft: false`, the part in `rules`\)", "(`tiger run . FILE INPUT`, the part in FILE)"),
    (r"`run` with\s+`show: (\w+)`", r"`tiger run . FILE INPUT --show \1`"),
    (r"with `show` on", "with `--show` on"),
    (r"`run`", "`tiger run`"),
    (r"`find_templates`", "`tiger templates . --search WORDS`"),
    (r"\(`template`\)", "(`tiger templates . NAME`)"),
    (r"\(`draft: false`\)", "(`tiger run . FILE INPUT`)"),
    (r"`add_examples`", "a new example in examples/"),
]


def as_commands(text: str) -> str:
    for pattern, replacement in TOOL_WORDS:
        text = re.sub(pattern, replacement, text)
    return text


MCP_WORDS = [  # the same, for an agent that has tiger's tools through its MCP server (tiger/mcp_server.py)
    (r"`draft: false`", "`solution_too: false`"),
    (r"\bthe draft\b", "solution.lp"),
    (r"`add_examples`", "a new example in examples/"),
]


def as_commands_mcp(text: str) -> str:
    for pattern, replacement in MCP_WORDS:
        text = re.sub(pattern, replacement, text)
    return text


def write_plugin(folder: Path) -> Path:
    """The plugin in folder (made or replaced): manifest, hooks, skills."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".claude-plugin").mkdir(exist_ok=True)
    (folder / ".claude-plugin" / "plugin.json").write_text(json.dumps(
        {"name": PLUGIN, "version": "0.1.0",
         "description": "Answer set programming with tiger: clingo's results after each edit, skills on ASP"},
        indent=2) + "\n")
    (folder / "hooks").mkdir(exist_ok=True)
    (folder / "hooks" / "hooks.json").write_text(json.dumps(hooks(), indent=2) + "\n")
    for skill in skills.available().values():
        (folder / "skills" / skill.name).mkdir(parents=True, exist_ok=True)
        (folder / "skills" / skill.name / "SKILL.md").write_text(skill_text(skill))
    return folder


CLI_TOOLS = """## tiger checks your work

Write and change `solution.lp` with your editing tools. After each change a hook runs it and gives you the results on
every example: which pass; for a failure, the constraints that reject the expected answer set or what the rules force
instead; for an error, its line; for a timeout, whether grounding or search did not end. A `<system-reminder>` in them is
tiger's own finding: consider it before the next change.

| Command | Use it to |
|---|---|
| `tiger templates . --search "WORDS"` | find the template for a step |
| `tiger templates . "NAME"` | read what a template reads, defines and requires |
| `tiger check .` | see the results on every example again |
| `tiger run . FILE INPUT --show PREDICATES` | see the answer sets of FILE on INPUT (a file of facts) |

Only tiger's commands expand templates: plain clingo does not. Files of your own (scratch encodings, small inputs) go
in `scratch/`. Try a step alone there: its rules, or a template and its call, in one file, two or three facts in
another. Write the calls and your own templates into `solution.lp` as shown below.

"""
CLI_WORDS = [  # the rest of CLAUDE.md, which names the MCP server's tools, for commands
    (r"\(`find_templates`, in the words", "(`tiger templates . --search`, in the words"),
    (r"\(`template`\)", "(`tiger templates . NAME`)"),
    (r"`run` the program", "`tiger run` the program"),
    (r"`run` with `show`", "`tiger run` with `--show`"),
]
CLI_CUTS = [  # what it says of tools that Claude Code does not have: (from, up to)
    ("    apply_template(name=", "```asp"),
    ("- **Order.**", "- **Shape.**"),
]
CLI_PROGRAM = "The program, with the facts of a small instance on top to run it:\n\n"


def _without(text: str, start: str, end: str, instead: str = "") -> str:
    """text with what is from start up to end replaced; ValueError when CLAUDE.md no longer has them."""
    a = text.index(start)
    return text[:a] + instead + text[text.index(end, a):]


def guide(node: Node, tools: str = "cli") -> str:
    """CLAUDE.md for a problem folder. The file is written for an agent that has tiger's tools through its MCP server
    (tools "mcp": AGENTS.md, as it is; it says what to do with the default toolset too); for Claude Code with the
    plugin ("cli": hooks and tiger's commands), its section on the tools is CLI_TOOLS, and what it says of tools that
    are not there is left out or said as commands."""
    text = GUIDE.read_text()
    if tools == "mcp":
        return text
    text = _without(text, "## tiger checks your work", "## Templates", CLI_TOOLS)
    for (start, end), instead in zip(CLI_CUTS, (CLI_PROGRAM, "")):
        text = _without(text, start, end, instead)
    for pattern, replacement in CLI_WORDS:
        text = re.sub(pattern, replacement, text)
    return text


# ---------------------------------------------------------------- what the hooks remember in a session
def _state_file(session: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", session or "none")
    return Path(tempfile.gettempdir()) / f"tiger-claude-{safe}.json"


def _load(session: str) -> dict:
    try:
        return json.loads(_state_file(session).read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _save(session: str, state: dict) -> None:
    try:
        _state_file(session).write_text(json.dumps(state))
    except OSError:
        pass


def forget(session: str) -> None:
    """What the hooks remember of a session, removed: once it can no longer be resumed (the bench, after a run)."""
    _state_file(session).unlink(missing_ok=True)


# ---------------------------------------------------------------- the hooks
def node_of(file: Path) -> Node | None:
    """The node whose solution.lp this is (a folder with problem.md), else None."""
    if file.name != SOLUTION or not (file.parent / "problem.md").exists():
        return None
    return Node(file.parent)


def results(node: Node, pushed: set[str], words=as_commands, **made) -> str:
    """The solution on every example, said as tiger says a draft's results; pushed: the skills said already; words:
    how a pushed skill names tiger's tools; made: what wrote solution.lp, for its attempt (attempts.sync)."""
    code = node.solution or ""
    if not code.strip():
        return "solution.lp is empty."
    if not node.examples:
        return "No examples: nothing tests solution.lp. Write examples from the text first (examples/NAME.in.lp and " \
               "examples/NAME.expect.yaml)."
    outcomes = checks.check_all(node)
    attempts.sync(node, outcomes, **made)
    if errors := run_errors(node, code, outcomes):
        return "tiger ran solution.lp on the examples. It does not run:\n" + "\n".join(f"- {e}" for e in errors)
    passed = sum(o.ok for o in outcomes)
    head = (f"tiger ran solution.lp: all {passed} examples pass." if passed == len(outcomes)
            else f"tiger ran solution.lp: {passed} of {len(outcomes)} examples pass.")
    notes = mistakes.notes(node, code)
    untested, cuts = mutants._split(node) if passed == len(outcomes) else ([], {})
    if cuts:
        notes.append("The examples pass also without these constraints, but each cuts the search (implied by the "
                     "other rules on the examples): keep them, no example is needed:\n"
                     + "\n".join(f"- `{c}` ({how})" for c, how in cuts.items()))
    if untested:
        notes.append("The examples pass also without any one of these constraints: either the other rules imply "
                     "it, or no example tests it. Add an example only if the text requires the constraint, on an "
                     "input where only it decides:\n" + "\n".join(f"- `{c}`" for c in untested))
    elif passed < len(outcomes):
        if text := context.blame_text(node):
            notes.append(text)
        for text in skills.pushed(skills.symptoms(node) | skills.symptoms(node, outcomes), pushed):
            notes.append(words(text))
    said = head + "\n" + context.outcome_lines(outcomes)
    return said + ("\n" + reminder("\n\n".join(notes)) if notes else "")


def post_edit(event: dict) -> dict:
    """After Write or Edit: the results of a node's solution.lp, as context for the model."""
    given = event.get("tool_input") or {}
    file = given.get("file_path") or ""
    if not file:
        return {}
    path = Path(file) if Path(file).is_absolute() else Path(event.get("cwd") or ".") / file
    node = node_of(path.resolve())
    if node is None:
        return {}
    session = event.get("session_id") or ""
    state = _load(session)
    pushed = set(state.get("pushed", []))
    text = results(node, pushed)
    state["pushed"] = sorted(pushed)
    _save(session, state)
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}


def stop(event: dict) -> dict:
    """Stopping is refused while an example of the folder's solution fails (STOPS times at most in a session)."""
    folder = Path(event.get("cwd") or ".").resolve()
    if not (folder / "problem.md").exists():
        return {}
    node = Node(folder)
    session = event.get("session_id") or ""
    state = _load(session)
    if state.get("stops", 0) >= STOPS:
        return {}
    if node.solution is None or not node.solution.strip():
        reason = "solution.lp is not written yet: write the program there and make the examples pass."
    else:
        outcomes = checks.check_all(node)
        failing = [o for o in outcomes if not o.ok]
        if not failing:
            return {}
        reason = (f"{len(failing)} of {len(outcomes)} examples fail on solution.lp, so the work is not done:\n"
                  + context.outcome_lines(failing) + "\nRun the parts in question, fix the program, and go on.")
    state["stops"] = state.get("stops", 0) + 1
    _save(session, state)
    return {"decision": "block", "reason": reason}


HOOKS = {"post-edit": post_edit, "stop": stop}


def hook(name: str, stdin: str) -> str:
    """The answer of hook name to the event in stdin (JSON), as JSON ('' when there is nothing to say)."""
    try:
        event = json.loads(stdin or "{}")
    except json.JSONDecodeError:
        return ""
    answer = HOOKS[name](event)
    return json.dumps(answer) if answer else ""
