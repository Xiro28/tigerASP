"""Colours for ASP programs on a terminal: a Pygments lexer for clingo's syntax with dumbo-asp's constructs, the
categories of dumbo-asp's own TextMate grammar (editors/dumbo-asp in its repository, for VS Code and PyCharm), so
that tiger shows a program as the editor does. Rich draws it (`syntax`)."""

from pygments.lexer import RegexLexer, bygroups
from pygments.token import (Comment, Keyword, Name, Number, Operator, Punctuation, String, Text, Whitespace)
from pygments.styles.monokai import MonokaiStyle
from rich.style import Style
from rich.syntax import ANSI_DARK, ANSISyntaxTheme, PygmentsSyntaxTheme, Syntax

LOCAL = Name.Decorator  # a template's own predicate, __name (Metadata in the editor)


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
            (r'(")(@[^"\\/]+/)([^"\\]*)(")', bygroups(String, Name.Namespace, Name.Class, String)),  # "@dumbo/..."
            (r'"', String, "string"),
            (r"\b__(template|end|test|end_test|example|end_example)__\b", Name.Tag),
            (r"\b__apply_template__\b", Keyword),
            (r"\b__(doc|topic|input|output|shared_costs)__\b", Name.Attribute),
            (r"\b__(expect|expect_model|expect_models|expect_true|expect_false|expect_possible|expect_cost|"
             r"project)__\b", Name.Builtin),
            (r"\b__debug(_off)?__\b", Keyword),
            (r"\b__[a-z][A-Za-z0-9_']*", LOCAL),
            (r"#(show|const|minimize|minimise|maximize|maximise|program|include|external|heuristic|project|defined|"
             r"edge|script|end|theory)\b", Keyword),
            (r"#(count|sum\+?|min|max)\b", Name.Builtin),
            (r"#(true|false|inf|sup|infimum|supremum)\b", Keyword.Constant),
            (r"\bnot\b", Keyword),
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
            (r"`[^`\"]*`", String.Backtick),
            (r'"', String, "#pop"),
            (r'[^"\\`]+|`', String),
        ],
    }


class TigerStyle(MonokaiStyle):
    """Monokai, with dumbo-asp's constructs apart: a template's own predicates, its blocks, its metadata."""
    styles = {**MonokaiStyle.styles,
              LOCAL: "italic #fd971f",  # __name: a template's own, renamed at each application
              Name.Tag: "bold #f92672",  # __template__ ... __end__
              Name.Attribute: "#a6e22e",  # __doc__, __input__, ...
              Name.Builtin: "#66d9ef",  # #count ..., __expect...__
              Name.Class: "bold #e6db74",  # the name of a template, "@dumbo/transitive closure"
              Name.Namespace: "#e6db74",
              Name.Constant: "#ae81ff",
              String.Backtick: "#fd971f"}


ANSI = ANSISyntaxTheme({**ANSI_DARK, LOCAL: Style(color="yellow", italic=True), Name.Tag: Style(color="red", bold=True),
                        Name.Class: Style(color="yellow", bold=True), Name.Namespace: Style(color="yellow"),
                        Name.Constant: Style(color="magenta"), Name.Variable: Style(color="bright_white")})


def syntax(code: str, theme: str = "tiger", **options) -> Syntax:
    """A program for Rich, coloured as ASP with dumbo-asp's constructs (options: Rich's, as line_numbers); theme
    "ansi_dark" keeps to the terminal's 16 colours (the live display)."""
    chosen = ANSI if theme == "ansi_dark" else PygmentsSyntaxTheme(TigerStyle) if theme == "tiger" else theme
    return Syntax(code, AspLexer(), theme=chosen, **options)
