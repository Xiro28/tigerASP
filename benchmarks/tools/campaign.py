"""Many benchmarks on many GPUs, from one queue: python benchmarks/tools/campaign.py run|status PLAN.json

The plan: "gpus", each {"url", "token"} (support/workers.py) with, when it has work of its own, "own": the names of the runs it does
first, one after the other, "pause" seconds apart; "runs", in order of importance: {"name", "set" (test or validazione), "seed",
"config", "env" (what the run changes), "problems" (all of the set when missing)}; "env", the settings of all; "model"; "deadline" ("2026-12-26 23:59"); "minutes", how long each
problem takes at most; "out", the folder of the logs.

One thread for each GPU, one problem at a time on each GPU. A GPU without work of its own takes the next problem of the first run
that can still end before the deadline, with the GPUs at work now; a problem that would not end in time is not started. A GPU
that has another model loaded is somebody else's: it waits. What is done is read from the runs.jsonl of the results, so a
campaign stopped and started again goes on from there; a run that crashed is tried TRIES times."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
WAIT = 300  # seconds before a GPU that is busy, or whose server does not answer, is looked at again
TRIES = 2
LOCK = threading.Lock()


class Campaign:
    def __init__(self, file: Path):
        self.plan = json.loads(file.read_text())
        self.runs = {r["name"]: r for r in self.plan["runs"]}
        self.own = {name for g in self.plan["gpus"] for name in g.get("own", [])}
        self.deadline = time.mktime(time.strptime(self.plan["deadline"], "%Y-%m-%d %H:%M"))
        self.out = Path(self.plan["out"])
        self.out.mkdir(parents=True, exist_ok=True)
        self.taken: set[tuple] = set()  # (run, problem) at work now
        self.active: set[str] = set()  # the GPUs on the queue now

    def log(self, text: str) -> None:
        line = f"{time.strftime('%d %H:%M:%S')} {text}"
        print(line, flush=True)
        with LOCK, open(self.out / "campaign.log", "a") as f:
            f.write(line + "\n")

    # ------------------------------------------------------------ what is done

    def problems(self, run: dict) -> list[str]:
        return run.get("problems") or sorted(p.name for p in (ROOT / "benchmarks" / run["set"]).iterdir() if p.is_dir())

    def records(self, name: str) -> dict[str, list[dict]]:
        """The records of a run by problem, in the order they were made."""
        found: dict[str, list[dict]] = {}
        for file in sorted((ROOT / "results" / "bench").glob("*/runs.jsonl")):
            for line in file.read_text().splitlines():
                record = json.loads(line)
                if record["label"] == name:
                    found.setdefault(record["problem"], []).append(record)
        return found

    def missing(self, name: str) -> list[str]:
        """The problems of a run still to do: never ended, or crashed fewer than TRIES times."""
        done = self.records(name)
        return [p for p in self.problems(self.runs[name]) if (name, p) not in self.taken
                and not any(r["outcome"] != "CRASH" for r in done.get(p, [])) and len(done.get(p, [])) < TRIES]

    def seconds(self, name: str, problem: str) -> float:
        return 60 * self.runs[name].get("minutes", self.plan["minutes"].get(problem, self.plan["minutes"]["*"]))

    def next_job(self) -> tuple[str, str] | None:
        """The next (run, problem) of the queue, taken; None when nothing can end before the deadline."""
        with LOCK:
            left = self.deadline - time.time()
            for name in (n for n in self.runs if n not in self.own):
                missing = self.missing(name)
                todo = sum(self.seconds(name, p) for p in missing)
                started = any(n == name for n, _ in self.taken) or bool(self.records(name))
                if not missing or (not started and todo > left * max(1, len(self.active))):
                    continue  # it could not end: a run that can is worth more than a piece of this one
                for problem in sorted(missing, key=lambda p: -self.seconds(name, p)):  # the longest first
                    if self.seconds(name, problem) <= left:
                        self.taken.add((name, problem))
                        return name, problem
        return None

    # ------------------------------------------------------------ the work of a GPU

    def bench(self, gpu: dict, name: str, problems: list[str]) -> bool:
        """tiger bench on some problems of a run, on one GPU; whether it ended well."""
        run, tag = self.runs[name], gpu["url"].replace(":", "-")
        workers = self.out / f"workers_{tag}.json"
        workers.write_text(json.dumps({"strategy": "multi-problem", "workers": [{k: gpu[k] for k in ("url", "token") if k in gpu}]}))
        command = [sys.executable, "cli.py", "bench", "--model", self.plan["model"], "--workers", str(workers), "-c", run.get("config", "agent"),
                   "-p", ",".join(problems), "--label", name]
        settings = self.plan["env"] | run.get("env", {}) | {"SEED": str(run["seed"])}
        time.sleep(1.1 * (hash(tag) % 5))  # the folder of a bench has the second in its name
        with open(self.out / f"{name}.{tag}.log", "a") as log:
            return subprocess.run(command, cwd=ROOT, env=os.environ | settings, stdout=log, stderr=subprocess.STDOUT).returncode == 0

    def others(self, gpu: dict) -> str:
        """Why a GPU cannot be used now: its server does not answer, or it has a model that is not ours; "" when free."""
        import httpx
        from support.workers import SERVERS
        token = str(gpu.get("token", ""))
        token = os.getenv(token[1:], "") if token.startswith("$") else token
        try:
            found = httpx.get(SERVERS.get(gpu["url"], gpu["url"]) + "/api/ps", timeout=20, headers={"Authorization": f"Bearer {token}"} if token else {})
            found.raise_for_status()
        except httpx.HTTPError as e:
            return f"no answer ({type(e).__name__})"
        return ", ".join(m["name"] for m in found.json().get("models", []) if m["name"] != self.plan["model"] and "embed" not in m["name"])

    def wait_free(self, gpu: dict) -> bool:
        """Wait until a GPU is free; False when the deadline comes first."""
        said = ""
        while busy := self.others(gpu):
            if busy != said:
                self.log(f"{gpu['url']}: waits, {busy}")
                said = busy
            if time.time() > self.deadline:
                return False
            time.sleep(WAIT)
        return True

    def work(self, gpu: dict) -> None:
        for i, name in enumerate(gpu.get("own", [])):
            if i:
                time.sleep(self.plan["pause"])
            for _ in range(TRIES + 1):
                if not (todo := self.missing(name)) or not self.wait_free(gpu):
                    break
                self.log(f"{gpu['url']}: {name}, {len(todo)} problems")
                if not self.bench(gpu, name, todo):
                    self.log(f"{gpu['url']}: {name} ended with an error")
                    time.sleep(WAIT)
            self.log(f"{gpu['url']}: {self.said(name)}")
        while self.wait_free(gpu):
            self.active.add(gpu["url"])
            if not (job := self.next_job()):
                break
            name, problem = job
            self.log(f"{gpu['url']}: {name} {problem}")
            ended = self.bench(gpu, name, [problem])
            self.taken.discard(job)
            self.log(f"{gpu['url']}: {self.said(name)}" + ("" if ended else " (ended with an error)"))
            if not ended:
                time.sleep(WAIT)
        self.active.discard(gpu["url"])
        self.log(f"{gpu['url']}: nothing more to do")

    # ------------------------------------------------------------ the status

    def said(self, name: str) -> str:
        """A run in one line: problems done, points, problems solved, minutes, servers."""
        last = {p: rs[-1] for p, rs in self.records(name).items()}
        right, total = sum(r["correct"] for r in last.values()), sum(r["total"] for r in last.values())
        servers = sorted({r["server"].rsplit(":", 1)[-1] for r in last.values()})
        crashed = [p for p, r in last.items() if r["outcome"] == "CRASH"]
        return (f"{name}: {len(last)}/{len(self.problems(self.runs[name]))} problems, {right}/{total} points, {sum(r['verified'] for r in last.values())} solved, "
                f"{sum(r['seconds'] for r in last.values()) / 60:.0f} min, on {', '.join(servers) or '-'}" + (f", CRASHED {crashed}" if crashed else ""))

    def start(self) -> None:
        threads = [threading.Thread(target=self.work, args=(g,)) for g in self.plan["gpus"]]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.log("ALL DONE")


if __name__ == "__main__":
    campaign = Campaign(Path(sys.argv[2]))
    if sys.argv[1] == "run":
        campaign.start()
    else:
        print("\n".join(campaign.said(name) for name in campaign.runs))
