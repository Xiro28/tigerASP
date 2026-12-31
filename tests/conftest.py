"""Make the modules of tigerASP importable from the tests (they are plain files, not a package)."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["PYTHON_FIRST"] = "off"  # the LLMs of the tests answer the steps of the agent alone; tests/test_python_first.py calls it by itself
