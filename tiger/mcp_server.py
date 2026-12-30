"""tiger's tools for an agent (Kilo), as an MCP server on stdio: `tiger mcp FOLDER`.

    write_solution, edit_solution   change solution.lp; the answer has the results on every example
    run                             the answer sets on an example or on facts, with rules added if any
    judge                           a verdict on facts of the agent's own, or on the examples
    submit                          a verdict on hidden instances, where someone judges them (tiger/submit.py)
    find_templates, template        the library of templates (not with TIGER_TEMPLATES=off)
    skill                           a note on a kind of problem or a symptom

Every call and its answer is kept in _tiger/.trace/conversations/mcp-TIME-PID.jsonl, and every version of solution.lp
as an attempt (tiger/attempts.py)."""
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tiger import context, results, running, skills, submit, texts
from tiger.lazy import Lazy
from tiger.node import CONVERSATIONS, Node

Template = Lazy("dumbo_asp.primitives.templates", "Template")  # imported when first used

INSTRUCTIONS = """tiger helps to write one answer set program (clingo 5.8), solution.lp, for the problem in this folder: \
problem.md (the text and its interface), examples/ (NAME.in.lp the input facts, NAME.expect.yaml what the answer sets \
must be). Work one step of the program at a time.
<!-- with templates -->
For each step, find_templates with what the step computes or requires, or with a part of it, and read the close matches \
with template. Apply (__apply_template__) one or several, with rules for what they do not cover.
<!-- end -->
Change solution.lp only with these tools: each change answers with the results on every example. Use run to see what \
rules or the program derive on a small input, instead of working it out by hand; judge for a verdict on inputs of your \
own; skill for a note on a kind of problem. Done when every example passes and inputs of your own come out right and fast."""


class Log:
    """The calls of an MCP session and their answers, one JSON object a line; the file is made at the first call."""

    def __init__(self, node: Node):
        self.node, self.path, self.client = node, None, ""

    def open(self) -> str:
        """The file's name (made now if needed), for the attempts the calls record."""
        if self.path is None:
            folder = self.node.path / CONVERSATIONS
            folder.mkdir(parents=True, exist_ok=True)
            self.path = folder / f"mcp-{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}.jsonl"
        return self.path.name

    def add(self, ctx: Context | None, tool: str, arguments: dict, answer: str) -> str:
        self.client = self.client or client_of(ctx)
        self.open()
        with self.path.open("a") as file:
            file.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"), "client": self.client,
                                   "tool": tool, "arguments": arguments, "answer": answer}, ensure_ascii=False) + "\n")
        return answer


def client_of(ctx: Context | None) -> str:
    """The client's name and version, as it said when it connected (e.g. "kilo 7.10.0"); '' when unknown."""
    try:
        info = ctx.session.client_params.client_info
        return f"{info.name} {info.version or ''}".strip()
    except Exception:  # no session (a call from a test), or a client that did not say
        return ""


def server(path: Path) -> MCPServer:
    """The server on the problem folder path."""
    node = Node(path.resolve())
    pushed: set[str] = set()  # the skills a result pushed already, in this server's life
    mcp = MCPServer("tiger", instructions=texts.shown(INSTRUCTIONS), log_level="WARNING")
    solution = node.path / results.SOLUTION
    log = Log(node)

    def code() -> str:
        return solution.read_text() if solution.exists() else ""

    def outcome(ctx: Context | None, action: str) -> str:
        log.client = log.client or client_of(ctx)
        return results.results(node, pushed, action=action, reason="", model=log.client or "mcp",
                               conversation=log.open())

    @mcp.tool()
    def write_solution(program: Annotated[str, Field(description="the whole program; no facts of an instance in it")],
                       ctx: Context) -> str:
        """Write the whole of solution.lp, replacing what is there, and run it on every example. Answers with the
        results: which examples pass, and for each other one what is wrong. To change a part, use edit_solution."""
        solution.write_text(program.rstrip() + "\n")
        return log.add(ctx, "write_solution", {"program": program}, outcome(ctx, "write_solution"))

    @mcp.tool()
    def edit_solution(old_text: Annotated[str, Field(description="text of solution.lp, copied exactly, that occurs "
                                                                 "once in it")],
                      new_text: Annotated[str, Field(description="what replaces it; empty to delete it")],
                      ctx: Context) -> str:
        """Replace one piece of solution.lp and run it on every example. Answers with the results. To add rules, replace
        a line with itself and the new rules."""
        arguments = {"old_text": old_text, "new_text": new_text}
        count = code().count(old_text) if old_text else 0
        if count != 1:
            return log.add(ctx, "edit_solution", arguments,
                           f"old_text occurs {count} times in solution.lp, not once: copy it exactly, with enough "
                           f"lines around it to be unique.\nsolution.lp now:\n{code()}")
        solution.write_text(code().replace(old_text, new_text, 1))
        return log.add(ctx, "edit_solution", arguments, outcome(ctx, "edit_solution"))

    @mcp.tool()
    def run(input: Annotated[str, Field(description="the name of an example (e.g. c1), facts of your own, or "
                                                    "the path of a file of them")],
            ctx: Context,
            rules: Annotated[str, Field(description="rules to add for this run only")] = "",
            show: Annotated[str, Field(description="the predicates to show, comma-separated; empty for all but "
                                                   "__helpers")] = "",
            solution_too: Annotated[bool, Field(description="false: run the rules alone, without solution.lp")] = True
            ) -> str:
        """See the first answer sets of solution.lp on one input, without changing any file. Use it to see what a step
        derives (show its predicates), or to try rules alone on two or three facts (rules, with solution_too false). A run
        stops after 10 seconds, saying whether grounding or search did not end."""
        arguments = {"input": input, "rules": rules, "show": show, "solution_too": solution_too}
        program = "\n".join(p for p in (code() if solution_too else "", rules) if p.strip())
        if not program.strip():
            return log.add(ctx, "run", arguments, "Nothing to run: solution.lp is empty and no rules were given.")
        said = running.run(node, program, input, show, judge=solution_too and not rules.strip())
        return log.add(ctx, "run", arguments, said)

    @mcp.tool()
    def judge(ctx: Context, input: Annotated[str, Field(description="facts of your own (a whole input), the path of a file "
                                                                    "of them, or the name of an example; empty for "
                                                                    "every example")] = "") -> str:
        """Judge solution.lp on an input of your own or on the examples: pass, fail with what the judge says, or timeout,
        and the seconds it took. An input of your own has at most 60 seconds."""
        return log.add(ctx, "judge", {"input": input}, running.judge(Node(node.path), input))

    if os.environ.get(submit.Submit.ENV):
        @mcp.tool(name="submit")
        def submit_solution(ctx: Context) -> str:
            """Submit solution.lp: it is judged on hidden instances, like those that score it, with 180 seconds for each,
            as in the scoring. Answers with the verdict and the seconds on each, and what the judge says of a wrong answer,
            but not with the instance. It answers within 10 seconds, with the verdicts known by then. Go on working, and
            call it again without changing solution.lp to get the others. A changed program replaces the one being judged.
            Submit as soon as the examples and one or two small inputs of your own come out right, before you work on
            speed, and again after a change that matters."""
            return log.add(ctx, "submit", {}, submit.send(code()))

    if texts.templates_on():
        @mcp.tool()
        def find_templates(query: Annotated[str, Field(description="what a step, or a part of it, computes or "
                                                                   "requires, in general words")], ctx: Context) -> str:
            """Search the library of tested templates for one step of the program, best match first. Say what the step
            computes or requires ("nodes reachable from a start", "at most k chosen in each group", "tasks on one machine
            do not overlap"), not the story of the problem. Call it for each step before writing its rules; when
            nothing does the whole step, call it for its parts: templates can be combined, with each other and with rules."""
            return log.add(ctx, "find_templates", {"query": query}, context.find_templates(node, query))

        @mcp.tool()
        def template(name: Annotated[str, Field(description="the name as find_templates gives it, with @dumbo/")],
                     ctx: Context) -> str:
            """Read how a template is used: what it guesses, computes or requires, the predicates it reads and defines with
            the names of their arguments in order, which inputs are optional, and an example call. Read it before applying
            the template."""
            return log.add(ctx, "template", {"name": name}, context.template_doc(node, name.strip().strip('"')))

    names = "; ".join(f"{s.name}: {s.description}" for s in skills.available().values())

    @mcp.tool(description="Read a short note, with small programs that work, on a kind of problem or a symptom: "
                          f"before writing that part, or when a result shows it. The notes: {names}")
    def skill(name: Annotated[str, Field(description="the name of a note")], ctx: Context) -> str:
        return log.add(ctx, "skill", {"name": name}, skills.text(name))

    return mcp


def warm() -> None:
    """dumbo-asp's templates loaded before the first call: an agent may send several template calls at once, and two
    threads loading them together broke the table for the server's life (up to dumbo-asp 0.26.1). A failure here is
    left to the tools, which say it."""
    try:
        Template.core_template_names()
    except Exception:
        pass


def main(path: Path) -> None:
    mcp = server(path)
    warm()
    mcp.run("stdio")
