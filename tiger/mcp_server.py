"""tiger as an MCP server: its checks as tools of any agent that speaks MCP (Kilo, OpenCode, Claude Code, Codex, ...),
on one problem folder (a node: problem.md, examples/, solution.lp).

    tiger mcp PATH      the server on stdio, for the problem folder PATH

The tools are tiger's own, as its agent has them (tiger/tools.py), with the solution file in place of the draft:
writing or editing solution.lp answers with its results on every example, so that an agent with no hooks gets them
too (errors with their fixes, the constraints that reject an expected answer set, timeouts, template calls that read
nothing, untested constraints once all pass).

    write_solution(program)               solution.lp is program; its results
    edit_solution(old_text, new_text)     old_text (once in solution.lp) replaced; its results
    check()                               the results of solution.lp
    run(input, rules, show, solution)     the first answer sets of rules (with solution.lp, unless solution is false)
                                          on an example (its name) or on facts
    find_templates(query)                 the templates that do a step, found by meaning
    template(name)                        a template's documentation
    skill(name)                           a note on ASP for a kind of problem

The server keeps what a tiger session keeps in the folder, so that tiger's commands and screens show an MCP agent's
work too: each solution.lp written is an attempt (_tiger/.trace/attempts/, attempts.md), its action the tool that
wrote it and its model the client (e.g. "kilo 7.10.0"); every call and its answer go in a conversation file of its own,
_tiger/.trace/conversations/mcp-TIME-PID.yaml (tiger's format; not NNN-session.yaml, which --resume would go on
with). The server does not see the agent's own text, only its calls.
"""

import os
import re
from datetime import datetime
from pathlib import Path

from mcp.server.mcpserver import Context, MCPServer
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart

from tiger import claude_code, context, problem_lp, skills
from tiger.llm import Conversation
from tiger.node import CONVERSATIONS, Node
from tiger.templates import Template

INSTRUCTIONS = """tiger checks answer set programs (clingo 5.8) for the problem in this folder: problem.md (the text and its \
interface), examples/ (NAME.in.lp the input facts, NAME.expect.yaml what the answer sets must be), solution.lp (the \
program). Write and edit solution.lp with write_solution and edit_solution: each answers with the results on every \
example. Use run to try a part, a scratch encoding or a template call on one input; find_templates and template for \
the templates (__apply_template__); skill for notes on ASP. Run, never simulate: clingo computes every output."""


class Log:
    """An MCP session's calls and their answers, saved after each call as tiger saves a session (llm.Conversation) in
    _tiger/.trace/conversations/mcp-TIME-PID.yaml; the file is made at the first call (a server never called leaves
    none). ended: '' while the server runs, 'closed' when its client went away."""

    def __init__(self, node: Node):
        self.node, self.path, self.client = node, None, ""
        self.conversation = Conversation(system=INSTRUCTIONS)

    def open(self) -> str:
        """The file's name (made now if needed), for the attempts the calls record."""
        if self.path is None:
            folder = self.node.path / CONVERSATIONS
            folder.mkdir(parents=True, exist_ok=True)
            self.path = folder / f"mcp-{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}.yaml"
        return self.path.name

    def add(self, ctx: Context | None, tool: str, arguments: dict, answer: str) -> str:
        self.client = self.client or client_of(ctx)
        self.open()
        number = len(self.conversation.messages) // 2 + 1
        call = f"mcp-{number}"
        self.conversation.messages += [
            ModelResponse(parts=[ToolCallPart(tool, arguments, tool_call_id=call)], model_name=self.client or None),
            ModelRequest(parts=[ToolReturnPart(tool, answer, tool_call_id=call)])]
        self.conversation.save(self.path)
        return answer

    def close(self) -> None:
        if self.path is not None:
            self.conversation.save(self.path, "closed")


def client_of(ctx: Context | None) -> str:
    """The client's name and version, as it said when it connected (e.g. "kilo 7.10.0"); '' when unknown."""
    try:
        info = ctx.session.client_params.client_info
        return f"{info.name} {info.version or ''}".strip()
    except Exception:  # no session (a call from a test), or a client that did not say
        return ""


def server(path: Path) -> MCPServer:
    node = Node(path.resolve())
    pushed: set[str] = set()  # the skills a result pushed already, in this server's life
    mcp = MCPServer("tiger", instructions=problem_lp.instructions(INSTRUCTIONS, node.path), log_level="WARNING")
    solution = node.path / claude_code.SOLUTION
    log = Log(node)
    mcp.tiger_log = log  # closed by main when the client goes away

    def results(ctx: Context | None, action: str) -> str:
        log.client = log.client or client_of(ctx)
        return claude_code.results(node, pushed, claude_code.as_commands_mcp, action=action, reason="",
                                   model=log.client or "mcp", conversation=log.open())

    @mcp.tool()
    def write_solution(program: str, ctx: Context) -> str:
        """Write solution.lp (the whole program) and run it on every example: the results come back."""
        solution.write_text(program.rstrip() + "\n")
        return log.add(ctx, "write_solution", {"program": program}, results(ctx, "write_solution"))

    @mcp.tool()
    def edit_solution(old_text: str, new_text: str, ctx: Context) -> str:
        """Replace old_text, which must occur exactly once in solution.lp, with new_text; then run it on every
        example: the results come back."""
        arguments = {"old_text": old_text, "new_text": new_text}
        code = solution.read_text() if solution.exists() else ""
        count = code.count(old_text) if old_text else 0
        if count != 1:
            return log.add(ctx, "edit_solution", arguments,
                           f"old_text occurs {count} times in solution.lp, not once: copy it exactly, with enough "
                           f"lines around it to be unique.\nsolution.lp now:\n{code}")
        solution.write_text(code.replace(old_text, new_text, 1))
        return log.add(ctx, "edit_solution", arguments, results(ctx, "edit_solution"))

    @mcp.tool()
    def check(ctx: Context) -> str:
        """The results of solution.lp on every example."""
        return log.add(ctx, "check", {}, results(ctx, "check"))

    @mcp.tool()
    def run(input: str, ctx: Context, rules: str = "", show: str = "", solution_too: bool = True) -> str:
        """The first answer sets of some rules on one input: input is the name of an example (e.g. "c1") or facts.
        rules are added to solution.lp (solution_too: false runs them alone, e.g. a scratch encoding or one template
        call). show: the predicates to show, comma-separated (default: all but __helpers). On facts and no rules: also
        whether the problem's judge, when its examples have one, accepts each answer set of solution.lp."""
        from tiger.tools import empty_template_inputs, endless, reminder, run_program
        arguments = {"input": input, "rules": rules, "show": show, "solution_too": solution_too}
        code = (solution.read_text() if solution.exists() else "") if solution_too else ""
        program = "\n".join(p for p in (code, rules) if p.strip())
        if not program.strip():
            return log.add(ctx, "run", arguments, "Nothing to run: solution.lp is empty and no rules were given.")
        shown = [s for s in re.split(r"[,\s]+", show) if s] or None
        said = run_program(node, program, input, shown, judge=solution_too and not rules.strip())
        if notes := empty_template_inputs(node, program) + endless(program):
            said += "\n" + reminder("\n".join(notes))
        return log.add(ctx, "run", arguments, said)

    @mcp.tool()
    def find_templates(query: str, ctx: Context) -> str:
        """The templates that do a step described in your words (e.g. "connected cells of a grid"), best first. One
        step at a time, in words of what it computes or checks: call it once for each step of the program."""
        return log.add(ctx, "find_templates", {"query": query}, context.find_templates(node, query))

    @mcp.tool()
    def template(name: str, ctx: Context) -> str:
        """A template's documentation: what it does, the predicates it reads and defines, an example call."""
        return log.add(ctx, "template", {"name": name}, context.template_doc(node, name.strip().strip('"')))

    names = ", ".join(f"{s.name} ({s.description})" for s in skills.available().values())

    @mcp.tool(description=f"A note on ASP for a kind of problem. The skills: {names}")
    def skill(name: str, ctx: Context) -> str:
        return log.add(ctx, "skill", {"name": name}, claude_code.as_commands_mcp(skills.text(name)))

    return mcp


def warm() -> None:
    """dumbo-asp's templates loaded before the first call: an agent may send several template calls at once, and
    up to dumbo-asp 0.26.1 two threads loading them together (in a fresh cache: Kilo's is one per session) broke the
    table for the server's life ("Error executing tool find_templates" for every call, in 6 of the 10 sessions of
    23 Dec that asked for templates). A failure here is left to the tools, which say it."""
    try:
        Template.core_template_names()
    except Exception:
        pass


def main(path: Path) -> None:
    mcp = server(path)
    warm()
    try:
        mcp.run("stdio")
    finally:
        mcp.tiger_log.close()
