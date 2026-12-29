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

With the switch on (TIGER_MCP_TOOLS=v2, Toolsets.ENV, or `tiger mcp PATH --tools v2`; tiger bench --mcp-tools v2
gives it to Kilo's server), six more tools carry tiger's own way of writing a program a step at a time, each step a
tested template, over to any agent (Toolsets.V2):

    compare(example, answer_set)          an answer set (or those of solution.lp) against an example's expectations
    add_example(name, input, expect)      an example of the agent's own, in examples/ (as tiger's add_examples)
    step(name, inputs, outputs, rules, tests, doc)
                                          a step as a template of solution.lp, with its interface and its tests
                                          inside (dumbo-asp's test blocks), applied once; its tests' results
    check_step(name)                      a step's tests, the step applied alone
    apply_template(name, mapping)         a template call appended to solution.lp, checked first; its results
    judge(input)                          pass, fail or timeout, with the seconds, on the examples, one of them, or
                                          facts of the agent's own (the problem's judge)

Off (the default), the tools are the seven above, as they were.

The server keeps what a tiger session keeps in the folder, so that tiger's commands and screens show an MCP agent's
work too: each solution.lp written is an attempt (_tiger/.trace/attempts/, attempts.md), its action the tool that
wrote it and its model the client (e.g. "kilo 7.10.0"); every call and its answer go in a conversation file of its own,
_tiger/.trace/conversations/mcp-TIME-PID.yaml (tiger's format; not NNN-session.yaml, which --resume would go on
with). The server does not see the agent's own text, only its calls.
"""

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart

from tiger import claude_code, context, examples, expected, mistakes, problem_lp, running, skills, steps, submit, testblocks
from tiger.llm import Conversation
from tiger.node import CONVERSATIONS, Node
from tiger.templates import Template

class Toolsets:
    """The switch of the toolset (a class, so that its names are no text constant of the module: the frozen texts
    of tiger/tests/test_agent_text_frozen.py stay as they were)."""
    ENV = "TIGER_MCP_TOOLS"  # v2: the tools of V2 too; '' (the default): the seven tools only
    NAMES = ("", "v2")
    V2 = ("compare", "add_example", "step", "check_step", "apply_template", "judge")


def toolset(value: str | None = None) -> str:
    """The toolset value names ('' or v2; None: as Toolsets.ENV says); ValueError naming the known ones for anything
    else."""
    value = (os.environ.get(Toolsets.ENV, "") if value is None else value).strip().lower()
    if value not in Toolsets.NAMES:
        raise ValueError(f"toolset {value!r}: the toolsets are v2, or none for the default ({Toolsets.ENV})")
    return value


INSTRUCTIONS = """tiger helps to write one answer set program (clingo 5.8), solution.lp, for the problem in this folder: \
problem.md (the text and its interface), examples/ (NAME.in.lp the input facts, NAME.expect.yaml what the answer sets \
must be). Work one step of the program at a time. For each step, find_templates with what the step computes or \
requires, read the best match with template, and apply it (__apply_template__) if it does the step; else write the \
rules. Change solution.lp only with these tools: each change answers with the results on every example. Use run to see \
what rules, a template call or the program derive on a small input, instead of working it out by hand; skill for a note \
on a kind of problem. Done when every example passes and inputs of your own come out right and fast."""
V2_INSTRUCTIONS = """ To apply a template use apply_template, which checks the mapping; to write a step that no template \
does use step, with its inputs, outputs and tests; add_example keeps a case of your own, compare says how an answer set \
differs from what an example expects."""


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


def server(path: Path, tools: str | None = None) -> MCPServer:
    """The server on the problem folder path; tools: the toolset ('' the default, v2 with Toolsets.V2; None: as
    Toolsets.ENV says)."""
    tools = toolset(tools)
    node = Node(path.resolve())
    pushed: set[str] = set()  # the skills a result pushed already, in this server's life
    said = INSTRUCTIONS + (V2_INSTRUCTIONS if tools == "v2" else "")
    mcp = MCPServer("tiger", instructions=problem_lp.instructions(said, node.path), log_level="WARNING")
    solution = node.path / claude_code.SOLUTION
    log = Log(node)
    mcp.tiger_log = log  # closed by main when the client goes away

    def results(ctx: Context | None, action: str) -> str:
        log.client = log.client or client_of(ctx)
        return claude_code.results(node, pushed, claude_code.as_commands_mcp, action=action, reason="",
                                   model=log.client or "mcp", conversation=log.open())

    @mcp.tool()
    def write_solution(program: Annotated[str, Field(description="the whole program; no facts of an instance in it")],
                       ctx: Context) -> str:
        """Write the whole of solution.lp, replacing what is there, and run it on every example. Answers with the
        results: which examples pass, and for each other one what is wrong. To change a part, use edit_solution."""
        solution.write_text(program.rstrip() + "\n")
        return log.add(ctx, "write_solution", {"program": program}, results(ctx, "write_solution"))

    @mcp.tool()
    def edit_solution(old_text: Annotated[str, Field(description="text of solution.lp, copied exactly, that occurs "
                                                                 "once in it")],
                      new_text: Annotated[str, Field(description="what replaces it; empty to delete it")],
                      ctx: Context) -> str:
        """Replace one piece of solution.lp and run it on every example. Answers with the results. To add rules, replace
        a line with itself and the new rules."""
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
        """Run solution.lp as it is on every example and give the results. Not needed after a change: each one gives
        them."""
        return log.add(ctx, "check", {}, results(ctx, "check"))

    @mcp.tool()
    def run(input: Annotated[str, Field(description="the name of an example (e.g. c1), or facts of your own")],
            ctx: Context,
            rules: Annotated[str, Field(description="rules to add for this run only; they may apply templates")] = "",
            show: Annotated[str, Field(description="the predicates to show, comma-separated; empty for all but "
                                                   "__helpers")] = "",
            solution_too: Annotated[bool, Field(description="false: run the rules alone, without solution.lp")] = True
            ) -> str:
        """See the first answer sets of solution.lp on one input, without changing any file. Use it to see what a step
        derives (show its predicates), to try rules or a template call alone on two or three facts (rules, with
        solution_too false), and to test the finished program on inputs that no example has: then, where the problem has a
        judge, it also says whether the judge accepts the answer sets (facts as input, no rules). A run stops after 10
        seconds, saying whether grounding or search did not end."""
        arguments = {"input": input, "rules": rules, "show": show, "solution_too": solution_too}
        code = (solution.read_text() if solution.exists() else "") if solution_too else ""
        program = "\n".join(p for p in (code, rules) if p.strip())
        if not program.strip():
            return log.add(ctx, "run", arguments, "Nothing to run: solution.lp is empty and no rules were given.")
        said = running.run(node, program, input, show, judge=solution_too and not rules.strip())
        return log.add(ctx, "run", arguments, said)

    @mcp.tool()
    def find_templates(query: Annotated[str, Field(description="what one step computes or requires, in general "
                                                               "words")], ctx: Context) -> str:
        """Search the library of tested templates for one step of the program, best match first. Say what the step
        computes or requires ("nodes reachable from a start", "at most k chosen in each group", "tasks on one machine
        do not overlap"), not the story of the problem. Call it once for each step, before writing its rules."""
        return log.add(ctx, "find_templates", {"query": query}, context.find_templates(node, query))

    @mcp.tool()
    def template(name: Annotated[str, Field(description="the name as find_templates gives it, with @dumbo/")],
                 ctx: Context) -> str:
        """Read how a template is used: what it guesses, computes or requires, the predicates it reads and defines with
        the names of their arguments in order, which inputs are optional, and an example call. Read it before applying the template."""
        return log.add(ctx, "template", {"name": name}, context.template_doc(node, name.strip().strip('"')))

    names = "; ".join(f"{s.name}: {s.description}" for s in skills.available().values())

    @mcp.tool(description="Read a short note, with small programs that work, on a kind of problem or a symptom: "
                          f"before writing that part, or when a result shows it. The notes: {names}")
    def skill(name: Annotated[str, Field(description="the name of a note")], ctx: Context) -> str:
        return log.add(ctx, "skill", {"name": name}, claude_code.as_commands_mcp(skills.text(name)))

    if tools == "v2":
        v2_tools(mcp, node, log, results)
    if os.environ.get(submit.Submit.ENV):
        submit_tool(mcp, node, log)
    return mcp


def submit_tool(mcp: MCPServer, node: Node, log: Log) -> None:
    """The tool submit (tiger/submit.py), where whoever started the agent judges submissions."""
    @mcp.tool(name="submit")
    def submit_solution(ctx: Context) -> str:
        """Submit solution.lp: it is judged on hidden instances, like those that score it. Answers with the verdict and the
        seconds on each, and what the judge says of a wrong answer, but not with the instance. Good once the examples and
        inputs of your own come out right; you can submit again after a change."""
        program = (node.path / claude_code.SOLUTION).read_text() if node.solution is not None else ""
        return log.add(ctx, "submit", {}, submit.send(program))

def _decoded(value):
    """A list or an object given as its JSON text (some models' tool calls send `"[...]"`), as the list or the
    object; anything else as it is."""
    if isinstance(value, str) and value.strip()[:1] in ("[", "{"):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _items(value) -> list[str]:
    """A list of texts, given as a list, as its JSON text, or as one text: one per line, or comma-separated when
    no item has a description (name/arity: what it holds)."""
    value = _decoded(value)
    if isinstance(value, (list, tuple)):
        return [" ".join(str(v).split()) for v in value if str(v).strip()]
    text = str(value or "")
    parts = re.split(r"[\n;]" if ":" in text else r"[\n;,]", text)
    return [" ".join(p.split()) for p in parts if p.strip()]


def _objects(value) -> tuple[list[dict], list[str]]:
    """A list of objects, given as a list (its items objects or their JSON texts), as its JSON text, or as one
    object; and what is no object."""
    value = _decoded(value)
    if value in (None, "", []):
        return [], []
    value = value if isinstance(value, list) else [value]
    found, wrong = [], []
    for item in value:
        item = _decoded(item)
        (found if isinstance(item, dict) else wrong).append(item if isinstance(item, dict) else repr(item)[:80])
    return found, wrong


PAIR = re.compile(r"^\s*\(?\s*([A-Za-z_][\w']*)\s*(?:,|=|:|->)\s*([A-Za-z_][\w']*(?:\s*/\s*\d+)?)\s*\)?\s*$")


def _pairs(value) -> tuple[list[tuple[str, str]], list[str]]:
    """A mapping of a template's predicates to the program's, given as an object, as a list of pairs (each a list,
    an object of one entry or a text "a=b", "(a, b)"), as the JSON text of either, or as one text of such pairs;
    and what is no pair."""
    value = _decoded(value)
    if value in (None, "", [], {}):
        return [], []
    if isinstance(value, dict):
        return [(str(a), str(b)) for a, b in value.items()], []
    if isinstance(value, str):
        value = re.findall(r"\([^()]*\)", value) or re.split(r"[,;\n]", value)
    found, wrong = [], []
    for item in value:
        item = _decoded(item)
        if isinstance(item, (list, tuple)) and len(item) == 2:
            found.append((str(item[0]), str(item[1])))
        elif isinstance(item, dict) and len(item) == 1:
            found += [(str(a), str(b)) for a, b in item.items()]
        elif isinstance(item, str) and (m := PAIR.match(item)):
            found.append((m.group(1), re.sub(r"\s", "", m.group(2))))
        elif str(item).strip():
            wrong.append(repr(item)[:80])
    return found, wrong


EXPECT = ('an object with any of sat (true or false), models (how many), contains, rejects, all (lists of whole outputs, '
          'each a text of facts), optimum, brave, cautious, never (texts of facts), e.g. '
          '{"models": 2, "rejects": ["at(a,1). at(b,1)."]}')
MAPPING = ('an object from each predicate of the template to the one of the program, e.g. {"start": "depot", "link": '
           '"road", "reach": "served"}; a predicate left out keeps its name')


def v2_tools(mcp: MCPServer, node: Node, log: Log, results) -> None:
    """The tools of Toolsets.V2 on mcp: a program written a step at a time, each step a tested template (the core:
    tiger/steps.py, testblocks.py, expected.py, examples.py, mistakes.py)."""
    solution = node.path / claude_code.SOLUTION

    def code() -> str:
        return solution.read_text() if solution.exists() else ""

    def example_names() -> str:
        return ", ".join(e.name for e in node.examples) or "none"

    @mcp.tool(description="Say how an answer set, or those of solution.lp when none is given, differ from what an "
                          "example expects: the atoms missing and the atoms too many.")
    def compare(example: Annotated[str, Field(description="the name of an example")], ctx: Context,
                answer_set: Annotated[str, Field(description="facts of the output predicates; empty for the answer sets "
                                                             "of solution.lp")] = "") -> str:
        arguments = {"example": example, "answer_set": answer_set}
        found = expected.example_named(node, example)
        if found is None:
            return log.add(ctx, "compare", arguments, f"There is no example {example!r}: the examples are "
                                                      f"{example_names()}.")
        if not str(answer_set).strip():
            return log.add(ctx, "compare", arguments, expected.compared_solution(node, found))
        from tiger import asp
        try:
            atoms = asp.parse_atoms(str(answer_set))
        except ValueError as e:
            return log.add(ctx, "compare", arguments, f"answer_set is not a set of facts: {e}")
        return log.add(ctx, "compare", arguments, expected.compared(node, found, atoms))

    @mcp.tool()
    def judge(ctx: Context, input: Annotated[str, Field(description="facts of your own (a whole input), or the name of an "
                                                                    "example; empty for every example")] = "") -> str:
        """Judge solution.lp on an input of your own or on the examples: pass, fail with what the judge says, or timeout,
        and the seconds it took."""
        return log.add(ctx, "judge", {"input": input}, running.judge(Node(node.path), input))

    @mcp.tool()
    def add_example(name: Annotated[str, Field(description="lowercase letters, digits and _")],
                    input: Annotated[str, Field(description="a few input facts")],
                    expect: Annotated[dict | str, Field(description=EXPECT)], ctx: Context) -> str:
        """Keep a small case that you worked out from the text as an example, run from now on at every change."""
        arguments = {"name": name, "input": input, "expect": expect}
        given = _decoded(expect)
        if isinstance(given, str):
            import yaml
            try:
                given = yaml.safe_load(given)
            except yaml.YAMLError:
                pass
        if not isinstance(given, dict):
            return log.add(ctx, "add_example", arguments,
                           "expect is no object of expectations (contains, rejects, all, sat, models, optimum, brave, "
                           "cautious, never): nothing written.")
        written, lines = examples.add(node, [{"name": name, "input": input, "expect": given}])
        if written:
            said = [f"Example {written[0]} written in examples/."]
        else:
            said = ["Not written:"] if lines else [f"Example {examples.example_name(name)} is in examples/ as given."]
        said += [f"- {line}" for line in lines]
        stored = expected.example_named(node, examples.example_name(name))
        if stored is not None and solution.exists() and code().strip():
            from tiger import checks
            said.append("solution.lp on " + checks.check(Node(node.path), stored).text())
        return log.add(ctx, "add_example", arguments, "\n".join(said))

    @mcp.tool(description="Write one step of the program that no library template does as a template of its own in "
                          "solution.lp, apply it, and run its tests alone and then every example; the same name "
                          "again replaces the step.")
    def step(name: Annotated[str, Field(description="a few words, without @")],
             inputs: Annotated[list[str] | str, Field(description="every predicate the rules read from outside, as "
                                                                  "name/arity: (Argument,Names): what it holds, e.g. "
                                                                  "at/2: (Exam,Slot): the slots given; begin what "
                                                                  "follows the arity with optional if the rules work "
                                                                  "without it")],
             outputs: Annotated[list[str] | str, Field(description="the predicates the rules define for the rest of the "
                                                                   "program, in the same form; none for constraints "
                                                                   "only")],
             rules: Annotated[str, Field(description="the rules alone; predicates that are no input or output are "
                                                     "private to the step")], ctx: Context,
             tests: Annotated[list[dict | str] | str, Field(
                 description="objects with name, input (facts of the inputs) and expect: " + EXPECT)] = "",
             doc: Annotated[str, Field(description="what the step does, in one sentence")] = "") -> str:
        arguments = {"name": name, "inputs": inputs, "outputs": outputs, "rules": rules, "tests": tests, "doc": doc}
        from tiger import checks
        name = " ".join(str(name).split()).strip('"')
        wrong = []
        if not steps.NAME.match(name) or name.startswith("@"):
            wrong.append(f"name: {name!r} is no name for a template of the program (no quotes, not starting with @)")
        ins, bad_ins = steps.interface_of(_items(inputs), "inputs")
        outs, bad_outs = steps.interface_of(_items(outputs), "outputs")
        wrong += bad_ins + bad_outs
        rules = checks.clean_code(str(rules))
        if not outs and not bad_outs and not steps.only_constraints(rules):
            wrong.append("outputs: none given (name/arity, e.g. reach/2); a step with no outputs has only "
                         "constraints")
        if re.search(r"__(template|end)__", rules):
            wrong.append("rules: the rules of the step alone, without __template__ and __end__ (the tool writes them)")
        given, not_objects = _objects(tests)
        wrong += [f"tests: {t} is no test (an object: name, input, expect)" for t in not_objects]
        cases = [steps.test_of(t, i) for i, t in enumerate(given, 1)]
        signatures = [f"{n}/{a}" for n, a, _ in ins], [f"{n}/{a}" for n, a, _ in outs]
        wrong += [f"tests: {p}".replace(" of this node", " of this step")
                  for p in examples.too_big(cases) + examples.problems(cases, *signatures)]
        if wrong:
            return log.add(ctx, "step", arguments, "Not written:\n" + "\n".join(f"- {w}" for w in wrong))
        before = code()
        replaced = steps.own_block(before, name) is not None
        program = steps.put_step(before, name, steps.step_block(name, str(doc), ins, outs, rules, cases))
        solution.write_text(program)
        said = [f"Step {name} {'replaced' if replaced else 'written'} in solution.lp."]
        said.append(_step_tests(node, program, name))
        said.append(results(ctx, "step"))
        return log.add(ctx, "step", arguments, "\n".join(said))

    @mcp.tool()
    def check_step(name: Annotated[str, Field(description="the name given to step")], ctx: Context) -> str:
        """Run the tests of one step again, on the step alone, to tell a wrong step from a wrong connection."""
        name = " ".join(str(name).split()).strip('"')
        program = code()
        if steps.own_block(program, name) is None:
            from tiger.templates import OWN_TEMPLATE
            own = ", ".join(m.group(2) for m in OWN_TEMPLATE.finditer(program)) or "none"
            return log.add(ctx, "check_step", {"name": name},
                           f"There is no step {name!r} in solution.lp: its templates are {own}.")
        return log.add(ctx, "check_step", {"name": name}, _step_tests(node, program, name))

    @mcp.tool(description="Add to solution.lp a call of a template, from the library or your own, after checking that "
                          "its inputs are defined with the right number of arguments, and run every example.")
    def apply_template(name: Annotated[str, Field(description="the template's name, e.g. @dumbo/reachable nodes")],
                       ctx: Context,
                       mapping: Annotated[dict | list | str, Field(description=MAPPING)] = "") -> str:
        arguments = {"name": name, "mapping": mapping}
        from tiger import templates
        name = " ".join(str(name).split()).strip('"')
        program = code()
        if templates.is_hidden(node, name):
            return log.add(ctx, "apply_template", arguments, f"Not written: {templates.hidden_error(name)}")
        role = mistakes.roles(node, program, name)
        if role is None:
            import difflib
            own = [m.group(2) for m in templates.OWN_TEMPLATE.finditer(program)]
            close = difflib.get_close_matches(name, own + templates.all_names(node), 5, 0.5)
            return log.add(ctx, "apply_template", arguments,
                           f"Not written: there is no template {name!r} (in dumbo-asp, the library or solution.lp)."
                           + (f" Close names: {', '.join(close)}." if close else ""))
        pairs, not_pairs = _pairs(mapping)
        call, wrong = mistakes.apply_call(node, program, name, pairs)
        wrong = [f"mapping: {p} is no pair (the template's predicate, the program's)" for p in not_pairs] + wrong
        if wrong:
            return log.add(ctx, "apply_template", arguments,
                           f"Not written: {call}\n" + "\n".join(f"- {w}" for w in wrong))
        said = [] if role else [f"The predicates of {name} are not known: the call is written unchecked."]
        if " ".join(call.split()) in " ".join(testblocks.strip(program).split()):
            said.append(f"solution.lp has {call} already: not written again.")
        else:
            solution.write_text((program.rstrip("\n") + "\n" if program.strip() else "") + call + "\n")
            said.append(f"Written: {call}")
        said.append(results(ctx, "apply_template"))
        return log.add(ctx, "apply_template", arguments, "\n".join(said))


def _step_tests(node: Node, program: str, name: str) -> str:
    """The outcomes of the tests of step name in program, one line each with what failed."""
    outcomes = testblocks.run_template(node, program, name)
    if not outcomes:
        return f"The step {name} has no tests."
    passed = sum(o.ok for o in outcomes)
    head = (f"Its tests (the step alone): all {passed} pass." if passed == len(outcomes)
            else f"Its tests (the step alone): {passed} of {len(outcomes)} pass.")
    return "\n".join([head] + [o.text() for o in outcomes])


def warm() -> None:
    """dumbo-asp's templates loaded before the first call: an agent may send several template calls at once, and
    up to dumbo-asp 0.26.1 two threads loading them together (in a fresh cache: Kilo's is one per session) broke the
    table for the server's life ("Error executing tool find_templates" for every call, in 6 of the 10 sessions of
    23 Dec that asked for templates). A failure here is left to the tools, which say it."""
    try:
        Template.core_template_names()
    except Exception:
        pass


def main(path: Path, tools: str | None = None) -> None:
    mcp = server(path, tools)
    warm()
    try:
        mcp.run("stdio")
    finally:
        mcp.tiger_log.close()
