"""The agent: one action on one node per call, chosen by the LLM (step) or by the user (encode, refine, compose,
decompose, examples). Everything it knows comes from the folder; everything it does goes back into it:

    encode, refine, compose   write a solution: recorded as an attempt (tiger/attempts.py); a program that does not
                              run (syntax, safety, templates) is given back to fix, up to `fixes` times, each fix an
                              attempt of its own
    decompose                 write subproblems, sub/<name>/ with problem.md and examples, and the node's program that
                              applies them (its solution, waiting for them); or decline, when no split pays off
    examples                  write new examples
    step                      the LLM chooses one of these (or a subproblem to work on) and it is done

Every LLM exchange is saved in conversations/NNN-<action>.json of the node (not in git).
"""

import json
import re
from dataclasses import dataclass, field

import yaml

from tiger import asp, attempts, checks, context, lint, mutants, templates
from tiger.llm import Conversation, Ollama, Progress
from tiger.node import EXAMPLES, Node, init

NAME = re.compile(r"^[a-z][a-z0-9_]*$")
CODE_ACTIONS = ("encode", "refine", "compose")
FENCE = re.compile(r"^```[a-z]*\n(.*?)\n```$", re.S)

EXPECT = {"type": "object", "properties": {
    "sat": {"type": "boolean"},
    "models": {"type": "integer"},
    "contains": {"type": "array", "items": {"type": "string"}},
    "rejects": {"type": "array", "items": {"type": "string"}},
    "all": {"type": "array", "items": {"type": "string"}},
    "optimum": {"type": "array", "items": {"type": "integer"}},
    "brave": {"type": "string"}, "cautious": {"type": "string"}, "never": {"type": "string"},
}}
EXAMPLE = {"type": "object", "required": ["name", "input", "expect"], "properties": {
    "name": {"type": "string"}, "input": {"type": "string"}, "expect": EXPECT}}
# "thought" first: a short plan of the program, written before it (reasoning in the open, kept in the conversation).
# Its length is enforced by the schema (Ollama turns it into a grammar): unbounded, the model drafted the program
# over and over in it, up to the token cap.
THOUGHT_CHARS = 1200
REASON_CHARS = 800  # "reason" says what was done: capped too, or the model reasons there instead
THOUGHT = {"type": "string", "maxLength": THOUGHT_CHARS}
REASON = {"type": "string", "maxLength": REASON_CHARS}
CODE = {"type": "object", "required": ["thought", "reason", "code"],
        "properties": {"thought": THOUGHT, "reason": REASON, "code": {"type": "string"}}}
SUBPROBLEM = {"type": "object", "required": ["name", "title", "description", "input", "output", "examples"], "properties": {
    "name": {"type": "string"}, "title": {"type": "string"}, "description": {"type": "string"},
    "input": {"type": "array", "items": {"type": "string"}}, "output": {"type": "array", "items": {"type": "string"}},
    # a few small examples, by schema: with one, a subproblem has too little to be checked against (it happened)
    "examples": {"type": "array", "items": EXAMPLE, "minItems": 3, "maxItems": 6}}}
DECOMPOSITION = {"type": "object", "required": ["thought", "reason", "subproblems", "code"], "properties": {
    "thought": THOUGHT, "reason": REASON, "subproblems": {"type": "array", "items": SUBPROBLEM}, "code": {"type": "string"}}}
APPLY = "__apply_template__"
DECLINED = "## Decomposition declined"  # in attempts.md: the decomposer found no split worth making
QUESTION = "question.md"  # in a node's folder: what the agent asks a human; the node waits until it is answered
BLOCKERS = ["example", "text", "interface", "part", "other"]
ASK_SCHEMA = {"type": "object", "required": ["thought", "blocker", "question", "evidence"], "properties": {
    "thought": THOUGHT, "blocker": {"type": "string", "enum": BLOCKERS},
    "question": {"type": "string", "maxLength": REASON_CHARS}, "evidence": {"type": "string", "maxLength": 1500}}}
EXAMPLES_SCHEMA = {"type": "object", "required": ["thought", "reason", "examples"], "properties": {
    "thought": THOUGHT, "reason": REASON, "examples": {"type": "array", "items": EXAMPLE}}}


@dataclass
class Report:
    """What an action did, for the user."""
    node: Node
    action: str
    reason: str = ""
    lines: list[str] = field(default_factory=list)
    tried: list[attempts.Attempt] = field(default_factory=list)  # the attempts it recorded
    created: list[Node] = field(default_factory=list)
    then: "Report | None" = None  # step: the action it chose


@dataclass
class Decision:
    action: str
    reason: str = ""
    hint: str = ""
    child: str = ""


def clean_code(text: str) -> str:
    text = text.strip()
    match = FENCE.match(text)
    return (match.group(1) if match else text).strip() + "\n"


def expectations(expect: dict) -> dict:
    """The expectations of an example as the model gives them, as they go in NAME.expect.yaml (no empty ones)."""
    found = {}
    for key in ("sat", "models", "optimum", "contains", "rejects", "all", "brave", "cautious", "never"):
        value = expect.get(key)
        if value is None or value == [] or (key in ("brave", "cautious", "never") and not str(value).strip()):
            continue
        found[key] = value
    return found


class Agent:
    def __init__(self, llm: Ollama, progress: Progress | None = None, fixes: int = 2):
        self.llm = llm
        self.progress = progress
        self.fixes = fixes

    # ---------------------------------------------------------------- the LLM
    def ask(self, conversation: Conversation, text: str, schema: dict, action: str | None = None) -> dict:
        return self.llm.ask(conversation, text, schema, self.progress, system=context.prompt("system"), action=action)

    def note(self, text: str) -> None:
        if self.progress:
            self.progress(text)

    @staticmethod
    def conversation_file(node: Node, action: str) -> str:
        folder = node.path / "conversations"
        folder.mkdir(exist_ok=True)
        if not (folder / ".gitignore").exists():
            (folder / ".gitignore").write_text("*\n")  # out of git, also outside this repository
        number = 1 + max((int(f.name.split("-")[0]) for f in folder.glob("*.json") if f.name[:3].isdigit()), default=0)
        return f"conversations/{number:03d}-{action}.json"

    @staticmethod
    def save(node: Node, name: str, conversation: Conversation) -> None:
        (node.path / name).write_text(json.dumps(conversation.dump(), indent=1, ensure_ascii=False))

    # ---------------------------------------------------------------- code
    def encode(self, node: Node, hint: str = "") -> Report:
        return self._code(node, "encode", hint)

    def refine(self, node: Node, hint: str = "") -> Report:
        if node.solution is None:
            raise ValueError(f"{node.template_name} has no solution to refine: encode it first")
        return self._code(node, "refine", hint)

    def compose(self, node: Node, hint: str = "") -> Report:
        if not node.children:
            raise ValueError(f"{node.template_name} has no subproblems to compose")
        return self._code(node, "compose", hint)

    def _code(self, node: Node, action: str, hint: str) -> Report:
        attempts.sync(node)
        report = Report(node, action)
        name = self.conversation_file(node, action)
        conversation = Conversation()
        self.note(f"{action} {node.template_name}")
        text = context.prompt(action, context=context.describe(node), templates=context.catalogue(node),
                              hint=context.hint_text(hint))
        try:
            answer = self.ask(conversation, text, CODE, action)
            parent = attempts.current(node)
            self._record(node, conversation, name, answer, action, hint,
                         parent.number if parent and action == "refine" else None, report)
        finally:
            self.save(node, name, conversation)
        return report

    def _record(self, node: Node, conversation: Conversation, name: str, answer: dict, action: str, hint: str,
                parent_number: int | None, report: Report) -> None:
        """Records the program of answer as an attempt; while it does not run, asks for a fix (up to self.fixes),
        each fix an attempt of its own."""
        for fix in range(self.fixes + 1):
            code = clean_code(str(answer.get("code", "")))
            reason = str(answer.get("reason", "")).strip()
            self.note(f"testing the {'fix' if fix else action} of {node.template_name}")
            outcomes = checks.check_all(node, code=code)
            attempt = attempts.record(node, code, action if fix == 0 else "fix", outcomes, reason=reason,
                                      hint=hint if fix == 0 else "", parent=parent_number,
                                      model=self.llm.settings.model, conversation=name)
            report.tried.append(attempt)
            report.reason = report.reason or reason
            errors = self.errors(node, code, outcomes)
            if not errors or fix == self.fixes:
                break
            report.lines.append(f"attempt {attempt.number} does not run; asking for a fix")
            parent_number = attempt.number
            answer = self.ask(conversation, context.prompt("fix", errors="\n".join(f"- {e}" for e in errors)), CODE,
                              action)

    @staticmethod
    def errors(node: Node, code: str, outcomes: list[checks.Outcome]) -> list[str]:
        """What keeps code from running: clingo's errors (once each), template errors, lint errors of a solution."""
        found = []
        for o in outcomes:
            if o.status == checks.ERROR:
                text = "\n".join([o.reason, *o.details])
                if text not in found:
                    found.append(text)
        found += [i.text for i in lint.solution_errors(node, code)]
        if found:  # the lines the errors point at, and advice for a known mistake
            messages = "\n".join(found)
            try:
                expanded = templates.expand(node, code)
            except Exception:
                expanded = None
            lines = checks.quoted(messages, code, expanded)
            found += lines + checks.hints(messages, lines, code)
        return found

    # ---------------------------------------------------------------- subproblems and examples
    def decompose(self, node: Node, hint: str = "") -> Report:
        report = Report(node, "decompose")
        name = self.conversation_file(node, "decompose")
        conversation = Conversation()
        self.note(f"decompose {node.template_name}")
        text = context.prompt("decompose", context=context.describe(node), templates=context.catalogue(node),
                              hint=context.hint_text(hint), prefix=node.template_name)
        try:
            answer = self.ask(conversation, text, DECOMPOSITION, "decompose")
            for retry in range(self.fixes + 1):
                problems = self.decomposition_problems(node, answer)
                if not problems or retry == self.fixes:
                    break
                report.lines.append(f"the decomposition has {len(problems)} problems; asking again")
                answer = self.ask(conversation, "That decomposition cannot be written as it is:\n" +
                                  "\n".join(f"- {p}" for p in problems) + "\nAnswer again, all of it, fixed.",
                                  DECOMPOSITION, "decompose")
            problems = self.decomposition_problems(node, answer)
            report.reason = str(answer.get("reason", "")).strip()
            if not answer.get("subproblems"):
                report.lines.append("no decomposition: " + " ".join(report.reason.split()))
                node.log(f"{DECLINED}\n{report.reason}")
                code = clean_code(str(answer.get("code", "")))
                if code.strip() and APPLY not in code:  # it wrote the direct program anyway: an encode attempt
                    self._record(node, conversation, name, answer, "encode", hint, None, report)
                return report
            existing = {c.path.name for c in node.children}
            # a wrong example is left out (the others are written); a subproblem with other problems, or with no
            # good example, is not written: then neither is the decomposition, whose code applies it
            blocking = [p for p in problems if p.startswith("code:")]
            for sub in answer.get("subproblems", []):
                sub_name = str(sub.get("name", ""))  # not name: that is the conversation's file
                if sub_name in existing:
                    continue
                if (wrong := [p for p in problems if p.startswith(f"{sub_name}:")
                              and not p.startswith(f"{sub_name}: example ")]):
                    blocking += wrong
                elif not [e for e in sub.get("examples", []) if not self.bad_example(sub_name, e, problems)]:
                    blocking.append(f"{sub_name}: no example without errors")
            if blocking:
                report.lines += [f"not written: {p}" for p in blocking]
                return report
            report.lines += [f"left out: {p}" for p in problems if ": example " in p]
            given = self.from_parent(node, answer)
            for sub in answer.get("subproblems", []):
                if sub.get("name") in existing:
                    report.lines.append(f"{sub['name']}: exists already, kept as it is")
                    continue
                text = sub["description"].strip() + self.parent_format(node, given.get(sub["name"], {}))
                child = init(node.path / "sub" / sub["name"], sub["title"].strip() or sub["name"],
                             sub["input"], sub["output"], text)
                written = self.write_examples(child, [e for e in sub["examples"]
                                                      if not self.bad_example(sub["name"], e, problems)])
                report.created.append(child)
                report.lines.append(f"{child.template_name}: {written} examples")
            if report.created:
                node.log(f"## Decomposition into {', '.join(c.path.name for c in report.created)}\n{report.reason}")
                code = clean_code(str(answer.get("code", "")))
                report.tried.append(attempts.record(node, code, "decompose", reason=report.reason, replace=True,
                                                    model=self.llm.settings.model, conversation=name))
        finally:
            self.save(node, name, conversation)
        return report

    @staticmethod
    def decomposition_problems(node: Node, answer: dict) -> list[str]:
        """What prevents writing the decomposition: in its subproblems (each problem starts with the name of the
        subproblem) and in its code (each starts with "code:"). No subproblems is no problem: a decision not to
        decompose."""
        problems = []
        names = set()
        for sub in answer.get("subproblems", []):
            n = str(sub.get("name", ""))
            if not NAME.match(n):
                problems.append(f"{n or '(no name)'}: the name must be lowercase letters, digits and _")
            if n in names:
                problems.append(f"{n}: two subproblems with this name")
            names.add(n)
            for key in ("input", "output"):
                for s in sub.get(key, []):
                    try:
                        asp.signature(s)
                    except ValueError as e:
                        problems.append(f"{n}: {key}: {e}")
            problems += [f"{n}: {p}" for p in Agent.example_problems(sub.get("examples", []))]
        if answer.get("subproblems"):
            problems += Agent.code_problems(node, answer)
            problems += Agent.shape_problems(node, answer)
        return problems

    @staticmethod
    def bad_example(sub: str, example: dict, problems: list[str]) -> bool:
        """Whether the example of subproblem sub has a problem in the list (it is then left out)."""
        return any(p.startswith(f"{sub}: example {example.get('name', '')}:") for p in problems) \
            or bool(Agent.example_problems([example]))

    @staticmethod
    def from_parent(node: Node | None, answer: dict) -> dict[str, dict[str, str]]:
        """For each subproblem of the answer, its predicates that are inputs or outputs of node itself, by the code's
        mappings (or by keeping the name): {subproblem: {its predicate: node's predicate}}."""
        if node is None:
            return {}
        try:
            found = templates.calls(clean_code(str(answer.get("code", ""))))
        except ValueError:
            return {}
        own = set()
        for s in node.inputs + node.outputs:
            try:
                own.add(asp.signature(s)[0])
            except ValueError:
                pass
        prefix = f"{node.template_name}/"
        given: dict[str, dict[str, str]] = {}
        for sub in answer.get("subproblems", []):
            n = str(sub.get("name", ""))
            names = set()
            for s in sub.get("input", []) + sub.get("output", []):
                try:
                    names.add(asp.signature(s)[0])
                except ValueError:
                    pass
            for called, pairs in found:
                if called != prefix + n:
                    continue
                mapping = {there: here for there, here in pairs if there and here}
                for p in sorted(names):
                    if mapping.get(p, p) in own:
                        given.setdefault(n, {}).setdefault(p, mapping.get(p, p))
        return given

    @staticmethod
    def format_lines(node: Node, predicate: str) -> list[str]:
        """The lines of node's text that describe predicate: its bullets, else any line naming it."""
        lines = [line.strip() for line in node.description.splitlines() if re.search(rf"\b{predicate}\(", line)]
        bullets = [line for line in lines if line[:1] in "-*"]
        return bullets or lines[:2]

    @staticmethod
    def parent_format(node: Node, given: dict[str, str]) -> str:
        """The section that a subproblem's text gets: how the parent's text describes the predicates it shares with
        the parent, so that the subproblem reads them as the parent gives them (a count is not a list)."""
        found = []
        for there, here in given.items():
            renamed = "" if there == here else f" (here `{there}`, the parent's `{here}`)"
            found += [f"{line}{renamed}" for line in Agent.format_lines(node, here)]
        if not found:
            return ""
        return "\n\n## Predicates shared with the parent (its text)\n\n" + "\n".join(dict.fromkeys(found))

    @staticmethod
    def shape_problems(node: Node | None, answer: dict) -> list[str]:
        """An example of a subproblem that gives one of the parent's inputs in another shape: in every example of
        the parent the predicate has exactly one fact (a count, a size), in the subproblem's example several."""
        if node is None or len(node.examples) < 2:  # one example with one fact may be a coincidence
            return []
        inputs = {asp.signature(s)[0] for s in node.inputs if "/" in s}
        problems = []
        for sub, given in Agent.from_parent(node, answer).items():
            for there, here in given.items():
                if here not in inputs:
                    continue
                if any(Agent.count_facts(e.input.read_text(), here) != 1 for e in node.examples):
                    continue
                example = next(iter(Agent.format_lines(node, here)), "")
                for e in next(s for s in answer["subproblems"] if s.get("name") == sub).get("examples", []):
                    k = Agent.count_facts(str(e.get("input", "")), there)
                    if k > 1:
                        problems.append(f"{sub}: example {e.get('name', '')}: it has {k} facts of {there}, but the "
                                        f"parent gives exactly one {here} fact in each example: {example} (to give the subproblem "
                                        f"another shape, derive a predicate in that shape in this node's code and "
                                        f"map {there} to it)")
        return problems

    @staticmethod
    def count_facts(text: str, predicate: str) -> int:
        try:
            return sum(1 for a in asp.parse_atoms(text) if a == predicate or a.startswith(predicate + "("))
        except ValueError:
            return 0

    @staticmethod
    def code_problems(node: Node, answer: dict) -> list[str]:
        """The code of a decomposition: it parses, applies only subproblems, each new one at least once, and maps
        only predicates of their interfaces."""
        code = clean_code(str(answer.get("code", "")))
        if not code.strip():
            return ["code: missing: the program of this node, applying the templates of the subproblems"]
        try:
            found = templates.calls(code)
        except ValueError as e:  # with the lines it points at, and advice for a known mistake
            lines = checks.quoted(str(e), code)
            return [f"code: {e}"] + [f"code: {x}" for x in lines + checks.hints(str(e), lines, code)]
        children = node.children if node is not None else []
        interfaces = {c.path.name: {asp.signature(s)[0] for s in c.inputs + c.outputs} for c in children}
        for sub in answer.get("subproblems", []):
            names = set()
            for s in sub.get("input", []) + sub.get("output", []):
                try:
                    names.add(asp.signature(s)[0])
                except ValueError:
                    pass  # reported with the subproblem
            interfaces.setdefault(str(sub.get("name", "")), names)
        prefix = f"{node.template_name}/" if node is not None else "tiger/"
        problems, applied = [], set()
        for name, pairs in found:
            if name is None:
                problems.append("code: the first argument of __apply_template__ must be the template's name, a string")
                continue
            if node is not None and templates.is_hidden(node, name):
                problems.append(f"code: {templates.hidden_error(name)}")
                continue
            if name.startswith("@") or name.startswith("lib/"):
                continue  # a template of dumbo-asp or of the library
            sub = name[len(prefix):] if name.startswith(prefix) else None
            if sub not in interfaces:
                known = ", ".join(f'"{prefix}{n}"' for n in interfaces)
                problems.append(f'code: "{name}" is not a subproblem of this node (they are: {known})')
                continue
            applied.add(sub)
            for here_and_there in pairs:
                there, here = here_and_there
                if there is None or here is None:
                    problems.append(f'code: in "{name}", a mapping is a pair of predicate names: '
                                    f'(predicate of the subproblem, predicate here)')
                elif there not in interfaces[sub]:
                    problems.append(f'code: in "{name}", ({there}, {here}): {there} is not an input or output of '
                                    f'{sub} ({", ".join(sorted(interfaces[sub]))})')
        for sub in answer.get("subproblems", []):
            if sub.get("name") in interfaces and sub.get("name") not in applied:
                problems.append(f'code: the subproblem {sub.get("name")} is never applied '
                                f'(__apply_template__("{prefix}{sub.get("name")}", ...))')
        return problems

    @staticmethod
    def example_problems(examples: list[dict]) -> list[str]:
        problems = []
        for e in examples:
            name = str(e.get("name", ""))
            if not NAME.match(name):
                problems.append(f"example {name or '(no name)'}: the name must be lowercase letters, digits and _")
            try:
                asp.parse_atoms(str(e.get("input", "")))
                for key in ("contains", "rejects", "all"):
                    for output in e.get("expect", {}).get(key) or []:
                        asp.parse_atoms(output)
                for key in ("brave", "cautious", "never"):
                    asp.parse_atoms(str(e.get("expect", {}).get(key) or ""))
            except ValueError as error:
                problems.append(f"example {name}: {error}")
                continue  # the expectations would report the same error
            expect = expectations(e.get("expect", {}))
            if not expect:
                problems.append(f"example {name}: no expectations")
                continue
            try:
                spec = checks.spec_of_data(expect)
            except ValueError as error:
                problems.append(f"example {name}: {error}")
                continue
            problems += [f"example {name}: expectations that contradict each other: {c}" for c in checks.contradictions(spec)]
        return problems

    @staticmethod
    def broken_examples(node: Node) -> set[str]:
        """The examples of node with errors (lint): the only ones an action may write again."""
        return {i.where.split("/", 1)[1].split(".")[0].split(" ")[0] for i in lint.lint(node)
                if i.level == lint.ERROR and i.where.startswith(f"{EXAMPLES}/")}

    @staticmethod
    def write_examples(node: Node, examples: list[dict]) -> int:
        """Writes the examples that are well formed and whose name is new, or names an example that may be written
        again: one with errors, one kept against the solution, or one the model wrote that the solution fails (it
        may be the wrong one). The human's examples are never replaced. Returns how many; the names are logged."""
        folder = node.path / EXAMPLES
        folder.mkdir(exist_ok=True)
        again = Agent.broken_examples(node) | Agent.disputed_names(node)
        failing = None  # computed only if needed: it runs the examples
        by_model = context.model_written(node)
        names = []
        for e in examples:
            name = str(e.get("name", ""))
            if Agent.example_problems([e]):
                continue
            if (folder / f"{name}.in.lp").exists() and name not in again:
                if name not in by_model:
                    continue
                if failing is None:
                    failing = {o.example for o in checks.check_all(node) if not o.ok} if node.solution else set()
                if name not in failing:
                    continue
            (folder / f"{name}.in.lp").write_text(str(e["input"]).strip() + "\n")
            (folder / f"{name}.expect.yaml").write_text(yaml.safe_dump(expectations(e["expect"]), sort_keys=False))
            names.append(name)
        if names and node.parent is None:
            node.log(context.MODEL_WRITTEN + ", ".join(names))
        return len(names)

    DISPUTED = "## Example {} kept against the solution"  # in attempts.md
    STILL_UNTESTED = "## Constraints still tested by no example"  # in attempts.md, after one more try

    def retest(self, node: Node, conversation: Conversation, untested: set[str]) -> list[str]:
        """The new examples were meant for constraints no example tested: if some still are not (an example that
        gives the same result without the constraint does not test it), ask once more, saying so."""
        still = [c for c in mutants.untested(node) if c in untested]
        if not still:
            return [f"the new examples test all {len(untested)} constraints no example tested"]
        listed = "\n".join(f"- `{c}`" for c in still)
        text = (f"These constraints are still tested by no example: the examples give the same results without "
                f"them.\n{listed}\nAn example that has no answer set anyway (for another reason) does not test a "
                f"constraint. For each one, start from an input that has an answer set and change one thing, so that "
                f"only this constraint rejects it (sat: false), or so that the answer depends on it (all, rejects). "
                f"Answer with new examples (new names).")
        answer = self.ask(conversation, text, EXAMPLES_SCHEMA, "examples")
        written = self.write_examples(node, answer.get("examples", []))
        if written and (disputed := self.disputed(node, [str(e.get("name", "")) for e in answer.get("examples", [])])):
            return [f"{written} more examples"] + self.recheck(node, conversation, disputed)
        left = [c for c in mutants.untested(node) if c in untested]
        if left:
            node.log(f"{self.STILL_UNTESTED}\n" + "\n".join(f"- `{c}`" for c in left))
        return [f"{written} more examples; still tested by no example: {len(left)} of {len(untested)}"]

    @staticmethod
    def disputed_names(node: Node) -> set[str]:
        """The examples kept against a solution: a later examples step may still correct them."""
        return set(re.findall(r"^## Example (\S+) kept against the solution", node.attempts or "", re.M))

    @staticmethod
    def disputed(node: Node, names: list[str]) -> list[tuple[checks.Outcome, list[str]]]:
        """The new examples (of names) that the solution fails, with the outputs of its answer sets on them (some):
        it passed all the other examples, so either it or the example is wrong."""
        found = []
        for o in checks.check_all(node):
            if o.example in names and not o.ok:
                example = next(e for e in node.examples if e.name == o.example)
                found.append((o, checks.outputs(node, example.input.read_text(), 5)))
        return found

    def recheck(self, node: Node, conversation: Conversation, disputed) -> list[str]:
        """Asks once whether each disputed example is right, given what the solution answers; rewrites those that
        are corrected, and logs those that are kept."""
        shown = []
        for o, outputs in disputed:
            answers = "\n".join(f"  - {checks.facts_text(out)}" for out in outputs) or "  (none: no answer set)"
            shown.append(f"- {o.text()}\n  The solution's answer sets on it (up to 5):\n{answers}")
        answer = self.ask(conversation, context.prompt("recheck", disputed="\n".join(shown)), EXAMPLES_SCHEMA,
                          "examples")
        names = {o.example for o, _ in disputed}
        corrected = [e for e in answer.get("examples", []) if str(e.get("name", "")) in names]
        lines = Agent.example_problems(corrected)
        fixed = 0
        for e in corrected:
            if Agent.example_problems([e]):
                continue
            n = str(e["name"])
            old = (node.path / EXAMPLES / f"{n}.expect.yaml").read_text()
            new = yaml.safe_dump(expectations(e["expect"]), sort_keys=False)
            (node.path / EXAMPLES / f"{n}.in.lp").write_text(str(e["input"]).strip() + "\n")
            (node.path / EXAMPLES / f"{n}.expect.yaml").write_text(new)
            fixed += old != new
        kept = [n for n in sorted(names) if n in {o.example for o in checks.check_all(node) if not o.ok}]
        for n in kept:
            node.log(f"{self.DISPUTED.format(n)}\n{str(answer.get('reason', '')).strip()}")
        lines.append(f"rechecked {len(names)} disputed examples: {len(names) - len(kept)} now agree with the "
                     f"solution" + (f", kept against it: {', '.join(kept)}" if kept else ""))
        return lines

    def examples(self, node: Node, hint: str = "") -> Report:
        report = Report(node, "examples")
        name = self.conversation_file(node, "examples")
        conversation = Conversation()
        self.note(f"examples for {node.template_name}")
        try:
            answer = self.ask(conversation, context.prompt("examples", context=context.describe(node),
                                                           hint=context.hint_text(hint)), EXAMPLES_SCHEMA, "examples")
            report.reason = str(answer.get("reason", "")).strip()
            given = answer.get("examples", [])
            report.lines += Agent.example_problems(given)
            solved = checks.status(node) == "solved"  # before the new ones: the solution passes all the others
            untested = set(mutants.untested_cached(node)) if solved else set()
            written = self.write_examples(node, given)
            report.lines.append(f"{written} new examples of {len(given)}")
            if hint == self.TEXT_HINT or self.TEXT_HINT in hint:
                node.log(f"{self.TEXT_REVIEWED}: {written} new\n{report.reason}")
            elif written:
                node.log(f"## New examples ({written})\n{report.reason}")
            disputed = self.disputed(node, [str(e.get("name", "")) for e in given]) if solved and written else []
            if disputed:
                report.lines += self.recheck(node, conversation, disputed)
            elif untested and written and checks.status(node) == "solved":
                report.lines += self.retest(node, conversation, untested)
        finally:
            self.save(node, name, conversation)
        return report

    # ---------------------------------------------------------------- the choice
    REVIEWED = "## Reviewed attempt {}"  # in attempts.md: its untested constraints were looked at
    TEXT_REVIEWED = "## Examples checked against the text"  # in attempts.md: once a node first passes all its examples
    TEXT_HINT = ("The solution passes all the examples, which may not test every requirement of the text. Go through "
                 "the text requirement by requirement (each condition on the output, each thing forbidden or required). "
                 "For each one no example tests (a solution that ignores it would still pass every example), write an "
                 "example whose input makes that requirement matter: one that breaks it only, or whose single answer "
                 "depends on it. If every requirement is tested already, answer with no examples.")

    @staticmethod
    def text_reviewed(node: Node) -> bool:
        return Agent.TEXT_REVIEWED in (node.attempts or "")

    @staticmethod
    def to_review(node: Node) -> list[str]:
        """The constraints no example tests, of a solved node whose current attempt was not reviewed yet."""
        now = attempts.sync(node)  # a hand-written solution becomes an attempt first
        if now is None or Agent.REVIEWED.format(now.number) in node.attempts:
            return []
        return mutants.untested_cached(node)

    @staticmethod
    def solved(node: Node) -> bool:
        return checks.status(node) == "solved" and not [i for i in lint.lint(node) if i.level == lint.ERROR]

    # ---------------------------------------------------------------- a human
    @staticmethod
    def waiting(node: Node) -> bool:
        """Whether node waits for a human: it has a question, and its text and examples have not changed since (a
        change answers it)."""
        q = node.path / QUESTION
        if not q.exists():
            return False
        asked = q.stat().st_mtime
        files = [node.path / "problem.md", *(node.path / EXAMPLES).glob("*")]
        if any(f.stat().st_mtime > asked for f in files if f.exists()):
            Agent.answered(node, "the text or the examples were changed")
            return False
        return True

    @staticmethod
    def answered(node: Node, how: str) -> None:
        q = node.path / QUESTION
        node.log(f"## Question answered: {how}\n{q.read_text().strip()}")
        q.unlink()

    @staticmethod
    def waiting_in(node: Node) -> Node | None:
        """The node of the tree that waits for a human, if any (subproblems first)."""
        for child in node.children:
            if found := Agent.waiting_in(child):
                return found
        return node if Agent.waiting(node) else None

    @staticmethod
    def ask_reasons(node: Node) -> list[str]:
        """Why a human may be needed now: the node is stuck, or an example was kept against the solution and it
        still fails."""
        found = []
        count, failing = context.stuck(node)
        if count >= context.STUCK:
            found.append(f"the last {count} attempts did not improve" + (f" (failing: {', '.join(failing)})"
                                                                          if failing else ""))
        if disputed := Agent.disputed_names(node):
            failing_now = {o.example for o in checks.check_all(node) if not o.ok}
            if kept := sorted(disputed & failing_now):
                found.append(f"examples kept against the solution, which still fails them: {', '.join(kept)}")
        return found

    def ask_human(self, node: Node, hint: str = "") -> Report:
        """A report for a human on what blocks the node (question.md): the node waits until it is answered."""
        report = Report(node, "ask")
        name = self.conversation_file(node, "ask")
        conversation = Conversation()
        self.note(f"a question on {node.template_name}")
        reasons = "\n".join(f"- {r}" for r in self.ask_reasons(node)) or "- (none found by tiger)"
        try:
            answer = self.ask(conversation, context.prompt("ask", context=context.describe(node), reasons=reasons,
                                                           hint=context.hint_text(hint)), ASK_SCHEMA, "decide")
        finally:
            self.save(node, name, conversation)
        blocker = answer.get("blocker", "other")
        question = " ".join(str(answer.get("question", "")).split())
        evidence = str(answer.get("evidence", "")).strip()
        (node.path / QUESTION).write_text(
            f"# A question on {node.template_name}\n\nWhat blocks it: {blocker}\n\n{question}\n\n## Evidence\n\n"
            f"{evidence}\n\n## To answer\n\nChange the text (problem.md) or the examples, or run `tiger step "
            f"--hint \"...\"` with the answer, or delete this file.\n")
        node.log(f"## Question for a human ({blocker})\n{question}")
        report.reason = question
        report.lines.append(f"waiting for a human: {node.path / QUESTION}")
        return report

    @staticmethod
    def pending(node: Node) -> list[Node]:
        """The subproblems to address before the node itself: not solved, or with untested constraints not reviewed."""
        return [c for c in node.children if not Agent.solved(c) or Agent.to_review(c)]

    @staticmethod
    def choices(node: Node) -> list[str]:
        """What the model may choose on a node whose subproblems are all solved: solve it (an encoding, applying
        templates) or decompose it; examples to fix or add them; done once it passes."""
        if Agent.solved(node):
            return ["done", "examples"] if Agent.to_review(node) else ["done"]
        return (["solve"] + ([] if Agent.declined(node) else ["decompose"]) + ["examples"]
                + (["ask"] if Agent.ask_reasons(node) else []))

    def solve(self, node: Node, hint: str = "") -> Report:
        """An encoding of the node: from scratch (applying its subproblems' templates, if any), or a fix of the
        current one."""
        if node.solution is not None:
            return self.refine(node, hint)
        return self.compose(node, hint) if node.children else self.encode(node, hint)

    @staticmethod
    def declined(node: Node) -> bool:
        """The decomposer found no split worth making, and no attempt came after: not offered again."""
        log = node.attempts or ""
        at = log.rfind(DECLINED)
        return at >= 0 and log.find("## Attempt", at) < 0

    def decide(self, node: Node, hint: str = "") -> Decision:
        if self.waiting(node):
            return Decision("wait", f"it waits for a human: {node.path / QUESTION}")
        if pending := self.pending(node):  # subproblems are separate tasks, addressed first
            return Decision("child", f"the subproblem {pending[0].path.name} comes first", "", pending[0].path.name)
        if self.solved(node) and not self.text_reviewed(node):  # once: examples for what the text requires
            return Decision("examples", "it passes all its examples: are all the requirements of the text tested?",
                            self.TEXT_HINT)
        choices = self.choices(node)
        if choices == ["done"]:
            return Decision("done", "it passes all its examples")
        name = self.conversation_file(node, "decide")
        conversation = Conversation()
        schema = {"type": "object", "required": ["reason", "action", "hint"], "properties": {
            "reason": REASON, "action": {"type": "string", "enum": choices}, "hint": REASON}}
        self.note(f"deciding the next step on {node.template_name}")
        try:
            answer = self.ask(conversation, context.prompt("decide", context=context.describe(node),
                                                           choices="\n".join(f"- {c}" for c in choices),
                                                           hint=context.hint_text(hint)), schema, "decide")
        finally:
            self.save(node, name, conversation)
        action = answer.get("action") if answer.get("action") in choices else choices[0]
        return Decision(action, str(answer.get("reason", "")).strip(), str(answer.get("hint", "")).strip())

    def step(self, node: Node, hint: str = "") -> Report:
        """One step: decide, then do it (on a subproblem, for "child": a step there)."""
        review = self.to_review(node) if self.solved(node) else []
        decision = self.decide(node, hint)
        report = Report(node, "step", decision.reason, [f"chose {decision.action}" +
                                                         (f" {decision.child}" if decision.child else "")])
        if review:  # looked at once per attempt, whatever was chosen
            now = attempts.current(node)
            node.log(f"{self.REVIEWED.format(now.number)}: {decision.action}\n{decision.reason}\n\nUntested:\n"
                     + "\n".join(f"- `{c}`" for c in review))
        if decision.action in ("done", "wait"):
            return report
        if decision.action == "child":  # the user's hint was for this node, not for the subproblem
            report.then = self.step(Node(node.path / "sub" / decision.child))
        else:
            act = self.ask_human if decision.action == "ask" else getattr(self, decision.action)
            report.then = act(node, "\n".join(h for h in (hint, decision.hint) if h))
        return report
