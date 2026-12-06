"""Import the instances of an LPCP problem scored by the contest's checker (meta.yaml score: checker, see bench.py):
each instance.<k>.in of the contest's folder is kept as instances/c<k>.in (read by the checker) and written as facts
in instances/c<k>.lp by the facts() of the problem's convert.py; the example of the problem statement, saved by hand
in a file, becomes instances/example.lp (not scored).

    git clone --depth 1 https://github.com/lpcp-contest/lpcp-contest-2021 /tmp/lpcp-2021
    python benchmarks/import_lpcp_checked.py /tmp/lpcp-2021/problem-1 crazy_frog example.in

The checker of the contest (checker.py or check.py) is copied by hand next to convert.py.
"""

import importlib.util
import sys
from pathlib import Path

PROBLEMS = Path(__file__).resolve().parent / "problems"


def main() -> None:
    """Write instances/c<k>.in, c<k>.lp and example.lp of one problem."""
    source, name = Path(sys.argv[1]), sys.argv[2]
    folder = PROBLEMS / name
    spec = importlib.util.spec_from_file_location("convert", folder / "convert.py")
    convert = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(convert)
    (folder / "instances").mkdir(exist_ok=True)
    for given in sorted(source.glob("instance.*.in"), key=lambda f: int(f.name.split(".")[1])):
        k = given.name.split(".")[1]
        (folder / "instances" / f"c{k}.in").write_text(given.read_text())
        (folder / "instances" / f"c{k}.lp").write_text(convert.facts(given.read_text()))
        print(name, f"c{k}")
    if len(sys.argv) > 3:
        (folder / "instances" / "example.lp").write_text(convert.facts(Path(sys.argv[3]).read_text()))
        print(name, "example")


if __name__ == "__main__":
    main()
