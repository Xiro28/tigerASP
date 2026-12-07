"""The tools of the agent, on the folder of its problem. They are deterministic: the model gives only contents (a path,
the text of a file, keywords) and the framework does the rest, so there is no command to get wrong.

    ls                list the files of the folder (or of a folder in it)
    cat               read a file; a long one in blocks (BLOCK_LINES lines, BLOCK_CHARS characters at most); a template
                      of templates/ without its wrapping (__template__, __doc__, __end__), which the framework adds
    next_block        the next block of the file read with cat
    grep              search the files for a regular expression (a template without its wrapping, as cat shows it)
    echo              write a file (never problem.md or instances/)
    time              measure a run of an encoding file on an instance: seconds of grounding and solving, ground rules
    clingo            run ASP code (or a file) on an instance, with its templates expanded by dumbo-asp
    search_templates  the k templates of the library closest to some keywords (core/template_search.py)
    read_skill        a skill: the procedure for one kind of work in ASP (core/prompts/skills/), listed by name in the
                      system prompt and read when the step needs it
    think             reason on a question: the agent answers without reasoning, and reasons only when it calls this
                      tool (run by the agent, core/agent.py: it has the conversation)
"""

import json
import re

from core.asp import run_limited, shorten
from core.llm import skills
from core.folder import FRAMEWORK, INPUTS, Folder
from core.templater import expand, located, unwrapped
from core.template_search import DESCRIPTION as SEARCH, Search

RESULT_CHARS = 6000  # a result longer than this is cut
BLOCK_LINES = 80  # lines of a block of a file read with cat
BLOCK_CHARS = 3000  # characters of a block of a file read with cat
ADAPT = ("\n\nA template whose predicates have other arguments than yours (a pair (R,C) where you have R,C, a size where "
         "you have another number) still applies: rename its predicates to predicates of your own and write rules around "
         "the application that convert, before it (given((R,C),V) :- clue(R,C,V).) and after it (out(R,C,V) :- "
         "cell((R,C),V).). Try it with clingo before you write the code it already has.")
THINK = ("Reason step by step on a question, with all the time you need: your answers are written without reasoning, "
         "so call this when something needs thought (the choice of a strategy, why an encoding fails, a hard rule). "
         "The result is your conclusions; your reasoning itself is not kept. Before you call it again, read the result "
         "of your last think: it may already hold the whole solution.")
GROUND = 30  # seconds of grounding of a run of the tools
SOLVE = 30  # seconds of solving of a run of the tools
MODELS = 3  # answer sets shown by clingo
ATOMS = 80  # atoms shown of each answer set


def spec(name: str, description: str, **params: str) -> dict:
    """A tool in the format of the chat APIs: string parameters, those written with a trailing ? optional."""
    properties = {p.rstrip("?"): {"type": "string", "description": d} for p, d in params.items()}
    required = [p for p in params if not p.endswith("?")]
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": {"type": "object", "properties": properties, "required": required}}}


def block(lines: list[str], start: int) -> tuple[str, int]:
    """A block of a file read with cat or next_block: from line start (counted from 0), at most BLOCK_LINES lines and
    BLOCK_CHARS characters (a longer line comes alone, cut); its text and where the next block starts."""
    end, size = start, 0
    while end < len(lines) and end - start < BLOCK_LINES and (end == start or size + len(lines[end]) + 1 <= BLOCK_CHARS):
        size += len(lines[end]) + 1
        end += 1
    return "\n".join(lines[start:end])[:BLOCK_CHARS], end


class Tools:
    """The tools of the agent on one folder."""

    def __init__(self, folder: Folder, llm, templates: list):
        self.folder, self.search = folder, Search(templates, llm)
        self.reading: tuple[list[str], int] | None = None  # the file read in blocks: its lines, where its next block starts

    def specs(self) -> list[dict]:
        """The tools, as the LLM gets them."""
        instance = "the name of an instance (e.g. c1 for instances/c1.lp), or empty for none"
        return [spec("ls", "List the files of the problem folder, with their size.", **{"path?": "a folder in it (default: all)"}),
                spec("cat", f"Read a file of the problem folder. A file longer than {BLOCK_LINES} lines or {BLOCK_CHARS} "
                     "characters comes in blocks: this gives the first one, next_block the next.", path="its path in the folder"),
                spec("next_block", "The next block of the file you are reading with cat."),
                spec("grep", "Search the files of the folder for a regular expression; the matching lines.", pattern="a Python regular expression",
                     **{"path?": "a file or folder in it (default: all)"}),
                spec("echo", "Write a file in the folder (created or replaced): notes, facts to try. Never problem.md, instances/ or "
                     "a file of the framework (encodings/, runs/, subtasks/, templates/, votes/, failures.json, analysis.json).", path="its path in the folder",
                     text="the whole content"),
                spec("time", "Measure a run of an encoding file on an instance: seconds of grounding and of solving, ground rules.",
                     path="the encoding file, e.g. encodings/encoding_2.lp", instance=instance),
                spec("clingo", "Run ASP code with clingo on an instance (templates applied with __apply_template__ are expanded "
                     "by dumbo-asp first): status, answer sets, errors, seconds, ground rules.",
                     **{"code?": "the ASP code", "path?": "or a file of the folder with the code", "instance?": instance}),
                spec("search_templates", SEARCH, keywords="keywords of the piece you need, comma separated"),
                spec("read_skill", "Read a skill of the list in your instructions: the procedure, step by step, for one kind of "
                     "work in ASP. Read it before you do that work, and follow it.", skill="the name of the skill, as the list gives it"),
                spec("think", THINK, question="what to reason about")]

    def __call__(self, name: str, args: dict) -> str:
        """The text result of a tool call; errors are results too."""
        tools = {"ls": self.ls, "cat": self.cat, "grep": self.grep, "echo": self.echo, "time": self.time,
                 "clingo": self.clingo, "search_templates": self.search_templates, "next_block": self.next_block,
                 "read_skill": self.read_skill}
        if name not in tools:
            return f"unknown tool {name}: use one of {', '.join(tools)}"
        try:
            text = tools[name](**{k: str(v) for k, v in args.items() if v is not None})
        except TypeError as e:
            return f"wrong arguments for {name}: {e}"
        except (OSError, ValueError, re.error) as e:
            return f"error: {e}"
        return text if len(text) <= RESULT_CHARS else text[:RESULT_CHARS] + "\n... (cut)"

    def ls(self, path: str = "") -> str:
        lines = self.folder.listing().splitlines()
        return "\n".join(line for line in lines if line.startswith(path.strip("./"))) or f"nothing in {path}"

    def shown(self, file) -> str:
        """The text of a file as cat and grep show it: a template of templates/ without its wrapping (the agent sees
        only the rules of a subtask, the framework wraps them)."""
        text = file.read_text(encoding="utf-8", errors="replace")
        in_templates = file.relative_to(self.folder.path).parts[0] == "templates" and file.suffix == ".lp"
        return unwrapped(text) if in_templates else text

    def cat(self, path: str) -> str:
        file = self.folder.inside(path)
        if not file.is_file() or not self.folder.visible(file):
            return f"there is no file {path} (see ls)"
        text = self.shown(file)
        lines = text.splitlines()
        if len(lines) <= BLOCK_LINES and len(text) <= BLOCK_CHARS:
            self.reading = None
            return text
        self.reading = (lines, 0)
        return self.next_block()

    def next_block(self) -> str:
        if self.reading is None:
            return "no file is being read in blocks: read one with cat"
        lines, start = self.reading
        text, end = block(lines, start)
        self.reading = (lines, end) if end < len(lines) else None
        return text + ("\n... (more of this file: call next_block)" if self.reading else "\n... (the end of the file)")

    def grep(self, pattern: str, path: str = "") -> str:
        found, regex = [], re.compile(pattern)
        root = self.folder.inside(path or ".")
        files = [root] if root.is_file() else sorted(f for f in root.rglob("*") if f.is_file() and self.folder.visible(f))
        for f in files:
            for n, line in enumerate(self.shown(f).splitlines(), 1):
                found += [f"{f.relative_to(self.folder.path)}:{n}: {line}"] if regex.search(line) else []
        return "\n".join(found) or "no match"

    def echo(self, path: str, text: str) -> str:
        relative = self.folder.inside(path).relative_to(self.folder.path)
        if relative.parts[0] in INPUTS:
            return f"{path} is an input of the problem: it cannot be written"
        if not self.folder.visible(self.folder.inside(path)) or relative.parts[0] in FRAMEWORK:
            return (f"{path} is written by the framework, it cannot be written: your answer gives the code, and the framework "
                    "saves it; write your own files elsewhere (e.g. notes/)")
        self.folder.write(str(relative), text)
        return f"written {relative} ({len(text)} characters)"

    def time(self, path: str, instance: str = "") -> str:
        code = self.cat(path)
        if code.startswith("there is no file"):
            return code
        result = self.run(code, instance)
        if isinstance(result, str):
            return result
        times = result.get("times", {})
        return (f"{result['status']}: grounding {times.get('ground', '-')} s, solving {times.get('solve', '-')} s, "
                f"{result.get('rules', 0)} ground rules" + (f"; {located(result['error'], code, self.folder.templates())[0]}" if result["error"] else ""))

    def clingo(self, code: str = "", path: str = "", instance: str = "") -> str:
        code = code or (self.cat(path) if path else "")
        if not code.strip():
            return "give the code, or the path of a file with it"
        result = self.run(code, instance)
        if isinstance(result, str):
            return result
        lines = [f"status: {result['status']}", f"seconds: {json.dumps(result.get('times', {}))}, ground rules: {result.get('rules', 0)}"]
        lines += [f"error: {located(result['error'], code, self.folder.templates())[0]}"] if result["error"] else []
        lines += [f"clingo says: {m}" for m in result["messages"][:10]]
        lines += [f"answer sets (at most {MODELS}, the optimal ones when it optimizes):\n{shorten(result['answers'][-MODELS:], ATOMS)}"] if result["answers"] else []
        return "\n".join(lines)

    def run(self, code: str, instance: str) -> dict | str:
        """clingo on code with its templates expanded and the facts of an instance; a text when it cannot run."""
        program, error, _ = expand(code, self.folder.templates())
        if error:
            return error
        facts = ""
        if instance.strip():
            instances = self.folder.instances()
            name = instance.strip().removesuffix(".lp")
            if name not in instances:
                return f"there is no instance {instance} (the instances: {', '.join(instances)})"
            facts = instances[name]
        optimize = "#minimize" in program or "#maximize" in program or ":~" in program
        return run_limited(program + "\n" + facts, models=0 if optimize else MODELS, timeout=SOLVE, ground_limit=GROUND)

    def read_skill(self, skill: str) -> str:
        found = skills()
        key = skill.strip().removesuffix(".md")
        return found[key][1] if key in found else f"there is no skill {skill} (the skills: {', '.join(found) or 'none'})"

    def search_templates(self, keywords: str) -> str:
        found = self.search(keywords)
        return re.sub(r'^- "', '- "@dumbo/', found, flags=re.M) + ADAPT if found.startswith("- ") else found
