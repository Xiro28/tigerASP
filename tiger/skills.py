"""Skills: notes on ASP for kinds of problems (tiger/prompts/skills/NAME.md). The `skill` tool lists them, one line
each, and gives the whole text. One may name a symptom (`push`) that tiger detects itself; it is then given with the
results, once:

    optimum   an example expects an optimal cost
    timeout   an example timed out

Front matter: description (one line), push (optional), templates: only (a skill left out when templates are off). What a
text says of templates is marked (tiger/texts.py). A folder in TIGER_PROMPTS replaces skills file by file (its
skills/NAME.md); an empty file there leaves one out."""

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

from tiger import checks, texts
from tiger.context import PROMPTS, PROMPTS_ENV
from tiger.node import Node

FOLDER = "skills"
OPTIMUM, TIMEOUT = "optimum", "timeout"
WHY = {OPTIMUM: "The examples expect an optimal cost", TIMEOUT: "An example timed out"}


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    text: str
    push: str = ""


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
    if front.get("templates") == "only" and not texts.templates_on():
        return None
    return Skill(name, " ".join(str(front.get("description", "")).split()), texts.shown(body).strip(),
                 str(front.get("push", "")))


def available() -> dict[str, Skill]:
    """The skills by name: tiger's, replaced (or left out, by an empty file) by those of TIGER_PROMPTS."""
    files = {f.stem: f for f in sorted((PROMPTS / FOLDER).glob("*.md"))}
    if folder := os.environ.get(PROMPTS_ENV, "").strip():
        files |= {f.stem: f for f in sorted((Path(folder) / FOLDER).glob("*.md"))}
    found = {name: _parse(name, f.read_text()) for name, f in sorted(files.items())}
    return {name: skill for name, skill in found.items() if skill}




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
