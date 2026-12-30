"""Programs of the agent's own beside solution.lp, in scratch/: what the `clingo` of an agent with tiger's templates does
before it runs one that applies some (isolated.commands): `python -m tiger.drafts PROBLEM_FOLDER FILE...` writes, for
each FILE, the expanded program beside the others in a temporary folder, and prints as JSON the new paths and the clingo
options the programs and their templates ask for."""
import json
import sys
import tempfile
from pathlib import Path

from tiger import asp, templates
from tiger.node import Node


def expanded(node: Node, files: list[str]) -> tuple[list[str], list[str]]:
    folder, made, options = Path(tempfile.mkdtemp(prefix="expanded-")), [], []
    for i, file in enumerate(files):
        try:
            program = templates.expand(node, Path(file).read_text())
        except ValueError as e:
            raise ValueError(f"{file}: error: {e}") from None
        new = folder / f"{i}-{Path(file).name}"
        new.write_text(program)
        made.append(str(new))
        options.append(asp.requested(program))
    return made, asp.merged(*options)


if __name__ == "__main__":
    try:
        print(json.dumps(expanded(Node(Path(sys.argv[1])), sys.argv[2:])))
    except ValueError as said:
        sys.exit(str(said))
