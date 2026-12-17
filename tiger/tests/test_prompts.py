"""The ASP shown to the model in the system prompt is right: every pattern and every fix grounds with clingo, and
every mistake shown as one is rejected by it."""

import re

import clingo
import pytest

from tiger.context import prompt_file

CODE = re.compile(r"`([^`]+)`")


def section(title: str) -> list[str]:
    text = prompt_file("system").read_text().split(f"# {title}\n", 1)[1].split("\n# ", 1)[0]
    return [line for line in text.splitlines() if "→" in line]


def grounds(program: str) -> str:
    """'' when program parses and grounds, else clingo's message."""
    said: list[str] = []
    try:
        control = clingo.Control(logger=lambda code, message: said.append(message))
        control.add("base", [], program)
        control.ground([("base", [])])
    except RuntimeError:
        return "\n".join(said) or "error"
    return ""


def statements(snippets: list[str]) -> list[str]:
    return [s for s in snippets if s.rstrip().endswith(".")]


@pytest.mark.parametrize("line", section("From the text to rules"))
def test_each_pattern_grounds(line):
    for code in statements(CODE.findall(line.split("→", 1)[1])):
        assert grounds(code) == "", code


@pytest.mark.parametrize("line", section("Mistakes clingo rejects, and their fix"))
def test_each_mistake_is_rejected_and_its_fix_grounds(line):
    wrong, right = line.split("→", 1)
    for code in statements(CODE.findall(right)):
        assert grounds(code) == "", code
    for code in statements(CODE.findall(wrong)):
        assert grounds(code) != "", code
