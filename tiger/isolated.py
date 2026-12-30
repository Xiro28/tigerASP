"""tiger bench's agents, each seeing its own folder only (TIGER_ISOLATED=1; the default: as before).

On 29 Dec 2026 a repair run of Claude Code found a problem's reference solution in tiger's repository and ran it (its
Glob and Grep, and cat in Kilo's shell, read any file), and 12 of 260 programs of the agents with clingo only were Lua
scripts that solve the problem in Lua: right with the machine's clingo, refused by the scoring. With the switch on:

- the agent and all it starts read the system, their own programs and the run's folder, and write in the latter only
  (Landlock: a rule of the kernel a process sets on itself and its children; no administrator needed). Agents with
  tiger's tools read tiger's code and the judge too, for the tools run as the agent's children: never the benchmarks,
  the results or the hidden instances. The network is not limited (the LLM server).
- `clingo` is the clingo that scores, with the scoring's rule on scripts (script_rule.py), and answers soon
  (shell_clingo.py);
- the shell has python3, to write inputs: the prompt says what for (Isolated.NOTE), and the logs show what it did.

This file is also the launcher, run on its own: isolated.py SPEC.json COMMAND... (it imports nothing of tiger then)."""
import ctypes
import json
import os
import resource
import shutil
import struct
import sys
from pathlib import Path

CREATE, ADD, RESTRICT = 444, 445, 446  # Landlock's system calls (the same numbers on x86-64 and arm64)
READ = 1 << 0 | 1 << 2 | 1 << 3  # run a file, read a file, list a folder
MOST = 1 << 30  # bytes in one file: a run wrote its ground program, 5 GB (29 Dec 2026)
ALL = (1 << 13) - 1  # every right of ABI 1
FILE = 1 << 0 | 1 << 1 | 1 << 2 | 1 << 14 | 1 << 15  # those a rule on a file (not a folder) may give


class Isolated:
    """The switch and the text (a class: see bench.BareShell)."""
    ENV = "TIGER_ISOLATED"
    PYTHON = ("python3", "python")
    NOTE = """

python3 is there only to write input files of your own (larger or random ones, say). Do not solve the problem in Python, \
nor search for answers with it: the work is the answer set program. In solution.lp a #script (python) may only define \
functions that compute terms, for @f(...); a script with a main, or one in Lua, is refused, here and in the scoring."""


def on() -> bool:
    return os.environ.get(Isolated.ENV, "").strip().lower() in ("1", "true", "yes", "on")


def restrict(read: list[str], write: list[str]) -> None:
    """This process and its children, from now on: they read (and run) what is under read, and do anything under
    write; every other file is refused. OSError where the kernel has no Landlock: never on without it."""
    libc = ctypes.CDLL(None, use_errno=True)

    def call(number, *args):
        done = libc.syscall(ctypes.c_long(number), *args)
        if done < 0:
            raise OSError(ctypes.get_errno(), f"Landlock (system call {number}): {os.strerror(ctypes.get_errno())}")
        return done

    abi = call(CREATE, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    handled = ALL | (1 << 13 if abi >= 2 else 0) | (1 << 14 if abi >= 3 else 0)  # moves between folders, truncate
    ruleset = call(CREATE, struct.pack("Q", handled), ctypes.c_size_t(8), ctypes.c_uint32(0))
    for paths, rights in ((read, READ), (write, handled)):
        for path in paths:
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except FileNotFoundError:
                continue
            given = rights if os.path.isdir(path) else rights & FILE
            call(ADD, ctypes.c_int(ruleset), ctypes.c_int(1), struct.pack("=Qi", given & handled, fd), ctypes.c_uint32(0))
            os.close(fd)
    if libc.prctl(38, 1, 0, 0, 0):  # PR_SET_NO_NEW_PRIVS, which Landlock asks for
        raise OSError(ctypes.get_errno(), "no_new_privs")
    call(RESTRICT, ctypes.c_int(ruleset), ctypes.c_uint32(0))


_system = ("/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc", "/proc", "/sys", "/run/systemd/resolve")
_clingo = r"""import sys, tempfile
sys.path.insert(0, {lib!r})
import clingo
from dumbo_asp.primitives.scripts import SandboxedPython
from script_rule import scripts_said
args, files = sys.argv[1:], []
if not any(a in ("--version", "-v", "--help", "-h") or a.startswith("--help=") for a in args):
    values = {{"-c", "--const", "-t", "--parallel-mode", "-n", "--models", "-e", "--enum-mode", "-W", "--warn"}}
    files = [i for i, a in enumerate(args) if (a == "-" or not a.startswith("-")) and not a.isdigit()
             and not (i and args[i - 1] in values)]
    if not files or any(args[i] == "-" for i in files):
        given = tempfile.NamedTemporaryFile("w", suffix=".lp", prefix="stdin-")
        given.write(sys.stdin.read())
        given.flush()
        for i in files:
            args[i] = given.name if args[i] == "-" else args[i]
        if not files:
            args.append(given.name)
            files = [len(args) - 1]
    for i in files:
        try:
            said = scripts_said(open(args[i], errors="replace").read())
        except OSError:
            continue  # clingo says it
        if said:
            sys.exit(f"{{args[i]}}: error: {{said}}")
problem = {problem!r}  # with tiger's templates: the programs that apply some are expanded first
if problem:
    import json, os, re, shutil, subprocess, threading

    def applies(file):
        try:
            return "__apply_template__" in open(file, errors="replace").read()
        except OSError:
            return False  # clingo says it
    using = [i for i in files if applies(args[i])]
    if using:
        done = subprocess.run([{tigers!r}, "-P", "-m", "tiger.drafts", problem, *(args[i] for i in using)],
                              capture_output=True, text=True)
        if done.returncode:
            sys.exit("*** ERROR: (clingo): " + (done.stderr.strip() or "the templates could not be expanded"))
        new, options = json.loads(done.stdout)
        first, names = args[files[0]], {{}}
        for i, file in zip(using, new):
            names[file], args[i] = args[i], file
        args += [o for o in options if not any(a.split("=")[0] == o.split("=")[0] for a in args)]
        # clingo on the expanded programs, its messages about the agent's own files; the expanded ones go at the end
        place = re.compile("(" + "|".join(map(re.escape, names)) + r")(?::(\d+))?")

        def say(line):
            if line.startswith("Reading from "):
                return f"Reading from {{first}}{{' ...' if len(files) > 1 else ''}}\n"
            at = place.match(line)
            shown = place.sub(lambda m: names[m[1]] + (" (templates expanded), line " + m[2] if m[2] else ""), line)
            if at and at[2]:
                rules = open(at[1]).read().splitlines()
                shown += f"  in: {{rules[int(at[2]) - 1].strip()[:300]}}\n" if int(at[2]) <= len(rules) else ""
            return shown

        def pass_on(source, to):
            for line in source:
                to.write(say(line))
                to.flush()
        try:
            process = subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), *args], text=True, errors="replace",
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            both = [threading.Thread(target=pass_on, args=p) for p in ((process.stdout, sys.stdout), (process.stderr, sys.stderr))]
            for t in both:
                t.start()
            for t in both:
                t.join()
            sys.exit(process.wait())
        finally:
            shutil.rmtree(os.path.dirname(new[0]), ignore_errors=True)
SandboxedPython.install(trusted=False)


class Clingo(clingo.Application):
    program_name = "clingo"
    version = clingo.__version__


sys.exit(int(clingo.clingo_main(Clingo(), args)))
"""


def commands(folder: Path, work: Path, templates: bool = False) -> Path:
    """folder/bin, with the agents' clingo and python3; folder/lib has what clingo needs, and no more (no templates,
    nothing of tiger). work: the agent's folder. templates: a clingo that expands tiger's first (tiger/drafts.py)."""
    import _cffi_backend
    import clingo
    from dumbo_asp.primitives import scripts
    from tiger import script_rule, shell_clingo
    lib, bin_ = folder / "lib", folder / "bin"
    (lib / "dumbo_asp" / "primitives").mkdir(parents=True)
    bin_.mkdir()
    shutil.copytree(Path(clingo.__file__).parent, lib / "clingo", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(_cffi_backend.__file__, lib)
    shutil.copy(scripts.__file__, lib / "dumbo_asp" / "primitives" / "scripts.py")
    shutil.copy(script_rule.__file__, lib / "script_rule.py")
    shutil.copy(shell_clingo.__file__, folder / "shell_clingo.py")
    (folder / "clingo.py").write_text(_clingo.format(lib=str(lib), problem=str(work) if templates else "", tigers=sys.executable))
    python = os.path.realpath(sys.executable)
    for name, line in {"clingo": f"'{python}' -I '{folder / 'shell_clingo.py'}' '{work}' '{python}' -I '{folder / 'clingo.py'}'",
                       "python3": f"'{python}' -s",
                       "python": f"'{python}' -s"}.items():
        (bin_ / name).write_text(f'#!/bin/sh\nexec {line} "$@"\n')
        (bin_ / name).chmod(0o755)
    return bin_


def _program(command: str) -> list[str]:
    """The folder of an agent's program: its npm package (kilo), else the file itself (claude)."""
    real = Path(command).resolve()
    for parent in real.parents:
        if parent.name == "node_modules":
            return [str(parent)]
    return [str(real)]


def wrap(command: str, temporary: Path, env: dict, tiger: bool) -> list[str]:
    """What to put before the agent's command line, and env changed for it: the agent in temporary only (its problem
    and home). tiger: tiger's tools run as its children, and read tiger's code and the judge."""
    from tiger import texts
    bin_ = commands(temporary / "commands", temporary / "problem", templates=tiger and texts.templates_on())
    tmp = temporary / "tmp"
    tmp.mkdir()
    # HOME: the run's own, or bash says at every command that it cannot read the user's .bashrc
    env |= {"HOME": str(temporary / "home"), "TMPDIR": str(tmp), "CLAUDE_CODE_TMPDIR": str(tmp), "PATH": f"{bin_}{os.pathsep}{env.get('PATH', '')}"}
    read = [*_system, *_program(command), str(Path(os.path.realpath(sys.executable)).parent.parent), sys.base_prefix,
            *(str(temporary / f) for f in ("commands", "plugin"))]
    if tiger:
        code = Path(__file__).resolve().parent
        read += [str(temporary / "judge"), sys.prefix, *(str(f) for f in code.iterdir() if f.name != "tests")]
        env["TIGER_CACHE"] = str(tmp / "cache")
        found = temporary / "commands" / "tiger"  # Python lists the folder it finds a package in: not the repository
        (found / "tiger").mkdir(parents=True)
        for f in code.iterdir():
            if f.name not in ("tests", "__pycache__"):
                (found / "tiger" / f.name).symlink_to(f)
        env["PYTHONPATH"] = str(found)
    write = ["/dev", str(tmp), *(str(temporary / f) for f in ("problem", "home", "config"))]
    spec = temporary / "isolated.json"
    spec.write_text(json.dumps({"read": read, "write": write}))
    return [os.path.realpath(sys.executable), "-I", str(Path(__file__).resolve()), str(spec)]


if __name__ == "__main__":
    given = json.loads(Path(sys.argv[1]).read_text())
    resource.setrlimit(resource.RLIMIT_FSIZE, (MOST, MOST))
    restrict(given["read"], given["write"])
    os.execvp(sys.argv[2], sys.argv[2:])
