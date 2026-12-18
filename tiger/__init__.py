"""tiger: an agent for answer set programming that works on a problem folder one step at a time (proposal, v5)."""

import os

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")  # its banner on stdout would break `tiger solution --expand | clingo`
