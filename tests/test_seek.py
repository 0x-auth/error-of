import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from error_of.seek import golden_points, seek


class TestSeek(unittest.TestCase):
    def test_root_of_abs_f(self):
        x, e, n = seek(lambda v: abs(v[0] ** 2 - 2), 1)
        self.assertLessEqual(e, 1e-6)
        self.assertAlmostEqual(abs(x[0]), math.sqrt(2), places=5)

    def test_bowl_and_l1_crease(self):
        for f in (lambda v: (v[0] - 3) ** 2 + (v[1] + 4) ** 2, lambda v: abs(v[0] - 7) + abs(v[1] + 2)):
            x, e, n = seek(f, 2)
            self.assertLessEqual(e, 1e-6)
            self.assertLess(n, 500)

    def test_escapes_local_dip(self):
        # |x^3 - x - 1| has a false minimum near x = -0.58 where |f| never reaches 0
        x, e, n = seek(lambda v: abs(v[0] ** 3 - v[0] - 1), 1)
        self.assertLessEqual(e, 1e-6)

    def test_multimodal_rastrigin(self):
        f = lambda v: sum((t - 1.3) ** 2 - 10 * math.cos(2 * math.pi * (t - 1.3)) + 10 for t in v)
        x, e, n = seek(f, 2)
        self.assertLessEqual(e, 1e-6)

    def test_golden_points_spread(self):
        g = golden_points(2)
        pts = [next(g) for _ in range(64)]
        cells = {(int(p[0] * 4), int(p[1] * 4)) for p in pts}
        self.assertEqual(len(cells), 16)          # 64 points cover every cell of a 4x4 grid


if __name__ == "__main__":
    unittest.main()
