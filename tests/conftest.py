"""Make the modules of tigerASP importable from the tests (they are plain files, not a package)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
