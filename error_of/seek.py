"""seek: verifier-only search in three moves.

1. Cut   - starting points from a golden (Weyl) sequence: countable, evenly
           spread, never repeating.
2. Walk  - along each axis, three probes (x-h, x, x+h) give two candidate
           steps in one go:
             a parabola vertex  (bowls: error ~ distance^2)
             a V vertex         (roots of |f| and |x| creases: error ~ distance)
           both are tried, the better one kept. If the middle probe is not
           the lowest, the walk slides toward the low side and doubles h.
           After each sweep the same fit runs along the sweep's own
           displacement, doubling the stride while it keeps improving
           (curved valleys).
3. Leak  - when a walk settles above tolerance, its basin is crossed out and
           the next golden point starts a fresh walk. Walks that run into a
           crossed-out basin stop early.

seek(verify, dim, bounds, tol, budget) -> (best_x, best_err, calls)
"""
import math


def golden_points(dim):
    """R-sequence: x_n = frac(0.5 + n * a_d), a_d = phi_d^-(d+1), phi_d^(dim+1) = phi_d + 1."""
    g = 2.0
    for _ in range(64):
        g = (1 + g) ** (1.0 / (dim + 1))
    alpha = [(1 / g) ** (d + 1) for d in range(dim)]
    n = 0
    while True:
        n += 1
        yield [(0.5 + n * a) % 1.0 for a in alpha]


class _Done(Exception):
    pass


def seek(verify, dim, bounds=(-10.0, 10.0), tol=1e-6, budget=20000, xtol=1e-12):
    lo, hi = bounds
    span = hi - lo
    best = {"x": None, "e": float("inf"), "calls": 0}
    cache = {}

    def f(x):
        x = tuple(min(hi, max(lo, v)) for v in x)
        if x in cache:
            return cache[x], list(x)
        if best["calls"] >= budget:
            raise _Done
        best["calls"] += 1
        e = float(verify(list(x)))
        cache[x] = e
        if e < best["e"]:
            best["x"], best["e"] = list(x), e
        if e <= tol:
            raise _Done
        return e, list(x)

    def vertex(a, b, c, h):
        cands = []
        den = a - 2 * b + c
        if den > 0:                                   # parabola
            cands.append(h * (a - c) / (2 * den))
        if a > c and b != a:                          # V, vertex to the right
            cands.append(h * (c - a) / (2 * (b - a)))
        elif c > a and c != b:                        # V, vertex to the left
            cands.append(h * (a - c) / (2 * (c - b)))
        return [max(-2 * h, min(2 * h, t)) for t in cands if t == t]

    crossed = []                                      # settled basins: (x, e, radius)

    def walk(x):
        e, x = f(x)
        h = [span / 8] * dim
        while max(h) > xtol:
            moved = False; x0, e0 = x[:], e
            for d in range(dim):
                if h[d] <= xtol:
                    continue
                xm, xp = x[:], x[:]
                xm[d] -= h[d]; xp[d] += h[d]
                a, xm = f(xm)
                c, xp = f(xp)
                if min(a, c) < e and not (a > e and c > e):
                    # slide toward the low side, double the step
                    x, e = (xm, a) if a < c else (xp, c)
                    h[d] *= 2; moved = True
                    continue
                trial = []
                for t in vertex(a, e, c, h[d]):
                    xt = x[:]; xt[d] += t
                    et, xt = f(xt)
                    trial.append((et, abs(t), xt))
                if trial:
                    et, t, xt = min(trial)
                    if et < e:
                        x, e = xt, et; h[d] = max(t, h[d] / 4); moved = True
                        continue
                h[d] /= 2
            if e < e0:
                # the sweep's own displacement is a direction: walk along it the same way (curved valleys)
                D = [u - v for u, v in zip(x, x0)]
                xm = [u - v for u, v in zip(x, D)]; xp = [u + v for u, v in zip(x, D)]
                a, xm = f(xm); c, xp = f(xp)
                best_t = (c, xp) if c < a else (a, xm)
                for t in vertex(a, e, c, 1.0):
                    xt = [u + t * v for u, v in zip(x, D)]
                    et, xt = f(xt)
                    if et < best_t[0]: best_t = (et, xt)
                if best_t[0] < e:
                    step = [u - v for u, v in zip(best_t[1], x)]
                    e, x = best_t
                    for _ in range(20):               # keep going while the valley keeps giving: double the stride
                        step = [2 * v for v in step]
                        en, xn = f([u + v for u, v in zip(x, step)])
                        if en >= e: break
                        e, x = en, xn
                    # progress along the valley keeps the axis probes at the scale of the progress
                    h = [max(hd, abs(sd)) for hd, sd in zip(h, step)]
            for cx, ce, r in crossed:                 # entered a known basin: stop
                if e >= ce and max(abs(u - v) for u, v in zip(x, cx)) < r:
                    return x, e
            if not moved and max(h) < xtol:
                break
        return x, e

    try:
        for u in golden_points(dim):
            start = [lo + span * v for v in u]
            x, e = walk(start)
            crossed.append((x, e, span / 50))
    except _Done:
        pass
    return best["x"], best["e"], best["calls"]
