"""tiger convert FOLDER: the instances of a problem from the text of its statement to ASP facts, before the agent (which writes only ASP and never
Python). The model alone proposes the predicates and writes three Python functions (core/prompts/convert/); they are run on the instances, and what
goes wrong is told to it, up to CORRECTIONS times.

    problem.md               the statement; the predicates are added at its end (after MARK)
    instances/<name>.in      an instance as the statement describes it; <name>.out: one valid output of it, if known
    instances/<name>.lp      written here: the facts; <name>.possible: the atoms of <name>.out
    conversion.py            written here: the functions; conversion.json: what the model answered"""

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import clingo
import clingo.ast

from core.asp import strip_think
from core.folder import Folder
from core.llm import LLM, env, prompt
from core.validate import output_asked

CORRECTIONS = 4  # of the first answer
MARK = "<!-- the predicates, by tiger convert -->"
RUNNER = Path(__file__).with_name("conversion_run.py")
_CODE = re.compile(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```", re.S | re.M)


class Failed(Exception):
    """No conversion that works: the last errors."""


def convert(folder: Folder, llm: LLM, corrections: int = CORRECTIONS) -> dict:
    """Convert the .in instances of a folder: the predicates and how many answers it took. Nothing is written before all works."""
    given, outputs = texts(folder, "in"), texts(folder, "out")
    if not given:
        raise Failed("there is no instances/*.in to convert")
    statement = folder.problem().split(MARK)[0].strip()
    messages = [{"role": "user", "content": prompt("convert", "ask", statement=statement, example=example_of(given, outputs))}]
    errors, made = [], 0
    while made <= corrections:
        with llm.tagged(where="convert", state="CONVERT"):
            answer = llm.chat(messages, most=int(env("THINK_LIMIT", "8192")))
            if not answer.get("content"):  # its reasoning did not end
                answer = llm.chat(messages, think="false")
        made += 1
        folder.save_conversation("convert", messages + [answer])
        text = strip_think(answer.get("content") or "")
        predicates, code = parts_of(text)
        errors, facts, possible = tried(predicates, code, given, outputs)
        folder.event("step", f"conversion {made}: " + ("; ".join(errors)[:500] if errors else f"right on {len(given)} instances"))
        if not errors:
            for name, found in facts.items():
                folder.write(f"instances/{name}.lp", found.strip() + "\n")
            for name, atoms in possible.items():
                folder.write(f"instances/{name}.possible", "\n".join(f"{a}." for a in atoms) + "\n")
            folder.write("conversion.py", code + "\n")
            folder.write_json("conversion.json", {"answers": made, "model": llm.model, "answer": text})
            folder.write("problem.md", f"{statement}\n\n\n{MARK}\n\n{predicates}\n")
            return {"answers": made, "instances": len(given), "predicates": predicates}
        messages = messages + [{"role": "assistant", "content": answer.get("content") or "(no answer)"},
                               {"role": "user", "content": prompt("convert", "again", errors="\n".join(f"- {e}" for e in errors))}]
    raise Failed("\n".join(errors))


def texts(folder: Folder, end: str) -> dict[str, str]:
    return {f.stem: f.read_text(encoding="utf-8") for f in sorted((folder.path / "instances").glob(f"*.{end}"))}


def example_of(given: dict[str, str], outputs: dict[str, str]) -> str:
    """The shortest instance, one with its output when there is one, as the model reads it."""
    name = min((n for n in given if n in outputs), key=lambda n: len(given[n]), default="") or min(given, key=lambda n: len(given[n]))
    said = f"\nAn instance:\n\n```\n{given[name].rstrip()}\n```\n"
    return said + (f"\nA valid output of it:\n\n```\n{outputs[name].rstrip()}\n```\n" if name in outputs else "")


def parts_of(answer: str) -> tuple[str, str]:
    """The two sections on the predicates, as problem.md gets them, and the code (the last block)."""
    blocks = _CODE.findall(answer)
    found = re.search(r"^#+ *Input predicates.*?(?=^#+ *Conversions|^[ \t]*```|\Z)", answer, re.S | re.M | re.I)
    return (found[0].strip() if found else ""), (blocks[-1].strip() if blocks else "")


def tried(predicates: str, code: str, given: dict[str, str], outputs: dict[str, str]) -> tuple[list[str], dict, dict]:
    """The errors of the conversions; the facts of every instance and the atoms of the known outputs."""
    if not code or not re.search(r"^#+ *Output predicates", predicates, re.M | re.I):
        return ["the answer lacks a part: the headings Input predicates and Output predicates, and one Python code block"], {}, {}
    if not output_asked(predicates):
        return ["the predicates are not written as asked, one per line: - `name(Arg1,Arg2)`: what it means"], {}, {}
    names = list(given)
    known = [n for n in outputs if n in given]
    results, why = execute(code, [["facts", [given[n]]] for n in names] + [["atoms", [outputs[n], given[n]]] for n in known])
    if results is None:
        return [why], {}, {}
    errors, facts, possible = [], {}, {}
    for name, (status, got) in zip(names, results):
        if status == "ok" and isinstance(got, str) and atoms_of(got):
            facts[name] = got
        else:
            errors.append(f"facts, instance {name}: " + (got if status != "ok" else "the result is not a text of ground ASP facts"))
    for name, (status, got) in zip(known, results[len(names):]):
        atoms = atoms_in(got) if status == "ok" and isinstance(got, list) else None
        if atoms:
            possible[name] = sorted(atoms)  # not in the order the model gave: answer must not need it
        else:
            errors.append(f"atoms, the output of {name}: " + (str(got) if status != "ok" else "the result is not a list of ground ASP atoms"))
    if possible:
        back, why = execute(code, [["answer", [possible[n], given[n]]] for n in possible])
        errors += [why] if back is None else []
        again = [n for n, (status, got) in zip(possible, back or []) if status == "ok" and isinstance(got, str)]
        errors += [f"answer, {n}: {got}" for n, (status, got) in zip(possible, back or []) if status != "ok"]
        errors += [f"answer, {n}: the result is not a text" for n, (status, got) in zip(possible, back or []) if status == "ok" and n not in again]
        texts_back = {n: got for n, (_, got) in zip(possible, back or []) if n in again}
        once_more = (execute(code, [["atoms", [texts_back[n], given[n]]] for n in again])[0] if again else None) or []
        for n, (status, got) in zip(again, once_more):  # not the texts as they are: the lines, and the two ends of a line, may come in another order
            same = status == "ok" and isinstance(got, list) and sorted(set(atoms_in(got) or [])) == possible[n]
            if not same or sorted(texts_back[n].split()) != sorted(outputs[n].split()):
                errors.append(f"the output of {n}, made into atoms and back by answer, is not the same output: something is lost (equal atoms are one atom), or it needs the order of the "
                              f"atoms. It was:\n{outputs[n].strip()[:600]}\nIt became:\n{texts_back[n].strip()[:600]}")
    return errors[:6], facts, possible


def execute(code: str, calls: list) -> tuple[list | None, str]:
    """The results of the calls, in a process apart; None and why when the code does not run."""
    with tempfile.TemporaryDirectory() as work:
        try:
            done = subprocess.run([sys.executable, "-I", str(RUNNER)], input=json.dumps({"code": code, "calls": calls}), capture_output=True, text=True, timeout=60, cwd=work, env={})
        except subprocess.TimeoutExpired:
            return None, "the code does not end"
    if done.returncode or not done.stdout:
        return None, "the code does not run: " + (done.stderr.strip()[-400:] or "stopped by its limits of time or memory")
    return json.loads(done.stdout), ""


def atoms_in(found: list) -> list[str] | None:
    """The atoms of a list, as clingo writes them."""
    return atoms_of(" ".join(f"{str(a).strip().rstrip('.')}." for a in found))


def atoms_of(text: str) -> list[str] | None:
    """The atoms of a text of ground facts; None when it holds anything else."""
    statements = []
    try:
        clingo.ast.parse_string(text, statements.append, logger=lambda *_: None)
        rules = [s for s in statements if s.ast_type != clingo.ast.ASTType.Program]
        if any(s.ast_type != clingo.ast.ASTType.Rule or s.body or s.head.ast_type != clingo.ast.ASTType.Literal for s in rules):
            return None
        control = clingo.Control(["--warn=none"], logger=lambda *_: None)
        control.add("base", [], text)
        control.ground([("base", [])])
    except RuntimeError:
        return None
    return [str(a.symbol) for a in control.symbolic_atoms]
