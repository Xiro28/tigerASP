"""The Textual screen (tiger/tui.py), run headless with a fake session: a line per call that opens on a click, the
status line at the bottom, and the record printed at the end."""

import re
import asyncio
import time
import io
from pathlib import Path
from types import SimpleNamespace

from rich.console import Console

from tiger import display as displays
from tiger.tui import REASONING_VERBS, Item, Session, TextualDisplay, TigerApp, diff_lines

def bottom(app) -> str:
    """What the bar at the bottom shows, and the blocks of the answers coming (the wait, the thinking)."""
    return getattr(app, "bar_text", "") + "\n" + " ".join(i.plain() for i in app.query(".streaming").results(Item))


async def until(pilot, event, seconds: float = 5.0) -> None:
    """Wait for the session's thread without blocking the screen's loop (which the thread waits on)."""
    for _ in range(int(seconds / 0.02)):
        if event.is_set():
            return
        await pilot.pause(0.02)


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
    assert sessions["Session on @tiger/part"][1]  # a session beside, folded once it ended
    assert items["✻ thought for 1s, 4 tokens · 1 line"][1]  # the reasoning, folded
    assert "the cells first" not in items["✻ thought for 1s, 4 tokens · 1 line"][0]
    assert "done after 2 turns" in sessions["Session on puzzle (the root)"][0] and opened
    out = io.StringIO()
    app.record(Console(file=out, width=100, color_system=None))
    text = out.getvalue()
    assert "╭ session on puzzle" in text and "● write" in text and "1 of 2 examples pass" in text
    assert "@tiger/part" in text and "╰ done" in text


def _turns(display, count=60):
    """A session of short turns that stops, as tiger's, before a turn when the user asked to."""
    display.session(ROOT, 0, "c.yaml")
    for _ in range(count):
        if display.stop_wanted():
            raise KeyboardInterrupt
        time.sleep(0.05)
    return "finished"


def _stop(keys, work=_turns):
    async def stop():
        app = TigerApp(work)
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            for key in keys:
                await pilot.press(key)
                await pilot.pause(0.05)
            for _ in range(120):
                await pilot.pause(0.05)
                if app.finished or not app.is_running:
                    break
        return app
    return asyncio.run(stop())


def test_a_stop_reaches_the_session_before_its_next_turn():
    app = _stop(["ctrl+c"])
    assert isinstance(app.error, KeyboardInterrupt)


def test_a_stop_asked_is_undone_with_esc():
    def slow_turns(display):  # turns of 0.5s: esc comes before the next one
        display.session(ROOT, 0, "c.yaml")
        for _ in range(6):
            time.sleep(0.5)
            if display.stop_wanted():
                raise KeyboardInterrupt
        return "finished"
    app = _stop(["ctrl+c", "escape"], slow_turns)
    assert app.error is None and app.outcome == "finished"


def test_a_second_ctrl_c_stops_at_once():
    def slow(display):  # never at a turn's start: only the interrupt stops it
        display.session(ROOT, 0, "c.yaml")
        for _ in range(200):
            time.sleep(0.05)
        return "never"
    app = _stop(["ctrl+c", "ctrl+c"], slow)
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
            header = app.bar_text
            summary = app.query_one("#summary")
        return app, header, summary

    app, header, summary = asyncio.run(drive_to_end())
    assert "tiger solve · m" in header and "finished" in header and "2/2 examples pass" in header
    assert " turn " not in header.split("  ")[0] and "3 calls" in header  # the subproblem's call too and "4 tokens" in header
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
            during = bottom(app)
            gate.set()
            for _ in range(60):
                await pilot.pause(0.05)
                if app.finished:
                    break
            await pilot.pause(0.3)
            after = bottom(app)
        return during, after

    during, after = asyncio.run(look())
    assert "the part first" in during and "the root waits" in during  # each streams in its block
    assert "+1 subproblem" in during and "q leaves" in after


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
            text = bottom(app) + app.query_one(".call", Item).plain()
            gate.set()
            await pilot.pause(0.3)
        return text

    text = asyncio.run(look())
    assert "edit" in text and "1 checked" in text and "1 pass" in text and "running c2" in text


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


def test_a_call_running_opens_whole_on_a_click():
    import threading
    gate = threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.turn(1, 10, 0)
        display.call("edit", {"old_text": "a.", "new_text": "\n".join(f"p({i})." for i in range(30))})
        gate.wait(10)  # the edit checks the examples: no result yet

    async def click():
        app = TigerApp(work)
        async with app.run_test(size=(120, 60)) as pilot:
            await pilot.pause(0.3)
            item = app.query_one(".call", Item)
            short = item.plain()
            await pilot.click(item, offset=(3, 0))
            await pilot.pause(0.3)
            whole = item.plain()
            gate.set()
        return short, whole

    short, whole = asyncio.run(click())
    assert "p(29)." not in short and "p(29)." in whole  # the whole edit, while it runs


def test_a_resumed_session_says_so_however_it_ended():
    assert [displays.resumed_title(w) for w in ("", "stopped", "done", "ask", "chat ", "chat done")] == [
        "session", "session resumed", "session resumed", "session resumed", "chat", "chat resumed"]


def test_a_double_click_selects_a_word_and_a_triple_click_a_line():
    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.call("write", {"program": "cell(1..3).\nvalue(X) :- cell(X)."})
        display.result("write", "The draft has 2 lines. 1 of 2 examples pass.\n- a: pass\n- b: fail")
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def click():
        app = TigerApp(work)
        async with app.run_test(size=(120, 40)) as pilot:
            for _ in range(60):
                await pilot.pause(0.05)
                if app.finished:
                    break
            item = app.query_one(".call", Item)
            folded = item.collapsed
            line = item.content().plain.split("\n")[0]
            at = line.index("write") + 2  # in the call's name
            await pilot.click(item, offset=(at, 0), times=2)
            await pilot.pause(0.2)
            word, still = app.screen.get_selected_text(), item.collapsed
            await pilot.click(item, offset=(at, 0), times=3)
            await pilot.pause(0.2)
            whole = app.screen.get_selected_text()
        return folded, word, still, whole, line

    folded, word, still, whole, line = asyncio.run(click())
    assert word == "write" and still == folded  # a double click selects, and neither opens nor folds
    assert whole == line.rstrip() and "write" in whole and len(whole) > len(word)


def test_a_drag_after_a_double_click_selects_words_after_a_triple_click_lines():
    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.call("write", {"program": "cell(1..3)."})
        display.result("write", "The draft has 1 lines. 1 of 2 examples pass.\n- alpha: pass\n- beta: fail")
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def drag():
        app = TigerApp(work)
        async with app.run_test(size=(120, 40)) as pilot:
            for _ in range(60):
                await pilot.pause(0.05)
                if app.finished:
                    break
            item = app.query_one(".call", Item)
            item.collapsed = False
            await pilot.pause(0.1)
            lines = item.content().plain.split("\n")
            y = next(i for i, l in enumerate(lines) if "The draft" in l)
            x0, x1 = lines[y].index("draft") + 1, lines[y + 1].index("alpha") + 2  # inside a word on each line
            got = []
            for times in (1, 2):  # a double click, then a triple click, each held and dragged
                await pilot.click(item, offset=(x0, y), times=times)
                await pilot.mouse_down(item, offset=(x0, y))
                await pilot.hover(item, offset=(x1, y + 1))
                await pilot.mouse_up(item, offset=(x1, y + 1))
                await pilot.pause(0.2)
                got.append(app.screen.get_selected_text())
                app.screen.clear_selection()
                await pilot.pause(0.6)  # the chain ends
        return got, lines, y

    (words, whole), lines, y = asyncio.run(drag())
    assert words.startswith("draft has 1 lines.") and words.endswith("alpha"), words
    assert whole.startswith(lines[y].strip()) and whole.endswith("alpha: pass"), whole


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
        async with app.run_test(size=(200, 40)) as pilot:
            await until(pilot, second)
            second.clear()
            await pilot.pause(0.4)
            reading = bottom(app)
            gate.set()
            await until(pilot, second)
            await pilot.pause(0.4)
            failed = bottom(app)
            gate.set()
        return reading, failed

    reading, failed = asyncio.run(look())
    assert "turn 2 of 10: reading ~38.0k tokens" in reading and "last turn: first token after" in reading
    assert "after check" in reading  # what the model was last sent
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
            await until(pilot, streamed)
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
    verb = next(v for v in REASONING_VERBS if f"{v}…" in live[0][0])  # the reasoning's line: a verb of the turn
    assert len(live) == 1 and verb and "then the walls" in live[0][0]  # its last lines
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
        app.copier.copy = lambda app_, text: copied.append(text) or ["the clipboard"]  # not the user's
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


def test_a_running_call_is_animated_in_its_line():
    import threading
    gate, started = threading.Event(), threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.call("check", {})
        display.progress("start", "c1")
        display.progress("start", "c9")
        display.progress("done", "c1", SimpleNamespace(ok=True))
        started.set()
        gate.wait(5)
        display.result("check", "1 of 2 examples pass.")
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test() as pilot:
            await until(pilot, started)
            await pilot.pause(0.6)
            first = app.query_one(".call", Item).plain()
            await pilot.pause(0.5)
            second = app.query_one(".call", Item).plain()
            gate.set()
            for _ in range(60):
                await pilot.pause(0.05)
                if app.finished:
                    break
            await pilot.pause(0.3)
            last = app.query_one(".call", Item).plain()
        return first, second, last

    first, second, last = asyncio.run(look())
    assert first != second and "check" in first and "1 pass" in first and "running c9" in first  # it moves
    assert last.startswith("● check") and "⎿ 1 of 2 examples pass." in last and "running" not in last


def test_a_thought_streaming_opens_whole_on_a_click():
    import threading
    gate, streamed = threading.Event(), threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.turn(1, 10)
        display.stream("thinking", "".join(f"line {i}\n" for i in range(30)), 90, 5.0)
        streamed.set()
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(100, 80)) as pilot:
            await until(pilot, streamed)
            await pilot.pause(0.5)
            end = app.query_one(".streaming", Item).plain()
            await pilot.click(".streaming")
            await pilot.pause(0.5)
            whole = app.query_one(".streaming", Item).plain()
            gate.set()
        return end, whole

    end, whole = asyncio.run(look())
    import re
    assert "line 29" in end and not re.search(r"\bline 0\b", end)  # its last lines
    assert re.search(r"\bline 0\b", whole) and "line 29" in whole  # opened: all of it so far


def test_scrolled_up_the_screen_stays_and_counts_the_new_blocks():
    import threading
    gate, filled, more = threading.Event(), threading.Event(), threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        for i in range(30):
            display.call("check", {})
            display.result("check", f"{i} of 30 examples pass.")
        filled.set()
        more.wait(5)
        for i in range(3):
            display.note(f"new {i}")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(100, 30)) as pilot:
            await until(pilot, filled)
            await pilot.pause(0.5)
            log = app.query_one("#log")
            at_end = log.scroll_y >= log.max_scroll_y - 1
            log.scroll_to(y=0, animate=False)
            await pilot.pause(0.3)
            more.set()
            await pilot.pause(1.0)
            stayed, jump = log.scroll_y, app.query_one("#jump")
            shown, said = app.query_one("#jumprow").has_class("shown"), str(jump.render())
            await pilot.press("ctrl+end")
            await pilot.pause(0.5)
            back = log.scroll_y >= log.max_scroll_y - 1 and not app.query_one("#jumprow").has_class("shown")
            gate.set()
        return at_end, stayed, shown, said, back

    at_end, stayed, shown, said, back = asyncio.run(look())
    assert at_end and stayed == 0 and shown and "3 new below" in said and back


def test_the_wait_is_estimated_from_the_reading_speed_of_the_last_turns():
    from tiger.tui import TextualDisplay
    app = TigerApp(lambda display: None)
    d = TextualDisplay(app, None, False)
    d._ui = lambda *a: None  # no screen: the arithmetic only
    d.turn(1, 10, 0)
    d.first_token, d.waiting = 2.0, False
    d.answer({})
    d.result("check", "x" * 3500)  # ~1000 new tokens to read
    d.turn(2, 10, 10_000)
    d.first_token, d.tokens = 2.0, 100
    d.answer({})
    d.result("check", "x" * 7000)  # ~2000
    d.turn(3, 10, 12_100)  # the last turn read 12100 - 100 - 10000 = 2000 tokens in 2s: 1000 per second
    assert d.new_tokens == 2000 and round(d.expected_wait()) == 2
    assert "of ~2s: ~2.0k new tokens" in d.wait_line().plain


def test_a_folded_session_running_moves():
    import threading
    gate, started = threading.Event(), threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        inner = displays.fork(display)
        inner.session(PART, 1, "c.yaml")
        started.set()
        gate.wait(5)
        inner.end(SimpleNamespace(ended="done", turns=1, reason=""))
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test() as pilot:
            await until(pilot, started)
            await pilot.pause(0.3)
            part = [s for s in app.query(Session) if "@tiger/part" in s.title_text][0]
            part.collapsed = True
            await pilot.pause(0.5)
            first = str(part.heading.render())
            await pilot.pause(0.5)
            second = str(part.heading.render())
            gate.set()
        return first, second

    first, second = asyncio.run(look())
    assert "running" in first and first != second  # its spinner turns


def test_the_chat_on_the_screen_reads_the_box_and_shows_commands():
    heard = []

    def work(display):
        display.session(ROOT, 0, "c.yaml", "chat")
        while (said := display.app.listen()) is not None:
            heard.append(said)
            display.answer({"content": f"you said {said}"})
        display.end(SimpleNamespace(ended="stopped", turns=1, reason=""))
        return "report"

    def commands(said):
        return ("show", "\x1b[32m3 of 3 pass\x1b[0m") if said == "/check" else ("unknown", "unknown command")

    async def look():
        app = TigerApp(work, commands=commands)
        async with app.run_test() as pilot:
            for _ in range(50):
                if app.listening:
                    break
                await pilot.pause(0.05)
            await pilot.press(*"hello", "enter")
            await pilot.pause(0.3)
            await pilot.press(*"/check", "enter")
            await pilot.pause(0.5)
            text = " ".join(w.plain() if isinstance(w, Item) else str(w.render()) for w in app.query(".said"))
            await pilot.press(*"/exit", "enter")
            await pilot.pause(0.5)
        return text, app.outcome

    text, outcome = asyncio.run(look())
    assert heard == ["hello"] and "hello" in text and "3 of 3 pass" in text and outcome == "report"


def test_a_chat_prepared_says_it_is_ready_not_preparing():
    def work(display):
        display.session(ROOT, 0, "c.yaml", "chat ")
        display.preparing("preparing the session: checking the draft on the examples")
        while display.app.listen() is not None:
            pass
        display.end(SimpleNamespace(ended="stopped", turns=0, reason=""))
        return "report"

    async def look():
        app = TigerApp(work, commands=lambda said: ("show", ""))
        async with app.run_test() as pilot:
            for _ in range(50):
                if app.listening:
                    break
                await pilot.pause(0.05)
            await pilot.pause(0.5)  # the screen's timer: the block redrawn
            shown = " ".join(i.plain() for i in app.query(".streaming").results(Item))
            await pilot.press(*"/exit", "enter")
            await pilot.pause(0.3)
        return shown

    shown = asyncio.run(look())
    assert "ready" in shown and "waits for your message" in shown and "preparing" not in shown


def test_solve_has_a_box_whose_messages_reach_the_session():
    import threading
    got, gate = [], threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.call("write", {"program": "a."})
        display.result("write", "The draft has 1 line.\n- a: pass")
        for _ in range(200):
            if said := display.heard():
                got.extend(said)
                break
            time.sleep(0.02)
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work, messages=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.4)
            unfocused = app.focused is None
            await pilot.press("e")  # a key of the screen, not typed in the box
            await pilot.pause(0.1)
            opened = not app.query_one(".call", Item).collapsed
            await pilot.click("#say")
            await pilot.press(*"use rows", "enter")
            await pilot.pause(0.5)
            shown = " ".join(w.plain() if isinstance(w, Item) else str(w.render()) for w in app.query(".said"))
            after = app.focused is None
            gate.set()
            await pilot.pause(0.2)
        return unfocused, opened, shown, after

    unfocused, opened, shown, after = asyncio.run(look())
    assert unfocused and opened and after
    assert got == ["use rows"] and "use rows" in shown and "next turn" in shown


def test_the_box_takes_several_lines_and_btw_notes_in_a_chat():
    import threading
    heard, gate, working = [], threading.Event(), threading.Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml", "chat ")
        said = display.app.listen()  # the first message: then the model works until the gate opens
        heard.append(("message", said))
        working.set()
        gate.wait(5)
        heard.append(("notes", display.heard()))
        while (said := display.app.listen()) is not None:
            heard.append(("message", said))
        display.end(SimpleNamespace(ended="stopped", turns=1, reason=""))
        return "report"

    async def look():
        app = TigerApp(work, commands=lambda said: ("show", ""))
        async with app.run_test(size=(120, 40)) as pilot:
            for _ in range(50):
                if app.listening:
                    break
                await pilot.pause(0.05)
            await pilot.press(*"first line", "alt+enter", *"second", "ctrl+j", *"third\\", "enter")
            for _ in range(50):
                if working.is_set():
                    break
                await pilot.pause(0.05)
            await pilot.click("#say")
            await pilot.press(*"/btw count per row", "enter")
            await pilot.pause(0.3)
            gate.set()
            await pilot.pause(0.3)
            await pilot.press(*"/exit", "enter")
            await pilot.pause(0.5)
        return app

    asyncio.run(look())
    assert heard[0] == ("message", "first line\nsecond\nthird\\")  # a \\ at the end stays as it is
    assert heard[1] == ("notes", ["count per row"])  # read with the next turn, not a message of the chat


def test_the_solve_box_takes_btw_and_plain_notes_not_commands():
    import threading
    gate = threading.Event()
    notes = []

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        gate.wait(5)
        notes.extend(display.heard())
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work, messages=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.3)
            for text in ("/btw rows first", "then columns", "/check"):
                await pilot.click("#say")
                await pilot.press(*text, "enter")
                await pilot.pause(0.1)
            gate.set()
            await pilot.pause(0.3)

    asyncio.run(look())
    assert notes == ["rows first", "then columns"]


def test_alt_enter_is_a_key_of_its_own_in_any_terminal():
    from textual import events
    from textual._xterm_parser import XTermParser

    def keys(data):
        parser = XTermParser()
        return [e.key for e in [*parser.feed(data), *parser.feed("")] if isinstance(e, events.Key)]

    assert keys("\x1b\r") == ["alt+enter"]  # escape then a carriage return, as a terminal without kitty's protocol
    assert keys("\r") == ["enter"] and keys("\x1b") == ["escape"] and keys("\x1ba") == ["alt+a"]


def _waiting_chat(heard):
    """A chat whose turns wait for ever (as on a server reading the prompt), and stop as the session does."""
    import asyncio as aio

    def work(display):
        async def session():
            display.session(ROOT, 0, "c.yaml", "chat")
            while (said := display.app.listen()) is not None:
                heard.append(said)
                try:
                    display.turn(1, 10, 0)
                    await aio.sleep(3600)
                except aio.CancelledError:
                    aio.current_task().uncancel()
                    heard.append("stopped")
            display.end(SimpleNamespace(ended="stopped", turns=1, reason=""))
            return "report"
        return aio.run(session())
    return work


def test_in_a_chat_ctrl_c_stops_the_waiting_turn_and_twice_leaves():
    heard = []

    async def look():
        app = TigerApp(_waiting_chat(heard), commands=lambda said: ("show", ""))
        async with app.run_test() as pilot:
            for _ in range(50):
                if app.listening:
                    break
                await pilot.pause(0.05)
            await pilot.press(*"go", "enter")
            await pilot.pause(0.3)
            await pilot.press("ctrl+c")  # the turn: stopped at once, though it waits
            await pilot.pause(0.3)
            stopped = "stopped" in heard and app.listening
            await pilot.press("ctrl+c")
            await pilot.pause(0.1)
            await pilot.press("ctrl+c")  # twice in a row: leaves
            await pilot.pause(0.5)
        return stopped, app.outcome

    stopped, outcome = asyncio.run(look())
    assert stopped and outcome == "report"


def test_in_a_chat_exit_while_the_model_works_leaves_at_once():
    heard = []

    async def look():
        app = TigerApp(_waiting_chat(heard), commands=lambda said: ("show", ""))
        async with app.run_test() as pilot:
            for _ in range(50):
                if app.listening:
                    break
                await pilot.pause(0.05)
            await pilot.press(*"go", "enter")
            await pilot.pause(0.3)
            started = time.monotonic()
            await pilot.press(*"/exit", "enter")
            for _ in range(40):
                if app.finished:
                    break
                await pilot.pause(0.05)
            return time.monotonic() - started, app.outcome

    seconds, outcome = asyncio.run(look())
    assert seconds < 1.5 and outcome == "report"


def test_the_tokens_open_a_panel_of_where_they_went():
    from tiger.tui import TokensPanel
    gate = __import__("threading").Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.turn(1, 10, 5000)
        for i in range(30):
            display.stream("thinking", "x", i + 1, 1.0)
        for i in range(5):
            display.stream("text", "y", 31 + i, 1.5)
        display.answer({"content": "yyyyy", "tokens": 75})  # the server's count: 40 more, the calls' arguments
        display.call("edit", {"old_text": "a" * 30, "new_text": "b" * 30})
        display.call("run", {"input": "c1"})
        display.result("edit", "Edited.")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause(0.5)
            record = app.token_turns[0]
            split = (record.thinking, record.text, record.tools())
            where = app.bar_text.index("token")
            start = app.bar_text.rfind("· ", 0, where) + 2
            await pilot.click("#header", offset=(start + 1, 0))
            await pilot.pause(0.3)
            opened = isinstance(app.screen, TokensPanel)
            from rich.console import Console
            console = Console(width=120, record=True, file=io.StringIO())
            console.print(app.screen.render_panel()) if opened else None
            await pilot.press("escape")
            await pilot.pause(0.1)
            closed = not isinstance(app.screen, TokensPanel)
            gate.set()
        return split, opened, console.export_text(), closed

    split, opened, panel, closed = asyncio.run(look())
    thinking, text, tools = split
    assert thinking == 30 and text == 5 and set(tools) == {"edit", "run"} and tools["edit"] > tools["run"]
    assert opened and closed and "thinking" in panel and "edit" in panel and "By session" in panel


def test_help_opens_a_panel_one_line_per_key():
    from tiger.tui import HELP, HelpPanel

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.end(SimpleNamespace(ended="done", turns=0, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause(0.3)
            header = app.query_one("#header")
            await pilot.click("#header", offset=(header.content_region.width - 3, 0))  # "? help", at the right
            await pilot.pause(0.2)
            clicked = isinstance(app.screen, HelpPanel)
            console = Console(width=100, record=True, file=io.StringIO())
            console.print(app.screen.render_panel()) if clicked else None
            await pilot.click(offset=(1, 1))
            await pilot.pause(0.1)
            closed = not isinstance(app.screen, HelpPanel)
            await pilot.press("question_mark")
            await pilot.pause(0.1)
            pressed = isinstance(app.screen, HelpPanel)
        return clicked, console.export_text(), closed, pressed

    clicked, panel, closed, pressed = asyncio.run(look())
    assert clicked and closed and pressed
    lines = panel.splitlines()
    for keys, what in (row for row in HELP if row):  # each key on a line of its own, with what it does
        assert any(line.strip().startswith(keys) and what[:30].lower() in line.lower() for line in lines), keys


def test_the_examples_open_a_panel_of_their_state():
    from tiger import checks
    from tiger.tui import ExamplesPanel
    gate = __import__("threading").Event()
    node = SimpleNamespace(path=Path("p"), template_name="p", parent=None, name="p", examples=[1, 2])

    def work(display):
        display.session(node, 0, "c.yaml")
        display.call("check", {})
        display.progress("done", "c1", checks.Outcome("c1", checks.PASS, seconds=0.2))
        display.progress("done", "c2", checks.Outcome("c2", "fail", "1 answer set, expected none",
                                                      details=["found: a(1)"], seconds=0.4))
        display.result("check", "1 of 2 examples pass.")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause(0.5)
            where = app.bar_text.index(app.passing)
            await pilot.click("#header", offset=(where + 1, 0))
            await pilot.pause(0.3)
            opened = isinstance(app.screen, ExamplesPanel)
            console = Console(width=130, record=True, file=io.StringIO())
            console.print(app.screen.render_panel()) if opened else None
            gate.set()
        return opened, console.export_text()

    opened, panel = asyncio.run(look())
    assert opened and "1/2 pass" in panel and "expected none" in panel and "found: a(1)" in panel
    assert panel.index("c2") < panel.index("c1")  # failures first


def test_a_session_that_opens_on_a_draft_shows_its_examples_before_any_call():
    from tiger import checks
    gate = __import__("threading").Event()
    node = SimpleNamespace(path=Path("p"), template_name="p", parent=None, name="p", examples=[1, 2])

    def work(display):
        display.session(node, 0, "c.yaml", "resumed")
        display.examples(node, [checks.Outcome("c1", checks.PASS, seconds=0.2),
                                checks.Outcome("c2", "fail", "no answer set", seconds=0.3)])
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause(0.5)
            bar, seen = app.bar_text, dict(app.examples_seen.get("p", {}))
            gate.set()
        return bar, seen

    bar, seen = asyncio.run(look())
    assert "1/2 examples pass" in bar and set(seen) == {"c1", "c2"}


def test_esc_leaves_the_box_so_that_the_keys_work_and_enter_goes_back():
    from tiger.tui import HelpPanel, Prompt
    gate = __import__("threading").Event()
    node = SimpleNamespace(path=Path("p"), template_name="p", parent=None, name="p", examples=[1])

    def work(display):
        display.session(node, 0, "c.yaml")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work, messages=True)
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause(0.3)
            box = app.query_one("#say", Prompt)
            box.focus()
            await pilot.press("escape")
            out = app.focused is None
            await pilot.press("question_mark")
            await pilot.pause(0.2)
            helped = isinstance(app.screen, HelpPanel)
            await pilot.press("escape")
            await pilot.pause(0.1)
            still_out = app.focused is None  # a panel closed: the box stays left
            await pilot.press("enter")
            await pilot.pause(0.1)
            back = app.focused is box
            gate.set()
        return out, helped, still_out, back

    assert asyncio.run(look()) == (True, True, True, True)


def test_the_step_in_the_bar_opens_the_plan():
    from tiger.tui import PlanPanel
    gate = __import__("threading").Event()
    node = SimpleNamespace(path=Path("p"), template_name="p", parent=None, name="p", examples=[1])
    parts = [{"name": "moves", "does": "one move per step", "defines": ["move/2"], "template": "none"},
             {"name": "goal", "does": "the goal at the end", "defines": [], "template": "@dumbo/goal at horizon"}]

    def work(display):
        display.session(node, 0, "c.yaml")
        display.call("plan", {"parts": parts})
        display.result("plan", "Planned: one program, written in 2 steps.\n\nStep 1 of 2: moves. One move per step.")
        display.call("next_step", {})
        display.result("next_step", "Step 1 done.\n\nStep 2 of 2: goal. The goal at the end.")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(160, 30)) as pilot:
            await pilot.pause(0.5)
            bar = app.bar_text
            await pilot.press("p")
            await pilot.pause(0.3)
            opened = isinstance(app.screen, PlanPanel)
            console = Console(width=130, record=True, file=io.StringIO())
            console.print(app.screen.render_panel()) if opened else None
            gate.set()
        return opened, console.export_text(), bar

    opened, panel, bar = asyncio.run(look())
    assert "step 2/2: goal" in bar
    assert opened and re.search(r"✓\s+1\. moves", panel) and re.search(r"▸\s+2\. goal", panel)
    assert "@dumbo/goal at horizon" in panel and "not applied yet" in panel


def test_the_examples_panel_shows_the_solution_and_on_p_the_draft(tmp_path):
    from tiger import checks
    from tiger.node import SOLUTION, init
    from tiger.tools import DRAFT
    from tiger.tui import ExamplesPanel
    node = init(tmp_path, "p", ["x/1"], ["a/1"])
    (tmp_path / SOLUTION).write_text("a(1).\n")
    (tmp_path / DRAFT).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / DRAFT).write_text("a(1).\nb(2).\n")
    seen = {"p": {"c1": (checks.Outcome("c1", checks.PASS, seconds=0.1), 0.0, "edit")}}
    panel = ExamplesPanel(seen, {"p": node})
    which, code = panel.render_program()
    assert "The solution" in which.plain and code == "a(1).\n"
    panel.draft = True
    which, code = panel.render_program()
    assert "The draft" in which.plain and "b(2)." in code
    (tmp_path / DRAFT).write_text("a(1).\n")
    assert "the same as the solution" in panel.render_program()[0].plain


def test_each_kind_of_work_moves_its_own_way_and_rests_on_its_symbol():
    from tiger.tui import SPINNERS, spinner
    assert len({frames for frames in SPINNERS.values()}) == len(SPINNERS)  # no two alike
    assert "✻" in SPINNERS["thinking"] and "●" in SPINNERS["writing"]  # at rest: ✻ thought, ● text
    assert {spinner("call", f) for f in range(4)} == set("◐◓◑◒")


def test_a_second_ctrl_c_ends_a_wait_on_the_server_at_once():
    import asyncio as aio

    def waiting(display):  # a session waiting on the server: no Python runs in its thread to take an interrupt
        async def session():
            display.session(ROOT, 0, "c.yaml")
            display.turn(1, 10, 0)
            await aio.sleep(3600)
        return aio.run(session())

    async def stop():
        app = TigerApp(waiting)
        async with app.run_test() as pilot:
            await pilot.pause(0.3)
            await pilot.press("ctrl+c")
            await pilot.pause(0.05)
            await pilot.press("ctrl+c")
            started = time.monotonic()
            for _ in range(40):
                await pilot.pause(0.05)
                if app.finished or not app.is_running:
                    break
            return app, time.monotonic() - started

    app, seconds = asyncio.run(stop())
    assert isinstance(app.error, KeyboardInterrupt) and seconds < 1.0


def test_the_clock_opens_a_panel_of_where_the_time_went():
    from tiger.tui import TimePanel
    gate = __import__("threading").Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.turn(1, 10, 0)
        time.sleep(0.3)  # reading the prompt
        display.stream("thinking", "x", 1, 0.3)
        display.answer({"content": "", "tokens": 1})
        display.call("check", {})
        time.sleep(0.4)
        display.result("check", "All pass.")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause(1.0)
            where = app.bar_text.index("0:0")
            await pilot.click("#header", offset=(where + 1, 0))
            await pilot.pause(0.3)
            opened = isinstance(app.screen, TimePanel)
            console = Console(width=130, record=True, file=io.StringIO())
            console.print(app.screen.render_panel()) if opened else None
            gate.set()
            model = TimePanel.split(app.token_turns, time.monotonic())
            ran = app.token_turns[0].ran
        return opened, console.export_text(), model, ran

    opened, panel, model, ran = asyncio.run(look())
    assert opened and "reading the prompt" in panel and "check" in panel and "tiger" in panel
    assert 0.25 < model["reading the prompt"] < 0.6 and ran[0][0] == "check" and ran[0][1] >= 0.35


def test_the_calls_open_a_panel_of_each_tool():
    from tiger.tui import CallsPanel
    gate = __import__("threading").Event()

    def work(display):
        display.session(ROOT, 0, "c.yaml")
        display.turn(1, 10, 0)
        display.answer({"content": "", "tokens": 40})
        display.call("edit", {"old_text": "a", "new_text": "b"})
        display.result("edit", "Edited. All 2 examples pass.")
        display.call("run", {"input": "c1"})
        display.result("run", "It does not run: unsafe variables")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause(0.5)
            bar = app.bar_text
            where = bar.index("2 calls")
            await pilot.click("#header", offset=(where + 1, 0))
            await pilot.pause(0.3)
            opened = isinstance(app.screen, CallsPanel)
            console = Console(width=130, record=True, file=io.StringIO())
            console.print(app.screen.render_panel()) if opened else None
            gate.set()
        return bar, opened, console.export_text()

    bar, opened, panel = asyncio.run(look())
    assert " turn " not in bar.split("  ")[0]  # the turns: at the bar's right only
    assert opened and "Tool calls: 2" in panel and "edit" in panel and "1 ✓" in panel and "1 ✗" in panel


def test_a_resumed_session_shows_its_past_folded_and_its_preparation_moves():
    from pydantic_ai.messages import (ModelRequest, ModelResponse, TextPart, ThinkingPart, ToolCallPart,
                                      ToolReturnPart, UserPromptPart)
    gate = __import__("threading").Event()
    past = [ModelRequest(parts=[UserPromptPart("Solve this node")]),
            ModelResponse(parts=[ThinkingPart("the grid first"), TextPart("I will write the grid."),
                                 ToolCallPart("write", {"program": "a."}, tool_call_id="1")]),
            ModelRequest(parts=[ToolReturnPart("write", "The draft has 1 line. All 2 examples pass.",
                                               tool_call_id="1")])]

    def work(display):
        display.session(ROOT, 0, "001-session.yaml", "stopped")
        display.history(past)
        display.preparing("preparing the session: the draft checked on the examples")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause(0.6)
            history = [s for s in app.query(Session) if s.has_class("history")]
            folded = history and history[0].collapsed
            shown = " ".join(i.plain() for i in history[0].query(Item)) if history else ""
            preparing = " ".join(i.plain() for i in app.query(".streaming").results(Item))
            gate.set()
        return history and history[0].title_text, folded, shown, preparing

    title, folded, shown, preparing = asyncio.run(look())
    assert title.startswith("Earlier in this session: 1 turn") and not folded  # shown open
    assert "thought" in shown and "write" in shown and "All 2 examples pass" in shown
    assert "preparing the session" in preparing


def test_a_starting_block_moves_until_the_first_session():
    gate = __import__("threading").Event()

    def work(display):
        gate.wait(5)  # the tree checked before the session
        display.session(ROOT, 0, "c.yaml")
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test() as pilot:
            await pilot.pause(0.5)
            before = app.starting.plain() if app.starting is not None else ""
            gate.set()
            await pilot.pause(0.5)
            return before, app.starting

    before, after = asyncio.run(look())
    assert before.startswith(tuple("◜◝◞◟")) and "starting: the tree checked" in before and after is None


def test_the_reasoning_line_keeps_its_verb_for_the_turn_and_says_still_past_a_minute():
    display = TextualDisplay.__new__(TextualDisplay)
    display.kind, display.seconds, display.verb, display.tokens = "thinking", 5.0, None, 9
    first = display.reasoning_verb()
    assert first in REASONING_VERBS and display.reasoning_verb() == first
    display.seconds = 75.0
    assert display.reasoning_verb() == f"still {first}"
    display.kind = "text"
    assert "writing…" in display.streaming_title().plain  # what is written stays literal



def test_f_opens_the_files_with_the_subproblems_and_their_files(tmp_path):
    from tiger.node import init
    from tiger.tui import TreePanel
    root = init(tmp_path / "root", "Root", ["a/1"], ["b/1"], "# Root\n\nThe whole problem.\n")
    sub = init(root.path / "sub" / "part", "Part", ["a/1"], ["c/1"], "# Part\n\nA part of it.\n")
    root.write_solution("b(X) :- a(X).\n")
    (sub.path / "_tiger").mkdir(exist_ok=True)
    (sub.path / "_tiger" / "spec.md").write_text("# Spec\n\n- **R1**: every c.\n")
    (sub.path / "examples" / "one.in.lp").write_text("a(1).\n")
    gate = __import__("threading").Event()

    def work(display):
        display.session(root, 0, "c.yaml")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    def labels(branch, depth=0):
        found = [("  " * depth) + str(branch.label)]
        for child in branch.children:
            found += labels(child, depth + 1)
        return found

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(0.5)
            await pilot.press("f")
            await pilot.pause(0.3)
            panel = app.screen
            opened = isinstance(panel, TreePanel)
            tree = panel.query_one("#nodes").root if opened else None
            listed = labels(tree) if opened else []
            panel.show(sub.path / "_tiger" / "spec.md") if opened else None
            await pilot.pause(0.2)
            where = str(panel.query_one("#where").render()) if opened else ""
            shown = panel.body if opened else None
            await pilot.press("escape")
            await pilot.pause(0.2)
            closed = not isinstance(app.screen, TreePanel)
            gate.set()
        return opened, listed, where, shown, closed

    opened, listed, where, shown, closed = asyncio.run(look())
    assert opened and closed
    text = "\n".join(listed)
    assert "✓ root  Root" in text and "· part  Part" in text  # the root has a solution, the part none yet
    assert "problem.md" in text and "solution.lp, the best attempt" in text and "spec.md, the model's specification" in text
    assert "examples/" in text and "one.in.lp" in text
    assert where.startswith("root/sub/part/_tiger/spec.md")
    console = Console(width=100, record=True, file=io.StringIO())
    console.print(shown)
    assert "R1: every c." in console.export_text()  # markdown rendered: no ** left


def test_s_shows_each_subproblem_with_what_its_predicates_mean_and_how_its_parent_applies_it(tmp_path):
    from tiger.node import init
    from tiger.tools import DRAFT
    from tiger.tui import SubproblemsPanel
    root = init(tmp_path / "root", "Root", ["edge/2"], ["path/2"],
                "# Root\n\n- `edge(X,Y)`: a road from X to Y.\n- `path(X,Y)`: Y is reached from X.\n")
    sub = init(root.path / "sub" / "reach", "Reach", ["link/2", "start/1"], ["seen/1"],
               "# Reach\n\n- `link(X,Y)`: a road from X to Y.\n")
    (root.path / DRAFT).parent.mkdir(parents=True, exist_ok=True)
    (root.path / DRAFT).write_text('__apply_template__("@tiger/reach", (link, edge), (seen, path)).\n')
    gate = __import__("threading").Event()

    def work(display):
        display.session(root, 0, "c.yaml")
        gate.wait(5)
        display.end(SimpleNamespace(ended="done", turns=1, reason=""))

    async def look():
        app = TigerApp(work)
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(0.5)
            await pilot.press("s")
            await pilot.pause(0.3)
            panel = app.screen
            opened = isinstance(panel, SubproblemsPanel)
            tree = panel.query_one("#nodes").root if opened else None
            labels = [str(tree.label)] + [str(c.label) for c in tree.children] if opened else []
            panel.show(tree.children[0].data) if opened else None
            await pilot.pause(0.2)
            card = panel.body if opened else None
            await pilot.press("escape")
            gate.set()
        return opened, labels, card

    opened, labels, card = asyncio.run(look())
    assert opened
    assert "root" in labels[0] and "a session" in labels[0] and "?" not in labels[0]  # all its predicates said
    assert "reach" in labels[1] and "?" in labels[1]  # start/1 and seen/1: nothing says what they hold
    console = Console(width=120, record=True, file=io.StringIO())
    console.print(card)
    text = console.export_text()
    assert "link/2  link(X,Y): a road from X to Y." in text
    assert "start/1  no meaning given" in text and "seen/1  no meaning given" in text
    assert "in its draft: link → edge, seen → path" in text


def test_the_bar_reads_the_examples_count_of_every_tool():
    """tiger's own tools say "All N examples pass", its MCP server (Kilo, Claude Code) "all N examples pass": the bar's
    count reads both (28 Dec 2026: a Kilo session that passed everything showed the last "0 of 4")."""
    from tiger.tui import PASSING
    for text, count in (("tiger ran solution.lp: all 4 examples pass.", (None, None, "4")),
                        ("All 3 examples pass.", (None, None, "3")),
                        ("tiger ran solution.lp: 1 of 4 examples pass.", ("1", "4", None))):
        assert PASSING.search(text).groups() == count
