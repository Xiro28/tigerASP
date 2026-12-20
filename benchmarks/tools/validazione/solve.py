"""solve.py ENCODING FACTS [N] [--opt]: print up to N answer sets (shown atoms, sorted), with their count and status; with --opt, only the models proven optimal."""
import sys, time, clingo

def solve(program, n=2, opt=False, timeout=600):
    ctl = clingo.Control([str(n) if not opt else "0", "--opt-mode=optN" if opt else "--opt-mode=ignore"] if opt else [str(n)])
    ctl.add("base", [], program)
    t = time.time(); ctl.ground([("base", [])]); g = time.time() - t
    models = []
    def on_model(m):
        if opt:
            if m.optimality_proven:
                models.append((sorted(str(s) for s in m.symbols(shown=True)), list(m.cost)))
        else:
            models.append((sorted(str(s) for s in m.symbols(shown=True)), list(m.cost)))
    with ctl.solve(on_model=on_model, async_=True) as h:
        done = h.wait(timeout); h.cancel() if not done else None
        r = h.get()
    return models, ("SAT" if r.satisfiable else "UNSAT" if r.unsatisfiable else "UNKNOWN"), g, time.time() - t, r.exhausted

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opt = "--opt" in sys.argv
    prog = open(args[0]).read() + "\n" + open(args[1]).read()
    n = int(args[2]) if len(args) > 2 else 2
    models, st, g, t, ex = solve(prog, n, opt)
    for atoms, cost in models[:3]:
        print(" ".join(atoms)[:2000], cost)
    print(f"{st} models={len(models)} exhausted={ex} ground={g:.1f}s total={t:.1f}s")
