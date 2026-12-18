"""I4 column order and the logged tie decision in examples/pdf2html.

Run: python3 -m unittest discover tests
The end-to-end tests need pdfminer.six and reportlab; they skip without them.
"""
import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
P2H = os.path.join(os.path.dirname(HERE), "examples", "pdf2html")
sys.path.insert(0, P2H)
try:
    import pdf2html
except ImportError:  # pdfminer missing
    pdf2html = None
try:
    from reportlab.pdfgen import canvas
except ImportError:
    canvas = None


def table(rows, geo):
    return {"t": "table", "rows": rows, "geo": geo}


@unittest.skipIf(pdf2html is None, "pdfminer.six not installed")
class Order(unittest.TestCase):
    HEAD = ["Earnings", "Amount", "Deductions", "Amount"]
    LTR = [(10, 60), (100, 140), (200, 260), (300, 340)]

    def test_clean_left_to_right(self):
        b = table([self.HEAD, ["Basic", "100", "Tax", "10"]], [self.LTR, self.LTR])
        self.assertEqual(pdf2html.check_order([b]), ([], []))

    def test_swapped_columns_fire(self):
        # A representation that put the deduction columns first in one row:
        # same words, unfused cells, sums intact; only the order is wrong.
        swapped = [self.LTR[2], self.LTR[3], self.LTR[0], self.LTR[1]]
        b = table([self.HEAD, ["Tax", "10", "Basic", "100"]], [self.LTR, swapped])
        viol, abstain = pdf2html.check_order([b])
        self.assertEqual(len(viol), 1)
        self.assertEqual(viol[0]["boundary"], "column order")
        self.assertEqual(abstain, [])

    def test_consistent_right_to_left_passes(self):
        rtl = list(reversed(self.LTR))
        b = table([self.HEAD, ["a", "b", "c", "d"], ["e", "f", "g", "h"]], [rtl, rtl, rtl])
        self.assertEqual(pdf2html.check_order([b]), ([], []))

    def test_merged_header_abstains_instead_of_guessing(self):
        b = table([["Salary statement for April", "", "", ""], ["Basic", "100", "Tax", "10"]],
                  [[(10, 340), None, None, None], self.LTR])
        viol, abstain = pdf2html.check_order([b])
        self.assertEqual(viol, [])
        self.assertEqual(len(abstain), 1)

    def test_short_rows_are_not_judged(self):
        b = table([self.HEAD, ["Note", "", "", ""]], [self.LTR, [(10, 60), None, None, None]])
        self.assertEqual(pdf2html.check_order([b]), ([], []))


def payslip(path, xs):
    """Payslip table with columns starting at the given x positions."""
    c = canvas.Canvas(path, pagesize=(500, 400))
    c.setFont("Helvetica", 10)
    rows = [("Earnings", "Amount", "Deductions", "Amount"),
            ("Basic", "50000", "Tax", "6000"),
            ("HRA", "20000", "PF", "1800"),
            ("Bonus", "5000", "Insurance", "700")]
    for k, row in enumerate(rows):
        for x, txt in zip(xs, row):
            c.drawString(x, 350 - 18 * k, txt)
    c.save()


WIDE = (40, 130, 230, 330)      # generous gutters: every representation is clean
TIGHT = (40, 93, 130, 190)      # amounts nearly touch the next label: wide and tight cells fuse them


def run(pdf, out, state):
    r = subprocess.run([sys.executable, os.path.join(P2H, "pdf2html.py"), pdf, out,
                        "--no-graphics", "--state", state], capture_output=True, text=True)
    obs = [json.loads(l[9:]) for l in r.stderr.splitlines() if l.startswith("ERROR-OF ")]
    return r, [o for o in obs if o.get("boundary") == "representation choice"]


@unittest.skipIf(pdf2html is None or canvas is None, "pdfminer.six or reportlab not installed")
class Ties(unittest.TestCase):
    def test_first_run_then_held(self):
        d = tempfile.mkdtemp()
        pdf, out, state = (os.path.join(d, n) for n in ("a.pdf", "a.html", "s.json"))
        payslip(pdf, WIDE)
        r1, c1 = run(pdf, out, state)
        self.assertIn(r1.returncode, (0, 3), r1.stderr)
        first = json.load(open(state))["winner"]
        self.assertIn("I4 coverage: 1 table(s), 1 checked, 0 abstained, 0 fired", r1.stdout)
        # A clean payslip ties every representation at 0; with no history the
        # tie is broken by order and the run says so.
        self.assertEqual([o["outcome"] for o in c1], ["tie broken by order"])
        r2, c2 = run(pdf, out, state)
        self.assertEqual(json.load(open(state))["winner"], first)
        self.assertEqual([o["outcome"] for o in c2], ["held on tie"])

    def test_previous_winner_losing_is_a_change_point(self):
        d = tempfile.mkdtemp()
        pdf, out, state = (os.path.join(d, n) for n in ("b.pdf", "b.html", "s.json"))
        payslip(pdf, TIGHT)
        # Last document was won by 'wide cells'. On this layout wide cells
        # runs amounts into the next label, so it loses on violations.
        json.dump({"winner": "wide cells"}, open(state, "w"))
        _, c = run(pdf, out, state)
        self.assertTrue(c, "no representation-choice observation")
        self.assertEqual(c[0]["outcome"], "change point")
        self.assertNotEqual(json.load(open(state))["winner"], "wide cells")

if __name__ == "__main__":
    unittest.main()
