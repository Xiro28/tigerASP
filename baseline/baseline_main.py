"""agentic-asp-solver (almasp.main, its own arguments) with two changes for the benchmark: its program is the one its
validator last read with get_model, not the last message of its solver, which is often prose about the program; and
its Ollama client gets the context size of tigerASP (NUM_CTX), so that both have the same context (agentic-asp-solver
never sets it: the server's default would be used, which with Ollama 0.40.11 is the model's maximum, 262144, twice
tigerASP's).

Run by baseline/baseline.py with the clone's code on PYTHONPATH; the rest of agentic-asp-solver is unchanged.
"""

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
