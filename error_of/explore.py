import ast, importlib.util, json, math, os, random, sys
from . import core
from .walk import Walk, diagnose

def _emit(**kw): print("ERROR-OF " + json.dumps(kw, default=str), file=sys.stderr)

def compile_inline(expr, is_int=False):
    tree = ast.parse(expr, mode="eval")
    funcs = {k for k in dir(math) if not k.startswith("_")} | {"abs", "min", "max", "sum"}
    vnames = sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id not in funcs}) or ["x"]
    code = compile(expr, "<expr>", "eval")
    env = {k: getattr(math, k) for k in dir(math) if not k.startswith("_")}
    env.update({"abs": abs, "min": min, "max": max, "sum": sum})
    def verify(vec):
        ns = dict(env)
        for k, v in zip(vnames, vec): ns[k] = int(round(v)) if is_int else v
        return abs(float(eval(code, {"__builtins__": {}}, ns)))
    return verify, vnames, ("int" if is_int else "real"), len(vnames)

def load_file(path):
    spec = importlib.util.spec_from_file_location("u_ver", path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    dom = getattr(mod, "DOMAIN", "real"); dim = getattr(mod, "DIM", 2)
    return mod.verify, getattr(mod, "VARS", [f"x{i}" for i in range(dim)]), dom, dim, getattr(mod, "TOL", 1e-6 if dom == "real" else 0.0)


# ------------------------------------------------------------------- priors
# What a run learns about which moves work is a property of the SPACE
# (domain, dim), not of the one target. `run` keeps its cases; explore kept
# nothing. These two functions close that gap: weights and synthesized
# composites survive the process and bias the next run's opening wave.

def priors_path():
    return os.path.dirname(core.kb_path()) + "/atoms.json"


def _priors_key(domain, dim):
    return f"{domain}:{dim}"


def load_priors(domain, dim):
    """Return {"weights": {...}, "vocab": {...}, "runs": n} for this space, or empty."""
    try:
        with open(priors_path()) as f:
            return json.load(f).get(_priors_key(domain, dim), {})
    except (FileNotFoundError, ValueError):
        return {}


def save_priors(domain, dim, weights, vocab, solved, waves):
    """Blend this run's weights into the stored ones. A run that solved counts
    double; a run that exhausted its waves still counts, because a move that
    failed everywhere is information too."""
    path = priors_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path) as f:
            all_p = json.load(f)
    except (FileNotFoundError, ValueError):
        all_p = {}
    key = _priors_key(domain, dim)
    cur = all_p.get(key, {"weights": {}, "vocab": {}, "runs": 0})
    alpha = 0.45 if solved else 0.2
    w = dict(cur.get("weights", {}))
    for k, v in weights.items():
        w[k] = (1 - alpha) * w.get(k, 1.0) + alpha * float(v)
    # keep only composites that earned their place: above the base mean
    base = [w[k] for k in w if "->" not in k] or [1.0]
    cutoff = sum(base) / len(base)
    v_keep = {k: lst for k, lst in vocab.items()
              if "->" not in k or w.get(k, 0.0) >= cutoff}
    merged_vocab = dict(cur.get("vocab", {}))
    merged_vocab.update({k: lst for k, lst in v_keep.items() if "->" in k})
    if len(merged_vocab) > 24:
        order = sorted(merged_vocab, key=lambda k: w.get(k, 0.0), reverse=True)[:24]
        merged_vocab = {k: merged_vocab[k] for k in order}
    all_p[key] = {"weights": {k: round(val, 4) for k, val in w.items()},
                  "vocab": merged_vocab, "runs": cur.get("runs", 0) + 1,
                  "last": {"solved": bool(solved), "waves": waves}}
    with open(path, "w") as f:
        json.dump(all_p, f, indent=2)
    return all_p[key]


class WaveExplorer:
    def __init__(self, verify, domain="real", dim=2, bounds=(-10.0, 10.0), width=48, tol=1e-6, priors=None):
        self.verify, self.domain, self.dim, self.bounds, self.width, self.tol = verify, domain, dim, bounds, width, tol
        self.vocab = {k: [k] for k in ("contract", "mirror", "origin_mirror", "orthogonal", "fine_step", "twin_slide", "axial")}
        self.weights = {k: 1.0 for k in self.vocab}; self.synth = []; self.lin = 1.0
        self.inherited = []
        if priors:
            for k, lst in (priors.get("vocab") or {}).items():
                if k not in self.vocab and len(self.vocab) < 16 and isinstance(lst, list):
                    # only inherit a composite whose parts this run actually has
                    if all(a in self.vocab or a in ("contract", "mirror", "origin_mirror", "orthogonal", "fine_step", "twin_slide", "axial") for a in lst):
                        self.vocab[k] = list(lst); self.inherited.append(k)
            for k, v in (priors.get("weights") or {}).items():
                if k in self.vocab:
                    self.weights[k] = max(0.25, min(20.0, float(v)))
            if self.inherited:
                _emit(**{"class": "Representation"}, boundary=f"priors: {priors.get('runs', 0)} prior run(s)",
                      observation=f"opened with {len(self.inherited)} inherited composite(s): {', '.join(self.inherited)}",
                      transformation="load_priors", outcome="continued")

    def _seed(self, i, jitter=0.0):
        p = 2.0 * math.tan(math.radians(((i / (self.width + 1)) * 89.0 + jitter) % 89.5))
        if self.domain == "perm": a = list(range(self.dim)); random.Random(i + int(jitter * 100) + 515).shuffle(a); return a
        if self.domain == "bits": return [random.Random(i * 97 + d + int(jitter * 10)).randint(0, 1) for d in range(self.dim)]
        lo, hi = self.bounds; mid, span = (hi + lo) * 0.5, (hi - lo) * 0.5
        v = [mid + math.sin(p + d * 1.6180339 + jitter) * span for d in range(self.dim)]
        return [int(round(x)) for x in v] if self.domain == "int" else v

    def _step(self, st, best, atom, sc):
        if self.domain == "perm":
            a = list(st); i, j = sorted(random.sample(range(len(a)), 2))
            if atom == "contract":
                seg = [c for c in best[i:j+1] if c in a]; rem = [c for c in a if c not in seg]
                return rem[:i] + seg + rem[i:]
            if atom in ("mirror", "origin_mirror"): a[i:j+1] = reversed(a[i:j+1]); return a
            a[i], a[j] = a[j], a[i]; return a
        if self.domain == "bits":
            a = list(st)
            if atom == "contract":
                d = [i for i in range(self.dim) if a[i] != best[i]]
                a[random.choice(d) if d else random.randrange(self.dim)] ^= 1
            elif atom in ("mirror", "origin_mirror"):
                for _ in range(2): a[random.randrange(self.dim)] ^= 1
            else: a[random.randrange(self.dim)] ^= 1
            return a
        lo, hi = self.bounds
        if atom == "axial":
            # one coordinate at a time, in error units: follows the creases of |x| (L1) minima without diagonal overshoot
            a = list(st); d = random.randrange(len(a))
            h = max(1.0, self.lin / len(a)) if self.domain == "int" else self.lin / len(a)
            a[d] = max(lo, min(hi, a[d] + h * random.choice([-1.0, 1.0])))
            return [int(round(x)) for x in a] if self.domain == "int" else a
        if atom == "twin_slide" and len(st) >= 2:
            a = list(st); i, j = random.sample(range(len(a)), 2)
            gm = math.sqrt(abs(a[i] * a[j])) if a[i] * a[j] > 0 else (a[i] + a[j]) * 0.5
            step_mag = max(1.0, abs(gm - a[i]) * 0.5) if self.domain == "int" else abs(gm - a[i]) * 0.5
            s_i = step_mag if gm > a[i] else (-step_mag if gm < a[i] else random.choice([-1.0, 1.0]))
            a[i] = max(lo, min(hi, a[i] + s_i)); a[j] = max(lo, min(hi, a[j] - s_i))
            return [int(round(x)) for x in a] if self.domain == "int" else a
        out = []
        for v, b in zip(st, best):
            if atom == "contract": nv = b + 0.5 * (v - b)
            elif atom == "mirror": nv = b - 0.5 * (v - b)
            elif atom == "origin_mirror": nv = (lo + hi) - v
            elif atom == "orthogonal": nv = v + (max(1.0, sc) if self.domain == "int" else sc) * random.choice([-1.0, 1.0])
            else: nv = b + (random.choice([-2, -1, 1, 2]) if self.domain == "int" else sc * 0.1 * random.choice([-1.0, 1.0]))
            nv = max(lo, min(hi, nv)); out.append(int(round(nv)) if self.domain == "int" else nv)
        return out

    def _self_heal_plateau(self, wave, bst, berr, sc, step, heal_idx):
        # Rotating self-heal ladder: escalates across distinct representations instead of repeating a failed move
        heals = [
            ("twin_slide_geometric_mean", lambda n, k: (
                [int(round(math.sqrt(abs(bst.__getitem__(0) * bst.__getitem__(1))))) + ((k % 5) - 2) * (1 if idx == 0 else -1) for idx in range(len(bst))]
                if len(bst) >= 2 and bst.__getitem__(0) * bst.__getitem__(1) > 0 else self._step(list(bst), bst, "twin_slide", sc)
            )),
            ("origin_mirror_reflection",  lambda n, k: self._step(n["st"], bst, "origin_mirror", sc * 2.0)),
            ("orthogonal_burst",          lambda n, k: self._step(list(bst), bst, "orthogonal", (self.bounds.__getitem__(1) - self.bounds.__getitem__(0)) * 0.35)),
            ("angular_reseed",            lambda n, k: self._seed(k + 1, jitter=step * 0.73)),
        ]
        if self.domain in ("perm", "bits"):
            # a geometric mean of entries is not a permutation or a bit string
            heals[0] = ("mirror_from_best", lambda n, k: self._step(list(bst), bst, "mirror", sc))
        name, fn = heals[heal_idx % len(heals)]
        wave.sort(key=lambda n: n["err"])
        # Keep top 2 elites untouched; transform the rest to explore new basins
        for k_idx, n in enumerate(wave[2:]):
            cand = fn(n, k_idx)
            n["st"] = cand; n["err"] = float(self.verify(cand)); n["pbst"] = cand; n["perr"] = n["err"]; n["w"] = Walk(); n["w"].step(n["err"])
            if n["err"] < berr:
                berr, bst = n["err"], cand
        _emit(**{"class": "Representation"}, side="too slow", error=berr, boundary=f"plateau wave {step}",
              observation=f"Stalled; escalated to heal #{heal_idx % len(heals) + 1}: {name}",
              transformation=name, outcome="continued")
        return bst, berr

    def _key(self, st):
        if self.domain in ("perm", "bits", "int"): return tuple(st)
        q = self.tol or 1e-12
        return tuple(round(v / q) for v in st)

    def run(self, max_waves=150, label="verifier"):
        wave = []
        for i in range(1, self.width + 1):
            st = self._seed(i); err = float(self.verify(st)); w = Walk(); w.step(err)
            wave.append({"st": st, "err": err, "w": w, "prev": None, "ok": False, "pbst": st, "perr": err})
        bn = min(wave, key=lambda n: n["err"]); bst, berr, stall, heal_idx = bn["st"], bn["err"], 0, 0
        for step in range(1, max_waves + 1):
            if berr <= self.tol:
                _emit(**{"class": "Precision"}, side="too coarse", error=berr, boundary=f"{label}: tol={self.tol}",
                      observation=f"Solved wave {step}; synth={len(self.synth)}", transformation=", ".join(self.synth) or "base", outcome="continued")
                return step, berr, bst, self.weights, self.synth
            span = (self.bounds[1] - self.bounds[0]) * 0.25; floor = self.tol or 1e-5
            imp = False; sc = max(floor, min(span, berr * 0.25))
            # two units: error ~ distance near a simple zero, error ~ distance^2 near a minimum
            sq = max(floor, min(span, math.sqrt(berr) * 0.25)); self.lin = sc
            seen = {self._key(n["st"]) for n in wave}
            for ni, n in enumerate(wave):
                tot = sum(self.weights.values()); r, acc = random.uniform(0, tot), 0.0; mv = "contract"
                for k, wv in self.weights.items():
                    acc += wv
                    if r <= acc: mv = k; break
                # even nodes walk their own path in error units; odd nodes circle the global best in root units
                cand, anchor, unit = (n["st"], n["pbst"], sc) if ni % 2 == 0 else (bst, bst, sq)
                for a in self.vocab[mv]: cand = self._step(cand, anchor, a, unit)
                for _ in range(3):
                    # resolvability: a state already held by the wave is not evaluated again; kick it sideways
                    if self._key(cand) not in seen: break
                    cand = self._step(cand, cand, "orthogonal", unit)
                seen.add(self._key(cand))
                ce = float(self.verify(cand)); dg = diagnose(n["w"].prev, n["w"].last, ce)
                if ce <= n["err"] or dg["state"] in ("converging", "arrived"):
                    changed = (cand != n["st"]); n["st"], n["err"] = cand, ce; n["w"].step(ce); self.weights[mv] = min(20.0, self.weights[mv] * (1.25 if changed else 0.98))
                    if n["ok"] and n["prev"]:
                        cn = f"{n['prev']}->{mv}"
                        if cn not in self.vocab and len(self.vocab) < 16:
                            self.vocab[cn] = self.vocab[n["prev"]] + self.vocab[mv]; self.weights[cn] = 0.6 * (self.weights[n["prev"]] + self.weights[mv]); self.synth.append(cn)
                    n["prev"], n["ok"] = mv, True
                    if ce < n["perr"]: n["perr"], n["pbst"] = ce, cand
                    if ce < berr: berr, bst, imp = ce, cand, True
                else: self.weights[mv] = max(0.25, self.weights[mv] * 0.96); n["ok"] = False
            if imp:
                stall = 0
            else:
                stall += 1
                if stall >= 8:
                    bst, berr = self._self_heal_plateau(wave, bst, berr, sc, step, heal_idx)
                    heal_idx += 1
                    stall = 0
        return max_waves, berr, bst, self.weights, self.synth
