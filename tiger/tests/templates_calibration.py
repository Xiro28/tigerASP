"""How well find_templates finds the template of a step said in plain words, with the real embedding server (run by
hand: poetry run python -m tiger.tests.templates_calibration; not a test, the tests have no server). Each line is a
generic step and the templates that do it; printed: the best rank of one of them, and MISS when find_templates does
not show it. Queries of no benchmark problem. PLAIN_WORDS (tiger/context.py) was written knowing the first list; the
second was written after it, only to measure it (25 Dec 2026: 12 of 15 found, 10 without PLAIN_WORDS, no template
ranked lower with them). Six templates are hidden unless TIGER_GENERATED_TEMPLATES=1 (tiger/generated.py)."""

import re
import tempfile
from pathlib import Path

from dotenv import load_dotenv

from tiger import context, semantic
from tiger.node import Node

STEPS = {
    "every coloured area must be a rectangle": "rectangular regions of grid cells",
    "rectangular blocks, solid rectangles, bounding box of a region": "rectangular regions of grid cells",
    "divide the board into rectangular pieces": "rectangular regions of grid cells",
    "which cells cannot reach the border": "cells enclosed in grid",
    "area enclosed by barriers": "cells enclosed in grid",
    "what does not change stays the same between time steps": "inertia",
    "state changes by actions with preconditions and effects": "STRIPS state transition",
    "goal reached at the last step": "goal at horizon",
    "each worker is given exactly one shift": "guess total function|exactly one per group",
    "at most three tasks on each machine": "at most k per group",
    "minimize the largest load": "minimize the maximum",
    "tasks on one machine do not overlap": "no overlapping tasks",
    "group people into teams": "guess partition",
    "network stays connected": "connected graph|connected undirected graph",
    "chosen edges must not form any cycle": "undirected forest|acyclic graph",
    "every parcel goes on one truck": "guess total function|exactly one per group",
    "assign a colour label to each folder": "guess total function",
    "choose one supplier for each product": "guess total function|exactly one per group",
    "no room hosts more than five meetings": "at most k per group",
    "each class gets precisely two exams": "exactly k per group",
    "a door left alone remains open or shut": "inertia|inertia of multi-valued fluents",
    "facts persist unless an action changes them": "inertia",
    "where each truck is after it drives": "inertia of multi-valued fluents|multi-valued action effects",
    "an object has one location that a move updates": "multi-valued action effects|inertia of multi-valued fluents",
    "who is an ancestor of whom": "transitive closure",
    "people working at the same time never exceed the staff": "resource usage over time",
    "total price of each basket": "sum per group",
    "cheapest option for each customer": "minimize chosen option cost",
}
UNSEEN = {
    "every patient sees one doctor": "guess total function|exactly one per group",
    "give each invoice a category": "guess total function|exactly one per group",
    "select one hotel for each night": "guess total function|exactly one per group",
    "a shelf holds no more than eight jars": "at most k per group|capacity per group",
    "each jury has exactly four judges": "exactly k per group",
    "no judge sits on over two panels": "at most k per group",
    "switches keep their setting if nobody touches them": "inertia|inertia of multi-valued fluents",
    "a book changes shelf when somebody moves it": "multi-valued action effects|inertia of multi-valued fluents",
    "the level of a tank persists between steps": "inertia of multi-valued fluents|inertia",
    "courses required directly or indirectly by a course": "transitive closure",
    "electricity drawn by the appliances running together": "resource usage over time",
    "number of cranes busy at each hour": "resource usage over time",
    "who reports to whom through any number of managers": "transitive closure",
    "the shortest overall schedule": "minimize the maximum",
    "guests who dislike each other sit apart": "graph coloring|independent set",
}


def main() -> None:
    load_dotenv()
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "problem.md").write_text("---\ninput: [p/1]\noutput: [q/1]\n---\n# A problem\n")
        node = Node(Path(folder))
        candidates = context._candidates(node)
        for title, steps in (("steps", STEPS), ("unseen", UNSEEN)):
            missed = 0
            for query, fitting in steps.items():
                names = [f"@dumbo/{n}" for n in fitting.split("|")]
                scores = semantic.rank(query, [text for _, _, text in candidates])
                if scores is None:
                    raise SystemExit("no semantic search: set the embedding server in .env")
                order = [candidates[i][0] for _, i in sorted(zip(scores, range(len(scores))), reverse=True)]
                shown = re.findall(r"^- (@dumbo/[^:]+)", context.find_templates(node, query), re.M)
                found = any(n in shown for n in names)
                missed += not found
                ranks = [order.index(n) + 1 for n in names if n in order]
                print(f"{'' if found else 'MISS '}{query}: " + (f"rank {min(ranks)}" if ranks else "hidden"))
            print(f"{title}: {len(steps) - missed} of {len(steps)} found\n")


if __name__ == "__main__":
    main()
