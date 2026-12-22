"""A class of another package, imported when first used: dumbo-asp takes about half of tiger's start (valid8,
numpy), and many commands never expand a template."""

import importlib


DUMBO_TEMPLATE = ("dumbo_asp.primitives.templates", "Template")  # tiger's generated templates added when it loads


class Lazy:
    def __init__(self, module: str, name: str):
        self._module, self._name, self._value = module, name, None

    def _load(self):
        if self._value is None:
            value = getattr(importlib.import_module(self._module), self._name)
            if (self._module, self._name) == DUMBO_TEMPLATE:
                from tiger import generated
                generated.register(value)  # once a process: the class is the same wherever it is loaded
            self._value = value
        return self._value


    def __getattr__(self, attribute):
        return getattr(self._load(), attribute)

    def __call__(self, *arguments, **keywords):
        return self._load()(*arguments, **keywords)
