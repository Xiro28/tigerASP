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
"""

import re
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from tiger import claude_code, context, skills
from tiger.node import Node

INSTRUCTIONS = """tiger checks answer set programs (clingo 5.8) for the problem in this folder: problem.md (the text and its \
interface), examples/ (NAME.in.lp the input facts, NAME.expect.yaml what the answer sets must be), solution.lp (the \
program). Write and edit solution.lp with write_solution and edit_solution: each answers with the results on every \
example. Use run to try a part, a scratch encoding or a template call on one input; find_templates and template for \
the templates (__apply_template__); skill for notes on ASP. Run, never simulate: clingo computes every output."""


def server(path: Path) -> MCPServer:
    node = Node(path.resolve())
    pushed: set[str] = set()  # the skills a result pushed already, in this server's life
    mcp = MCPServer("tiger", instructions=INSTRUCTIONS, log_level="WARNING")
    solution = node.path / claude_code.SOLUTION

    def results() -> str:
        return claude_code.results(node, pushed, claude_code.as_commands_mcp)

    @mcp.tool()
    def write_solution(program: str) -> str:
        """Write solution.lp (the whole program) and run it on every example: the results come back."""
        solution.write_text(program.rstrip() + "\n")
        return results()

    @mcp.tool()
    def edit_solution(old_text: str, new_text: str) -> str:
        """Replace old_text, which must occur exactly once in solution.lp, with new_text; then run it on every
        example: the results come back."""
        code = solution.read_text() if solution.exists() else ""
        count = code.count(old_text) if old_text else 0
        if count != 1:
            return (f"old_text occurs {count} times in solution.lp, not once: copy it exactly, with enough lines "
                    f"around it to be unique.\nsolution.lp now:\n{code}")
        solution.write_text(code.replace(old_text, new_text, 1))
        return results()

    @mcp.tool()
    def check() -> str:
        """The results of solution.lp on every example."""
        return results()

    @mcp.tool()
    def run(input: str, rules: str = "", show: str = "", solution_too: bool = True) -> str:
        """The first answer sets of some rules on one input: input is the name of an example (e.g. "c1") or facts.
        rules are added to solution.lp (solution_too: false runs them alone, e.g. a scratch encoding or one template
        call). show: the predicates to show, comma-separated (default: all but __helpers)."""
        from tiger.tools import empty_template_inputs, endless, reminder, run_program
        code = (solution.read_text() if solution.exists() else "") if solution_too else ""
        program = "\n".join(p for p in (code, rules) if p.strip())
        if not program.strip():
            return "Nothing to run: solution.lp is empty and no rules were given."
        shown = [s for s in re.split(r"[,\s]+", show) if s] or None
        said = run_program(node, program, input, shown)
        if notes := empty_template_inputs(node, program) + endless(program):
            said += "\n" + reminder("\n".join(notes))
        return said

    @mcp.tool()
    def find_templates(query: str) -> str:
        """The templates that do a step described in your words (e.g. "connected cells of a grid"), best first."""
        return context.find_templates(node, query)

    @mcp.tool()
    def template(name: str) -> str:
        """A template's documentation: what it does, the predicates it reads and defines, an example call."""
        return context.template_doc(node, name.strip().strip('"'))

    names = ", ".join(f"{s.name} ({s.description})" for s in skills.available().values())

    @mcp.tool(description=f"A note on ASP for a kind of problem. The skills: {names}")
    def skill(name: str) -> str:
        return claude_code.as_commands_mcp(skills.text(name))

    return mcp


def main(path: Path) -> None:
    server(path).run("stdio")
