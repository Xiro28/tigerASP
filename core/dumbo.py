"""dumbo-asp, with its parser made to accept every statement clingo accepts. Import SymbolicProgram and Template from
here, never from dumbo_asp, so that the override is always on.

dumbo-asp 0.3.17 takes only rules whose head atom is a plain function: it rejects directives (:~, #minimize,
#show, #const, ...), a comparison in the head (N <= 1 :- ...), pools (p(1;2)) and classical negation (-p). Its
expansion of a template does not need more than that: it renames predicates with a clingo Transformer, which
works on any statement. So the checks of its parser are overridden, and every statement that is not such a rule
is treated as one it does not look into (is_normal_rule False): it is copied into the template and renamed like
the others. The code is checked anyway by the checks (core/validate.py) and by clingo.
"""

from functools import cached_property

import clingo
from clingo.ast import ASTType
import dumbo_asp.primitives.parsers as _parsers
import dumbo_asp.primitives.programs as _programs
import dumbo_asp.primitives.rules as _rules
from dumbo_asp.primitives.programs import SymbolicProgram
from dumbo_asp.primitives.rules import Predicate, SymbolicRule
from dumbo_asp.primitives.templates import Template

__all__ = ["SymbolicProgram", "Template"]


def _skipping(checks: set[str], validate):
    """dumbo-asp's validate without some of its checks (by name)."""
    def checked(name, *args, **kwargs):
        return None if name in checks else validate(name, *args, **kwargs)
    return checked


_parsers.validate = _skipping({"only rules"}, _parsers.validate)  # directives too
_rules.validate = _skipping({"type", "value"}, _rules.validate)  # statements that are not rules


def _is_normal_rule(rule: SymbolicRule) -> bool:
    """A rule whose head is one atom, a plain function: the only statements dumbo-asp looks into."""
    value = rule._SymbolicRule__value
    head = value.head if value.ast_type == ASTType.Rule else None
    return (head is not None and head.ast_type == ASTType.Literal and head.sign == clingo.ast.Sign.NoSign
            and head.atom.ast_type == ASTType.SymbolicAtom and head.atom.symbol.ast_type == ASTType.Function)


def _predicates(rule: SymbolicRule) -> tuple[Predicate, ...]:
    """The predicates of a statement, also inside pools and classical negation."""
    found = set()

    class Collect(clingo.ast.Transformer):
        def visit_Function(self, node):
            if node.name:  # a tuple is a function without a name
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
    """dumbo-asp's SymbolicProgram.parse; a statement that is not a rule is read from clingo's text of it (its
    location may cover only a piece of it, e.g. one element of a #minimize)."""
    found = _parsers.Parser.parse_program(string)
    rules = tuple(SymbolicRule.parse(_programs.utils.extract_parsed_string(string, s.location)
                                     if s.ast_type == ASTType.Rule else str(s)) for s in found)
    return SymbolicProgram(rules, string, key=SymbolicProgram._SymbolicProgram__key)


SymbolicRule.is_normal_rule = property(_is_normal_rule)
SymbolicRule.predicates = cached_property(_predicates)
SymbolicRule.predicates.__set_name__(SymbolicRule, "predicates")
SymbolicProgram.parse = staticmethod(_parse)

# dumbo-asp registers its core templates the first time one is asked for, and not safely for threads: the first thread
# sets an empty registry and fills it, a second one finds it already set and fails on a template not yet there
# ("Unknown template: @dumbo/collect arguments (arity 2)": the first benchmark of version 41 with two workers). They
# are registered here, at import, before any thread starts.
Template.core_templates()
