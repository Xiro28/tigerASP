import sys
from os import environ
from pathlib import Path

from fsm import FSM, State

import ollama
import yaml

LLM_MODEL = environ.get("MODEL", "--")
PROBLEMS = Path(__file__).resolve().parent.parent / "tigerASP-v3" / "benchmarks" / "problems"

def load_model(model_name):
    try:
        ollama.show(model_name)
        return True
    except ollama.ResponseError:
        return pull_model(model_name)
    except Exception as e:
        print(f"Error loading model {model_name}: {e}")
        return False


def pull_model(model_name):
    try:
        ollama.pull(model_name)
        return True
    except Exception as e:
        print(f"Error pulling model {model_name}: {e}")
        return False



def infer(step, prompt):
    try:
        response = ollama.chat(model=LLM_MODEL, prompt=prompt, )
        return response["response"]
    except Exception as e:
        print(f"Error during inference: {e}")
        return None


def load_problems():
    return {folder.name: load_problem(folder) for folder in sorted(PROBLEMS.iterdir()) if folder.is_dir()}


def load_problem(folder):
    meta = yaml.safe_load((folder / "meta.yaml").read_text())
    instances = sorted((folder / "instances").glob("*.lp"))
    return {"text": (folder / "problem.md").read_text(),
            "output": meta["output"],
            "instances": {f.stem: f.read_text() for f in instances},
            "expected": {f.stem: f.with_suffix(".expected").read_text()
                         for f in instances if f.with_suffix(".expected").exists()}}


def main():
    problems = load_problems()
    for name, problem in problems.items():
        print(f"{name}: output {problem['output']}, {len(problem['instances'])} instances, "
              f"{len(problem['expected'])} expected")


if __name__ == "__main__":
    main()
