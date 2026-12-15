"""python chat.py [FOLDER] [--workers FILE] [--votes N] [--model NAME] [--env FILE] [--no-stream]

The console of tigerASP v4 in the terminal (curses). Left: cd, ls, pwd through the folders; solve, decompose, code
and run on the folder you are in, in the background; cmd for the shell; set, load, unset, env for the environment
variables. Right: what the agent does and what its LLM does now. help lists commands, keys and variables."""

import curses
import json
import locale
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from dotenv import dotenv_values

from core.folder import Folder
from core.llm import ENV
from debugger import right_of, running_of
from run import COMMON_OPTIONS, env_file, missing, parser_with

ROOT = Path(__file__).resolve().parent
SINGLE = ROOT / "results" / "agent"  # where new makes its folders
PROBLEMS = ROOT / "benchmarks" / "problems"
SOURCES = [ROOT / "agent.py", *sorted((ROOT / "core").glob("*.py")), *sorted((ROOT / "support").glob("*.py"))]
SETTING = re.compile(r'\benv\("([A-Z][A-Z0-9_]*)",\s*(?:"([^"]*)"|([\w.]+))\)(?:.*#\s*(.*))?')  # env("NAME", default)  # meaning
SECRET = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)$")  # values never shown (MAX_TOKENS is not one)
COMMAND = re.compile(r"^(solve|decompose|code|run)(?:\s+(?:--encoding-n[= ])?(\d+))?(?:\s+(?:--)?use[= ]([\w,-]*))?$")
TICK = 200  # ms between two looks at the files followed
BACKLOG = 40  # actions shown when the log starts following a folder
TAIL = 2_000_000  # bytes read from the end of a history.jsonl for them
KEPT = 3000  # lines kept by a pane
LEFT = 0.45  # share of the columns for the console
WORDS = ["cd", "ls", "pwd", "status", "new", "problem_list", "cmd", "solve", "decompose", "code", "run", "stop", "history",
         "env", "set", "load", "unset", "clear", "help", "quit"]
OPTIONS = [(("folder",), {"type": Path, "nargs": "?", "help": "the folder to start in (default: where it is launched)"})] \
    + COMMON_OPTIONS

HELP = """l'agente lavora sulla cartella in cui sei (con problem.md);
a destra quello che fa (sul comando in corso, o qui)
righe tagliate: allarga la finestra per vederle intere
qui: ↑ ↓ PgUp PgDn spazio per scorrere, q per uscire

cartelle
  cd [CARTELLA]   ci va (senza: tigerASP; -: la precedente)
  ls [CARTELLA]   il contenuto; ★ = cartella di un problema
  pwd, status     dove sei, e lo stato del problema
  problem_list    i problemi del benchmark
  new PROBLEMA    cartella nuova da uno di loro, e ci va
  cmd COMANDO     comando della shell qui (cmd git log -3)

l'agente, qui, in background
  solve           un giro completo fino all'encoding finale
  decompose       solo la decomposizione
  code            l'encoding finale (dalla decomposizione)
  solve use=1,4,5 dopo decompose: continua dalla decomposizione
  code use=1,4,5  con questi subtask come template (numeri da 1
                  o id), senza scelta; gli altri li scrive
                  l'encoding finale (use= : nessuno)
  run [K]         istanze sull'encoding K (senza: l'ultimo)
  stop            ferma il comando, anche lanciato altrove
                  (un'altra console, run.py); Ctrl-C quello di qui
  history [N]     a destra le ultime N azioni (default 40)

variabili d'ambiente (per i comandi di questa sessione)
  env [TESTO]     le variabili dell'agente, valore e fonte
  set NOME=VALORE la imposta (es. set THINK=low)
  load FILE       quelle di un file .env (NOME=VALORE per riga)
  unset NOME      la toglie (torna a ambiente/.env/default)

tasti
  Tab completa · ↑ ↓ comandi di prima · PgUp PgDn console
  Shift-PgUp/PgDn o Alt-↑/↓ log · Ctrl-L ridisegna
  clear pulisce · quit o Ctrl-D esce (il comando continua)"""
START = ("problem_list: i problemi del benchmark; new NOME ne crea la cartella",
         "un problema non nella lista: cd nella sua cartella (con problem.md)")
VARIABLES = "variabili d'ambiente che cambiano il framework (set NOME=VALORE)"


# ---------------------------------------------------------------- environment variables


@cache
def settings() -> dict[str, tuple[str, str]]:
    """The variables the agent reads, from its code: name -> (default, meaning). A default that is a constant of the
    file (NAME = "value") is read from it; one known only at run time (llm.base_url) is ""."""
    found = {var: (default, meaning) for var, default, meaning in ENV.values()}
    for file in SOURCES:
        text = file.read_text(encoding="utf-8")
        for name, literal, constant, meaning in SETTING.findall(text):
            if constant:
                literal = (re.search(rf'^{constant} = "([^"]*)"', text, re.M) or [None, ""])[1]
            found.setdefault(name, (literal, meaning.strip()))
    return dict(sorted(found.items()))


def variables() -> str:
    """The help's list of the variables: NAME=default  meaning."""
    size = max(len(f"{name}={default}") for name, (default, _) in settings().items())
    return "\n".join(f"  {f'{name}={default}':<{size}}  {meaning}" for name, (default, meaning) in settings().items())


class Environment:
    """The variables of the commands: those chosen in the console (set, load) over the process's, over the .env."""

    def __init__(self, env_path: Path | None):
        self.path = env_path
        self.dotenv = {k: v for k, v in dotenv_values(env_path).items() if v is not None} if env_path else {}
        self.chosen: dict[str, tuple[str, str]] = {}  # name -> (value, origin: "set" or the file loaded)

    def value(self, name: str, default: str = "") -> tuple[str, str]:
        """The value of a variable for the next command, and where it comes from."""
        if name in self.chosen:
            return self.chosen[name]
        for origin, found in (("ambiente", os.environ), (".env", self.dotenv)):
            if name in found:
                return found[name], origin
        return default, "default"

    def for_command(self) -> dict[str, str]:
        """The environment of a command (run.py loads the .env without overriding it)."""
        return dict(os.environ) | {name: value for name, (value, _) in self.chosen.items()}


def shown(name: str, value: str) -> str:
    """A value as the console shows it: never a secret."""
    return "(nascosto)" if SECRET.search(name) and value else value or '""'


# ---------------------------------------------------------------- folders and files


def is_problem(path: Path) -> bool:
    """Whether a folder is a problem's (it has problem.md)."""
    return (path / "problem.md").is_file()


def one_line(folder: Folder) -> str:
    """A problem's folder in one line: instances, encodings, the outcome of the one kept, a command running."""
    k = folder.kept()
    run = folder.run(k) if k else None
    right, running = right_of(run), running_of(folder)
    text = f"{len(folder.instances())} istanze · {len(folder.encodings())} encoding"
    if run:
        text += f" · l'encoding {k}: {run['status']}" + (f", {right[0]}/{right[1]} istanze giuste" if right else "")
    return text + (f" · in corso: {running['command']}" if running else "")


def short(path: Path) -> str:
    """A path from tigerASP's folder, else from home (~), else whole."""
    for base, name in ((ROOT, ROOT.name), (Path.home(), "~")):
        if path.is_relative_to(base):
            return name if path == base else f"{name}/{path.relative_to(base)}"
    return str(path)


def size_of(file: Path) -> int:
    """The bytes of a file (0 when there is none)."""
    return file.stat().st_size if file.exists() else 0


def read_from(file: Path, place: int) -> bytes:
    """A file from byte place to its end (nothing when there is no file)."""
    if not file.exists():
        return b""
    with file.open("rb") as f:
        f.seek(place)
        return f.read()


def json_lines(data: bytes) -> list[dict]:
    """The JSON objects of some lines (unreadable ones skipped)."""
    found = []
    for line in data.decode("utf-8", errors="replace").splitlines():
        try:
            found.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return found


def read_events(file: Path, place: int) -> tuple[list[dict], int]:
    """The JSON lines of a file from byte place on, and where the next read starts (a line not ended yet waits)."""
    data = read_from(file, place)
    end = data.rfind(b"\n") + 1
    return json_lines(data[:end]), place + end


def last_events(file: Path, n: int) -> list[dict]:
    """The last n JSON lines of a file (from its last TAIL bytes)."""
    size = size_of(file)
    data = read_from(file, max(0, size - TAIL))
    if size > TAIL:
        data = data[data.find(b"\n") + 1:]  # the first line is cut
    return json_lines(data)[-n:]


def event_line(e: dict) -> tuple[str, str]:
    """An action of the agent as a line of the log, with its style."""
    kind, text = e.get("kind", ""), " ".join(str(e.get("text", "")).split())
    clock = time.strftime("%H:%M:%S ", time.localtime(e.get("time", 0)))
    if kind == "state":
        return f"{clock}── {text} ──", "cyan"
    if kind == "tool":
        return f"{clock}  · {text[:400]}", "dim"
    if kind == "run":
        return clock + text, {"correct": "green", None: ""}.get(e.get("status"), "red")
    return clock + text, {"encoding": "bold", "command": "bold", "vote": "magenta", "decision": "magenta",
                          "failure": "red", "error": "red", "end": "dim"}.get(kind, "")


def llm_line(e: dict) -> str:
    """What the LLM does, from an event of live.jsonl."""
    if e.get("status") == "answered":
        return "LLM: ha risposto" + (f" in {e['seconds']} s" if e.get("seconds") else "") + \
            (f", {e['tokens']} token" if e.get("tokens") else "")
    if e.get("status") == "waiting":
        return "LLM: in attesa"
    return "LLM: " + " ".join(str(e.get("text", "")).split())


def is_result(line: str) -> bool:
    """Whether a line of a log is the JSON run.py prints at its end."""
    try:
        found = json.loads(line)
    except json.JSONDecodeError:
        return False
    return isinstance(found, dict) and bool({"encoding", "subtasks"} & set(found))


def completions(before: str) -> tuple[int, list[str]]:
    """Tab completion of the text before the cursor: where its last word starts, and what that word can become (the
    first word: a command; then a path, only folders after cd)."""
    start = before.rfind(" ") + 1
    word = before[start:]
    if not before[:start].strip():
        return start, [w for w in WORDS if w.startswith(word)]
    if word in (".", ".."):
        word += "/"
    tail = "" if not word or word.endswith("/") else Path(word).name
    prefix = word[:len(word) - len(tail)]
    folders_only = before.split()[0] == "cd"
    try:
        entries = sorted(Path(prefix or ".").expanduser().iterdir())
    except OSError:
        return start, []
    return start, [prefix + p.name + ("/" if p.is_dir() else "") for p in entries
                   if p.name.startswith(tail) and (tail.startswith(".") or not p.name.startswith("."))
                   and (p.is_dir() or not folders_only)]


# ---------------------------------------------------------------- the console, without the screen


class Pane:
    """The lines of one side (text, style), and how many lines back it is scrolled (0: it follows the end)."""

    def __init__(self):
        self.lines: list[tuple[str, str]] = []
        self.back = 0

    def add(self, text: str, style: str = "") -> None:
        """Lines at the end; a pane scrolled back keeps its view."""
        new = [(part, style) for part in str(text).split("\n")]
        self.lines += new
        if self.back:
            self.back += len(new)
        del self.lines[:-KEPT]

    def clear(self) -> None:
        self.lines, self.back = [], 0


@dataclass
class Job:
    """A command of the agent running in the background; start: where its output begins in terminal.log."""
    folder: Folder
    line: str
    process: subprocess.Popen
    start: int
    since: float = field(default_factory=time.time)
    stopped: bool = False


class Watch:
    """The folder the log follows: its history.jsonl and live.jsonl, each read from where the last read ended."""

    def __init__(self, folder: Folder):
        self.folder = folder
        self.files = [folder.path / "history.jsonl", folder.path / "live.jsonl"]
        self.places = [size_of(f) for f in self.files]
        self.llm = ""  # what the LLM does now
        self.state = ""  # the state of the FSM: "direct: PLAN", "S1: DEBUG", ...
        self.where, self.step, self.seen = "", "", set()  # its piece of code, its step, the steps it went through
        for e in last_events(self.files[0], TAIL):
            self.moved(e)

    def moved(self, event: dict) -> None:
        """A state event: the step of the FSM now, and the ones its piece of code went through (from scratch on another piece)."""
        if event.get("kind") != "state":
            return
        self.state, where, self.step = event["text"], event.get("where", ""), event.get("state", "")
        if where != self.where:
            self.where, self.seen = where, set()
        self.seen.add(self.step)

    def new(self) -> list[dict]:
        """The actions written since the last read."""
        events, self.places[0] = read_events(self.files[0], self.places[0])
        live, self.places[1] = read_events(self.files[1], self.places[1])
        for e in events:
            self.moved(e)
        for e in live:
            if e.get("kind") == "llm":
                self.llm = llm_line(e)
        return events


class Console:
    """What the two panes say, and the commands of a line: the folder, the job, the command of cmd, the log."""

    def __init__(self, options: list[str] | None = None, env_path: Path | None = None):
        self.left, self.right = Pane(), Pane()
        self.options = options or []  # given to every run.py
        self.env = Environment(env_path)
        self.before = Path.cwd()  # for cd -
        self.job: Job | None = None
        self.watch: Watch | None = None
        self.shell: subprocess.Popen | None = None  # the command of cmd
        self.output: queue.Queue = queue.Queue()  # its lines, from a thread
        self.page: list[str] = []  # a text shown on the whole screen, as man shows it (help); [] when none
        self.top = 0  # its first line shown

    def show(self, text: str) -> None:
        """A text on the whole screen, from its top (q closes it)."""
        self.page, self.top = text.splitlines(), 0

    def say(self, text: str = "", style: str = "") -> None:
        """Lines in the console."""
        self.left.add(text, style)

    @property
    def folder(self) -> Folder | None:
        """The folder the console is in, when it is a problem's."""
        return Folder(Path.cwd()) if is_problem(Path.cwd()) else None

    def prompt(self) -> str:
        return short(Path.cwd()) + (" ★" if self.folder else "") + " › "

    def do(self, line: str) -> bool:
        """One line of the user; False to quit."""
        self.say(self.prompt() + line, "cmd")
        word, _, rest = line.partition(" ")
        rest = rest.strip()
        if word in ("quit", "exit"):
            if self.job:
                self.say(f"{self.job.line} continua in background su {short(self.job.folder.path)}", "yellow")
            return False
        actions = {"cd": self.cd, "ls": self.ls, "new": self.new, "cmd": self.cmd, "env": self.list_env, "set": self.set,
                   "load": self.load, "unset": self.unset, "history": lambda n: self.history(int(n or BACKLOG)),
                   "pwd": lambda _: self.where(), "status": lambda _: self.where(), "problem_list": lambda _: self.problem_list(),
                   "stop": lambda _: self.stop(), "clear": lambda _: self.left.clear(), "help": lambda _: self.show(f"{HELP}\n\n{VARIABLES}\n{variables()}")}
        try:
            if word in actions:
                actions[word](rest)
            elif match := COMMAND.match(" ".join(line.split())):
                self.command(match[1], int(match[2]) if match[2] else None, match[3])
            elif line:
                self.say(f"comando sconosciuto: {line} (help per l'elenco)", "yellow")
        except Exception as e:  # noqa: BLE001 - a line that fails never ends the console
            self.say(f"errore: {e}", "red")
        return True

    # ------------------------------------------------------------ folders

    def cd(self, given: str) -> None:
        """Go to a folder (none: tigerASP's; -: the one before)."""
        target = self.before if given == "-" else Path(given).expanduser() if given else ROOT
        if not target.is_dir():
            return self.say(f"cd: {given}: non è una cartella", "yellow")
        self.before = Path.cwd()
        os.chdir(target)
        if self.folder:
            self.say("★ " + one_line(self.folder), "dim")

    def where(self) -> None:
        """Where the console is, and the problem's status there."""
        self.say(str(Path.cwd()), "dim")
        folder = self.folder
        if not folder:
            return self.say("non è la cartella di un problema (non c'è problem.md)", "dim")
        title = (folder.problem().splitlines() or [""])[0].lstrip("# ")
        self.say(f"★ {title}: {one_line(folder)}")
        if decomposition := folder.decomposition():
            self.say(f"decomposizione: {len(decomposition.subtasks)} subtask")

    def ls(self, given: str) -> None:
        """The content of a folder, folders first; a problem's is marked ★, with its status."""
        path = Path(given).expanduser() if given else Path.cwd()
        if not path.is_dir():
            return self.say(f"ls: {given}: non è una cartella", "yellow")
        entries = sorted((p for p in path.iterdir() if not p.name.startswith(".")), key=lambda p: (not p.is_dir(), p.name))
        for p in entries:
            if p.is_dir() and is_problem(p):
                self.say(f"★ {p.name}/  {one_line(Folder(p))}", "cyan")
            elif p.is_dir():
                self.say(f"  {p.name}/", "blue")
            else:
                self.say(f"  {p.name}")
        if not entries:
            self.say("(vuota)", "dim")

    def problem_list(self) -> None:
        """The benchmark problems, one per line, with their instances."""
        self.say("problemi del benchmark (new NOME):")
        for p in sorted(p for p in PROBLEMS.iterdir() if is_problem(p)):
            given = [f for f in (p / "instances").glob("*.lp") if f.stem != "example"]
            self.say(f"  {p.name:<22} {len(given)} istanze")

    def new(self, name: str) -> None:
        """A folder from a benchmark problem, as a benchmark makes it; the console goes there."""
        if not name or not is_problem(PROBLEMS / name):
            return self.say(f"problema sconosciuto: {name or '(nessuno)'} (problem_list per l'elenco)", "yellow")
        import bench  # only here: it loads the benchmark's code
        found = bench.load_problem(PROBLEMS / name)  # only this one: the expected outputs may need clingo runs
        folder = bench.prepare_folder(found, SINGLE / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}")
        folder.event("command", "folder made from the benchmark problem " + name)
        self.cd(str(folder.path))

    def history(self, n: int) -> None:
        """The log again, from the last n actions."""
        if not self.watch:
            return self.say("il log non segue nessuna cartella: vai nella cartella di un problema", "yellow")
        self.start_watch(self.watch.folder, n)

    # ------------------------------------------------------------ environment variables

    def list_env(self, text: str) -> None:
        """The variables the agent reads (those whose name or meaning has text): value, origin, meaning."""
        rows = [(name, *self.env.value(name, default), meaning) for name, (default, meaning) in settings().items()
                if text.upper() in name or text.lower() in meaning.lower()]
        if not rows:
            return self.say(f"nessuna variabile con {text}", "yellow")
        size = max(len(row[0]) for row in rows)
        for name, value, origin, meaning in rows:
            style = {"default": "dim", "ambiente": "", ".env": ""}.get(origin, "bold")  # bold: chosen here
            self.say(f"{name:<{size}} {shown(name, value)[:40]} ({origin})" + (f" · {meaning}" if meaning else ""), style)

    def set(self, text: str) -> None:
        """NAME=VALUE (or NAME VALUE) for the next commands."""
        name, sep, value = text.partition("=") if "=" in text else text.partition(" ")
        name, value = name.strip(), value.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_]\w*", name):
            return self.say("uso: set NOME=VALORE", "yellow")
        if len(value) > 1 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        self.env.chosen[name] = (value, "set")
        self.say(f"{name} = {shown(name, value)} per i prossimi comandi")
        if name not in settings():
            self.say("l'agente non legge questa variabile: controlla il nome (env per l'elenco)", "yellow")

    def load(self, given: str) -> None:
        """The variables of an env file (NAME=VALUE lines, # comments) for the next commands."""
        path = Path(given).expanduser()
        if not given or not path.is_file():
            return self.say("uso: load FILE (un file .env)" + (f": {given} non è un file" if given else ""), "yellow")
        found = {k: v for k, v in dotenv_values(path).items() if v is not None}
        if not found:
            return self.say(f"{given}: nessuna variabile NOME=VALORE", "yellow")
        self.env.chosen |= {name: (value, path.name) for name, value in found.items()}
        self.say(f"da {short(path.resolve())}, per i prossimi comandi: " + ", ".join(f"{n}={shown(n, v)}" for n, v in found.items()))
        unknown = [n for n in found if n not in settings() and not SECRET.search(n)]
        if unknown:
            self.say("l'agente non legge: " + ", ".join(unknown), "dim")

    def unset(self, name: str) -> None:
        """Remove a variable chosen with set or load."""
        if not self.env.chosen.pop(name, None):
            return self.say(f"{name}: non impostata con set o load", "yellow")
        value, origin = self.env.value(name, settings().get(name, ("", ""))[0])
        self.say(f"{name} torna a {shown(name, value)} ({origin})")

    # ------------------------------------------------------------ a command of the shell (cmd)

    def cmd(self, line: str) -> None:
        """Run a command of the shell where the console is, in the background; its output comes in the console."""
        if not line:
            return self.say("uso: cmd COMANDO (es. cmd ls -la)", "yellow")
        if self.shell:
            return self.say("è già in corso un cmd (Ctrl-C per fermarlo)", "yellow")
        self.shell = subprocess.Popen(line, shell=True, cwd=Path.cwd(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      stdin=subprocess.DEVNULL, env=self.env.for_command(), start_new_session=True)
        threading.Thread(target=self.read_shell, args=(self.shell,), daemon=True).start()

    def read_shell(self, process: subprocess.Popen) -> None:
        """In a thread: the lines of the command into the queue, then None."""
        for raw in process.stdout:
            self.output.put(raw.decode("utf-8", errors="replace").rstrip("\n"))
        self.output.put(None)

    def shell_output(self) -> None:
        """The lines of the command written since the last look, and its end."""
        while not self.output.empty():
            line = self.output.get()
            if line is not None:
                self.say(line)
                continue
            code = self.shell.wait()
            if code:
                self.say(f"(codice di uscita {code})", "red" if code > 0 else "yellow")
            self.shell = None

    def interrupt(self) -> None:
        """Ctrl-C: stop the command of cmd, else the job."""
        self.say("^C", "cmd")
        if self.shell:
            kill(self.shell)
        elif self.job:
            self.stop()

    # ------------------------------------------------------------ a command of the agent (the job)

    def command(self, command: str, k: int | None, use: str | None = None) -> None:
        """Start a command of run.py on the folder the console is in, in the background (use: its --use)."""
        folder = self.folder
        if self.job:
            return self.say(f"è già in corso {self.job.line} su {short(self.job.folder.path)} (stop per fermarlo)", "yellow")
        if not folder:
            return self.say("qui non c'è problem.md: vai con cd nella cartella di un problema, o new PROBLEMA", "yellow")
        if running := running_of(folder):
            return self.say(f"su questa cartella è già in corso {running['command']} (da un altro processo)", "yellow")
        line = command + (f" --encoding-n={k}" if k else "") + (f" --use={use}" if use is not None else "")
        log_file = folder.path / "terminal.log"
        with log_file.open("a", encoding="utf-8") as log:
            log.write(f"\n$ {line}\n")
            log.flush()
            args = [sys.executable, str(ROOT / "run.py"), str(folder.path), *line.split(), *self.options]
            process = subprocess.Popen(args, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                       env=self.env.for_command(), start_new_session=True)
        self.job = Job(folder, line, process, size_of(log_file))
        chosen = " ".join(f"{n}={shown(n, v)}" for n, (v, _) in self.env.chosen.items())
        self.say(f"{line} avviato su {short(folder.path)}" + (f" con {chosen}" if chosen else ""), "green")

    def stop(self) -> None:
        """Stop the job (the whole process group of run.py); without one, the command running on the folder the
        console is in, started elsewhere (another console, run.py in a shell), but never a benchmark."""
        job = self.job
        if not job:
            return self.stop_other()
        kill(job.process, wait=10)
        job.stopped = True
        (job.folder.path / "running.json").unlink(missing_ok=True)
        job.folder.event("end", f"{job.line} stopped from the console")

    def stop_other(self) -> None:
        """Stop the run.py that running.json of this folder names (TERM to its group when it leads one)."""
        running = running_of(self.folder) if self.folder else None
        if not running:
            return self.say("nessun comando in corso qui", "yellow")
        pid = running["pid"]
        if "bench.py" in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace"):
            return self.say(f"è un benchmark (pid {pid}): fermarlo ferma tutti i suoi problemi; se vuoi, cmd kill {pid}", "yellow")
        try:
            os.killpg(pid, signal.SIGTERM) if os.getpgid(pid) == pid else os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        (self.folder.path / "running.json").unlink(missing_ok=True)
        self.folder.event("end", f"{running['command']} stopped from the console")
        self.say(f"{running['command']} (pid {pid}, un altro processo): fermato", "yellow")

    def tick(self) -> None:
        """A look at everything that runs: the output of cmd, the log, the end of the job."""
        self.shell_output()
        target = self.job.folder if self.job else self.folder
        if not target:
            self.watch = None
        elif not self.watch or self.watch.folder.path != target.path:
            self.start_watch(target, BACKLOG)
        self.follow()
        if self.job and self.job.process.poll() is not None:
            self.ended(self.job)

    def start_watch(self, folder: Folder, n: int) -> None:
        """The log follows a folder, from its last n actions."""
        self.watch = Watch(folder)
        self.right.clear()
        self.right.add(f"── {short(folder.path)} ──", "bold")
        for e in last_events(self.watch.files[0], n):
            self.right.add(*event_line(e))

    def follow(self) -> None:
        """The new actions of the folder followed, in the log."""
        for e in self.watch.new() if self.watch else []:
            self.right.add(*event_line(e))

    def ended(self, job: Job) -> None:
        """The job ended: its result (run.py's last JSON line, then the report, in the log) or the end of its output."""
        self.job = None
        self.follow()
        if self.watch:
            self.watch.llm = ""
        if job.stopped:
            return self.say(f"{job.line}: fermato", "yellow")
        lines = read_from(job.folder.path / "terminal.log", job.start).decode("utf-8", errors="replace").splitlines()
        at = next((i for i in reversed(range(len(lines))) if is_result(lines[i])), None)
        code = job.process.returncode
        if code or at is None:
            self.say(f"{job.line}: finito con il codice {code}; la fine di terminal.log è a destra", "red")
            return self.right.add("\n".join(lines[-15:]), "red")
        result = json.loads(lines[at])
        status = result.get("status", "")
        self.say(f"{job.line} finito: " + ", ".join(f"{k} {v}" for k, v in result.items()),
                 "green" if status == "correct" else "red" if status else "")
        if report := "\n".join(lines[at + 1:]).strip():
            self.right.add(report)


def kill(process: subprocess.Popen, wait: float = 0) -> None:
    """Stop a process and its children (its own session): TERM, then KILL after wait seconds."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
        if wait:
            process.wait(timeout=wait)
    except ProcessLookupError:
        pass
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)


# ---------------------------------------------------------------- the screen (curses)

COLORS = {"red": curses.COLOR_RED, "green": curses.COLOR_GREEN, "yellow": curses.COLOR_YELLOW, "blue": curses.COLOR_BLUE,
          "magenta": curses.COLOR_MAGENTA, "cyan": curses.COLOR_CYAN}
# The state machine of a piece of code, drawn above the log: a wide drawing, and a narrow one for a narrow pane.
FSM_DRAWINGS = (("ANALYZE ─▶ PLAN ─┬─▶ ┌ WRITE  FIX  DEBUG  GROUND ┐ ─┬─▶ DONE",
                 "                 │   └───── ↺ dopo ogni run ─────┘  ├─▶ STOP",
                 "                 └──────────────────────────────────┴─▶ DECOMPOSE"),
                ("ANALYZE▶PLAN┬▶[WRITE FIX DEBUG GROUND]┬▶DONE",
                 "            │  ↺ dopo ogni run        ├▶STOP",
                 "            └─────────────────────────┴▶DECOMPOSE"))
FSM_STATES = ("ANALYZE", "PLAN", "WRITE", "FIX", "DEBUG", "GROUND", "DONE", "STOP", "DECOMPOSE")
ALT_UP, ALT_DOWN = (566, 567), (525, 526)  # xterm's codes of Alt-↑ and Alt-↓


def fitted(text: str, room: int) -> str:
    """A line on one row: what does not fit is cut, with …."""
    text = text.expandtabs(4)
    return text if len(text) <= room else text[:max(room - 1, 0)] + "…"


class Screen:
    """The console on a curses screen: the two panes, the line being typed, the keys."""

    def __init__(self, scr, console: Console):
        self.scr, self.console = scr, console
        self.text, self.at = "", 0  # the line being typed, the cursor in it
        self.past: list[str] = []  # the lines typed
        self.back_in = 0  # how far back in them (↑ ↓)
        curses.raw()  # Ctrl-C is a key, not a signal
        scr.keypad(True)
        scr.timeout(TICK)
        curses.start_color()
        curses.use_default_colors()
        self.attrs = {"": curses.A_NORMAL, "dim": curses.A_DIM, "bold": curses.A_BOLD, "head": curses.A_REVERSE}
        for i, (name, color) in enumerate(COLORS.items(), 1):
            curses.init_pair(i, color, -1)
            self.attrs[name] = curses.color_pair(i)
        self.attrs["cmd"] = self.attrs["cyan"] | curses.A_BOLD
        self.attrs["now"] = self.attrs["yellow"] | curses.A_REVERSE | curses.A_BOLD  # the state of the FSM now

    def run(self) -> None:
        """Look, draw, read a key; until quit."""
        while True:
            self.console.tick()
            self.draw()
            try:
                key = self.scr.get_wch()
            except curses.error:  # no key in TICK
                continue
            if self.key(key) is False:
                return

    # ------------------------------------------------------------ keys

    def key(self, key) -> bool | None:
        """One key; False to quit."""
        if self.console.page:
            return self.page_key(key)
        c, text, at = self.console, self.text, self.at
        page = max(self.scr.getmaxyx()[0] - 4, 1)
        if key in ("\n", "\r", curses.KEY_ENTER):
            return self.enter()
        if key == "\x04" and not text:  # Ctrl-D on an empty line
            return c.do("quit")
        if key == "\x03" and (c.shell or c.job):  # Ctrl-C stops what runs
            c.interrupt()
        elif key == "\x03":  # else it empties the line
            self.edit("", 0)
        elif key in (curses.KEY_BACKSPACE, "\x7f", "\x08") and at:
            self.edit(text[:at - 1] + text[at:], at - 1)
        elif key in (curses.KEY_DC, "\x04"):  # Delete, Ctrl-D
            self.edit(text[:at] + text[at + 1:], at)
        elif key == curses.KEY_LEFT:
            self.at = max(at - 1, 0)
        elif key == curses.KEY_RIGHT:
            self.at = min(at + 1, len(text))
        elif key in (curses.KEY_HOME, "\x01"):  # Ctrl-A
            self.at = 0
        elif key in (curses.KEY_END, "\x05"):  # Ctrl-E
            self.at = len(text)
        elif key == "\x15":  # Ctrl-U: up to the cursor
            self.edit(text[at:], 0)
        elif key == "\x0b":  # Ctrl-K: from the cursor
            self.edit(text[:at], at)
        elif key == "\x17":  # Ctrl-W: the word before
            start = text[:at].rstrip().rfind(" ") + 1
            self.edit(text[:start] + text[at:], start)
        elif key in (curses.KEY_UP, curses.KEY_DOWN):
            self.browse(1 if key == curses.KEY_UP else -1)
        elif key == "\t":
            self.complete()
        elif key in (curses.KEY_PPAGE, curses.KEY_NPAGE):
            scroll(c.left, page if key == curses.KEY_PPAGE else -page)
        elif key in (curses.KEY_SPREVIOUS, curses.KEY_SNEXT):
            scroll(c.right, page if key == curses.KEY_SPREVIOUS else -page)
        elif key in ALT_UP + ALT_DOWN:
            scroll(c.right, 3 if key in ALT_UP else -3)
        elif key == "\x0c":  # Ctrl-L
            self.scr.clear()
        elif isinstance(key, str) and key.isprintable():
            self.edit(text[:at] + key + text[at:], at + 1)
        return None

    def page_key(self, key) -> None:
        """A key on a text shown on the whole screen: ↑ ↓ j k a line, PgUp PgDn b space a page, Home End g G the ends,
        q (or Esc, Ctrl-C) closes it."""
        c, rows = self.console, max(self.scr.getmaxyx()[0] - 1, 1)
        if key in ("q", "Q", "\x1b", "\x03"):
            c.page = []
            return
        moves = {curses.KEY_UP: -1, "k": -1, curses.KEY_DOWN: 1, "j": 1, "\n": 1, "\r": 1, curses.KEY_PPAGE: -rows,
                 "b": -rows, curses.KEY_NPAGE: rows, " ": rows, curses.KEY_HOME: -len(c.page), "g": -len(c.page),
                 curses.KEY_END: len(c.page), "G": len(c.page)}
        if key in moves:
            c.top = min(max(c.top + moves[key], 0), max(len(c.page) - rows, 0))

    def edit(self, text: str, at: int) -> None:
        self.text, self.at = text, at

    def enter(self) -> bool:
        """The line typed goes to the console."""
        line = self.text.strip()
        if line and self.past[-1:] != [line]:
            self.past.append(line)
        self.edit("", 0)
        self.back_in = self.console.left.back = 0
        return self.console.do(line)

    def browse(self, step: int) -> None:
        """↑ ↓: the lines typed before."""
        if self.past:
            self.back_in = min(max(self.back_in + step, 0), len(self.past))
            line = self.past[-self.back_in] if self.back_in else ""
            self.edit(line, len(line))

    def complete(self) -> None:
        """Tab: the one candidate, else what all candidates share, else their list."""
        start, found = completions(self.text[:self.at])
        if not found:
            return
        common = os.path.commonprefix(found)
        if len(found) == 1 and not common.endswith("/"):
            common += " "
        if len(common) > self.at - start:
            self.edit(self.text[:start] + common + self.text[self.at:], start + len(common))
        elif len(found) > 1:
            self.console.say("  ".join(found[:60]) + (" …" if len(found) > 60 else ""), "dim")

    # ------------------------------------------------------------ drawing

    def put(self, y: int, x: int, text: str, room: int, style: str = "") -> None:
        """Text at a place, at most room cells (curses fails on the last cell of the screen: ignored)."""
        try:
            self.scr.addnstr(y, x, text, max(room, 0), self.attrs.get(style, curses.A_NORMAL))
        except curses.error:
            pass

    def pane(self, pane: Pane, x: int, rows: int, room: int, top: int = 1) -> None:
        """The lines of a pane that fit, from row top, as far back as it is scrolled."""
        pane.back = min(pane.back, max(len(pane.lines) - rows, 0))
        end = len(pane.lines) - pane.back
        for y, (text, style) in enumerate(pane.lines[max(end - rows, 0):end], top):
            self.put(y, x, fitted(text, room), room, style)

    def about(self) -> str:
        """The header of the log: the folder followed, the command running there."""
        c = self.console
        if not c.watch:
            return " agente · nessuna cartella di un problema"
        text = f" agente · FSM {c.watch.state or '-'} · {short(c.watch.folder.path)}"
        if c.job:
            spent = int(time.time() - c.job.since)
            return text + f" · {c.job.line} da {spent // 60}m{spent % 60:02d}s"
        running = running_of(c.watch.folder)
        return text + (f" · in corso: {running['command']} (un altro processo)" if running else "")

    def draw(self) -> None:
        """Headers, panes, the line of the LLM, the line being typed."""
        c, scr = self.console, self.scr
        h, w = scr.getmaxyx()
        scr.erase()
        if h < 5 or w < 40:
            self.put(0, 0, "finestra troppo piccola", w)
            return scr.refresh()
        if c.page:
            return self.draw_page(h, w)
        lw = max(30, int(w * LEFT))  # the console; the log from lw + 1
        rx, rw = lw + 1, w - lw - 1
        self.put(0, 0, fitted(f" console · {short(Path.cwd())}", lw).ljust(lw), lw, "head")
        self.put(0, rx, fitted(self.about(), rw).ljust(rw), rw, "head")
        for y in range(h):
            self.put(y, lw, "│", 1, "dim")
        self.pane(c.left, 0, h - 2, lw)
        drawn = self.draw_fsm(rx, rw) if c.watch and h >= 16 else 0
        self.pane(c.right, rx, h - 2 - drawn, rw, 1 + drawn)
        scrolled = [name for name, p in (("console", c.left), ("log", c.right)) if p.back]
        status = (c.watch.llm or "LLM: fermo") if c.watch else ""
        self.put(h - 1, rx, fitted(status + (f"  [scorri: {', '.join(scrolled)}]" if scrolled else ""), rw - 1), rw - 1, "dim")
        prompt = c.prompt()
        if len(prompt) > lw // 2:
            prompt = "…" + prompt[-(lw // 2):]
        room = lw - len(prompt) - 1
        first = max(0, self.at - room)  # the line scrolls to keep the cursor in view
        self.put(h - 1, 0, prompt, len(prompt), "cmd")
        self.put(h - 1, len(prompt), self.text[first:first + room], room)
        scr.move(h - 1, len(prompt) + self.at - first)
        scr.refresh()

    def draw_fsm(self, x: int, room: int) -> int:
        """The state machine under the header of the log, the drawing that fits: the state now highlighted, the ones
        its piece of code went through in green; then a line with the piece. The rows it took (0: none fits)."""
        drawing = next((d for d in FSM_DRAWINGS if max(map(len, d)) <= room), None)
        if not drawing:
            return 0
        watch = self.console.watch
        for y, line in enumerate(drawing, 1):
            self.put(y, x, line, room, "dim")
            for name in FSM_STATES:
                if (at := line.find(name)) >= 0:  # each name is in one line, once
                    style = "now" if name == watch.step else "green" if name in watch.seen else ""
                    self.put(y, x + at, name, len(name), style)
        piece = f" {watch.where or 'nessuno stato ancora'} "
        self.put(len(drawing) + 1, x, ("──" + piece).ljust(room, "─"), room, "dim")
        return len(drawing) + 1

    def draw_page(self, h: int, w: int) -> None:
        """The text shown on the whole screen from its line top, and at the bottom where it is and how to move, as man."""
        c, rows = self.console, h - 1
        c.top = min(c.top, max(len(c.page) - rows, 0))  # the window may have grown
        for y, line in enumerate(c.page[c.top:c.top + rows]):
            self.put(y, 0, fitted(line, w), w)
        end = min(c.top + rows, len(c.page))
        where = "tutto" if len(c.page) <= rows else "fine" if end == len(c.page) else f"{end * 100 // len(c.page)}%"
        status = f" help · righe {c.top + 1}-{end} di {len(c.page)} ({where}) · ↑ ↓ PgUp PgDn spazio · q per uscire "
        self.put(h - 1, 0, fitted(status, w - 1), w - 1, "head")
        self.scr.move(h - 1, min(len(status), w - 1))
        self.scr.refresh()


def scroll(pane: Pane, lines: int) -> None:
    """Scroll a pane back (lines > 0) or forward."""
    pane.back = max(pane.back + lines, 0)


def not_ready(console: Console, args) -> list[str]:
    """What the servers lack for the commands of the console, with the variables they will get (the .env, the
    environment, --model, --workers): [] when every LLM server answers with its model and the embedder is there."""
    from core.llm import LLM
    from support import workers as workers_of
    saved = dict(os.environ)
    os.environ.update({k: v for k, v in console.env.dotenv.items() if k not in os.environ})
    try:
        llm = LLM.from_env()
        llm.model = args.model or llm.model
        return missing(workers_of.load(args.workers, llm))
    finally:
        os.environ.clear()
        os.environ.update(saved)


def main() -> None:
    args = parser_with(__doc__, OPTIONS).parse_args()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("chat.py needs a terminal")
    options = [f"--votes={args.votes}"] + [f"--{name}={value}" for name, value in
                                           (("workers", args.workers), ("model", args.model), ("env", args.env)) if value]
    options += ["--no-stream"] if args.no_stream else []
    if args.folder:
        os.chdir(args.folder.expanduser())
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:  # the terminal's locale is not installed here (e.g. it_IT.UTF-8 over ssh)
        locale.setlocale(locale.LC_ALL, "C.UTF-8")
    os.environ.setdefault("ESCDELAY", "25")  # Esc without delay
    console = Console(options, args.env or env_file())
    if problems := not_ready(console, args):
        raise SystemExit("tigerASP non parte:\n" + "\n".join(f"- {p}" for p in problems) +
                         f"\nImpostali in {short(console.env.path) if console.env.path else 'tigerASP/.env'} (vedi .env.example), "
                         "o avvia l'Ollama locale (ollama serve) e scarica i modelli.")
    console.say(f"tigerASP v4 · {f'settings: {short(console.env.path)}' if console.env.path else 'nessun .env'} · help per i comandi",
                "bold")
    for line in START:
        console.say(line, "dim")
    if console.folder:
        console.say("★ " + one_line(console.folder), "dim")
    curses.wrapper(lambda scr: Screen(scr, console).run())


if __name__ == "__main__":
    main()
