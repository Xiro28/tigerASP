"""The agent: one action on one node per call, chosen by the LLM (step) or by the user (encode, refine, compose,
decompose, examples). Everything it knows comes from the folder; everything it does goes back into it:

    encode, refine, compose   write a solution: recorded as an attempt (tiger/attempts.py); a program that does not
                              run (syntax, safety, templates) is given back to fix, up to `fixes` times, each fix an
                              attempt of its own
    decompose                 write subproblems, sub/<name>/ with problem.md and examples, and the node's program that
                              applies them (its solution, waiting for them); or decline, when no split pays off
    extract                   split the current (stuck) program into its parts: subproblems whose first attempt is
                              their rules, taken from it; the split must behave as the program on the examples
    counterexample            no LLM: write into a subproblem what the node needs from it (tiger/blame.py)
    examples                  write new examples
    step                      the LLM chooses one of these (or a subproblem to work on) and it is done

A code action may ask several programs at once (samples, each checked, the best kept), and may let the model run
programs before it answers (probes). What it decides from is in state.json (tiger/state.py), not in attempts.md.

Every LLM exchange is saved in conversations/NNN-<action>.json of the node (not in git).
"""

import json
import os
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from tiger import asp, attempts, blame, checks, context, library, lint, mutants, state, templates
from tiger.llm import Conversation, LLMError, Ollama, Progress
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
# a probe: a program the model runs before it answers (Agent.probes > 0); empty when it answers with code
PROBE = {"type": "object", "required": ["program", "input"],
         "properties": {"program": {"type": "string"}, "input": {"type": "string"}}}
CODE_OR_PROBE = {"type": "object", "required": ["thought", "reason", "probe", "code"],
                 "properties": CODE["properties"] | {"probe": PROBE}}
PROBE_MODELS = 3  # answer sets shown for a probe
PROBE_CHARS = 1500  # of each one
PROBE_TIMEOUT = 10.0
SUBPROBLEM = {"type": "object", "required": ["name", "title", "description", "input", "output", "examples"], "properties": {
    "name": {"type": "string"}, "title": {"type": "string"}, "description": {"type": "string"},
    "input": {"type": "array", "items": {"type": "string"}}, "output": {"type": "array", "items": {"type": "string"}},
    # a few small examples, by schema: with one, a subproblem has too little to be checked against (it happened)
    "examples": {"type": "array", "items": EXAMPLE, "minItems": 3, "maxItems": 6}}}
DECOMPOSITION = {"type": "object", "required": ["thought", "reason", "subproblems", "code"], "properties": {
    "thought": THOUGHT, "reason": REASON, "subproblems": {"type": "array", "items": SUBPROBLEM}, "code": {"type": "string"}}}
# extract: a split of the current program, each part with its rules (taken from it) as its first solution
PART = {"type": "object", "required": SUBPROBLEM["required"] + ["code"],
        "properties": SUBPROBLEM["properties"] | {"code": {"type": "string"}}}
EXTRACTION = {"type": "object", "required": DECOMPOSITION["required"],
              "properties": DECOMPOSITION["properties"] | {"subproblems": {"type": "array", "items": PART}}}
EXTRACT_DECLINED = "## Extraction declined"
APPLY = "__apply_template__"
DECLINED = "## Decomposition declined"  # in attempts.md (for a human; state.json has declined_at)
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


def samples_from_env() -> int:
    """TIGER_SAMPLES: the programs asked at once for each code action (default 1)."""
    return max(1, int(os.environ.get("TIGER_SAMPLES", "").strip() or 1))


def probes_from_env() -> int:
    """TIGER_PROBES: the programs the model may run before it answers a code action (default 0: none)."""
    return max(0, int(os.environ.get("TIGER_PROBES", "").strip() or 0))


class Agent:
    def __init__(self, llm: Ollama, progress: Progress | None = None, fixes: int = 2, samples: int = 1,
                 probes: int = 0):
        self.llm = llm
        self.progress = progress
        self.fixes = fixes
        self.samples = max(1, samples)  # code actions: this many programs asked at once, each checked
        self.probes = max(0, probes)  # code actions: programs the model may run before it answers

    # ---------------------------------------------------------------- the LLM
    def ask(self, conversation: Conversation, text: str, schema: dict, action: str | None = None) -> dict:
        return self.llm.ask(conversation, text, schema, self.progress, system=context.prompt("system"), action=action)

    def note(self, text: str) -> None:
        if self.progress:
            self.progress(text)

    @staticmethod
    def conversation_file(node: Node, action: str, count: int = 1) -> str:
        """The name of the next conversation of node (with count, the first of count names in a row: see
        conversation_files)."""
        return Agent.conversation_files(node, action, count)[0]

    @staticmethod
    def conversation_files(node: Node, action: str, count: int) -> list[str]:
        folder = node.path / "conversations"
        folder.mkdir(exist_ok=True)
        if not (folder / ".gitignore").exists():
            (folder / ".gitignore").write_text("*\n")  # out of git, also outside this repository
        number = 1 + max((int(f.name.split("-")[0]) for f in folder.glob("*.json") if f.name[:3].isdigit()), default=0)
        return [f"conversations/{number + i:03d}-{action}.json" for i in range(count)]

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
        """One program (or self.samples programs, asked at once with different seeds), each checked and recorded as
        an attempt: the best becomes the solution. Once one passes every example, the others are not recorded."""
        attempts.sync(node)
        report = Report(node, action)
        count = self.samples
        names = self.conversation_files(node, action, count)
        conversations = [Conversation(sample=i) for i in range(count)]
        self.note(f"{action} {node.template_name}" + (f" ({count} samples)" if count > 1 else ""))
        text = context.prompt(action, context=context.describe(node), templates=context.catalogue(node),
                              hint=context.hint_text(hint))
        if self.probes:
            text += "\n" + context.prompt("probe", probes=str(self.probes))
        parent = attempts.current(node)
        parent_number = parent.number if parent and action == "refine" else None

        def first(i: int) -> dict:
            conversation = conversations[i]
            return self.probing(node, conversation, self.ask(conversation, text, CODE_OR_PROBE if self.probes
                                                             else CODE, action), action, report)
        try:
            if count == 1:
                answers: list = [first(0)]
            else:
                def one(i: int):
                    try:
                        return first(i)
                    except LLMError as e:
                        return e
                with ThreadPoolExecutor(max_workers=count) as pool:
                    answers = list(pool.map(one, range(count)))
                if all(isinstance(a, LLMError) for a in answers):
                    raise answers[0]
            for i, answer in enumerate(answers):
                if isinstance(answer, LLMError):
                    report.lines.append(f"sample {i + 1}: {answer}")
                    continue
                if count > 1 and checks.status(node) == "solved" and report.tried:
                    report.lines.append(f"sample {i + 1}: not recorded, an earlier sample passes every example")
                    continue
                self._record(node, conversations[i], names[i], answer, action, hint, parent_number, report)
        finally:
            for name, conversation in zip(names, conversations):
                if conversation.messages:
                    self.save(node, name, conversation)
        return report

    def probing(self, node: Node, conversation: Conversation, answer: dict, action: str,
                report: Report | None = None) -> dict:
        """While the answer is a probe (a program to run, no code) and probes are left, run it and ask again."""
        left = self.probes
        while left:
            probe = answer.get("probe") or {}
            program = clean_code(str(probe.get("program", ""))) if isinstance(probe, dict) else ""
            if clean_code(str(answer.get("code", ""))).strip() or not program.strip():
                break
            left -= 1
            self.note(f"a probe on {node.template_name}")
            result = self.run_probe(node, program, str(probe.get("input", "")))
            if report is not None:
                first = next((line for line in program.splitlines() if line.strip()), "")
                report.lines.append(f"probe ({len(program.splitlines())} lines: {first[:60]}) on "
                                    f"{str(probe.get('input', '')).strip()[:40] or '(no input)'}: "
                                    f"{result.splitlines()[0][:100] if result else ''}")
            more = (f"Probes left: {left}." if left else "No probes left: answer with the code now.")
            answer = self.ask(conversation, f"Result of the probe:\n{result}\n\n{more}",
                              CODE_OR_PROBE if left else CODE, action)
        return answer

    @staticmethod
    def run_probe(node: Node, program: str, given: str) -> str:
        """What a probe gives: its first answer sets (helper atoms of templates left out), or the error."""
        example = next((e for e in node.examples if e.name == given.strip()), None)
        facts = example.input.read_text() if example else given
        try:
            expanded = templates.expand(node, program)
        except ValueError as e:
            return f"it does not expand: {e}"
        result = asp.solve(expanded + "\n" + facts + "\n", PROBE_MODELS, PROBE_TIMEOUT)
        if result.status in ("ERROR", "TIMEOUT"):
            return f"{result.status.lower()}: {result.error}"
        if result.status == "UNSAT":
            return f"no answer set (on {'example ' + example.name if example else 'the facts given'})"
        shown = []
        for i, m in enumerate(result.models, 1):
            atoms = [a for a in m.atoms if not a.startswith("__")]
            text = checks.facts_text(atoms)
            shown.append(f"answer set {i}" + (f" (cost {m.cost})" if m.cost else "") + ": "
                         + (text if len(text) <= PROBE_CHARS else text[:PROBE_CHARS] + " ..."))
        return "\n".join(shown)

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
        return self._split(node, hint, "decompose")

    def extract(self, node: Node, hint: str = "") -> Report:
        """Split the current program into parts (subproblems whose first solution is their rules, taken from it), so
        that the part that fails its own examples shows where the program is wrong. The split must behave as the
        program on the node's examples."""
        if node.solution is None:
            raise ValueError(f"{node.template_name} has no solution to split: encode it first")
        attempts.sync(node)
        return self._split(node, hint, "extract")

    def _split(self, node: Node, hint: str, action: str) -> Report:
        extract = action == "extract"
        schema = EXTRACTION if extract else DECOMPOSITION
        report = Report(node, action)
        name = self.conversation_file(node, action)
        conversation = Conversation()
        self.note(f"{action} {node.template_name}")
        text = context.prompt(action, context=context.describe(node), templates=context.catalogue(node),
                              hint=context.hint_text(hint), prefix=node.template_name)
        try:
            answer = self.ask(conversation, text, schema, "decompose")
            for retry in range(self.fixes + 1):
                problems = self.decomposition_problems(node, answer, extract)
                if not problems or retry == self.fixes:
                    break
                report.lines.append(f"the {'split' if extract else 'decomposition'} has {len(problems)} problems; "
                                    f"asking again:")
                report.lines += [f"  - {' '.join(p.split())[:200]}" for p in problems[:5]]
                answer = self.ask(conversation, f"That {'split' if extract else 'decomposition'} cannot be written as "
                                  f"it is:\n" + "\n".join(f"- {p}" for p in problems) +
                                  "\nAnswer again, all of it, fixed.", schema, "decompose")
            problems = self.decomposition_problems(node, answer, extract)
            report.reason = str(answer.get("reason", "")).strip()
            if not answer.get("subproblems"):
                report.lines.append(f"no {'split' if extract else 'decomposition'}: " + " ".join(report.reason.split()))
                node.log(f"{EXTRACT_DECLINED if extract else DECLINED}\n{report.reason}")
                done = len(attempts.all_of(node))
                state.update(node, lambda s: setattr(s, "extract_declined_at" if extract else "declined_at", done))
                code = clean_code(str(answer.get("code", "")))
                if not extract and code.strip() and APPLY not in code:  # the direct program anyway: an encode attempt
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
                if extract:  # its rules, taken from the program, are its first attempt: tested on its examples
                    part = attempts.record(child, clean_code(str(sub.get("code", ""))), "extract",
                                           reason=f"rules taken from the solution of {node.template_name}",
                                           model=self.llm.settings.model, conversation=f"../../{name}")
                    report.lines.append(f"{child.template_name}: its rules pass {part.passed} of {part.total} of its "
                                        f"examples" + ("" if part.passed == part.total else
                                                       ": this part (or one of its examples) is wrong"))
            if report.created:
                node.log(f"## {'Split' if extract else 'Decomposition'} into "
                         f"{', '.join(c.path.name for c in report.created)}\n{report.reason}")
                code = clean_code(str(answer.get("code", "")))
                keep = self.passes_human(node)  # a solution right on every example of the human stays, until the
                # split does as well (reconsider, once its subproblems are solved)
                report.tried.append(attempts.record(node, code, action, reason=report.reason, replace=not keep,
                                                    model=self.llm.settings.model, conversation=name))
                if keep:
                    report.lines.append("the solution passes every example of the human: it stays until the split, "
                                        "once its subproblems are solved, does as well")
        finally:
            self.save(node, name, conversation)
        return report

    @staticmethod
    def decomposition_problems(node: Node, answer: dict, extract: bool = False) -> list[str]:
        """What prevents writing the decomposition: in its subproblems (each problem starts with the name of the
        subproblem) and in its code (each starts with "code:"). No subproblems is no problem: a decision not to
        decompose. With extract, also the code of each part, and whether the split behaves as the program."""
        problems = Agent._decomposition_problems(node, answer)
        if extract and answer.get("subproblems") and not problems:
            problems += Agent.extraction_problems(node, answer)
        return problems

    @staticmethod
    def extraction_problems(node: Node, answer: dict) -> list[str]:
        """A split of the program, made in a copy of the tree: each part's code must run as its solution, and the node
        must pass and fail the same examples as with its current program."""
        existing = {c.path.name for c in node.children}
        problems = []
        for sub in answer.get("subproblems", []):
            n = str(sub.get("name", ""))
            if n in existing:
                problems.append(f"{n}: a subproblem with this name exists already: choose another name for this part")
            elif not clean_code(str(sub.get("code", ""))).strip():
                problems.append(f"{n}: code: missing: the rules of this part, taken from the current solution")
        if problems:
            return problems
        root = node.root
        with tempfile.TemporaryDirectory() as work:
            copy_root = Path(work) / root.path.name
            shutil.copytree(root.path, copy_root, ignore=shutil.ignore_patterns("conversations", "attempts"))
            copy = Node(copy_root / node.path.relative_to(root.path))
            for sub in answer["subproblems"]:
                child = init(copy.path / "sub" / sub["name"], sub["name"], sub["input"], sub["output"], "")
                code = clean_code(str(sub["code"]))
                child.write_solution(code)
                problems += [f"{sub['name']}: code: {i.text}" for i in lint.solution_errors(child, code)]
                try:
                    templates.statements(code)
                except ValueError as e:
                    problems.append(f"{sub['name']}: code: {e}")
            if problems:
                return problems
            code = clean_code(str(answer.get("code", "")))
            before = {o.example: o for o in checks.check_all(node)}
            after = checks.check_all(copy, code=code)
            for o in after:
                was = before.get(o.example)
                if was is None or was.ok != o.ok or (o.status == checks.ERROR) != (was.status == checks.ERROR):
                    problems.append(f"code: the split does not behave as the current program on {o.example}: "
                                    f"before {was.status if was else '?'}, now {o.text().splitlines()[0]}")
            if problems or any(o.status == checks.ERROR for o in after):
                return problems
            for e in node.examples:  # the same pass and fail, and the same answer sets
                old, new = (Agent.answer_sets(n, c, e.input.read_text()) for n, c in ((node, node.solution),
                                                                                      (copy, code)))
                if old is not None and new is not None and old != new:
                    differ = sorted(new - old) or sorted(old - new)
                    problems.append(f"code: the split does not behave as the current program on {e.name}: it has "
                                    f"{len(new)} answer sets where the program has {len(old)}; "
                                    f"{'only the split' if new - old else 'only the program'} has: "
                                    f"{checks.facts_text(sorted(differ[0]))}")
        return problems

    EQUIVALENCE_CAP = 20  # answer sets compared, at most: with more, the example is not compared

    @staticmethod
    def answer_sets(node: Node, code: str, facts: str) -> set[frozenset[str]] | None:
        """The outputs of the (optimal) answer sets of code on facts; None when it does not run, or has too many."""
        try:
            run = checks._Run(node, templates.expand(node, code), facts, asp.TIMEOUT)
            found, more = run.outputs_of_all(Agent.EQUIVALENCE_CAP)
        except Exception:
            return None
        return None if more else found

    @staticmethod
    def _decomposition_problems(node: Node, answer: dict) -> list[str]:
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
        by_model = state.model_written(node)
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
            state.update(node, lambda s: setattr(s, "model_written", sorted(set(s.model_written) | set(names))))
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
        return set(state.load(node).disputed)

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
        if kept:
            state.update(node, lambda s: setattr(s, "disputed", sorted(set(s.disputed) | set(kept))))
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
                state.update(node, lambda s: setattr(s, "text_reviewed", True))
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

    # ---------------------------------------------------------------- a counterexample for a subproblem
    @staticmethod
    def counterexamples(node: Node) -> list[blame.Finding]:
        """The findings that blame a subproblem with a counterexample it does not have yet."""
        found = []
        for f in context.findings(node):
            if f.counterexample is None:
                continue
            child = Node(node.path / "sub" / f.child)
            if not (child.path / EXAMPLES / f"{f.counterexample['name']}.in.lp").exists():
                found.append(f)
        return found

    def counterexample(self, node: Node, hint: str = "") -> Report:
        """Writes into each blamed subproblem the example the node needs from it (no LLM call): the subproblem then
        fails it, and is addressed first."""
        report = Report(node, "counterexample")
        for f in self.counterexamples(node):
            child = Node(node.path / "sub" / f.child)
            written = self.write_examples(child, [f.counterexample])
            name = f.counterexample["name"]
            if written:
                child.log(f"## Counterexample from {node.template_name}: {name}\n{f.text}")
                node.log(f"## Counterexample for {child.template_name}: {name}\n{f.text}")
                state.update(node, lambda s: s.counterexamples.setdefault(f.child, []).append(name))
                report.lines.append(f"{child.template_name}: example {name} ({f.example} of this node)")
        report.reason = "a subproblem cannot give what this node needs on one of its examples"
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
        return state.load(node).text_reviewed

    @staticmethod
    def to_review(node: Node) -> list[str]:
        """The constraints no example tests, of a solved node whose current attempt was not reviewed yet."""
        now = attempts.sync(node)  # a hand-written solution becomes an attempt first
        if now is None or now.number in state.load(node).reviewed:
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
    def passes_human(node: Node) -> bool:
        """The solution passes every example of the human (there is at least one)."""
        human = state.human(node)
        if node.solution is None or not human:
            return False
        return all(o.ok for o in checks.check_all(node) if o.example in human)

    @staticmethod
    def accepted(node: Node) -> bool:
        """Done was chosen on the current attempt, which fails only examples the model kept against it."""
        now = attempts.current(node)
        return (now is not None and state.load(node).accepted == now.number and context.only_disputed_fail(node))

    @staticmethod
    def settled(node: Node) -> bool:
        return Agent.solved(node) or Agent.accepted(node)

    @staticmethod
    def pending(node: Node) -> list[Node]:
        """The subproblems to address before the node itself: not solved (nor accepted), or with untested constraints
        not reviewed."""
        return [c for c in node.children if not Agent.settled(c) or Agent.to_review(c)]

    @staticmethod
    def choices(node: Node) -> list[str]:
        """What the model may choose on a node whose subproblems are all solved: solve it (an encoding, applying
        templates) or decompose it; examples to fix or add them; done once it passes. A node that fails only examples
        the model kept against it is not stuck: done (accept it), examples (correct them) or ask."""
        if Agent.solved(node):
            return ["done", "examples"] if Agent.to_review(node) else ["done"]
        if Agent.accepted(node):
            return ["done"]
        if context.only_disputed_fail(node):
            return ["done", "examples", "ask"]
        return (["solve"] + ([] if Agent.declined(node) else ["decompose"])
                + (["extract"] if Agent.may_extract(node) else [])
                + (["counterexample"] if Agent.counterexamples(node) else []) + ["examples"]
                + (["ask"] if Agent.ask_reasons(node) else []))

    def solve(self, node: Node, hint: str = "") -> Report:
        """An encoding of the node: from scratch (applying its subproblems' templates, if any), or a fix of the
        current one."""
        if node.solution is not None:
            return self.refine(node, hint)
        return self.compose(node, hint) if node.children else self.encode(node, hint)

    @staticmethod
    def may_extract(node: Node) -> bool:
        """Stuck with a program that fails (see context.stuck), and no split of it declined since the last attempt."""
        if node.solution is None or checks.status(node) != "failing" or context.stuck(node)[0] < context.STUCK:
            return False
        at = state.load(node).extract_declined_at
        return at is None or at != len(attempts.all_of(node))

    @staticmethod
    def declined(node: Node) -> bool:
        """The decomposer found no split worth making, and no attempt came after: not offered again."""
        at = state.load(node).declined_at
        return at is not None and at == len(attempts.all_of(node))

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
            return Decision("done", "accepted: it fails only examples kept against it" if self.accepted(node)
                            else "it passes all its examples")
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

    @staticmethod
    def share(node: Node) -> list[str]:
        """Puts the subproblems of node that are solved and reviewed in the shared library (TIGER_LIBRARY), each
        attempt once; those that apply a template of their own tree stay. Returns what was shared."""
        if library.folder() is None:
            return []
        lines = []
        for child in node.children:
            now = attempts.sync(child)  # a hand-written solution becomes an attempt first
            if now is None or not Agent.solved(child) or Agent.to_review(child) or library.shareable(child):
                continue
            if state.load(child).shared.get("attempt") == now.number:
                continue
            entry = library.add(child)
            state.update(child, lambda s: setattr(s, "shared", {"name": entry.template_name, "attempt": now.number}))
            child.log(f"## Shared as {entry.template_name} (attempt {now.number})")
            lines.append(f"shared {child.template_name} as {entry.template_name}")
        return lines

    @staticmethod
    def reconsider(node: Node) -> list[str]:
        """The latest split that did not replace the solution (it passed every example of the human), compared with
        it again once the subproblems it applies are settled: it becomes the solution when it does as well. Once per
        state of those subproblems."""
        now = attempts.current(node)
        for a in reversed(attempts.all_of(node)):
            if a.info.get("action") not in ("decompose", "extract"):
                continue
            if now is not None and a.number == now.number:
                return []
            applied = [c for c in node.children if c.template_name in templates.CALLED.findall(a.code)]
            if not applied or not all(Agent.settled(c) for c in applied):
                return []
            key = "\n".join(f"{c.template_name}:{c.solution}" for c in applied)
            if state.load(node).splits_checked.get(str(a.number)) == key:
                return []
            state.update(node, lambda s: s.splits_checked.__setitem__(str(a.number), key))
            split = attempts.score_of(node, checks.check_all(node, code=a.code))
            kept = attempts.score(node, now) if now else (-1, -1)
            if split >= kept:
                attempts.restore(node, a.number)
                attempts.sync(node)
                return [f"the split (attempt {a.number}) does as well as the solution now: it is the solution"]
            return [f"the split (attempt {a.number}) does worse than the solution: the solution stays"]
        return []

    def step(self, node: Node, hint: str = "") -> Report:
        """One step: decide, then do it (on a subproblem, for "child": a step there)."""
        review = self.to_review(node) if self.solved(node) else []
        shared = self.share(node) + self.reconsider(node)
        decision = self.decide(node, hint)
        report = Report(node, "step", decision.reason, shared + [f"chose {decision.action}" +
                                                                  (f" {decision.child}" if decision.child else "")])
        if decision.action == "done" and not self.solved(node) and context.only_disputed_fail(node):
            now = attempts.current(node)
            if state.load(node).accepted != now.number:
                state.update(node, lambda s: setattr(s, "accepted", now.number))
                node.log(f"## Accepted attempt {now.number}, against the examples the model kept\n{decision.reason}")
        if review:  # looked at once per attempt, whatever was chosen
            now = attempts.current(node)
            node.log(f"{self.REVIEWED.format(now.number)}: {decision.action}\n{decision.reason}\n\nUntested:\n"
                     + "\n".join(f"- `{c}`" for c in review))
            state.update(node, lambda s: setattr(s, "reviewed", sorted(set(s.reviewed) | {now.number})))
        if decision.action in ("done", "wait"):
            return report
        if decision.action == "child":  # the user's hint was for this node, not for the subproblem
            report.then = self.step(Node(node.path / "sub" / decision.child))
        else:
            act = self.ask_human if decision.action == "ask" else getattr(self, decision.action)
            report.then = act(node, "\n".join(h for h in (hint, decision.hint) if h))
        return report
