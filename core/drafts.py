"""Code drafted in the reasoning: the first new rule of clingo in it, where the reasoning stops and the code is run instead
(agent.py, turn)."""
import re

BULLET = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?`{0,3}")  # what may come before a rule on its line
ATOM = r"-?_*[a-z]\w*(?:\([^:{}]*\))?"
CHOICE = r"(?:[0-9A-Z]\w*\s*(?:[<>!]?=|[<>])?\s*)?\{\s*-?_*[a-z]\w*\s*[(:;}][^{}]*\}[^.:]*"  # not a formula, as x_{i+1}
RULE = re.compile(rf"(?:{ATOM}|{CHOICE})?\s*(?::-|:~)\s*\S|{CHOICE}\.\s*(?:%.*)?$|#(?:show|minimize|maximize|const|external)\b.*\.\s*(?:%.*)?$|__apply_template__\(")


def squeezed(text: str) -> str:
    """A text without spaces, as rules are compared (the code of a message is written in JSON)."""
    return re.sub(r"\s+", "", text.replace("\\n", "\n").replace('\\"', '"'))


def drafted(reasoning: str, shown: str) -> str:
    """The first whole line of a reasoning that is a rule and is not in what the model was shown (squeezed); "" when none.
    A rule quoted from the code above, one inside a sentence and a sketch (with "...") are not drafts."""
    for line in reasoning.split("\n")[:-1]:  # the last one is still being written
        rule = BULLET.sub("", line, count=1).partition("`")[0].strip()
        if RULE.match(rule) and "..." not in rule and squeezed(rule.partition("%")[0]).rstrip(".,") not in shown:
            return rule
    return ""
