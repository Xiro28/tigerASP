"""agentic-asp-solver (almasp.main) with two changes for the benchmark: its program is the one its validator last
read with get_model (its solver's last message is often prose), and its Ollama client gets tigerASP's NUM_CTX.
Run by baseline/baseline.py with the clone's code on PYTHONPATH."""

import os
import re
from functools import partial

import almasp.graph
import almasp.llm
import almasp.workflow
from almasp.main import cli
from almasp.utils import analyze_asp_code

_validate = almasp.workflow.validator_node


async def validator_node(state, validator_agent):
    """The validator of agentic-asp-solver, its program then taken from what get_model gave it."""
    update = await _validate(state, validator_agent)
    code = program_read(update.get("validation_history", []))
    if code:
        update["asp_code"] = analyze_asp_code(code)[0] if update.get("is_validated") else code
    return update


def program_read(messages: list) -> str:
    """The program of the last get_model answer in some messages ("" when none): its items without the index."""
    answers = [text(m.content) for m in messages if getattr(m, "type", "") == "tool" and getattr(m, "name", "") == "get_model"]
    model = answers[-1] if answers else ""
    return "" if model.strip() in ("", "Model is empty") else re.sub(r"(?m)^\d+ \| ", "", model).strip()


def text(content) -> str:
    """The text of a message content: a string, or a list of text blocks."""
    if isinstance(content, str):
        return content
    return "\n".join(block.get("text", "") if isinstance(block, dict) else str(block) for block in content)


almasp.graph.validator_node = validator_node  # graph.py builds its nodes from this name
if os.getenv("NUM_CTX"):  # llm.py builds ChatOllama from this name
    almasp.llm.ChatOllama = partial(almasp.llm.ChatOllama, num_ctx=int(os.environ["NUM_CTX"]))

if __name__ == "__main__":
    cli()
