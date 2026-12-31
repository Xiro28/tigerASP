"""The problem solved in Python before it is encoded: the model writes a search with backtracking and one function for each condition of the
problem; it is run on the instances and judged as an encoding is (the expected output, or the checker). What it leaves is a right output of an
instance, and outputs close to it that break one condition each: with them a piece of an encoding is tried on its own (check), before
the whole encoding exists. Everything stays in .python.json, which the agent does not see as a file.

The conditions are written by the model: the right output must respect all of them, and an output they refuse is dropped when the checker accepts
it, but nothing proves that they are complete."""

import json
import random
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import clingo

from core.asp import analyze, run_limited, strip_think
from core.folder import Folder
from core.llm import LLM, env, prompt
from core.validate import is_unsat, output_asked

PYTHON_FIRST = env("PYTHON_FIRST", "on") != "off"  # the problem is solved in Python first ("off": the agent as it was)
ANSWERS = int(env("PYTHON_ANSWERS", "4"))  # programs written, at most
MINUTES = float(env("PYTHON_MINUTES", "8"))  # after so many minutes no other program is asked
SECONDS = int(env("PYTHON_SECONDS", "60"))  # of a search on an instance
THINK = int(env("THINK_LIMIT", "8192"))  # tokens of reasoning of an answer
FILE = ".python.json"
RUNNER = Path(__file__).with_name("conversion_run.py")
MODULES = ["bisect", "collections", "copy", "functools", "heapq", "itertools", "math", "operator", "re", "typing"]
MUTANTS, EACH = 400, 3  # outputs made from a right one; of those kept for each condition
CHECK_SECONDS = 10  # of grounding and of solving of a try of a piece
_CODE = re.compile(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```", re.S | re.M)
WRAPPER = '''
import collections as tiger_collections
def tiger_in(value):
    return tuple(tiger_in(v) for v in value) if isinstance(value, list) else value
def tiger_facts(given):
    return tiger_collections.defaultdict(list, {name: [tiger_in(a) for a in atoms] for name, atoms in given.items()})
def tiger_solve(given):
    found = solve(tiger_facts(given))
    return None if found is None else [list(a) for a in found]
def tiger_names():
    return [str(name) for name in CONDITIONS]
def tiger_check(given, outputs):
    return [[bool(check(tiger_facts(given), {tiger_in(a) for a in output})) for check in CONDITIONS.values()] for output in outputs]
'''


# ---------------------------------------------------------------- the program


def solve_first(folder: Folder, llm: LLM, plan: str = "") -> dict:
    """Ask the program, up to ANSWERS times, until it is right on the instances; the reference it leaves ({} when none is right on any
    instance). A search that is only too slow on some instances is kept: it is a reference, not the answer."""
    messages = [{"role": "user", "content": prompt("python", "ask", problem=folder.problem().strip(), plan=f"The problem in plain words:\n{plan}\n\n" if plan else "",
                                                   examples=examples_of(folder), seconds=str(SECONDS), modules=", ".join(MODULES))}]
    start, best = time.time(), {}
    for made in range(1, ANSWERS + 1):
        with llm.tagged(where="direct", state="PYTHON"):
            answer = llm.chat(messages, most=THINK)
            if not (answer.get("content") or "").strip():  # its reasoning did not end
                reasoning = (answer.get("thinking") or answer.get("reasoning_content") or "")[-20000:]
                answer = llm.chat(messages + ([{"role": "user", "content": f"Your reasoning so far:\n{reasoning}\n\nAnswer now, with the program."}] if reasoning else []), think="false")
            folder.save_conversation("python", messages + [answer])
            with llm.timed("run"):
                found, errors = tried(folder, code_of(answer.get("content") or ""))
        folder.event("step", f"Python program {made}: " + (f"right on {', '.join(found['right']) or 'no instance'}" if found else "not kept")
                     + ("; " + " ".join(" ".join(errors).split())[:400] if errors else ""))
        if found and (not best or len(found["right"]) > len(best["right"])):
            best = found
            folder.write_json(FILE, best)  # at once: the session may be killed
        if not errors or time.time() - start > 60 * MINUTES:
            break
        messages = messages[:1] + [{"role": "assistant", "content": answer.get("content") or "(no answer)"},
                                   {"role": "user", "content": prompt("python", "again", errors="\n".join(f"- {e}" for e in errors))}]
    if not best:
        folder.event("decision", "no Python program is right: the encoding is written without it")
    return best


def reference(folder: Folder) -> dict:
    """What the Python program left ({} when there is none)."""
    return folder.read(FILE) or {}


def code_of(answer: str) -> str:
    """The code of an answer: its last block."""
    blocks = _CODE.findall(strip_think(answer))
    return blocks[-1].strip() if blocks else ""


def examples_of(folder: Folder) -> str:
    """The instances, each cut, with what they must give when it is a text."""
    def cut(text: str) -> str:
        return text.strip() if len(text) <= 3000 else text[:3000].rpartition("\n")[0] + "\n... (cut)"
    parts = []
    for name, facts in folder.instances().items():
        expected = folder.expected(name)
        known, said = (expected, "What it must give") if isinstance(expected, str) and expected.strip() else (folder.possible(name), "One valid output of it")
        parts.append(f"{name}:\n{cut(facts)}" + (f"\n{said}:\n{cut(known)}" if known.strip() else ""))
    return "\n\n".join(parts)


def execute(code: str, call: str, arguments: list, seconds: int = SECONDS) -> tuple[object, str]:
    """The result of a function of the program, in a process apart (core/conversion_run.py: a barrier against mistakes); None and why without one."""
    given = {"code": code + "\n" + WRAPPER, "calls": [[call, arguments]], "seconds": seconds, "modules": MODULES}
    with tempfile.TemporaryDirectory() as work:
        try:
            done = subprocess.run([sys.executable, "-I", str(RUNNER)], input=json.dumps(given), capture_output=True, text=True, timeout=seconds + 10, cwd=work, env={})
        except subprocess.TimeoutExpired:
            return None, SLOW.format(seconds)
    if done.returncode == -14:  # SIGALRM
        return None, SLOW.format(seconds)
    if done.returncode or not done.stdout:
        return None, "the program does not run: " + (done.stderr.strip()[-500:] or "stopped by its limit of memory")
    try:
        status, result = json.loads(done.stdout)[0]
    except ValueError:
        return None, "the program prints something: it must print nothing"
    return (result, "") if status == "ok" else (None, f"it raises {result}")


SLOW = "stopped after {} seconds"


def tried(folder: Folder, code: str) -> tuple[dict, list[str]]:
    """The reference a program leaves ({} when it is right nowhere), and what is wrong in it."""
    if not code:
        return {}, ["the answer has no Python code block"]
    names, why = execute(code, "tiger_names", [], 10)
    if names is None:
        return {}, [why]
    if not names:
        return {}, ["CONDITIONS is empty"]
    instances = folder.instances()
    facts = {name: facts_of(text) for name, text in instances.items()}
    with ThreadPoolExecutor(max_workers=3) as pool:
        solved = dict(zip(instances, pool.map(lambda n: execute(code, "tiger_solve", [facts[n]]), instances)))
    right, outputs, errors, slow = [], {}, [], []
    for name, (output, why) in solved.items():
        if why:
            (slow if why.startswith("stopped after") else errors).append(f"{name}: solve is {why}" if why.startswith("stopped") else f"{name}: solve: {why}")
        elif wrong := judged(folder, name, output):
            errors.append(f"{name}: {wrong}")
        else:
            right.append(name)
            if output:
                outputs[name] = output
    for name in instances:  # the output of the search, or the one that is known when the search is too slow
        if name not in outputs and (known := known_output(folder, name)):
            outputs[name] = known
    for name, output in outputs.items():
        kept, why = execute(code, "tiger_check", [facts[name], [output]], 20)
        if kept is None:
            errors.append(f"{name}: CONDITIONS: {why}")
        else:
            errors += [f"{name}: the condition \"{c}\" is False on a right output: {text_of(output)[:600]}" for c, ok in zip(names, kept[0]) if not ok]
    if errors or not outputs:
        return {}, (errors + slow or ["solve gives no output on any example"])[:6]
    least = min(outputs, key=lambda n: len(instances[n]))
    wrong, strict = wrong_outputs(folder, code, least, facts[least], outputs[least], names)
    if strict:
        return {}, strict[:4]
    checked = [n for n in right if folder.expected(n)]
    found = {"code": code, "conditions": names, "right": right, "checked": checked, "instance": least, "output": atoms_of(outputs[least]), "wrong": wrong}
    return found, [] if right else slow


def judged(folder: Folder, name: str, output) -> str:
    """What is wrong in an output ("" when it is right, or when nothing is known of the instance)."""
    expected = folder.expected(name)
    if isinstance(expected, str) and is_unsat(expected):
        return "" if output is None else "solve gives a solution, but there is none"
    if output is None:
        return "solve finds no solution, but there is one" if expected or folder.possible(name) else ""
    asked = output_asked(folder.problem())
    if other := sorted({f"{a[0]}/{len(a) - 1}" for a in output if a} - set(asked)) if asked else []:
        return f"the output has {', '.join(other)}, and problem.md asks for {', '.join(asked)}"
    atoms = atoms_of(output)
    if callable(expected):
        said = expected(sorted(atoms))
        return f"the checker refuses the output of solve: {said}. The output: {' '.join(atoms)[:600]}" if said else ""
    wanted = set(atoms_in(expected))
    extra, missing = sorted(set(atoms) - wanted), sorted(wanted - set(atoms))
    if not wanted or not extra and not missing:
        return ""
    return f"solve gives a wrong output: it has {' '.join(extra[:12]) or 'nothing more'} and lacks {' '.join(missing[:12]) or 'nothing'}"


def known_output(folder: Folder, name: str) -> list | None:
    """The output an instance is known to have, as the program writes it."""
    expected = folder.expected(name)
    text = expected if isinstance(expected, str) and not is_unsat(expected) and expected.strip() else folder.possible(name)
    symbols = [clingo.parse_term(a) for a in atoms_in(text)]
    return [[s.name, *map(value_of, s.arguments)] for s in symbols] or None


# ---------------------------------------------------------------- the outputs that break one condition


def wrong_outputs(folder: Folder, code: str, name: str, facts: dict, output: list, conditions: list[str]) -> tuple[list[dict], list[str]]:
    """Outputs close to a right one that break a condition, up to EACH for each: those that break no other first. And the conditions that
    refuse an output that is right (the checker accepts it): they say more than the problem."""
    made = mutants(output)
    kept, why = execute(code, "tiger_check", [facts, [m for m, _ in made]], 20)
    if kept is None:
        return [], [f"{name}: CONDITIONS, on an output that is not a solution: {why}"]
    expected, found, strict = folder.expected(name), [], []
    for i, condition in enumerate(conditions):
        broken = sorted((k for k, oks in enumerate(kept) if not oks[i]), key=lambda k: (kept[k].count(False), k))
        for k in broken[:EACH]:
            mutant, change = made[k]
            if callable(expected) and not expected(sorted(atoms_of(mutant))):
                strict.append(f"{name}: the condition \"{condition}\" is False on an output the checker accepts: {text_of(mutant)[:600]}")
                break
            found.append({"condition": i, "output": atoms_of(mutant), "change": change, "alone": kept[k].count(False) == 1})
    return found, strict


def mutants(output: list) -> list[tuple[list, str]]:
    """Outputs that differ from one in an atom or two: one taken away, one added, one with another value, two that exchange a value."""
    chance, atoms = random.Random(0), sorted(output, key=json.dumps)
    values: dict = {}  # of each place of each predicate
    for name, *arguments in atoms:
        for place, value in enumerate(arguments):
            values.setdefault((name, len(arguments), place), []).append(value)
    choices = {key: sorted({json.dumps(v) for v in found} | {json.dumps(v + d) for v in found if isinstance(v, int) for d in (-1, 1)}) for key, found in values.items()}
    found, seen = [], {json.dumps(atoms)}

    def add(changed: list, change: str) -> None:
        changed = sorted({json.dumps(a): a for a in changed}.values(), key=json.dumps)
        if changed and (key := json.dumps(changed)) not in seen:
            seen.add(key)
            found.append((changed, change))

    for _ in range(4 * MUTANTS):
        if len(found) >= MUTANTS:
            break
        i, kind = chance.randrange(len(atoms)), chance.choice(("value", "value", "swap", "add", "remove"))
        atom, rest = atoms[i], atoms[:i] + atoms[i + 1:]
        if kind == "remove":
            add(rest, f"without {text_of([atom])}")
            continue
        if len(atom) < 2:
            continue
        place = chance.randrange(1, len(atom))
        if kind == "swap":
            same = [a for a in rest if a[0] == atom[0] and len(a) == len(atom) and a[place] != atom[place]]
            if same:
                other = chance.choice(same)
                one, two = atom[:place] + [other[place]] + atom[place + 1:], other[:place] + [atom[place]] + other[place + 1:]
                add([a for a in rest if a != other] + [one, two], f"{text_of([one, two])} in place of {text_of([atom, other])}")
            continue
        changed = atom[:place] + [json.loads(chance.choice(choices[atom[0], len(atom) - 1, place - 1]))] + atom[place + 1:]
        add((rest if kind == "value" else atoms) + [changed], f"{text_of([changed])} in place of {text_of([atom])}" if kind == "value" else f"with {text_of([changed])} too")
    return found


# ---------------------------------------------------------------- the tries of a piece


def check(program: str, facts: str, known: dict, conditions: list[int]) -> dict:
    """A piece of an encoding (templates expanded) against the outputs known: nothing else of the output may be true, and it is given as facts, but for the
    predicates that the piece defines, which it has to derive (given as facts, they would pass by the rules that make them). right: whether it accepts the right output; for each condition, the wrong outputs it refuses and those it accepts. None: clingo did not
    decide in time. error: clingo's."""
    from support.runner import NOT_MEANT, statements_of  # here: it imports this file
    rules = "\n".join(str(s) for s in statements_of(program) if s.ast_type not in NOT_MEANT) or program
    heads = analyze(rules).heads
    names = sorted({signature(a) for atoms in [known["output"], *(w["output"] for w in known["wrong"])] for a in atoms})

    def accepts(atoms: list[str]) -> dict:
        return run_limited("\n".join([rules, facts, pinned(atoms, names, heads)]), models=1, timeout=CHECK_SECONDS, ground_limit=CHECK_SECONDS)
    first = accepts(known["output"])
    if first["error"]:
        return {"error": first["error"]}
    said = {"SAT": True, "UNSAT": False}
    asked = [w for w in known["wrong"] if w["condition"] in conditions]
    with ThreadPoolExecutor(max_workers=2) as pool:  # clingo has 4 threads each
        results = list(pool.map(lambda w: said.get(accepts(w["output"])["status"]), asked))
    return {"right": said.get(first["status"]), "wrong": [w | {"accepted": r} for w, r in zip(asked, results)]}


def pinned(atoms: list[str], names: list[tuple[str, int]], heads: set[str]) -> str:
    """The output fixed to some atoms: they are true, as facts or, for the predicates of heads (name/arity), as something to derive, and no other
    atom of its predicates is."""
    lines = [f"__pinned({a}). " + (f":- not {a}." if "{}/{}".format(*signature(a)) in heads else f"{a}.") for a in atoms]
    for name, arity in names:
        atom = f"{name}({','.join(f'V{i}' for i in range(arity))})" if arity else name
        lines.append(f":- {atom}, not __pinned({atom}).")
    return "\n".join(lines)


def piece_text(known: dict, found: dict, conditions: list[int]) -> str:
    """A try of a piece as the model reads it."""
    if found.get("error"):
        return f"the piece does not run: {found['error']}"
    lines = [{True: "It accepts the right output.", None: "clingo did not decide in time whether it accepts the right output.",
              False: f"It REFUSES a right output, so a rule is wrong or too strong: {' '.join(known['output'])[:800]}"}[found["right"]]]
    for i in conditions:
        mine = [w for w in found["wrong"] if w["condition"] == i]
        passed = [w for w in mine if w["accepted"]]
        refused = sum(w["accepted"] is False for w in mine)
        lines.append(f"Condition {i + 1}, {known['conditions'][i]}: " + ("no wrong output is known that breaks it" if not mine else
                     f"it refuses {refused} of the {len(mine)} outputs that break it" if not passed else
                     f"it ACCEPTS {len(passed)} of the {len(mine)} outputs that break it, for example the right output {passed[0]['change']}"))
    return "\n".join(lines)


def encoding_text(program: str, facts: str, known: dict) -> str:
    """What the outputs known say of a whole encoding that is wrong: only what does not go well ("" when all does)."""
    every = list(range(len(known["conditions"])))
    found = check(program, facts, known, every)
    if found.get("error"):
        return ""
    weak = [i for i in every if any(w["accepted"] for w in found["wrong"] if w["condition"] == i)]
    if found["right"] is not False and not weak:
        return ""
    if found["right"] is False:  # what it refuses besides says nothing
        return f"On {known['instance']}, with the output given: " + piece_text(known, found, [])
    return f"On {known['instance']}, with the output given, these conditions are missing or too weak:\n" + "\n".join(piece_text(known, found, weak).splitlines()[1:])


def reference_text(known: dict) -> str:
    """The Python program and its conditions, as the steps on the code read them."""
    if not known:
        return ""
    said = f"right on {', '.join(known['checked'])}" if known["checked"] else "whose results could not be checked" if known["right"] else "too slow on the examples, but whose conditions hold on a right output"
    return prompt("agent", "python_reference", verified=said, python_code=known["code"], conditions="\n".join(f"{i}. {c}" for i, c in enumerate(known["conditions"], 1))) + "\n"


# ---------------------------------------------------------------- facts and atoms


def value_of(symbol: clingo.Symbol):
    """A term as Python has it: a number, a name, a tuple (a list in json)."""
    if symbol.type == clingo.SymbolType.Number:
        return symbol.number
    if symbol.type == clingo.SymbolType.Function and not symbol.name:
        return [value_of(a) for a in symbol.arguments]
    return str(symbol)


def facts_of(text: str) -> dict[str, list]:
    """The facts of an instance: predicate -> its tuples."""
    control = clingo.Control(["--warn=none"], logger=lambda *_: None)
    control.add("base", [], text)
    control.ground([("base", [])])
    found: dict[str, list] = {}
    for atom in control.symbolic_atoms:
        found.setdefault(atom.symbol.name, []).append([value_of(a) for a in atom.symbol.arguments])
    return found


def term_of(value) -> str:
    """A Python value as a term."""
    if isinstance(value, (list, tuple)):
        return f"({','.join(map(term_of, value))}{',' if len(value) == 1 else ''})"
    return str(int(value)) if isinstance(value, (bool, float)) else str(value)


def atoms_of(output: list) -> list[str]:
    """An output as atoms."""
    return [f"{name}({','.join(map(term_of, arguments))})" if arguments else str(name) for name, *arguments in output]


def text_of(output: list) -> str:
    return " ".join(atoms_of(output))


def atoms_in(text: str) -> list[str]:
    """The atoms with arguments written in a text."""
    from support.runner import _ATOM  # here: it imports this file
    return [f"{name}({arguments})" for name, arguments in _ATOM.findall(re.sub(r"\s+", "", text))]


def signature(atom: str) -> tuple[str, int]:
    symbol = clingo.parse_term(atom)
    return symbol.name, len(symbol.arguments)
