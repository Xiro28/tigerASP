"""The tiger command: the CLI (tiger/cli.py), with a stack trace only when debugging (TIGER_DEBUG=1 or --debug).
Light on purpose: a Ctrl-C while the CLI is still importing (clingo, dumbo-asp, pydantic-ai) is caught here too."""

import os
import sys

DEBUG_FLAG = "--debug"


def debugging() -> bool:
    return os.environ.get("TIGER_DEBUG", "").strip().lower() not in ("", "0", "false", "no", "off")


def main() -> None:
    if DEBUG_FLAG in sys.argv[1:]:
        sys.argv.remove(DEBUG_FLAG)
        os.environ["TIGER_DEBUG"] = "1"  # for the CLI, and for what it starts
    debug = debugging()
    try:
        from tiger.cli import app
        app(prog_name="tiger")
    except KeyboardInterrupt:
        if debug:
            raise
        print("\nstopped", file=sys.stderr)
        sys.exit(130)
    except Exception as e:  # noqa: BLE001 - one line for the user; the trace with --debug
        if debug:
            raise
        print(f"tiger: {type(e).__name__}: {e}\n(the stack trace: run again with --debug, or TIGER_DEBUG=1)",
              file=sys.stderr)
        sys.exit(1)
