"""The console (chat.py) without its screen: folders, variables, cmd, the log."""

import json
import os
import time

import chat


def lines(pane) -> list[str]:
    return [text for text, _ in pane.lines]


def test_the_console_moves_through_folders_and_marks_a_problem(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    problem = tmp_path / "p"
    (problem / "instances").mkdir(parents=True)
    (problem / "problem.md").write_text("# P\n")
    console = chat.Console()
    console.do("ls")
    assert lines(console.left)[-1].startswith("★ p/  0 istanze · 0 encoding")
    console.do("solve")
    assert "non c'è problem.md" in lines(console.left)[-1] and console.job is None
    console.do("cd p")
    assert console.folder and console.prompt().endswith("p ★ › ")
    console.do("cd -")
    assert os.getcwd() == str(tmp_path)


def test_set_load_and_unset_choose_the_variables_of_the_commands(tmp_path):
    (tmp_path / "x.env").write_text("THINK=low\nMAX_TOKENS=16384  # more\nA_API_KEY=s\n")
    console = chat.Console()
    console.do(f"load {tmp_path / 'x.env'}")
    console.do("set DIRECT_ATTEMPTS='5'")
    assert console.env.value("THINK") == ("low", "x.env") and console.env.value("DIRECT_ATTEMPTS") == ("5", "set")
    assert console.env.for_command()["MAX_TOKENS"] == "16384" and "(nascosto)" in "\n".join(lines(console.left))
    console.do("env MAX_TOKENS")
    assert lines(console.left)[-1].startswith("MAX_TOKENS 16384 (x.env)")  # MAX_TOKENS is not a secret
    console.do("unset THINK")
    assert "THINK" not in console.env.chosen and console.env.value("DIRECT_ATTEMPTS", "3")[0] == "5"
    assert chat.settings()["DIRECT_ATTEMPTS"][0] == "3"  # read from the code
    assert chat.settings()["EMBED_MODEL"][0] == "qwen3-embedding:8b"  # a constant of its file
    assert all(meaning for _, meaning in chat.settings().values())  # every variable says what it changes
    console.do("help")
    assert any(line.strip().startswith("PLANS=3") for line in lines(console.left))


def test_cmd_shows_the_output_of_the_shell(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    console = chat.Console()
    console.do("set GREETING=ciao")
    console.do("cmd echo $GREETING; exit 3")
    for _ in range(50):
        console.tick()
        if not console.shell:
            break
        time.sleep(0.05)
    assert lines(console.left)[-2:] == ["ciao", "(codice di uscita 3)"]


def test_the_log_follows_the_actions_of_a_folder_and_a_line_ends_whole(tmp_path):
    history = tmp_path / "history.jsonl"
    history.write_text(json.dumps({"time": 0, "kind": "state", "text": "direct: WRITE"}) + "\n" + '{"time": 1, "kind": "run"')
    events, place = chat.read_events(history, 0)
    assert [e["kind"] for e in events] == ["state"] and place < history.stat().st_size  # the line not ended waits
    assert chat.event_line(events[0])[0].endswith("── direct: WRITE ──")
    assert chat.event_line({"kind": "run", "text": "r", "status": "wrong"})[1] == "red"
    assert chat.completions("so") == (0, ["solve"]) and chat.fitted("abcdef", 4) == "abc…"
