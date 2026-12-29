"""The texts an agent reads, with the templates or without them (TIGER_TEMPLATES=off: an arm of the experiment).

There is one text, so that the two arms differ in nothing else. What is about templates stands between two lines:

    <!-- with templates -->
    ...
    <!-- without templates -->      (optional: what is said instead)
    ...
    <!-- end -->
"""
import os

WITH, WITHOUT, END = "<!-- with templates -->", "<!-- without templates -->", "<!-- end -->"


class Templates:
    ENV = "TIGER_TEMPLATES"


def templates_on() -> bool:
    return os.environ.get(Templates.ENV, "").strip().lower() not in ("0", "off", "no", "false")


def shown(text: str, templates: bool | None = None) -> str:
    """text as the agent reads it: the marks taken out, and of what they mark the side that applies."""
    templates = templates_on() if templates is None else templates
    said, part = [], None
    for line in text.split("\n"):
        mark = line.strip()
        if mark == WITH and part is None:
            part = WITH
        elif mark == WITHOUT and part == WITH:
            part = WITHOUT
        elif mark == END and part is not None:
            part = None
        elif mark in (WITH, WITHOUT, END):
            raise ValueError(f"{mark} out of place")
        elif part is None or (part == WITH) == templates:
            said.append(line)
    if part is not None:
        raise ValueError(f"{part} without {END}")
    return "\n".join(said)
