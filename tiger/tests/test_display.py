"""What tiger shows while a session works (tiger.display)."""

import io
import shutil

from rich.console import Console

from tiger.display import Rich, call_line
from tiger.node import Node
from tiger.session import Session
from tiger.tests.test_cli import DEMO
from tiger.tests.test_session import GOOD, LOOSE, Tools


class Thinking(Tools):
    """A scripted model that streams a thought before each answer."""

    def turn(self, conversation, text, tools, progress=None, system=None):
        for i, word in enumerate("one successor per node, then a check".split()):
            progress("thinking", word + " ", i + 1, 1.0)
        message = super().turn(conversation, text, tools, progress, system)
        message["thinking"] = "one successor per node, then a check"
        return message


def shown(tmp_path, verbose):
    shutil.copytree(DEMO / "sub" / "guess", tmp_path / "guess",
                    ignore=shutil.ignore_patterns("attempts*", "conversations", "solution.lp"))
    model = Thinking([("write", {"program": LOOSE})],
                     [("edit", {"old_text": LOOSE.strip(), "new_text": GOOD.strip()})],
                     [("submit", {"reason": "it passes"}), ("done", {"reason": "all examples pass"})])
    console = Console(file=io.StringIO(), width=100, record=True)
    with Rich(console, verbose):
        pass  # the live part works in a terminal; the lines printed are what stays
    display = Rich(console, verbose)
    Session(model, display=display, turns=5).run(Node(tmp_path / "guess"))
    return console.export_text()


def test_a_session_as_it_shows(tmp_path):
    out = shown(tmp_path, verbose=False)
    lines = out.splitlines()
    assert lines[0].startswith("╭ session on guess (the root)") and lines[-1].startswith("╰ done after 3 turns")
    assert "✻ thought for 1s, 7 tokens" in out and "one successor per node, then" not in out  # the thought: one line
    assert "● write  1 line" in out and "● edit  1 line → 2 lines" in out and "● done  all examples pass" in out
    assert "  ⎿ The draft has" in out and "⚑ The node passes all its examples" in out
    assert "<system-reminder>" not in out and all(len(line) <= 100 for line in lines)


def test_verbose_shows_the_thought_and_the_program(tmp_path):
    out = shown(tmp_path, verbose=True)
    assert "  one successor per node, then a check" in out and GOOD.strip().splitlines()[0] in out


def test_call_lines():
    assert call_line("run", {"input": "forced", "show": "cycle", "rules": ":- a.\n:- b.", "draft": "false"}) \
        == "run  forced show cycle + 2 lines rules alone"
    assert call_line("add_examples", {"examples": [{"name": "a"}, {"name": "b"}]}) == "add_examples  a, b"
    assert call_line("decompose", {"subproblems": [{"name": "x"}], "split_program": True}) \
        == "decompose  x (split of the program)"
    assert call_line("read", {}) == "read" and call_line("todo", {"items": "oops"}) == "todo"


def test_the_box_says_what_the_model_does_now():
    from pathlib import Path
    console = Console(file=io.StringIO(), width=80, record=True)
    display = Rich(console, quiet=True)  # tiger bench: nothing printed, only the box
    display.session(Node(Path("tiger/demo/hamiltonian")), 0, "conversations/001-session.yaml")
    display.turn(1, 40)
    display.result("write", "The draft has 5 lines. 1 of 2 examples pass.\n- forced: fail")
    display.turn(2, 40, 14210)
    assert console.export_text() == ""

    def box():
        console.print(display._live())
        return console.export_text()

    reading = box()
    assert "the model reads a conversation of ~14210 tokens" in reading
    assert "write: The draft has 5 lines. 1 of 2 examples pass." in reading and "waiting for the model" in reading
    display.stream("thinking", "one edge into each node", 3, 2.0)
    assert "─ thinking ─" in box() and "one edge into each node" in box()
    display.stream("text", "I'll add the constraint.", 9, 3.0)
    assert "─ writing ─" in box() and "writing · 9 tokens · 3s" in box()
    display.answer({"content": "I'll add the constraint."})
    assert display.thinking == [] and display.text == []  # the box is cleared with the answer
