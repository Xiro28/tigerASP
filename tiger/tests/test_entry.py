"""The tiger command: one line for an error, the stack trace only when debugging."""

import subprocess
import sys


def command(*arguments, env=None):
    import os
    return subprocess.run([sys.executable, "-m", "tiger", *arguments], capture_output=True, text=True,
                          env={**os.environ, "TIGER_DEBUG": "", **(env or {})})


def test_an_error_is_one_line_and_debug_gives_the_trace(tmp_path):
    (tmp_path / "problem.md").write_text("---\ninput: [\n---\nx\n")
    said = command("check", str(tmp_path))
    assert said.returncode == 1 and "Traceback" not in said.stderr and "tiger: ParserError" in said.stderr
    assert "--debug" in said.stderr
    traced = command("--debug", "check", str(tmp_path))
    assert traced.returncode != 0 and "ParserError" in traced.stdout + traced.stderr
    assert "tiger: ParserError" not in traced.stderr  # the trace, not the line
