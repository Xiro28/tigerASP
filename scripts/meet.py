"""Two template benchmarks on the same problems, one in order and one in reverse order on other servers, meet in the
middle: when one of them starts the run of a problem the other already started, it is stopped (before it works on
it), so that every problem runs once. Checks every minute; ends when both are stopped or done.

    python scripts/meet.py FOLDER_A MARKER_A FOLDER_B MARKER_B

FOLDER: the output folder of a benchmark (results/bench/<time>); MARKER: a text that only the command line of its
python process holds (e.g. "-p water_sort" for the reverse one, "--no-stream" with "-p" absent: use "!-p").
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def started(folder: Path) -> list[str]:
    """The problems whose run this benchmark started, in order."""
    found = []
    try:
        for line in (folder / "progress.jsonl").open(encoding="utf-8"):
            e = json.loads(line)
            if e.get("kind") == "component" and e.get("node") == "run" and e.get("status") == "running":
                name = e["who"].split("#")[0]
                if name not in found:
                    found.append(name)
    except (OSError, ValueError):
        pass
    return found


def pid_of(marker: str) -> int | None:
    """The python bench.py process whose command line matches the marker ("!x": without x)."""
    out = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        pid, _, args = line.strip().partition(" ")
        if not args.startswith("../agentic-asp-solver/.venv/bin/python bench.py -c template"):
            continue
        if (marker.startswith("!") and marker[1:] not in args) or (not marker.startswith("!") and marker in args):
            return int(pid)
    return None


def stop(pid: int) -> None:
    """Stop a benchmark and its children (clingo runs)."""
    subprocess.run(["pkill", "-TERM", "-P", str(pid)])
    os.kill(pid, signal.SIGTERM)


def main() -> None:
    a, ma, b, mb = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4]
    benches = [(a, ma, b), (b, mb, a)]
    while any(pid_of(m) for _, m, _ in benches):
        for folder, marker, other in benches:
            mine, theirs = started(folder), started(other)
            pid = pid_of(marker)
            if pid and mine and mine[-1] in theirs and other_first(other, folder, mine[-1]):
                print(time.strftime("%H:%M:%S"), f"{folder.name} started {mine[-1]}, already started by {other.name}: stopped", flush=True)
                stop(pid)
        time.sleep(60)
    print(time.strftime("%H:%M:%S"), "both benchmarks ended", flush=True)


def other_first(other: Path, folder: Path, name: str) -> bool:
    """The other benchmark started the run of the problem before this one."""
    return start_time(other, name) < start_time(folder, name)


def start_time(folder: Path, name: str) -> float:
    for line in (folder / "progress.jsonl").open(encoding="utf-8"):
        e = json.loads(line)
        if e.get("kind") == "component" and e.get("node") == "run" and e.get("status") == "running" and e["who"].split("#")[0] == name:
            return e["time"]
    return float("inf")


if __name__ == "__main__":
    main()
