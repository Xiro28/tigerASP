"""The specification the agent writes before it plans: `spec.md` next to `problem.md`, which stays the human's.

Contest problems are often written to be hard to read. The agent first says the problem again, cleaned up: the
vocabulary (each predicate and what it means), the requirements one sentence each, numbered R1, R2, ..., each with
the words of problem.md it comes from (checked: a quote that is not in the text is refused), the objective, and the
readings it chose where the text is ambiguous (for a human to review).

The input and output formats are requirements too, of the interface: the vocabulary says them, and the root
meets them through its mappings (a subproblem has predicates of its own, remapped by __apply_template__), so no
part covers them. The requirements then drive the rest:
- plan groups them into parts (`covers`): every requirement in some part;
- a subproblem's problem.md lists the requirements it covers, word for word;
- each requirement has a rule tagged with it in a comment (`% R3: ...`), here or in a subproblem that covers it:
  `done` is refused until then.
A subproblem's requirements are those its problem.md lists (from its parent); a node with neither has none.
"""

import re

from tiger.node import Node

FILE = "spec.md"
REQUIREMENT = re.compile(r"^\s*(?:[-*]\s*)?\**(R\d+)\**[.:)]\s+(.+)$", re.M)
COMMENT = re.compile(r"%[^\n]*")
TAG = re.compile(r"\bR\d+\b")
ROLES = ("input", "output", "helper")


def exists(node: Node) -> bool:
    return (node.path / FILE).exists()


def text(node: Node) -> str:
    return (node.path / FILE).read_text() if exists(node) else ""


def requirements(node: Node) -> dict[str, str]:
    """The requirements of node, by id: its spec.md; else, for a subproblem, those its problem.md lists."""
    source = text(node) if exists(node) else (node.description if node.parent is not None else "")
    return {m.group(1): m.group(2).strip() for m in REQUIREMENT.finditer(source)}


def ids(given) -> list[str]:
    """The requirement ids in what a model gives as covers: "R1", "r1", "R1: each square ..." are R1."""
    found = []
    for item in given or []:
        found += [f"R{m}" for m in re.findall(r"\b[Rr](\d+)\b", str(item))] or [str(item).strip()]
    return list(dict.fromkeys(found))


def owner(node: Node, rid: str) -> Node | None:
    """The node of the tree, not node or one of its ancestors, whose requirements list rid (it says it)."""
    ancestors = set()
    up = node
    while up is not None:
        ancestors.add(up.path)
        up = up.parent
    return next((n for n in node.root.descendants() if n.path not in ancestors
                 and rid in REQUIREMENT_IDS(n.description)), None)


def meaning(node: Node, predicate: str) -> str:
    """What an atom of predicate (a name) means, by the vocabulary of the nearest spec.md, node's or an
    ancestor's ('' when none says)."""
    up = node
    while up is not None:
        for line in text(up).splitlines():
            m = re.match(rf"- `{re.escape(predicate)}/\d+` \(\w+\): (.+)$", line.strip())
            if m:
                return m.group(1)
        up = up.parent
    return ""


TERM = re.compile(r"^- `([a-z]\w*/\d+)` \((\w+)\): (.+)$")
RANGE = re.compile(r"\.\.\s*([A-Z]\w*)\b|\b([A-Z]\w*)\s*\.\.")


def vocabulary(node: Node) -> dict[str, tuple[str, str]]:
    """The vocabulary of the nearest spec.md (node's or an ancestor's): predicate/arity -> (role, meaning)."""
    up = node
    while up is not None and not exists(up):
        up = up.parent
    if up is None:
        return {}
    return {m.group(1): (m.group(2), m.group(3)) for line in text(up).splitlines()
            if (m := TERM.match(line.strip()))}


def bounds(text_: str) -> set[str]:
    """The variables a text uses as the bound of a range (N in "1..N"): data that some input must give."""
    return {a or b for a, b in RANGE.findall(text_)}


def carriers(node: Node, variable: str) -> list[str]:
    """The inputs of the vocabulary whose meaning names variable as an argument (size/1 for N, by "size(N): ...")."""
    found = []
    for predicate, (role, said) in vocabulary(node).items():
        head = re.match(r"\s*`?[a-z]\w*\(([^)]*)\)", said)
        if role == "input" and head and variable in [a.strip() for a in head.group(1).split(",")]:
            found.append(predicate)
    return found


def tagged(code: str) -> set[str]:
    """The requirement ids named in the comments of code."""
    return {t for c in COMMENT.findall(code or "") for t in TAG.findall(c)}


def untagged(node: Node, draft: str | None = None) -> list[str]:
    """The requirements of node that no rule says: not tagged in its program (draft, else its solution), nor
    listed by a subproblem (which then says it), nor tagged in a subproblem's program."""
    wanted = requirements(node)
    if not wanted:
        return []
    said = tagged(node.solution or "" if draft is None else draft)
    for child in node.descendants():
        said |= set(REQUIREMENT_IDS(child.description)) | tagged(child.solution or "")
    return sorted((r for r in wanted if r not in said), key=lambda r: int(r[1:]))


def REQUIREMENT_IDS(source: str) -> list[str]:  # noqa: N802 (a helper of untagged)
    return [m.group(1) for m in REQUIREMENT.finditer(source)]


def _words(s: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", s.lower()).split())


def quoted(node: Node, quote: str) -> bool:
    """Whether quote is in the problem's text (case, spacing and punctuation aside; "..." joins pieces, each of
    which must be there)."""
    source = _words(node.description)
    pieces = [_words(p) for p in re.split(r"\.\.\.|…", quote) if _words(p)]
    return bool(pieces) and all(p in source for p in pieces)


NO_ANSWER = re.compile(r"\b(no|not an?)\s+(answer|answer set|solution|model)s?\b|\bthere is (none|no\b)|"
                       r"\bunsatisfiable\b", re.I)
OUTPUT_FORMAT = re.compile(r"^\s*(the\s+)?(output|answer|result|solution)s?\s+(is|are|consists?|contains?|:)", re.I)


def not_a_requirement(text: str) -> str:
    """Why a requirement is none ('' when it is one): what the program does anyway (no answer set when nothing fits
    the constraints), or the output's format (the vocabulary says it: the output predicate and what it means)."""
    if NO_ANSWER.search(text):
        return ("that there is no answer when nothing fits is what every ASP program does: its constraints leave no "
                "answer set")
    if OUTPUT_FORMAT.search(text):
        return "the output's format is the vocabulary's (the output predicate and what an atom of it means)"
    return ""


def write(node: Node, vocabulary: list[dict], requirements: list[dict], objective: str = "",
          readings: list[str] | None = None) -> tuple[str, list[str]]:
    """spec.md from the parts given, or the problems that keep it from being written (nothing is written then)."""
    problems = []
    roles = {}
    for v in vocabulary:
        name, role = str(v.get("predicate", "")).strip(), str(v.get("role", "helper")).strip()
        if not re.fullmatch(r"[a-z_]\w*/\d+", name):
            problems.append(f"vocabulary: {name or '(no predicate)'}: a predicate is name/arity, e.g. edge/2")
        elif role not in ROLES:
            problems.append(f"vocabulary: {name}: role is one of {', '.join(ROLES)}")
        elif not str(v.get("meaning", "")).strip():
            problems.append(f"vocabulary: {name}: say what an atom of it means")
        roles[name] = role
    for p in node.inputs:
        if roles.get(p) != "input":
            problems.append(f"vocabulary: {p} is an input of this node: give it, with role input and its meaning")
    for p in node.outputs:
        if roles.get(p) != "output":
            problems.append(f"vocabulary: {p} is an output of this node: give it, with role output and its meaning")
    for p, role in roles.items():
        if role in ("input", "output") and p not in (node.inputs if role == "input" else node.outputs):
            problems.append(f"vocabulary: {p} is no {role} of this node (the interface is fixed): make it a helper")
    if not requirements:
        problems.append("requirements: none given: every condition of the text is one")
    for i, r in enumerate(requirements, 1):
        if not str(r.get("text", "")).strip():
            problems.append(f"R{i}: no text")
        quote = str(r.get("quote", "")).strip()
        if not quote:
            problems.append(f"R{i}: no quote: give the words of the text it comes from")
        elif not quoted(node, quote):
            problems.append(f"R{i}: the quote is not in the text, word for word: {quote!r}")
        if why := not_a_requirement(str(r.get("text", ""))):
            problems.append(f"R{i}: not a requirement: {why}. Leave it out.")
    if problems:
        return "", problems
    lines = ["# Specification", "", "Written by the agent from problem.md, which stays as it is.", "",
             "## Vocabulary", "",
             "The inputs and outputs are requirements of this node's interface: its program reads the inputs as "
             "given and defines the outputs in this format. A subproblem uses predicates of its own, in the shape "
             "its concern needs; the program that applies it remaps them (`__apply_template__`), with rules that "
             "reshape the data when the shapes differ.", ""]
    lines += [f"- `{v['predicate'].strip()}` ({v.get('role', 'helper')}): {' '.join(str(v['meaning']).split())}"
              for v in vocabulary]
    lines += ["", "## Requirements", ""]
    for i, r in enumerate(requirements, 1):
        said = re.sub(r"^\s*\**R\d+\**\s*[.:)\-]\s*", "", " ".join(str(r["text"]).split()))  # its id is given here
        lines += [f"R{i}. {said}", f"    > {' '.join(str(r['quote']).split())}"]
    if str(objective).strip():
        lines += ["", "## Objective", "", " ".join(str(objective).split())]
    if readings:
        lines += ["", "## Readings chosen (where the text is ambiguous)", ""]
        lines += [f"- {' '.join(str(r).split())}" for r in readings if str(r).strip()]
    content = "\n".join(lines) + "\n"
    (node.path / FILE).write_text(content)
    return content, []


def section(node: Node, ids: list[str]) -> str:
    """The requirements ids of node, as a subproblem's problem.md lists them."""
    wanted = requirements(node)
    found = [f"{r}. {wanted[r]}" for r in ids if r in wanted]
    return ("\n\n## Requirements (from the parent's specification; tag the rules that say each: `% R1: ...`)\n\n"
            + "\n".join(found)) if found else ""
