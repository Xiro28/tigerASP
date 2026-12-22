"""A split of a node into subproblems (decompose), or of its program into parts (extract): what keeps one from being
written (each problem names its subproblem, or "code:"), and the subproblem's text, which gets the parent's lines on
the predicates it shares with it."""

import re
import shutil
import tempfile
from pathlib import Path

from tiger import asp, checks, examples, spec, templates
from tiger.examples import NAME
from tiger.checks import clean_code
from tiger.node import ROOT_TEMPLATE, SUB, Node, init


def problems(node: Node, answer: dict, extract: bool = False) -> list[str]:
    """What prevents writing the decomposition: in its subproblems (each problem starts with the name of the
    subproblem) and in its code (each starts with "code:"). No subproblems is no problem: a decision not to
    decompose. The node's code is optional, unless the split is of the program (extract): without it, the node's
    program is written once the subproblems are solved. With extract, also whether the split behaves as the
    program."""
    problems = subproblem_problems(node, answer, need_code=extract)
    if extract and answer.get("subproblems") and not problems:
        problems += extraction_problems(node, answer)
    return problems


def extraction_problems(node: Node, answer: dict) -> list[str]:
    """A split of the program, made in a copy of the tree: with each part's code as its solution, the node must
    pass and fail the same examples as with its current program (an error in a part shows there)."""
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
            child = init(copy.path / SUB / sub["name"], sub["name"], sub["input"], sub["output"], "")
            child.write_solution(clean_code(str(sub["code"])))
        code = clean_code(str(answer.get("code", "")))
        before = {o.example: o for o in checks.check_all(node)}
        after = checks.check_all(copy, code=code)
        for o in after:
            was = before.get(o.example)
            if was is None or was.ok != o.ok or (o.status == checks.ERROR) != (was.status == checks.ERROR):
                problems.append(f"code: the split does not behave as the current program on {o.example}: "
                                f"before {was.status if was else '?'}, now "
                                + (o.text() if o.status == checks.ERROR else o.text().splitlines()[0]))
    return problems


def subproblem_problems(node: Node, answer: dict, need_code: bool = False) -> list[str]:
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
        sound = not any(p.startswith(f"{n}: input:") or p.startswith(f"{n}: output:") for p in problems)
        problems += [f"{n}: {p}" for p in examples.problems(sub.get("examples", []),
                                                             sub.get("input", []) if sound else None,
                                                             sub.get("output", []) if sound else None)]
    if answer.get("subproblems") and (need_code or clean_code(str(answer.get("code", ""))).strip()):
        problems += code_problems(node, answer)
    return problems


def bad_example(sub: str, example: dict, problems: list[str]) -> bool:
    """Whether the example of subproblem sub has a problem in the list (it is then left out)."""
    return any(p.startswith(f"{sub}: example {example.get('name', '')}:") for p in problems) \
        or bool(examples.problems([example]))


def from_parent(node: Node | None, answer: dict) -> dict[str, dict[str, str]]:
    """For each subproblem of the answer, its predicates that are inputs or outputs of node itself, by the code's
    mappings (or by keeping the name, also when the code does not apply it, or there is no code yet):
    {subproblem: {its predicate: node's predicate}}."""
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
        mappings = [{there: here for there, here in pairs if there and here} for called, pairs in found
                    if called == prefix + n] or [{}]
        for mapping in mappings:
            for p in sorted(names):
                if mapping.get(p, p) in own:
                    given.setdefault(n, {}).setdefault(p, mapping.get(p, p))
    return given


def format_lines(node: Node, predicate: str) -> list[str]:
    """The lines of node's text that describe predicate: its bullets, else any line naming it."""
    lines = [line.strip() for line in node.description.splitlines() if re.search(rf"\b{predicate}\(", line)]
    bullets = [line for line in lines if line[:1] in "-*"]
    return bullets or lines[:2]


def described(node: Node, predicate: str) -> str:
    """What node's own texts say an atom of predicate (a name) holds: the spec's vocabulary, else a line of its text
    naming it (a bullet first); '' when nothing does."""
    meaning = spec.meaning(node, predicate)
    if not meaning:
        lines = format_lines(node, predicate)
        meaning = lines[0].lstrip("-* ").strip() if lines else ""
    return meaning.replace("`", "")


def meanings(node: Node) -> dict[str, str]:
    """What each predicate of node's interface holds (name/arity -> text, '' when nothing says)."""
    return {s: described(node, s.split("/")[0]) for s in node.inputs + node.outputs}


def meaning_problem(signature: str, text: str) -> str:
    """What is wrong with the meaning given for a predicate: it must show an atom with its arguments, in order
    (lent(D,B,R): ...), so that every reader takes them in the same order. '' when it does."""
    name, arity = asp.signature(signature)
    if not text.strip():
        return f"no meaning for {signature}"
    if not arity:
        return ""
    atoms = re.findall(rf"\b{re.escape(name)}\(([^()]*)\)", text)
    if not atoms:
        return f"the meaning of {signature} does not write its atom with its arguments ({name}(...): ...)"
    if all(len(a.split(",")) != arity for a in atoms):
        return f"the meaning of {signature} writes {name}({atoms[0]}): not {arity} arguments"
    return ""


def given_meanings(sub: dict) -> dict[str, str]:
    """The meanings decompose gave for a subproblem, by its predicates' signatures."""
    found = {}
    for text in sub.get("meanings") or []:
        text = " ".join(str(text).split())
        for s in sub.get("input", []) + sub.get("output", []):
            name = asp.signature(s)[0]
            if s not in found and re.match(rf"`?{re.escape(name)}\b", text):
                found[s] = text
    return found


def unsaid(node: Node, sub: dict, shared: dict[str, str]) -> list[str]:
    """The problems of a subproblem's meanings: a predicate of its interface that neither node's texts (for one it
    shares with node) nor its meanings describe, or one whose meaning does not show its arguments in order."""
    given = given_meanings(sub)
    found = []
    for s in sub.get("input", []) + sub.get("output", []):
        name = asp.signature(s)[0]
        if s not in given and name in shared and described(node, shared[name]):
            continue
        if problem := meaning_problem(s, given.get(s, "")):
            found.append(problem)
    return found


def meanings_section(sub: dict) -> str:
    """The lines of a subproblem's section on its predicates from the meanings decompose gave."""
    lines = []
    for s, text in given_meanings(sub).items():
        name = asp.signature(s)[0]
        atom = re.match(rf"`?({re.escape(name)}(\([^()]*\))?)`?\s*:?\s*(.*)", text)
        lines.append(f"- `{atom.group(1)}`: {atom.group(3)}" if atom and atom.group(3) else f"- {text}")
    return "\n".join(lines)


def applied_section(node: Node, name: str, code: str) -> str:
    """The section of a subproblem's text with the program of the node that applies it, as given with the
    decomposition: how its input is made and its output read (which step, which state), in the parent's rules."""
    code = clean_code(str(code or "")).strip()
    if not code or f"{node.template_name}/{name}" not in code:
        return ""
    return ("\n\n## How the parent applies it\n\nThe program of the node that applies this one (its first version): "
            f"the call of `{node.template_name}/{name}` maps this node's predicates to the parent's (P, Q): P "
            "this node's, Q the parent's; the rules around it make what this node reads and use what it writes. "
            "Read your input as these rules give it.\n\n```\n" + code + "\n```")


def add_meanings(node: Node, lines: str) -> None:
    """lines (bullets on predicates) added to the section of node's text on what its predicates hold."""
    if not lines.strip():
        return
    node = Node(node.path)  # its text as it is now
    text, heading = node.description.rstrip("\n"), "## What its predicates hold"
    if heading not in text:
        text += f"\n\n{heading}\n\n{lines}\n"
    else:
        start = text.index(heading) + len(heading)
        end = text.find("\n## ", start)
        end = len(text) if end < 0 else end
        text = text[:end].rstrip("\n") + f"\n{lines}\n" + text[end:]
    (node.path / "problem.md").write_text(node.path.joinpath("problem.md").read_text().replace(
        node.description, text if text.endswith("\n") else text + "\n", 1))


def applied_meanings(node: Node, program: str) -> dict[tuple, list[str]]:
    """For each call of program that applies a subproblem of node: what the subproblem's predicates hold, each with
    the predicate of program it is mapped to: {(template, mapping): lines}. A subproblem reads its atoms as its text
    says; the predicates of program it is given must hold the same, argument by argument."""
    try:
        found = templates.calls(program)
    except Exception:  # noqa: BLE001 - a program that does not parse: nothing to say
        return {}
    children = {c.template_name: c for c in node.children}
    notes = {}
    for name, pairs in found:
        child = children.get(name or "")
        if child is None:
            continue
        mapping = {a: b for a, b in pairs if a and b}
        lines = []
        for s, meaning in meanings(child).items():
            p = asp.signature(s)[0]
            here = mapping.get(p, p)
            lines.append(f"  {s}, given {here}/{asp.signature(s)[1]}: " + (meaning or "its text does not say"))
        notes[(name, tuple(sorted(mapping.items())))] = lines
    return notes


def parent_format(node: Node, given: dict[str, str], own: str = "") -> str:
    """The section that a subproblem's text gets: what the predicates it shares with the parent mean, so that it
    reads them as the parent gives them (a count is not a list). The meaning comes from the specification's
    vocabulary (spec.md of the parent or an ancestor), else from the parent's text, its bullets only: a subproblem
    is isolated, and a sentence of the parent's text tells it about the larger problem."""
    found = []
    for there, here in given.items():
        renamed = "" if there == here else f" (here `{there}`, the parent's `{here}`)"
        meaning = spec.meaning(node, here)
        found += [f"- {meaning}{renamed}"] if meaning else [
            f"{line}{renamed}" for line in format_lines(node, here) if line[:1] in "-*"]
    found += [line for line in own.splitlines() if line.strip()]
    if not found:
        return ""
    return "\n\n## What its predicates hold\n\n" + "\n".join(dict.fromkeys(found))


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
    prefix = f"{node.template_name}/" if node is not None else f"{ROOT_TEMPLATE}/"
    problems, applied = [], set()
    for name, pairs in found:
        if name is None:
            problems.append("code: the first argument of __apply_template__ must be the template's name, a string")
            continue
        if node is not None and templates.is_hidden(node, name):
            problems.append(f"code: {templates.hidden_error(name)}")
            continue
        if (name.startswith("@") and not name.startswith(f"{ROOT_TEMPLATE}/")) or name.startswith("lib/"):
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
