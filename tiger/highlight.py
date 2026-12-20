"""Colours for ASP programs on a terminal, as dumbo-asp's editors show them: a Pygments lexer with the rules of
dumbo-asp's TextMate grammar (editors/dumbo-asp/syntaxes/dumbo-asp.tmLanguage.json in its repository, for VS Code and
PyCharm), in the same order, and each of its scopes coloured as VS Code's default dark theme colours it. Rich draws
it (`syntax`), the same in every view of tiger."""

from pygments.lexer import RegexLexer, bygroups
from pygments.style import Style as PygmentsStyle
from pygments.token import (Comment, Keyword, Name, Number, Operator, Punctuation, String, Text, Token, Whitespace)
from rich.syntax import PygmentsSyntaxTheme, Syntax

# the grammar's scopes, as Pygments tokens
BLOCK = Name.Tag  # keyword.control.block: __template__, __end__, __example__, __test__, their ends
APPLY = Keyword.Reserved  # keyword.other.apply (__apply_template__) and keyword.other.debug (__debug__)
METADATA = Name.Attribute  # storage.type.metadata: __doc__, __topic__, __input__, __output__, ...
EXPECTATION = Name.Builtin.Pseudo  # support.function.expectation: __expect...__ and a test block's settings
LOCAL = Name.Decorator  # variable.other.local: a template's own predicate, __name
DIRECTIVE = Keyword.Namespace  # keyword.control.directive: #show, #const, #program, ...
AGGREGATE = Name.Builtin  # support.function.aggregate (#count, ...) and support.function.theory (&diff, ...)
LANGUAGE = Keyword.Constant  # constant.language: #true, #inf, ...
NOT = Operator.Word  # keyword.operator.logical: not
TEMPLATE = Name.Class  # the name of a template, "@dumbo/transitive closure"
RAW = String.Backtick  # markup.inline.raw: `code` in a string

EXPECTATIONS = ("expect|expect_model|expect_models|expect_true|expect_false|expect_possible|expect_cost|"
                "expect_answer_set|expect_no_answer_set|expect_horizon|expect_value|project|timeout|input_file|"
                "max_steps|const")


class AspLexer(RegexLexer):
    """clingo's syntax and dumbo-asp's: templates, their metadata, expectations, __debug__, template names."""

    name = "ASP (dumbo-asp)"
    aliases = ["asp", "clingo", "dumbo-asp"]
    filenames = ["*.lp", "*.asp"]

    tokens = {
        "root": [
            (r"\s+", Whitespace),
            (r"%\*", Comment.Multiline, "block_comment"),
            (r"%.*?$", Comment.Single),
            (r'(")(@[^"\\/]+/)([^"\\]*)(")', bygroups(String, TEMPLATE, TEMPLATE, String)),  # "@dumbo/..."
            (r'"', String, "string"),
            (r"\b__(template|end|test|end_test|example|end_example)__\b", BLOCK),
            (r"\b__apply_template__\b", APPLY),
            (r"\b__(doc|topic|input|output|variable|theory|shared_costs)__\b", METADATA),
            (rf"\b__({EXPECTATIONS})__\b", EXPECTATION),
            (r"\b__debug(_off)?__\b", APPLY),
            (r"\b__[a-z][A-Za-z0-9_']*", LOCAL),
            (r"#(show|const|minimize|minimise|maximize|maximise|program|include|external|heuristic|project|defined|"
             r"edge|script|end|theory)\b", DIRECTIVE),
            (r"#(count|sum\+?|min|max)\b", AGGREGATE),
            (r"&[a-z][A-Za-z0-9_]*\b", AGGREGATE),
            (r"#(true|false|inf|sup|infimum|supremum)\b", LANGUAGE),
            (r"\bnot\b", NOT),
            (r":-|:~", Operator),
            (r"\.\.", Operator),
            (r"<=|>=|!=|==|<|>|=", Operator),
            (r"\*\*|[-+*/\\&?^~]", Operator),
            (r"@", Operator),
            (r"[|;:]", Punctuation),
            (r"\b_\b", Name.Variable),
            (r"\b_*[A-Z][A-Za-z0-9_']*", Name.Variable),
            (r"\b[a-z][A-Za-z0-9_']*(?=\s*\()", Name.Function),  # a predicate (or a function term)
            (r"\b[0-9]+\b", Number.Integer),
            (r"\b[a-z][A-Za-z0-9_']*", Name.Constant),
            (r"[.,]", Punctuation),
            (r"[(){}\[\]]", Punctuation),
            (r".", Text),
        ],
        "block_comment": [
            (r"\*%", Comment.Multiline, "#pop"),
            (r"[^*]+|\*", Comment.Multiline),
        ],
        "string": [
            (r'\\.', String.Escape),
            (r"`[^`\"]*`", RAW),
            (r'"', String, "#pop"),
            (r'[^"\\`]+|`', String),
        ],
    }


class DumboStyle(PygmentsStyle):
    """The grammar's scopes as VS Code's default dark theme (Dark+) colours them."""
    background_color = "default"
    styles = {
        Token: "#d4d4d4",  # constant.other.symbol, operators, punctuation: the default foreground
        Comment: "#6a9955",
        String: "#ce9178",
        String.Escape: "#d7ba7d",
        RAW: "#d7ba7d",
        TEMPLATE: "#4ec9b0",  # as entity.name.type, a class name
        BLOCK: "#c586c0",  # keyword.control
        DIRECTIVE: "#c586c0",
        APPLY: "#569cd6",  # keyword
        NOT: "#569cd6",
        METADATA: "#569cd6",  # storage.type
        LANGUAGE: "#569cd6",
        EXPECTATION: "#dcdcaa",  # support.function
        AGGREGATE: "#dcdcaa",
        Name.Function: "#dcdcaa",  # entity.name.function: a predicate
        Name.Variable: "#9cdcfe",  # variable
        LOCAL: "#9cdcfe",  # variable.other.local
        Name.Constant: "#d4d4d4",
        Number: "#b5cea8",
    }


THEME = PygmentsSyntaxTheme(DumboStyle)


def syntax(code: str, theme: str = "dumbo", **options) -> Syntax:
    """A program for Rich, coloured as dumbo-asp's editors show it (options: Rich's, as line_numbers). theme: another
    of Rich's (the older names "tiger" and "ansi_dark" are dumbo-asp's colours too)."""
    chosen = THEME if theme in ("dumbo", "tiger", "ansi_dark") else theme
    return Syntax(code, AspLexer(), theme=chosen, background_color="default", **options)
