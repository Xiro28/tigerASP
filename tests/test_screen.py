"""The screen (screen.py) on the small problem of test_agent.py, with its scripted LLM: what it shows of a round, its panels,
the note of the user, the stop."""

import asyncio

import pytest
from rich.console import Console

import run
import screen
from agent import notes_text
from core.asp import run_limited
from support import panels, progress
from support.blocks import Item, Section
from tests.test_agent import BROKEN, RIGHT, WRONG, FakeLLM, folder, saved  # noqa: F401 - folder is a fixture

ENOUGH = 40  # seconds a round may take


def shown(folder, llm, use) -> screen.Screen:
    """A round on the screen, with no terminal; use(app, pilot) once it has ended."""
    run_limited("a.")  # as show() does, before Textual replaces stderr

    async def main():
        app = screen.Screen(lambda heard: run.execute(folder, "solve", llm, None, heard), folder, "test")
        handler = progress.to_queue(app.events)
        try:
            async with app.run_test(size=(130, 46)) as pilot:
                for _ in range(ENOUGH * 10):
                    if app.ended is not None or app._exception:
                        break
                    await pilot.pause(0.1)
                await use(app, pilot)
        finally:
            progress.stop(handler)
        return app
    return asyncio.run(main())


def test_the_screen_shows_the_round_and_its_panels(folder):  # noqa: F811
    async def use(app, pilot):
        assert app.outcome["status"] == "correct" and app.correct() and app.passing == "1/1 instances right"
        assert [s.state for s in app.query(Section)] == ["ANALYZE", "PLAN", "WRITE", "WRITE", "DIAGNOSE", "WRITE"]
        calls = [i.title.plain for i in app.query(".call")]
        assert calls[0] == "● cat(problem.md)" and "● plan(12 lines)" in calls and calls[-1].startswith("● encoding 3(")
        await pilot.press("e")
        assert all(i.opened for i in app.query(Item))
        await pilot.press("c")
        for key in ("x", "s", "p", "f", "m", "l", "t", "question_mark"):
            await pilot.press(key)
            await pilot.pause(0.1)
            assert isinstance(app.screen, panels.Panel) and app.screen.key == key
            await pilot.press(key)
            await pilot.pause(0.1)
            assert len(app.screen_stack) == 1 and app.focused is None  # the keys are the screen's again

    app = shown(folder, FakeLLM([BROKEN, WRONG, RIGHT]), use)
    console = Console(width=120, record=True, file=open("/dev/null", "w"))
    app.record(console)
    text = console.export_text()
    assert "▾ DIAGNOSE" in text and "encoding 2(a try)" in text and "correct, 1/1 instances right" in text and "Failed attempts" in text


class Noting(FakeLLM):
    """The user writes a note, or stops, while the first turn is asked."""

    def chat(self, messages, think=None, schema=None, most=0, until=None):
        if not self.calls:
            self.first()
        return super().chat(messages, think, schema, most, until)


def test_a_note_reaches_the_model_at_its_next_turn(folder):  # noqa: F811
    llm, notes = Noting(), []
    llm.first = lambda: notes.append("the edges are directed")

    def heard():
        found = notes[:]
        notes.clear()
        return found
    run.execute(folder, "solve", llm, None, heard)
    note = notes_text(["the edges are directed"])
    assert note not in llm.asked[0] and llm.asked[1] == note  # after the result of the first call
    assert note in saved(folder, 1)[1]["content"]  # the steps on the code start from the plan: they are told it too


def test_a_stop_comes_before_the_next_turn(folder):  # noqa: F811
    llm = Noting()

    async def nothing(app, pilot):
        pass
    apps = []
    real = screen.Screen.on_mount
    llm.first = lambda: setattr(apps[0], "stopping", 1)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(screen.Screen, "on_mount", lambda self: (apps.append(self), real(self))[1])
        app = shown(folder, llm, nothing)
    assert isinstance(app.error, KeyboardInterrupt) and llm.calls == 1
    assert not (folder.path / "running.json").exists()
    assert '"end"' in (folder.path / "history.jsonl").read_text()


@pytest.mark.parametrize("tool, args, line", [
    ("clingo", {"code": "a.\nb.", "path": "", "instance": "i1"}, "2 lines on i1"),
    ("clingo", {"code": "", "path": "notes/x.lp", "instance": ""}, "notes/x.lp"),
    ("grep", {"pattern": "edge", "path": "notes"}, '"edge" in notes'),
    ("echo", {"path": "notes/x.md", "text": "one"}, "notes/x.md, 1 line"),
    ("search_templates", {"keywords": "path, graph"}, "path, graph")])
def test_the_line_of_a_call(tool, args, line):
    assert screen.call_line(tool, args) == line


def test_how_a_call_came_back():
    assert screen.klass("status: SAT\nseconds: {}") == "plain"
    assert screen.klass("status: ERROR\nerror: line 1") == "bad" and screen.klass("error: no file") == "bad"
    assert screen.klass("written notes/x.md (3 characters)") == "good"


def test_the_whole_fields_stay_out_of_the_files(tmp_path):
    handler = progress.to_file(tmp_path / "p.jsonl")
    try:
        progress.step("tool", "clingo", whole={"args": {"code": "secret of the screen"}}, tool="clingo")
    finally:
        progress.stop(handler)
    assert "secret" not in (tmp_path / "p.jsonl").read_text()
