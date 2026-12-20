"""The Textual screen (tiger/tui.py), run headless with a fake session: its blocks, which stay open, and the record
printed at the end."""

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console
from textual.widgets import Collapsible

from tiger import display as displays
from tiger.tui import TigerApp

ROOT = SimpleNamespace(parent=None, template_name="root", path=Path("/x/puzzle"))
PART = SimpleNamespace(parent=ROOT, template_name="@tiger/part", path=Path("/x/puzzle/sub/part"))


def session(display):  # noqa: D103
    display.session(ROOT, 0, "001-session.yaml")
    display.turn(1, 10)
    display.stream("thinking", "the cells first", 4, 1.0)
    display.answer({"thinking": "the cells first", "content": "I write the draft."})
    display.call("write", {"program": "cell(1..3).\n"})
    display.result("write", "The draft has 1 lines. 1 of 2 examples pass.\n- a: pass\n- b: fail")
    inner = displays.fork(display)  # a session beside others: its blocks inside this one
    inner.session(PART, 1, "001-session.yaml")
    inner.call("done", {"reason": "it passes"})
    inner.result("done", "Done.")
    inner.end(SimpleNamespace(ended="done", turns=1, reason="it passes"))
    display.call("edit", {"old_text": "3", "new_text": "4"})
    display.result("edit", "Edited. All 2 examples pass.\n<system-reminder>\ncall done\n</system-reminder>")
    display.end(SimpleNamespace(ended="done", turns=2, reason="all pass"))
    return "the report"


async def drive():
    app = TigerApp(session)
    async with app.run_test() as pilot:
        for _ in range(100):
            await pilot.pause(0.05)
            if app.finished:
                break
        titles = {b.title.split("  ")[0].split(" ·")[0]: (b.title, b.collapsed) for b in app.query(Collapsible)}
        await pilot.press("e")
        opened = all(not b.collapsed for b in app.query(Collapsible))
        await pilot.press("q")
    return app, titles, opened


def test_the_screen_shows_each_call_as_a_block_and_prints_the_record():
    app, titles, opened = asyncio.run(drive())
    assert app.outcome == "the report" and app.error is None
    write, edit = titles["● write 1 line"], titles["● edit 1 line → 1 line"]
    assert write[1] and not edit[1]  # the latest call stays open, the earlier ones fold
    assert edit[0].endswith("All 2 examples pass. ⚑")  # a reminder came with it
    assert "1 of 2 examples pass" in write[0]  # the first line of its result
    assert titles["session on @tiger/part"][1]  # a session beside, folded once it ended
    assert titles["✻ thought for 1s, 4 tokens"][1]  # the reasoning, folded
    assert "done after 2 turns" in titles["session on puzzle (the root)"][0] and opened
    out = io.StringIO()
    app.record(Console(file=out, width=100, color_system=None))
    text = out.getvalue()
    assert "╭ session on puzzle" in text and "● write" in text and "1 of 2 examples pass" in text
    assert "@tiger/part" in text and "╰ done" in text


def test_a_stop_reaches_the_session_as_at_the_terminal():
    import time

    def slow(display):
        display.session(ROOT, 0, "c.yaml")
        for _ in range(200):
            time.sleep(0.05)
        return "never"

    async def stop():
        app = TigerApp(slow)
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            await pilot.press("ctrl+c")
            for _ in range(60):
                await pilot.pause(0.05)
                if app.finished or not app.is_running:
                    break
        return app

    app = asyncio.run(stop())
    assert isinstance(app.error, KeyboardInterrupt)


def test_the_screen_ends_with_the_stats():
    def work(display):
        session(display)
        return SimpleNamespace(node=ROOT, ended="done", reason="all pass", tools={"write": 1, "edit": 1}, tried=[],
                               children=[], turns=2, seconds=60.0, examples=[])

    async def drive_to_end():
        app = TigerApp(work, about="solve · m")
        async with app.run_test() as pilot:
            for _ in range(100):
                await pilot.pause(0.05)
                if app.finished:
                    break
            await pilot.pause(0.1)
            header = str(app.query_one("#header").render())
            summary = app.query_one("#summary")
        return app, header, summary

    app, header, summary = asyncio.run(drive_to_end())
    assert "tiger solve · m" in header and "finished" in header and "2/2 examples pass" in header
    assert "1 turn ·" in header.replace("  ", " ") and "3 calls" in header  # the subproblem's call too and "4 tokens" in header
    assert app.summary is not None and not summary.has_class("failed")
