"""pytest plugin: every examples/NAME.in.lp and holdout/NAME.in.lp of a node becomes a test of its solution.

    python -m pytest -p tiger.pytest_plugin PATH        (what `tiger test PATH` runs)
"""

import pytest

from tiger.checks import PASS, SKIP, check
from tiger.node import EXAMPLES, HOLDOUT, PROBLEM, Node


def pytest_collect_file(parent, file_path):
    if file_path.name.endswith(".in.lp") and file_path.parent.name in (EXAMPLES, HOLDOUT) \
            and (file_path.parent.parent / PROBLEM).exists():
        return ExampleFile.from_parent(parent, path=file_path)


class ExampleFile(pytest.File):
    def collect(self):
        node = Node(self.path.parent.parent)
        name = self.path.name.removesuffix(".in.lp")
        kind = self.path.parent.name
        example = next(e for e in (node.holdout if kind == HOLDOUT else node.examples) if e.name == name)
        name = f"{kind}/{name}" if kind == HOLDOUT else name
        yield ExampleItem.from_parent(self, name=name, node=node, example=example)


class ExampleItem(pytest.Item):
    def __init__(self, *, node, example, **kwargs):
        super().__init__(**kwargs)
        self.node, self.example = node, example

    def runtest(self):
        outcome = check(self.node, self.example)
        if outcome.status == SKIP:
            pytest.skip(outcome.reason)
        if outcome.status != PASS:
            raise ExampleFailure(outcome.text())

    def repr_failure(self, excinfo, style=None):
        if isinstance(excinfo.value, ExampleFailure):
            return str(excinfo.value)
        return super().repr_failure(excinfo, style)

    def reportinfo(self):
        return self.path, None, f"{self.node.template_name} :: {self.name}"


class ExampleFailure(Exception):
    pass
