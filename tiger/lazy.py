"""A class of another package, imported when first used: dumbo-asp takes about half of tiger's start (valid8,
numpy), and many commands never expand a template."""

import importlib


class Lazy:
    def __init__(self, module: str, name: str):
        self._module, self._name, self._value = module, name, None

    def _load(self):
        if self._value is None:
            self._value = getattr(importlib.import_module(self._module), self._name)
        return self._value

    def __getattr__(self, attribute):
        return getattr(self._load(), attribute)

    def __call__(self, *arguments, **keywords):
        return self._load()(*arguments, **keywords)
