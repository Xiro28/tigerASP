"""Skills: notes on ASP for kinds of problems, as Claude Code's skills are. The session prompt lists each with its
one-line description; the `skill` tool gives the whole text. A skill may also name a symptom (`push`) that tiger
detects itself, so that a model that does not ask still gets the note when it applies:

    optimum   an example expects an optimal cost (with the session prompt)
    timeout   an example of the draft timed out (with the results of write and edit)
    untested  the solution passes every example also without some constraint (when a draft is recorded)
    stuck     the node fails the same way attempt after attempt (when a draft is recorded)

Each is given once a session, as a reminder, and not at all once the model asked for the skill.

The skills are tiger/prompts/skills/NAME.md, with front matter:

    ---
    description: one line, what the skill is for and when it helps
    push: timeout            (optional)
    kind: the kind of problem, as a problem's text would say it  (optional: kind_of matches a problem to it)
    topics: [planning]       (optional: dumbo-asp's topics of templates for that kind)
    ---

A skill with a kind is a family of problems: tiger matches the text of a problem with the kinds (kind_of), and a plan
of such a problem sees that family's templates first (Workbench.plan, _step_brief).

A folder of prompts in TIGER_PROMPTS replaces them file by file (its skills/NAME.md); an empty file there leaves a
skill out (an ablation).
"""

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

from tiger import checks
from tiger.context import PROMPTS, PROMPTS_ENV
from tiger.node import Node

FOLDER = "skills"
OPTIMUM, TIMEOUT, UNTESTED, STUCK = "optimum", "timeout", "untested", "stuck"
WHY = {OPTIMUM: "The examples expect an optimal cost", TIMEOUT: "An example timed out",
       UNTESTED: "Some constraints are tested by no example", STUCK: "The node fails the same way again"}


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    text: str
    push: str = ""
    kind: str = ""  # the kind of problem it is for, in a problem's words: kind_of matches problems to it
    topics: tuple[str, ...] = ()  # dumbo-asp's topics of the templates for that kind


def _parse(name: str, source: str) -> Skill | None:
    if not source.strip():
        return None
    front, body = {}, source
    if source.startswith("---"):
        _, head, body = source.split("---", 2)
        try:
            front = yaml.safe_load(head) or {}
        except yaml.YAMLError as e:
            raise ValueError(f"the skill {name}: its front matter is not YAML ({e})") from e
    topics = front.get("topics") or ()
    return Skill(name, " ".join(str(front.get("description", "")).split()), body.strip(), str(front.get("push", "")),
                 " ".join(str(front.get("kind", "")).split()),
                 tuple(str(t) for t in ([topics] if isinstance(topics, str) else topics)))


def available() -> dict[str, Skill]:
    """The skills by name: tiger's, replaced (or left out, by an empty file) by those of TIGER_PROMPTS."""
    files = {f.stem: f for f in sorted((PROMPTS / FOLDER).glob("*.md"))}
    if folder := os.environ.get(PROMPTS_ENV, "").strip():
        files |= {f.stem: f for f in sorted((Path(folder) / FOLDER).glob("*.md"))}
    found = {name: _parse(name, f.read_text()) for name, f in sorted(files.items())}
    return {name: skill for name, skill in found.items() if skill}


DECOMPOSITION = "decomposition"  # the skill on splitting: not listed to a session that may not split


def listing(without: tuple[str, ...] = ()) -> str:
    """The skills, one line each, for the session prompt ('' when there are none), those named in without left
    out."""
    skills = {name: s for name, s in available().items() if name not in without}
    if not skills:
        return ""
    return ("## Skills\n\nNotes on ASP for kinds of problems: call `skill` with a name for the whole note, when the "
            "problem is of that kind or a result shows the issue.\n\n"
            + "\n".join(f"- {s.name}: {s.description}" for s in skills.values()) + "\n")


KIND_INSTRUCTION = "Instruct: Given the text of a problem, retrieve the kind of problem it is\nQuery: "
KIND_SIMILAR = 0.54  # a problem's text this similar to a kind (qwen3-embedding) may be of that kind...
KIND_MARGIN = 0.02  # ...when no other kind comes this close: a problem that fits two kinds alike is of neither
# Both calibrated on textbook problems that no benchmark has (tests/kinds_heldout.yaml, tests/kinds_calibration.py):
# 24 of 25 right, none wrong, for 0.53-0.55 and margins 0-0.04 (27 Dec, the clean-room skills); the middle taken.


def kind_of(problem: str) -> Skill | None:
    """The skill of the kind of problem the text is (its kind the most similar, clearly), or None: no kind close
    enough, two alike, or no semantic search."""
    from tiger import semantic
    kinds = [s for s in available().values() if s.kind]
    if not kinds or not problem.strip():
        return None
    scores = semantic.rank(problem, [s.kind for s in kinds], instruction=KIND_INSTRUCTION)
    if not scores:
        return None
    ranked = sorted(zip(scores, range(len(kinds))), reverse=True)
    best, i = ranked[0]
    if best < KIND_SIMILAR or (len(ranked) > 1 and best - ranked[1][0] < KIND_MARGIN):
        return None
    return kinds[i]


def text(name: str) -> str:
    """What the skill tool answers."""
    skills = available()
    if skill := skills.get(str(name).strip()):
        return skill.text
    return f"No skill named {name!r}. The skills: " + ", ".join(skills) + "."


def symptoms(node: Node, outcomes: list[checks.Outcome] | None = None) -> set[str]:
    """The symptoms tiger sees: in the node's examples (outcomes None) or in the draft's results."""
    if outcomes is None:
        found = set()
        for example in node.examples:
            try:
                if checks.spec_of(example).optimum is not None:
                    found.add(OPTIMUM)
            except (ValueError, OSError, yaml.YAMLError):  # a broken example is reported elsewhere
                pass
        return found
    return {TIMEOUT} if any(o.status == checks.TIMEOUT for o in outcomes) else set()


def pushed(seen: set[str], given: set[str]) -> list[str]:
    """The texts of the skills these symptoms call for, not given yet in the session (given is updated)."""
    found = []
    for skill in available().values():
        if skill.push in seen and skill.name not in given:
            given.add(skill.name)
            found.append(f"{WHY.get(skill.push, skill.push)}: the skill `{skill.name}` applies.\n\n{skill.text}")
    return found
