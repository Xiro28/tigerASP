"""dumbo-asp, with a parser that accepts what clingo accepts (directives, weak constraints, pools, ...).

dumbo-asp 0.3.17 rejects statements that are not plain rules. The patch is the one in core/dumbo.py (Lorenzo's),
copied here so that this package does not depend on the rest of the repository. Import Template and SymbolicProgram
from here, never from dumbo_asp directly.
"""

from functools import cached_property

import clingo
import dumbo_asp.primitives.parsers as _parsers
import dumbo_asp.primitives.programs as _programs
import dumbo_asp.primitives.rules as _rules
from clingo.ast import ASTType
from dumbo_asp.primitives.programs import SymbolicProgram
from dumbo_asp.primitives.rules import Predicate, SymbolicRule
from dumbo_asp.primitives.templates import Template

__all__ = ["SymbolicProgram", "Template"]


def _skipping(checks: set[str], validate):
    def checked(name, *args, **kwargs):
        return None if name in checks else validate(name, *args, **kwargs)
    return checked


_parsers.validate = _skipping({"only rules"}, _parsers.validate)
_rules.validate = _skipping({"type", "value"}, _rules.validate)


def _is_normal_rule(rule: SymbolicRule) -> bool:
    value = rule._SymbolicRule__value
    head = value.head if value.ast_type == ASTType.Rule else None
    return (head is not None and head.ast_type == ASTType.Literal and head.sign == clingo.ast.Sign.NoSign
            and head.atom.ast_type == ASTType.SymbolicAtom and head.atom.symbol.ast_type == ASTType.Function)


def _predicates(rule: SymbolicRule) -> tuple[Predicate, ...]:
    found = set()

    class Collect(clingo.ast.Transformer):
        def visit_Function(self, node):
            if node.name:
                found.add((node.name, len(node.arguments)))
            return node

        def visit_Literal(self, node):
            if "symbol" in node.atom.keys() and node.atom.symbol.ast_type == ASTType.Function:
                found.add((node.atom.symbol.name, len(node.atom.symbol.arguments)))
            elif "elements" in node.atom.keys():
                for element in node.atom.elements:
                    self.visit(element.update(terms=[]))
            else:
                self.visit_children(node)
            return node

    Collect().visit(rule._SymbolicRule__value)
    return tuple(Predicate.parse(*p) for p in found)


def _parse(string: str) -> SymbolicProgram:
    found = _parsers.Parser.parse_program(string)
    rules = tuple(SymbolicRule.parse(_programs.utils.extract_parsed_string(string, s.location)
                                     if s.ast_type == ASTType.Rule else str(s)) for s in found)
    return SymbolicProgram(rules, string, key=SymbolicProgram._SymbolicProgram__key)


SymbolicRule.is_normal_rule = property(_is_normal_rule)
SymbolicRule.predicates = cached_property(_predicates)
SymbolicRule.predicates.__set_name__(SymbolicRule, "predicates")
SymbolicProgram.parse = staticmethod(_parse)

Template.core_templates()  # register dumbo's templates now, before any thread starts
