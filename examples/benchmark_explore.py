"""Call-count benchmark: WaveExplorer vs Nelder-Mead, Powell and CMA-ES.

Every method minimises the same verifier |f| and is stopped the moment it first
reaches |f| <= TOL. The cost is the number of verify() calls, not waves.

    python3 examples/benchmark_explore.py            (scipy needed; cma optional)
"""
import os, random, statistics, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from error_of.explore import WaveExplorer, compile_inline

TOL, SEEDS, LO, HI, BUDGET = 1e-6, 10, -10.0, 10.0, 20000
TESTS = ["x*x-2", "x**2+y**2-25", "(x-3)**2+(y+4)**2", "(x-1)**2+(y-2)**2+(z+3)**2",
         "x**3-x-1", "abs(x-7)+abs(y+2)"]


class Solved(Exception):
    pass


class Counted:
    """Counts calls; stops the method at the first call that reaches TOL."""
    def __init__(self, f):
        self.f, self.n = f, 0
    def __call__(self, x):
        self.n += 1
        if self.n > BUDGET:
            raise Solved("budget")
        v = float(self.f(list(x)))
        if v <= TOL:
            raise Solved("ok")
        return v


def run(method, f, dim, seed):
    c = Counted(f)
    rng = random.Random(seed)
    x0 = [rng.uniform(LO, HI) for _ in range(dim)]
    try:
        if method == "explore":
            random.seed(seed)
            WaveExplorer(c, "real", dim, (LO, HI), 48, TOL).run(1000)
        elif method in ("Nelder-Mead", "Powell"):
            from scipy.optimize import minimize
            minimize(c, x0, method=method, bounds=[(LO, HI)] * dim if method == "Powell" else None,
                     options={"xatol": 1e-12, "fatol": 1e-12, "xtol": 1e-12, "ftol": 1e-14, "maxfev": BUDGET})
        elif method == "CMA-ES":
            import cma
            es = cma.CMAEvolutionStrategy(x0, 5.0, {"seed": seed + 1, "verbose": -9, "bounds": [LO, HI],
                                                   "maxfevals": BUDGET, "tolfun": 1e-15, "tolx": 1e-15})
            while not es.stop():
                xs = es.ask(); es.tell(xs, [c(x) for x in xs])
    except Solved as s:
        return str(s) == "ok", c.n
    return False, c.n


def main():
    methods = ["explore", "Nelder-Mead", "Powell"]
    try:
        import cma  # noqa: F401
        methods.append("CMA-ES")
    except ImportError:
        pass
    print(f"tol {TOL}, {SEEDS} seeds, bounds [{LO}, {HI}], budget {BUDGET} calls; cell = solved/10, median calls when solved\n")
    print(f"{'verifier':28s}" + "".join(f"{m:>18s}" for m in methods))
    for e in TESTS:
        f, names, _, dim = compile_inline(e)
        row = f"{e:28s}"
        for m in methods:
            if m == "CMA-ES" and dim < 2:
                row += f"{'n/a (1-D)':>18s}"; continue
            res = [run(m, f, dim, s) for s in range(SEEDS)]
            ok = [n for good, n in res if good]
            cell = f"{len(ok)}/{SEEDS} " + (f"{int(statistics.median(ok))}" if ok else "-")
            row += f"{cell:>18s}"
        print(row, flush=True)


if __name__ == "__main__":
    main()
