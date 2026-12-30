"""The judge tool's verdicts: the answer has those known within WAIT seconds, and the others are added to the answers of
the next calls (Mario, 30 Dec 2026: an agent stood still for up to two minutes in a call, and could work meanwhile).

Each judging is a process of its own, `python -m tiger.judging FOLDER` (the program and the input as JSON on stdin, a line
of JSON for each verdict), so that it can be stopped with its clingo processes: when solution.lp, if that is what it
judges, changes, or when MOST go on and another starts."""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

WAIT = 10.0  # seconds, at most, for an answer
MOST = 4  # judgings at once


class Judging:
    def __init__(self, folder: Path, code: str, given: str, names: list[str], label: str, draft: bool):
        self.key, self.label, self.draft, self.names = (code, given), label, draft, names
        self.found: dict[str, str] = {}
        self.told: set[str] = set()
        self.began, self.done, self.stopped = time.monotonic(), threading.Event(), ""  # stopped: why
        path = os.pathsep.join([str(Path(__file__).parent.parent), os.environ.get("PYTHONPATH", "")]).strip(os.pathsep)
        # -P: the agent's folder is not a place for modules
        self.process = subprocess.Popen([sys.executable, "-P", "-m", "tiger.judging", str(folder)], cwd=folder,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                        env=os.environ | {"PYTHONPATH": path}, start_new_session=True)
        self.reader = threading.Thread(target=self._read, args=(json.dumps({"program": code, "input": given}),), daemon=True)
        self.reader.start()

    def _read(self, asked: str) -> None:
        try:
            self.process.stdin.write(asked)
            self.process.stdin.close()
        except OSError:
            pass
        for line in self.process.stdout:
            name, said = json.loads(line)
            self.found[name] = said
        self.process.wait()
        if not self.stopped:
            for name in self.names:
                self.found.setdefault(name, "not judged: the judging ended with an error")
        self.done.set()

    def stop(self, why: str) -> None:
        if not self.done.is_set():
            self.stopped = why
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.reader.join(10)

    def news(self) -> list[str]:
        """The verdicts not told yet, told now."""
        new = [n for n in self.names if n in self.found and n not in self.told]
        self.told.update(new)
        return [f"{n}: {self.found[n]}" for n in new]

    def answer(self) -> str:
        """Every verdict known within WAIT seconds, and which are not."""
        self.done.wait(WAIT)
        known = {n: self.found[n] for n in self.names if n in self.found}
        self.told.update(known)
        seconds = time.monotonic() - self.began
        missing = "stopped" if self.stopped else f"no verdict yet, after {seconds:.0f}s: it will be added to the answer of a later call"
        return "\n".join(f"{n}: {known.get(n, missing)}" for n in self.names)


class Judgings:
    """Those of a session: judge() starts or joins one, late() gives what came since."""

    def __init__(self):
        self.all: list[Judging] = []
        self.lock = threading.Lock()

    def judge(self, folder: Path, code: str, given: str, names: list[str], label: str, draft: bool) -> str:
        with self.lock:
            one = next((j for j in self.all if j.key == (code, given) and not j.stopped), None)
            if one is None:
                going = [j for j in self.all if not j.done.is_set()]
                for j in going[:max(0, len(going) - MOST + 1)]:
                    j.stop(f"more than {MOST} at once")
                one = Judging(folder, code, given, names, label, draft)
                self.all.append(one)
        return one.answer()

    def changed(self, code: str) -> None:
        """solution.lp is now code: the judgings of what it was end."""
        with self.lock:
            for j in self.all:
                if not j.draft and j.key[0] != code:
                    j.stop("the program changed")

    def late(self) -> list[str]:
        """What to add to an answer: the verdicts since the last one, and the judgings stopped."""
        said = []
        with self.lock:
            for j in list(self.all):
                done, stopped = j.done.is_set(), j.stopped  # before the verdicts: none is lost
                if new := j.news():
                    said.append(f"Late result of judge ({j.label}):\n" + "\n".join(new))
                if stopped:
                    left = [n for n in j.names if n not in j.found]
                    if left:
                        said.append(f"The judging of {j.label} stopped before a verdict on {', '.join(left)}: {stopped}.")
                    self.all.remove(j)
                elif done and len(self.all) > 50:
                    self.all.remove(j)
        return said


def _end_with(parent: int) -> None:
    """This process and its clingo processes end when the server that started it does."""
    while os.getppid() == parent:
        time.sleep(1)
    os.killpg(os.getpid(), signal.SIGKILL)


def main() -> None:
    parent = os.getppid()
    threading.Thread(target=_end_with, args=(parent,), daemon=True).start()
    from tiger import running
    from tiger.node import Node
    asked, lock = json.loads(sys.stdin.read()), threading.Lock()

    def tell(name: str, said: str) -> None:
        with lock:
            print(json.dumps([name, said]), flush=True)
    running.judge_each(Node(Path(sys.argv[1])), asked["program"], asked["input"], tell)


if __name__ == "__main__":
    main()
