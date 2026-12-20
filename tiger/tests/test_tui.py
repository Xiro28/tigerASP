"""The Textual screen (tiger/tui.py), run headless with a fake session: a line per call that opens on a click, the
status line at the bottom, and the record printed at the end."""

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

from tiger import display as displays
from tiger.tui import Item, Session, TigerApp, diff_lines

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
        items = {i.title.plain: (i.plain(), i.collapsed) for i in app.query(Item)}
        sessions = {s.title_text.split("  ")[0]: (s.title, s.collapsed) for s in app.query(Session)}
        await pilot.press("e")
        opened = all(not i.collapsed for i in app.query(Item))
        await pilot.press("q")
    return app, items, sessions, opened


def test_the_screen_shows_each_call_as_a_block_and_prints_the_record():
    app, items, sessions, opened = asyncio.run(drive())
    assert app.outcome == "the report" and app.error is None
    write, edit = items["● write(1 line)"], items["● edit(1 line → 1 line)"]
    assert write[1] and edit[1]  # a line each, with its short form under it
    assert "⎿ The draft has 1 lines. 1 of 2 examples pass.  (+2 lines)" in write[0]
    assert "- 3" in edit[0] and "+ 4" in edit[0]  # an edit's change, as a diff
    assert "⎿ Edited. All 2 examples pass." in edit[0] and "⚑ 1 reminder" in edit[0]
    assert sessions["session on @tiger/part"][1]  # a session beside, folded once it ended
    assert items["✻ thought for 1s, 4 tokens"][1]  # the reasoning, folded
    assert "the cells first" not in items["✻ thought for 1s, 4 tokens"][0]
    assert "done after 2 turns" in sessions["session on puzzle (the root)"][0] and opened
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


def test_each_session_shows_what_it_does_now_at_its_end():
    import threading
    gate = threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.call("write", {"program": "a.\n"})
        inner = displays.fork(display)
        inner.session(PART, 1, "c.yaml")
        inner.stream("thinking", "the part first\n", 7, 1.0)
        display.stream("thinking", "the root waits\n", 5, 1.0)
        gate.wait(5)
        inner.end(SimpleNamespace(ended="done", turns=1, reason=""))
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test() as pilot:
            await pilot.pause(0.6)
            during = str(app.query_one("#status").render()) + " ".join(
                i.plain() for i in app.query(".streaming").results(Item))
            gate.set()
            for _ in range(60):
                await pilot.pause(0.05)
                if app.finished:
                    break
            await pilot.pause(0.3)
            after = str(app.query_one("#status").render())
        return during, after

    during, after = asyncio.run(look())
    assert "the part first" in during and "the root waits" in during  # each streams in its block
    assert "part: thinking" in during and "ended" in after


def test_a_call_shows_the_examples_it_checks():
    import threading
    gate = threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.call("edit", {"old_text": "a", "new_text": "b"})
        display.progress("start", "c1")
        display.progress("start", "c2")
        display.progress("done", "c1", SimpleNamespace(ok=True))
        gate.wait(5)
        display.result("edit", "Edited. 1 of 2 examples pass.")
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test() as pilot:
            await pilot.pause(0.6)
            text = str(app.query_one("#status").render())
            gate.set()
            await pilot.pause(0.3)
        return text

    text = asyncio.run(look())
    assert "edit…" in text and "1 checked" in text and "1 pass" in text and "running c2" in text


def test_an_edit_is_shown_as_a_diff():
    shown = [t.plain for t in diff_lines("a.\nb.\nc.\n", "a.\nB.\nc.\nd.\n")]
    assert shown == ["  a.", "- b.", "+ B.", "  c.", "+ d."]


def test_a_click_opens_a_call_whole():
    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.call("write", {"program": "\n".join(f"p({i})." for i in range(10))})
        display.result("write", "The draft has 10 lines.\n" + "\n".join(f"line {i}" for i in range(6)))
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def click():
        app = TigerApp(work)
        async with app.run_test(size=(120, 60)) as pilot:
            for _ in range(60):
                await pilot.pause(0.05)
                if app.finished:
                    break
            item = app.query_one(".call", Item)
            short = item.plain()
            await pilot.click(".call")
            await pilot.pause(0.1)
            whole = item.plain()
        return short, whole

    short, whole = asyncio.run(click())
    assert "p(3)." in short and "p(9)." not in short and "+6 lines" in short and "(+6 lines)" in short
    assert "p(9)." in whole and "line 5" in whole


def test_a_turn_waiting_says_what_it_waits_for():
    import threading
    gate, second = threading.Event(), threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.turn(1, 10, 0)
        display.stream("thinking", "x", 1, 0.1)
        display.answer({"thinking": "x"})
        display.call("check", {})
        display.result("check", "2 of 3 examples pass.")
        display.turn(2, 10, 38_000)
        second.set()
        gate.wait(5)
        display.stream("waiting", "the server failed (502): asking again in 10s, try 2 of 4", 0, 0.0)
        gate.clear()
        second.set()
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=2, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test() as pilot:
            second.wait(5)
            second.clear()
            await pilot.pause(0.4)
            reading = str(app.query_one("#status").render())
            gate.set()
            second.wait(5)
            await pilot.pause(0.4)
            failed = str(app.query_one("#status").render())
            gate.set()
        return reading, failed

    reading, failed = asyncio.run(look())
    assert "turn 2 of 10: reading ~38.0k tokens" in reading and "last turn: first token after" in reading
    assert "after check: 2 of 3 examples pass." in reading
    assert "the server failed (502)" in failed


def test_the_thinking_streams_in_its_block_and_folds_at_the_answer():
    import threading
    gate, streamed = threading.Event(), threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.turn(1, 10)
        display.stream("thinking", "first the cells\nthen the walls\n", 9, 3.0)
        streamed.set()
        gate.wait(5)
        display.answer({"thinking": "first the cells\nthen the walls", "content": "Writing it."})
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test() as pilot:
            streamed.wait(5)
            await pilot.pause(0.5)
            live = [(i.plain(), i.collapsed) for i in app.query(".thought").results(Item)]
            gate.set()
            for _ in range(60):
                await pilot.pause(0.05)
                if app.finished:
                    break
            done = [(i.plain(), i.collapsed) for i in app.query(".thought").results(Item)]
        return live, done

    live, done = asyncio.run(look())
    assert len(live) == 1 and "thinking…" in live[0][0] and "then the walls" in live[0][0] and not live[0][1]
    assert len(done) == 1 and "thought for 3s" in done[0][0] and "the walls" not in done[0][0] and done[0][1]


def test_selected_text_is_copied_not_a_stop():
    import threading
    gate = threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.call("edit", {"old_text": "a(1).", "new_text": "a(2)."})
        display.result("edit", "Edited. All 2 examples pass.")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def select_and_copy():
        app = TigerApp(work)
        copied = []
        app.copy_to_clipboard = copied.append
        async with app.run_test() as pilot:
            await pilot.pause(0.4)
            app.screen.text_select_all()  # as a drag of the mouse selects some
            await pilot.pause(0.1)
            await pilot.press("ctrl+c")
            await pilot.pause(0.1)
            stopping = app.stopping
            gate.set()
        return copied, stopping

    copied, stopping = asyncio.run(select_and_copy())
    assert copied and "+ a(2)." in copied[0] and "Edited. All 2 examples pass." in copied[0] and stopping == 0
