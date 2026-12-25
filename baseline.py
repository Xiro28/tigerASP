"""The model alone (tiger bench -c baseline): one question with the problem and its instances, one answer with the encoding. No steps,
tools, templates, corrections or runs shown to the model: what the agent is measured against."""

from typing import Literal

from pydantic import Field

from agent import CAT_CHARS, Call, level_of, native_call, read, schema_of
from core.asp import without_prolog
from core.folder import Folder
from core.llm import LLM, prompt
from support import runner


class Encoding(Call):
    """The answer: the encoding."""
    tool: Literal["answer"]
    strategy: str = Field(description="what the code does, in one line")
    code: str = Field(description="the whole code, as clingo reads it")


def instances_text(folder: Folder) -> str:
    """The instances the agent can read, with what each must give when it is known, each cut to CAT_CHARS characters."""
    parts = []
    for file in sorted((folder.path / "instances").iterdir()):
        text = file.read_text(encoding="utf-8").strip()
        what = {".lp": "facts of the instance", ".expected": "what must come out of the instance", ".possible": "one valid output, among many, of the instance"}[file.suffix]
        parts.append(f"The {what} {file.stem}:\n{text[:CAT_CHARS]}" + ("\n... (cut)" if len(text) > CAT_CHARS else ""))
    return "\n\n".join(parts) + "\n"


def solve(folder: Folder, llm: LLM) -> int:
    """Ask the encoding once, save it and run it; its number."""
    folder.event("command", "baseline")
    messages = [{"role": "system", "content": prompt("baseline").strip()},
                {"role": "user", "content": prompt("baseline", "task", problem=folder.problem().strip(), instances=instances_text(folder))}]
    message = native_call(llm.chat(messages, think=level_of(llm), schema=schema_of([Encoding], ("DONE",))))
    answer = read(message.get("content") or "", [Encoding])
    path = folder.save_conversation("baseline", messages + [message])
    k = folder.add_encoding(without_prolog(answer.code.strip()) if answer and answer.code.strip() else "% no code",
                            {"step": "code", "phase": "baseline", "state": "WRITE", "strategy": answer.strategy if answer else "", "conversation": path, "templates": []})
    runner.run_encoding(folder, k)
    folder.keep(k)
    return k
