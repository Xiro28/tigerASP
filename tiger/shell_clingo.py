"""The `clingo` of the agents' shell answers soon (30 Dec 2026): agents waited up to 210 seconds for their own clingo, a
third of their time, and a program that printed its answer sets without end stopped Kilo itself.

It runs clingo (the command after the folder) and passes on what it prints. After Clingo.WAIT seconds it answers, and
clingo goes on in the background, up to Clingo.SECONDS in all, writing all its output to scratch/clingo-N.txt; at most
Clingo.BEHIND go on at once, a new one stops the oldest. More than Clingo.MOST bytes of output stop it.

A script on its own, copied beside the agents' clingo (isolated.commands): shell_clingo.py FOLDER COMMAND... It imports
nothing of tiger."""
import os
import selectors
import signal
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path


class Clingo:
    WAIT = float(os.environ.get("TIGER_CLINGO_WAIT", 20))  # the variables are for the tests
    SECONDS = float(os.environ.get("TIGER_CLINGO_SECONDS", 180))
    MOST = 10_000_000
    BEHIND = 2
    GOES_ON = ("Still running after {wait:.0f} seconds. It goes on in the background, up to {seconds:.0f} seconds in all, "
               "and writes to {file}. Go on working and read that file later.")
    TOO_MUCH = "Stopped: more than {most} MB of output. Ask for fewer answer sets, or show fewer predicates."
    # the last line of a file in scratch/
    ENDED = "Ended after {after:.0f} seconds."
    TOO_LONG = "Stopped after {seconds:.0f} seconds."
    REPLACED = "Stopped after {after:.0f} seconds: newer runs of clingo took its place."


class Replaced(Exception):
    pass


def behind(folder: Path) -> Path:
    """Where the runs in the background are listed: a file for each, named as its process."""
    return Path(tempfile.gettempdir()) / f"clingo-{os.getuid()}-{zlib.crc32(str(folder).encode())}"


def make_room(listed: Path) -> None:
    """Stops the oldest runs in the background: Clingo.BEHIND go on."""
    going = []
    for f in listed.iterdir():
        try:
            if Path(__file__).name in Path(f"/proc/{f.name}/cmdline").read_text():
                going.append((f.stat().st_mtime_ns, int(f.name)))
            else:  # it was killed, and its number is another process's
                f.unlink()
        except OSError:
            f.unlink(missing_ok=True)
    for _, process in sorted(going)[:-Clingo.BEHIND]:
        try:
            os.kill(process, signal.SIGTERM)
        except ProcessLookupError:
            pass


def new_file(folder: Path):
    """scratch/clingo-N.txt, with the first N that is free."""
    (folder / "scratch").mkdir(exist_ok=True)
    n = 1
    while True:
        try:
            return (folder / "scratch" / f"clingo-{n}.txt").open("xb", buffering=0)
        except FileExistsError:
            n += 1


def main(folder: Path, command: list[str]) -> int:
    began, file, listing, kept, size = time.monotonic(), None, None, [], 0
    # a group of its own, to stop it with what it starts; the alarm ends it even if this process is killed
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                               preexec_fn=lambda: signal.alarm(int(Clingo.SECONDS) + 20))

    def stop():
        """Ends clingo and what it started: asked first, for it removes its temporary files then."""
        process.stdout.close()
        process.stderr.close()
        try:
            os.killpg(process.pid, signal.SIGINT)
            for _ in range(20):
                time.sleep(0.1)
                process.poll()
                os.killpg(process.pid, 0)
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def stopped(number, frame):
        if file:
            raise Replaced
        stop()
        os._exit(128 + number)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, stopped)
    sources = selectors.DefaultSelector()
    sources.register(process.stdout, selectors.EVENT_READ, 1)
    sources.register(process.stderr, selectors.EVENT_READ, 2)
    last = Clingo.ENDED
    try:
        while sources.get_map():
            after = time.monotonic() - began
            if file is None and after >= Clingo.WAIT:
                file = new_file(folder)
                file.write(b"".join(kept))
                child = os.fork()
                if child:  # the agent's shell gets its answer; on stderr, for stdout may go to grep or to a file
                    said = Clingo.GOES_ON.format(wait=Clingo.WAIT, seconds=Clingo.SECONDS, file=os.path.relpath(file.name))
                    os.write(2, f"{said}\n".encode())
                    os._exit(1)  # as clingo when interrupted: what follows && does not run
                os.setsid()
                nothing = os.open(os.devnull, os.O_RDWR)
                for i in range(3):
                    os.dup2(nothing, i)
                behind(folder).mkdir(exist_ok=True)
                listing = behind(folder) / str(os.getpid())
                listing.touch()
                make_room(behind(folder))
            if after >= Clingo.SECONDS:
                last = Clingo.TOO_LONG
                break
            for key, _ in sources.select((Clingo.SECONDS if file else Clingo.WAIT) - after):
                got = os.read(key.fileobj.fileno(), 65536)
                if not got:
                    sources.unregister(key.fileobj)
                    continue
                got, over = got[:Clingo.MOST - size], size + len(got) > Clingo.MOST
                size += len(got)
                if file:
                    file.write(got)
                else:
                    kept.append(got)
                    os.write(key.data, got)
                if over:
                    last = Clingo.TOO_MUCH
                    raise StopIteration
    except StopIteration:
        pass
    except Replaced:
        last = Clingo.REPLACED
    except BrokenPipeError:  # `clingo ... | head`
        stop()
        return 1
    if last != Clingo.ENDED:
        stop()
    said = "\n" + last.format(after=time.monotonic() - began, seconds=Clingo.SECONDS, most=Clingo.MOST // 1_000_000) + "\n"
    if file:
        listing.unlink(missing_ok=True)
        file.write(said.encode())
        return 0
    if last != Clingo.ENDED:
        os.write(2, said.encode())
        return 1
    code = process.wait()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
