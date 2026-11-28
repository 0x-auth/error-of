import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from error_of.explore import WaveExplorer, compile_inline
from error_of.walk import diagnose


def solve(expr, is_int=False, bounds=(-10.0, 10.0), seed=0, waves=200):
    random.seed(seed)
    f, names, dom, dim = compile_inline(expr, is_int)
    tol = 0.0 if is_int else 1e-6
    st, err, best, _, _ = WaveExplorer(f, dom, dim, bounds, 48, tol).run(waves, expr)
    return err, dict(zip(names, best)), tol


class TestDiagnoseStability(unittest.TestCase):
    def test_large_k_has_no_zero_division(self):
        for k in (1e6, 1e9, 1e12, -1e12):
            d = diagnose(1.0, 1.0, k - 1.0)
            self.assertIn(d["state"], ("converging", "diverging"))
            self.assertTrue(d["rate"] > 0)

    def test_rate_matches_geometric_walk(self):
        r = 0.3
        d = diagnose(1.0, r, r * r)
        self.assertEqual(d["state"], "converging")
        self.assertAlmostEqual(d["rate"], r, places=9)


class TestContinuous(unittest.TestCase):
    def test_linear_root(self):
        err, sol, tol = solve("x*x-2")
        self.assertLessEqual(err, tol)
        self.assertAlmostEqual(abs(sol["x"]), 2 ** 0.5, places=5)

    def test_quadratic_bowl(self):
        err, sol, tol = solve("(x-3)**2+(y+4)**2")
        self.assertLessEqual(err, tol)
        self.assertAlmostEqual(sol["x"], 3, places=2)
        self.assertAlmostEqual(sol["y"], -4, places=2)

    def test_sharp_l1_minimum(self):
        solved = sum(solve("abs(x-7)+abs(y+2)", seed=s)[0] <= 1e-6 for s in range(5))
        self.assertGreaterEqual(solved, 4)


class TestDiscrete(unittest.TestCase):
    def test_int_diophantine(self):
        err, sol, _ = solve("x*x-y*y-15", is_int=True, bounds=(-100.0, 100.0))
        self.assertEqual(err, 0)
        self.assertEqual(sol["x"] ** 2 - sol["y"] ** 2, 15)

    def test_permutation(self):
        n = 8
        def inversions(a):
            if sorted(a) != list(range(n)):
                return 1e9
            return float(sum(a[i] > a[j] for i in range(n) for j in range(i + 1, n)))
        random.seed(1)
        st, err, best, _, _ = WaveExplorer(inversions, "perm", n, width=24, tol=0.0).run(200)
        self.assertEqual(err, 0)
        self.assertEqual(best, list(range(n)))

    def test_bits(self):
        target = [(i * 7 + 3) % 2 for i in range(32)]
        def hamming(a):
            if any(x not in (0, 1) for x in a):
                return 1e9
            return float(sum(x != t for x, t in zip(a, target)))
        random.seed(2)
        st, err, best, _, _ = WaveExplorer(hamming, "bits", 32, width=24, tol=0.0).run(200)
        self.assertEqual(err, 0)
        self.assertEqual(best, target)

    def test_no_duplicate_evaluations_in_a_wave(self):
        seen = []
        def f(v):
            seen.append(tuple(v))
            return float(sum(abs(x) for x in v))
        random.seed(3)
        WaveExplorer(f, "int", 2, (-50.0, 50.0), 16, 0.0).run(30)
        width = 16
        waves = [seen[i:i + width] for i in range(width, len(seen) - width, width)]
        dup_rate = sum(len(w) - len(set(w)) for w in waves) / max(1, sum(len(w) for w in waves))
        self.assertLess(dup_rate, 0.2)


if __name__ == "__main__":
    unittest.main()
