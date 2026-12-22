"""Templates generated from tiger's own runs, proposed to dumbo-asp's core (generated.template.asp): written once,
from the logic sessions wrote again and again in their programs (a tree's centroids, cells enclosed by walls, ...),
under the names they would have there (@dumbo/...).

They are registered in dumbo-asp's core when it is first loaded (those it does not have yet: once it has them, its
own are kept: dumbo-asp 0.26.1 has all six, as here), and hidden in every tree unless TIGER_GENERATED_TEMPLATES=1 (tiger bench --generated-templates): a
benchmark run sees dumbo-asp's library as it is, and a run with them visible measures whether they help.
"""

import functools
import os
import re
from pathlib import Path

FILE = Path(__file__).parent / "generated.template.asp"
ENV = "TIGER_GENERATED_TEMPLATES"
BLOCK = re.compile(r'^(__template__\("([^"]+)"\)\..*?^__end__\.)', re.M | re.S)


def visible() -> bool:
    return os.environ.get(ENV, "").strip().lower() in ("1", "true", "yes", "on")


@functools.cache
def names() -> tuple[str, ...]:
    return tuple(name for _, name in BLOCK.findall(FILE.read_text()))


def register(template) -> None:
    """Add to dumbo-asp's core (template: its Template class) the generated templates it does not have."""
    from dumbo_asp.primitives.programs import SymbolicProgram
    missing = [block for block, name in BLOCK.findall(FILE.read_text()) if not template.is_core_template(name)]
    if missing:
        template.expand_program(SymbolicProgram.parse("\n".join(missing)), register_templates=True)
