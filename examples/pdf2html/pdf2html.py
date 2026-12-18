#!/usr/bin/env python3
"""pdf2html -- PDF to HTML, driven by its own errors.

The converter makes assumptions about layout. Each assumption has an
invariant that can be checked against the source. When an invariant is
violated, the violation is reported as an observation (ERROR-OF line on
stderr) and the next representation is tried. The output is the
representation that violates the fewest invariants, together with the
record of what each attempt revealed.

    python3 pdf2html.py input.pdf [output.html] [--state FILE]

Invariants
  I0 coverage       every character drawn on the page is in some word
                    (checked against all characters, not against the words)
  I1 conservation   every word on the page appears exactly once in the output
  I2 unfused cells  no cell runs a number straight into words
                    (that means two columns were joined into one)
  I3 sums           where a row is labelled total/gross/sum, the numbers above
                    it in the same column add up to it (checked on the source
                    geometry, so it does not depend on the representation)
  I4 column order   every table row reads in the same direction as its header
                    row (direction read from the header, not assumed; the check
                    abstains, and says so, when the header has no single
                    direction)

Every representation is scored. Ties go to the previous winner when --state
FILE is given (for a run over similar documents), otherwise to list order, and
the decision is logged: "held on tie" carries no information, "change point"
means the previous winner lost on violations, so the document changed.

Graphics (vectors and images) come out as one SVG per page, chosen the same
way; see the graphics section for G1-G3. --no-graphics skips them.

Pages with no text layer (scans, photos saved as PDF) are OCR'd with
tesseract; the OCR words go through the same invariants.

Images and CSS are written to <output>_files/ so the HTML stays readable.
--inline keeps everything in one file (base64).

Requires: pdfminer.six (pure Python; `pip install pdfminer.six`).
OCR: tesseract and pdftoppm (`pkg install tesseract poppler` on Termux).
"""
import html
import json
import re
import sys

from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams, LTChar, LTTextContainer, LTTextLine

NUM = re.compile(r"^[₹$€£(+-]?\d[\d,]*(\.\d+)?\)?%?$")


def observe(**kw):
    print("ERROR-OF " + json.dumps(kw), file=sys.stderr)


# ------------------------------------------------------------------ geometry

def words_of(path, all_texts=False):
    """Words with positions. Word breaks come from pdfminer's space detection
    inside each text line; rows and columns are rebuilt here from positions."""
    pages = []
    for page in extract_pages(path, laparams=LAParams(all_texts=all_texts)):
        H = page.height
        words = []

        def walk(o):
            if isinstance(o, LTTextLine):
                cur = None
                for ch in o:
                    t = ch.get_text()
                    if isinstance(ch, LTChar) and t.strip():
                        if cur is None:
                            cur = {"text": t, "x0": ch.x0, "x1": ch.x1, "top": H - ch.y1, "size": ch.size}
                        else:
                            cur["text"] += t; cur["x1"] = max(cur["x1"], ch.x1)
                    else:
                        if cur: words.append(cur)
                        cur = None
                if cur: words.append(cur)
            elif hasattr(o, "__iter__"):
                for c in o:
                    walk(c)
        walk(page)

        def count(o):
            if isinstance(o, LTChar):
                return 1 if o.get_text().strip() else 0
            return sum(count(c) for c in o) if hasattr(o, "__iter__") else 0
        pages.append({"w": page.width, "h": H, "words": words, "chars": count(page)})
    return pages


def ocr_pages(src, pages, which, dpi=300, min_conf=40):
    """OCR as another source of words. Tesseract word boxes are mapped into the
    page's own coordinates, so the same lines/cells/invariants apply unchanged.
    Low-confidence words are observations, not silent drops."""
    if not (_have("pdftoppm") and _have("tesseract")):
        observe(**{"class": "Representation"}, boundary="ocr",
                observation="pdftoppm or tesseract not found",
                assumption="poppler and tesseract are installed",
                transformation="install poppler and tesseract", outcome="ocr skipped")
        return
    with tempfile.TemporaryDirectory() as tmp:
        for k in which:
            base = f"{tmp}/o{k}"
            subprocess.run(["pdftoppm", "-r", str(dpi), "-f", str(k + 1), "-l", str(k + 1),
                            "-png", "-singlefile", src, base], check=True)
            tsv = subprocess.run(["tesseract", base + ".png", "stdout", "--psm", "3", "tsv"],
                                 capture_output=True, text=True).stdout
            s = 72.0 / dpi
            words, low = [], []
            for row in tsv.splitlines()[1:]:
                f = row.split("\t")
                if len(f) < 12 or f[0] != "5" or not f[11].strip():
                    continue
                conf = float(f[10]); x, y, w, h = (int(v) for v in f[6:10])
                wd = {"text": f[11], "x0": x * s, "x1": (x + w) * s, "top": y * s, "size": h * s * 1.25}
                (words if conf >= min_conf else low).append((wd, conf))
            if low:
                observe(**{"class": "Precision"}, page=k + 1, boundary="ocr confidence",
                        observation=f"{len(low)} word(s) under {min_conf}% confidence dropped, e.g. "
                                    + ", ".join(repr(w["text"]) for w, _ in low[:6]),
                        assumption="every mark on the page is text", transformation="none",
                        outcome="reported")
            pages[k]["words"] = [w for w, _ in words]
            pages[k]["chars"] = sum(len(w["text"]) for w, _ in words)
            mean = sum(c for _, c in words) / max(len(words), 1)
            print(f"  ocr p{k + 1}: {len(words)} words, mean confidence {mean:.0f}%")


def merge_words(words):
    words = sorted(words, key=lambda w: (w["top"], w["x0"]))
    out = []
    for w in words:
        p = out[-1] if out else None
        if p and abs(w["top"] - p["top"]) < w["size"] * 0.5 and 0 <= w["x0"] - p["x1"] < w["size"] * 0.25:
            p["text"] += w["text"]; p["x1"] = w["x1"]
        else:
            out.append(dict(w))
    return out


def lines_of(words):
    L = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        l = L[-1] if L else None
        if l and abs(w["top"] - l["top"]) < l["size"] * 0.45:
            l["words"].append(w)
        else:
            L.append({"top": w["top"], "size": w["size"], "words": [w]})
    for l in L:
        l["words"].sort(key=lambda w: w["x0"])
        l["size"] = max(w["size"] for w in l["words"])
    return L


def cells_of(line, merge_gap):
    C = []
    for w in line["words"]:
        c = C[-1] if C else None
        if c and w["x0"] - c["x1"] < w["size"] * merge_gap:
            c["text"] += " " + w["text"]; c["x1"] = max(c["x1"], w["x1"]); c["n"] += 1
        else:
            C.append({"text": w["text"], "x0": w["x0"], "x1": w["x1"], "n": 1})
    return C


def gutters(rows):
    allc = [c for r in rows for c in r]
    lo, hi = int(min(c["x0"] for c in allc)), int(max(c["x1"] for c in allc)) + 1
    cover = [0] * (hi - lo + 1)
    for r in rows:
        for c in r:
            for x in range(int(c["x0"]), int(c["x1"]) + 1):
                cover[x - lo] += 1
    thr = len(rows) * 0.15
    cols, cur = [], None
    for k, v in enumerate(cover):
        if v > thr:
            if cur is None:
                cur = [k + lo, k + lo]; cols.append(cur)
            else:
                cur[1] = k + lo
        else:
            cur = None
    return cols


def assign(rows, cols):
    """Place cells into columns. Returns the text grid and, for each output
    cell, the source x-extent of what went into it (None if empty), so checks
    can compare the output arrangement with the page."""
    grid, geo = [], []
    for r in rows:
        g = [[] for _ in cols]
        for c in r:
            best = max(range(len(cols)), key=lambda i: min(cols[i][1], c["x1"]) - max(cols[i][0], c["x0"]))
            g[best].append(c)
        grid.append([" ".join(c["text"] for c in x) for x in g])
        geo.append([(min(c["x0"] for c in x), max(c["x1"] for c in x)) if x else None for x in g])
    return grid, geo


# ------------------------------------------------------------ representation

def represent(page, merge_gap):
    lines = lines_of(page["words"])
    for l in lines:
        l["cells"] = cells_of(l, merge_gap)
    blocks, i = [], 0
    while i < len(lines):
        if len(lines[i]["cells"]) >= 2:
            j = i + 1
            while (j < len(lines) and len(lines[j]["cells"]) >= 2
                   and lines[j]["top"] - lines[j - 1]["top"] < lines[j]["size"] * 3.2
                   and abs(len(lines[j]["cells"]) - len(lines[j - 1]["cells"])) < 2):
                j += 1
            rows = [l["cells"] for l in lines[i:j]]
            cols = gutters(rows)
            grid, geo = assign(rows, cols)
            blocks.append({"t": "table", "rows": grid, "geo": geo, "cells": [c for r in rows for c in r]})
            i = j
        else:
            l = lines[i]
            blocks.append({"t": "p", "text": l["cells"][0]["text"], "size": l["size"], "cells": l["cells"]})
            i += 1
    return blocks


# ---------------------------------------------------------------- invariants

def tokens(s):
    return s.split()


def check_conservation(page, blocks):
    src = sorted(w["text"] for w in page["words"])
    out = []
    for b in blocks:
        if b["t"] == "p":
            out += tokens(b["text"])
        else:
            for r in b["rows"]:
                for c in r:
                    out += tokens(c)
    out.sort()
    if src == out:
        return []
    from collections import Counter
    a, b = Counter(src), Counter(out)
    lost, extra = list((a - b).elements()), list((b - a).elements())
    return [dict(cls="Representation", boundary="conservation of words",
                 observation=f"lost {lost[:8]} extra {extra[:8]}",
                 assumption="grouping and column assignment keep every word")]


def fused(cell):
    """A number followed by a word in the same cell means two columns were
    joined ('306766 Tax Calculation', 'Payable Days 31.00 Bank A/c').
    A label ending in a number ('April 2025') and percentages are fine."""
    t = tokens(cell)
    for a, b in zip(t, t[1:]):
        if NUM.match(a) and not a.endswith("%") and re.search(r"[A-Za-z]{2,}", b):
            return True
    return False


def check_cells(blocks):
    v = [c for b in blocks if b["t"] == "table" for r in b["rows"] for c in r if fused(c)]
    if not v:
        return []
    return [dict(cls="Representation", boundary="one column per gutter",
                 observation=f"{len(v)} cells run a number straight into words, e.g. {v[:3]}",
                 assumption="words closer than the merge distance belong to the same cell")]


def row_direction(xs):
    """+1 if the x-centres increase along the row, -1 if they decrease,
    None if they are not strictly one or the other (or fewer than two)."""
    if len(xs) < 2:
        return None
    d = [b - a for a, b in zip(xs, xs[1:])]
    if all(v > 0 for v in d):
        return 1
    if all(v < 0 for v in d):
        return -1
    return None


def check_order(blocks):
    """I4: within a table, every row reads in the same direction as its header.

    The direction is not assumed. It is read from the first row: the x-centres
    of its cells, taken in output order, must run strictly one way. Each data
    row with two or more cells must run the same way. If the header itself has
    no clean direction (fewer than two cells, a merged or two-line header), the
    check abstains for that table instead of guessing; abstentions are returned
    separately so 'could not judge' never looks like 'judged clean'.

    I1-I3 cannot see this: swapping two whole columns keeps every word, keeps
    cells unfused, and keeps sums if the totals move with their columns."""
    viol, abstain = [], []
    for b in blocks:
        if b["t"] != "table" or "geo" not in b:
            continue
        rows = [[(g[0] + g[1]) / 2 for g in r if g] for r in b["geo"]]
        head = row_direction(rows[0]) if rows else None
        if head is None:
            abstain.append(" | ".join(c for c in b["rows"][0] if c)[:60] if b["rows"] else "")
            continue
        bad = [k for k, xs in enumerate(rows[1:], 1) if len(xs) >= 2 and row_direction(xs) != head]
        if bad:
            k = bad[0]
            viol.append(dict(cls="Representation", boundary="column order",
                             observation=f"{len(bad)} row(s) run against their header's direction, "
                                         f"e.g. {[c for c in b['rows'][k] if c][:4]}",
                             assumption="the output keeps the page's column order"))
    return viol, abstain


def check_sums(page):
    """Source-side check: for each total-labelled line, walk up the column."""
    lines = lines_of(page["words"])
    results = []
    for k, l in enumerate(lines):
        label = " ".join(w["text"] for w in l["words"] if not NUM.match(w["text"]))
        if not re.search(r"\b(total|gross)\b", label, re.I):
            continue
        for w in l["words"]:
            if not NUM.match(w["text"]):
                continue
            target = float(w["text"].replace(",", "").strip("₹$()"))
            vals = []
            for up in range(k - 1, -1, -1):
                hit = [u for u in lines[up]["words"]
                       if min(u["x1"], w["x1"]) - max(u["x0"], w["x0"]) > 0]
                if not hit:
                    if vals:
                        break
                    continue
                if not NUM.match(hit[0]["text"]):
                    break
                vals.append(float(hit[0]["text"].replace(",", "")))
            if len(vals) >= 2:
                results.append((label.strip()[:40], target, sum(vals), len(vals)))
    return results


# ------------------------------------------------------------------ graphics
#
# Graphics layer: the non-text content of each page (vectors and images) as SVG.
# Same discipline as the text layer: every representation carries assumptions,
# each assumption has an invariant checked against the source, a violation is
# an observation, and the next representation is tried.
#
#   G1 fidelity      the SVG, drawn by the target renderer, matches the source
#                    page drawn by poppler: under 0.5% of pixels off by >32/255,
#                    a pixel matching if its value lies in the range the source
#                    shows within 1 px of it (absorbs anti-aliasing phase);
#                    pixels under the text layer's words are left to I1
#   G2 closure       every reference (href="#id", url(#id)) resolves inside the
#                    page, and no id collides with another page's ids
#   G3 portability   only primitives target renderers agree on: no luminance
#                    <mask> filters (Chromium's print path gets them wrong; this
#                    holds even when G1 runs on cairo, which draws them fine)
#
# Requires: pdftocairo (poppler; `pkg install poppler` on Termux), numpy, Pillow.
# Renderer for G1, first one found: playwright+chromium, cairosvg, rsvg-convert.
import base64
import io
import os
import shutil
import subprocess
import tempfile

GL_PX_TOL = 32        # a pixel "differs" when some channel is off by more than this
GL_FRAC_MAX = 0.005   # G1 holds when under 0.5% of pixels differ
GL_DPI = 100


def _have(cmd):
    return shutil.which(cmd) is not None


class Renderer:
    """Draws an SVG string to an RGB array. Name says how much G1 can be trusted:
    chromium goes through print-to-PDF, the real HTML->PDF path; cairo agrees
    with poppler by construction."""

    def __init__(self):
        self.name, self._pw, self._b, self._page = None, None, None, None
        try:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            self._b = self._pw.chromium.launch()
            self._page = self._b.new_page()
            self.name = "chromium"
            return
        except Exception:
            self._pw = None
        try:
            import cairosvg  # noqa: F401
            self.name = "cairosvg"
            return
        except Exception:
            pass
        if _have("rsvg-convert"):
            self.name = "rsvg-convert"

    def draw(self, svg, w, h):
        import numpy as np
        from PIL import Image
        if self.name == "chromium":
            # the target path itself: Chromium prints the SVG to PDF, poppler
            # rasterizes that PDF. Print bugs (dropped images, masks) show up here.
            win, hin = w / GL_DPI, h / GL_DPI
            self._page.set_content(
                "<html><head><style>@page{margin:0}html,body{margin:0}"
                f"svg{{display:block;width:{win}in;height:{hin}in}}</style></head>"
                f"<body>{svg}</body></html>")
            with tempfile.TemporaryDirectory() as t:
                pdf = os.path.join(t, "r.pdf")
                self._page.pdf(path=pdf, width=f"{win:.5f}in", height=f"{hin:.5f}in",
                               print_background=True,
                               margin={"top": "0", "bottom": "0", "left": "0", "right": "0"})
                subprocess.run(["pdftocairo", "-png", "-singlefile", "-f", "1", "-l", "1",
                                "-scale-to-x", str(w), "-scale-to-y", str(h), pdf,
                                os.path.join(t, "r")], check=True)
                png = open(os.path.join(t, "r.png"), "rb").read()
        elif self.name == "cairosvg":
            import cairosvg
            png = cairosvg.svg2png(bytestring=svg.encode(), output_width=w,
                                   output_height=h, background_color="white")
        elif self.name == "rsvg-convert":
            png = subprocess.run(["rsvg-convert", "-w", str(w), "-h", str(h),
                                  "-b", "white"], input=svg.encode(),
                                 capture_output=True, check=True).stdout
        else:
            return None
        return np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(float)

    def close(self):
        if self._pw:
            self._b.close(); self._pw.stop()


def _page_png(src, pno, tmp):
    import numpy as np
    from PIL import Image
    out = os.path.join(tmp, f"src{pno}")
    subprocess.run(["pdftocairo", "-png", "-singlefile", "-r", str(GL_DPI),
                    "-f", str(pno), "-l", str(pno), src, out], check=True)
    return np.asarray(Image.open(out + ".png").convert("RGB")).astype(float)


def _page_svg(src, pno, tmp):
    out = os.path.join(tmp, f"p{pno}.svg")
    subprocess.run(["pdftocairo", "-svg", "-f", str(pno), "-l", str(pno), src, out],
                   check=True)
    return re.sub(r"<\?xml[^>]*\?>", "", open(out, encoding="utf-8").read())


# ---- transformations (each one answers a specific violation)

def t_namespace(svg, pno):
    """Answers G2 collisions: pages share one HTML document, so ids must not."""
    svg = re.sub(r'id="([^"]+)"', lambda m: f'id="p{pno}-{m.group(1)}"', svg)
    svg = re.sub(r'href="#([^"]+)"', lambda m: f'href="#p{pno}-{m.group(1)}"', svg)
    return re.sub(r"url\(#([^)]+)\)", lambda m: f"url(#p{pno}-{m.group(1)})", svg)


def _b64img(tag):
    from PIL import Image
    data = re.search(r"base64,([A-Za-z0-9+/=]+)", tag).group(1)
    return Image.open(io.BytesIO(base64.b64decode(data)))


def t_flatten(svg):
    """Answers G3: bake luminance masks into RGBA images. Masked images are
    drawn through <use>, so images are first placed directly."""
    imgs = {m.group(1): m.group(0)
            for m in re.finditer(r'<image id="([^"]+)"[^>]*/>', svg)}
    masks = {m.group(1): m.group(2) for m in re.finditer(
        r'<mask id="([^"]+)">.*?<use xlink:href="#([^"]+)"', svg, re.S)}

    def bake(m):
        mid, img = m.group(1), m.group(2)
        if mid not in masks or masks[mid] not in imgs:
            return m.group(0)
        rgb = _b64img(img).convert("RGB")
        a = _b64img(imgs[masks[mid]]).convert("L")
        if a.size != rgb.size:
            a = a.resize(rgb.size)
        rgb.putalpha(a)
        buf = io.BytesIO(); rgb.save(buf, "PNG", optimize=True)
        return re.sub(r"base64,[A-Za-z0-9+/=]+",
                      "base64," + base64.b64encode(buf.getvalue()).decode(), img)

    def inline(m):
        src = imgs.get(m.group(1))
        if not src:
            return m.group(0)
        return re.sub(r'^<image id="[^"]+"', f'<image transform="{m.group(2)}"', src)

    svg = re.sub(r'<use xlink:href="#([^"]+)" transform="([^"]*)"\s*/>', inline, svg)
    svg = re.sub(r'<g mask="url\(#([^)]+)\)">\s*(<image[^>]*/>)\s*</g>', bake, svg)
    svg = re.sub(r'<mask id="[^"]+">.*?</mask>', "", svg, flags=re.S)

    for k, v in imgs.items():
        if f'#{k}"' not in svg:          # drop sources nothing points to any more
            svg = svg.replace(v, "", 1)
    return svg


def t_raster(svg, renderer, w, h):
    """Last resort: a picture of the graphics, drawn by the target renderer."""
    from PIL import Image
    arr = renderer.draw(svg, w, h)
    buf = io.BytesIO(); Image.fromarray(arr.astype("uint8")).save(buf, "PNG", optimize=True)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'viewBox="0 0 {w} {h}"><image width="{w}" height="{h}" xlink:href="data:image/png;base64,'
            f'{base64.b64encode(buf.getvalue()).decode()}"/></svg>')


def strip_text(svg):
    """The text layer already carries the words; keep only graphics."""
    svg = re.sub(r'<use xlink:href="#[^"]*glyph-[^"]*"[^>]*/>', "", svg)
    return re.sub(r'<g id="[^"]*glyph-[^"]*">.*?</g>', "", svg, flags=re.S)


def has_graphics(svg):
    body = re.sub(r"<defs>.*?</defs>", "", svg, flags=re.S)
    return bool(re.search(r"<(path|image|rect|circle|ellipse|line|polygon|polyline|use)\b", body))


# ---- invariants

def check_closure(svg, seen_ids):
    ids = re.findall(r'id="([^"]+)"', svg)
    refs = set(re.findall(r'href="#([^"]+)"', svg)) | set(re.findall(r"url\(#([^)]+)\)", svg))
    v = []
    dangling = sorted(refs - set(ids))
    if dangling:
        v.append(dict(cls="Representation", boundary="reference closure",
                      observation=f"{len(dangling)} references point nowhere, e.g. {dangling[:3]}",
                      assumption="every referenced definition is kept"))
    clash = sorted(set(ids) & seen_ids)
    if clash:
        v.append(dict(cls="Representation", boundary="one id space per document",
                      observation=f"{len(clash)} ids already used by an earlier page, e.g. {clash[:3]}",
                      assumption="each page's SVG is drawn on its own"))
    return v


def check_portable(svg):
    n_mask = len(re.findall(r"<mask\b", svg))
    if not n_mask:
        return []
    return [dict(cls="Representation", boundary="renderer agreement",
                 observation=f"{n_mask} luminance mask(s); Chromium's print path draws these wrong",
                 assumption="soft masks render the same everywhere")]


def text_mask(words, shape, pad=2):
    """Pixels covered by the text layer's words. Text fidelity is I1's job;
    G1 judges the graphics around and under it."""
    import numpy as np
    m = np.zeros(shape[:2], bool)
    k = GL_DPI / 72.0
    for w in words or []:
        y0 = int(w["top"] * k) - pad; y1 = int((w["top"] + w["size"]) * k) + pad
        x0 = int(w["x0"] * k) - pad; x1 = int(w["x1"] * k) + pad
        m[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = True
    return m


def check_fidelity(svg, ref, renderer, mask=None):
    import numpy as np
    if renderer.name is None:
        return [], None
    h, w = ref.shape[:2]
    got = renderer.draw(svg, w, h)
    hh, ww = min(h, got.shape[0]), min(w, got.shape[1])
    got, ref = got[:hh, :ww], ref[:hh, :ww]
    # renderers anti-alias edges at different sub-pixel phases: a pixel counts
    # as matching when its value lies inside the range the source shows within
    # one pixel of it. A dropped image or a wrong colour still falls outside.
    pad = np.pad(ref, ((1, 1), (1, 1), (0, 0)), mode="edge")
    win = [pad[dy:dy + hh, dx:dx + ww] for dy in (0, 1, 2) for dx in (0, 1, 2)]
    lo, hi = np.minimum.reduce(win), np.maximum.reduce(win)
    d = np.maximum(np.maximum(lo - got, got - hi), 0).max(2)
    keep = ~mask[:hh, :ww] if mask is not None else np.ones((hh, ww), bool)
    frac = float((d[keep] > GL_PX_TOL).mean()) if keep.any() else 0.0
    if frac <= GL_FRAC_MAX:
        return [], frac
    return [dict(cls="Precision", boundary="visual fidelity",
                 observation=f"{frac*100:.2f}% of pixels differ by >{GL_PX_TOL}/255 "
                             f"(allowed {GL_FRAC_MAX*100:.1f}%), renderer {renderer.name}",
                 assumption="this representation draws what the source draws")], frac


# ---- driver

def graphics_layer(src, pages=None):
    """Returns one SVG string (or None) per page, chosen by fewest violations."""
    if not _have("pdftocairo"):
        observe(**{"class": "Representation"}, boundary="graphics layer",
                observation="pdftocairo not found", assumption="poppler is installed",
                transformation="install poppler (pkg install poppler)", outcome="graphics skipped")
        return None
    renderer = Renderer()
    if renderer.name is None:
        observe(**{"class": "Representation"}, boundary="visual fidelity",
                observation="no SVG renderer found; G1 cannot be checked",
                assumption="a renderer is available to verify the graphics",
                transformation="pip install cairosvg, or playwright", outcome="G1 unchecked")
    elif renderer.name != "chromium":
        observe(**{"class": "Precision"}, boundary="visual fidelity",
                observation=f"G1 uses {renderer.name}, which shares cairo with poppler",
                assumption="the verifying renderer is independent of the producing one",
                transformation="G3 stands in for browser-specific failures", outcome="G1 weaker")
    out, seen = [], set()
    n = int(re.search(r"Pages:\s+(\d+)",
                      subprocess.run(["pdfinfo", src], capture_output=True, text=True).stdout).group(1)) \
        if _have("pdfinfo") else None
    with tempfile.TemporaryDirectory() as tmp:
        pno = 1
        while n is None or pno <= n:
            try:
                raw = _page_svg(src, pno, tmp)
            except subprocess.CalledProcessError:
                break
            ref = _page_png(src, pno, tmp) if renderer.name else None
            mask = (text_mask(pages[pno - 1]["words"], ref.shape)
                    if ref is not None and pages and pno <= len(pages) else None)
            h, w = (ref.shape[:2] if ref is not None else (0, 0))
            cands = [("raw svg", lambda: raw),
                     ("namespaced svg", lambda: t_namespace(raw, pno)),
                     ("flattened svg", lambda: t_flatten(t_namespace(raw, pno)))]
            if renderer.name:
                def raster():
                    flat = t_flatten(t_namespace(raw, pno))
                    return (t_namespace(t_raster(flat, renderer, w, h), pno),
                            t_namespace(t_raster(strip_text(flat), renderer, w, h), f"{pno}g"))
                cands.append(("raster", raster))
            attempts = []
            for name, make in cands:
                made = make()
                svg, emit = made if isinstance(made, tuple) else (made, None)
                viol = check_closure(svg, seen) + check_portable(svg)
                fv, frac = check_fidelity(svg, ref, renderer, mask) if ref is not None else ([], None)
                viol += fv
                attempts.append((len(viol), name, svg, frac, emit))
                for v in viol:
                    observe(**{"class": v["cls"]}, page=pno, boundary=v["boundary"],
                            observation=v["observation"], assumption=v["assumption"],
                            transformation=f"try a graphics representation after '{name}'",
                            outcome="next representation")
                if not viol:
                    break
            best = min(attempts, key=lambda a: a[0])
            seen |= set(re.findall(r'id="([^"]+)"', best[2]))
            g = best[4] if best[4] is not None else strip_text(best[2])
            fr = f", {best[3]*100:.3f}% px differ" if best[3] is not None else ""
            print(f"  graphics p{pno}: '{best[1]}', {best[0]} violation(s){fr}")
            out.append(g if has_graphics(g) else None)
            pno += 1
    renderer.close()
    return out


# ---------------------------------------------------------------------- html

CSS = ("body{margin:0;padding:24px 16px;background:#f2f3f5;font:13px/1.45 Arial,sans-serif;color:#1b1f29}"
       ".doc{max-width:900px;margin:auto;background:#fff;padding:28px}h1{font-size:18px}h2{font-size:15px}"
       "p{margin:3px 0}.tw{overflow-x:auto;margin:10px 0}table{border-collapse:collapse;width:100%}"
       "td{border:1px solid #d3d6dd;padding:4px 8px;vertical-align:top}.n{text-align:right;"
       "font-variant-numeric:tabular-nums;white-space:nowrap}.pg svg{display:block;width:100%;height:auto;margin:6px 0 14px}hr{border:0;border-top:2px dashed #d3d6dd;margin:22px 0}")


EXT = {"image/png": "png", "image/jpeg": "jpg", "image/svg+xml": "svg", "image/gif": "gif", "image/webp": "webp"}


def split_assets(page, dst):
    """Keep the HTML readable: every base64 data URI becomes a file in <name>_files/
    and the CSS becomes <name>_files/style.css. SVG stays inline (it is small once
    its images are out), and its <image> tags point at the files by relative path.
    --inline keeps the old single-file output."""
    import base64, hashlib, os
    stem = os.path.splitext(os.path.basename(dst))[0]
    rel = stem + "_files"
    adir = os.path.join(os.path.dirname(os.path.abspath(dst)), rel)
    os.makedirs(adir, exist_ok=True)
    n = [0]

    def out(m):
        attr, mime, data = m.group(1), m.group(2), m.group(3)
        raw = base64.b64decode(data)
        n[0] += 1
        name = f"img{n[0]}-{hashlib.sha1(raw).hexdigest()[:8]}.{EXT.get(mime, 'bin')}"
        with open(os.path.join(adir, name), "wb") as f:
            f.write(raw)
        return f'{attr}="{rel}/{name}"'

    page = re.sub(r'((?:xlink:)?href|src)="data:([\w/+.-]+);base64,([A-Za-z0-9+/=\s]+)"', out, page)
    m = re.search(r"<style>(.*?)</style>", page, re.S)
    if m:
        with open(os.path.join(adir, "style.css"), "w") as f:
            f.write(m.group(1).replace("}", "}\n"))
        page = page.replace(m.group(0), f'<link rel="stylesheet" href="{rel}/style.css">')
    print(f"  assets: {n[0]} image(s) and style.css in {rel}/")
    return page


def render(pages_blocks, title, graphics=None):
    out = []
    for k, blocks in enumerate(pages_blocks):
        if graphics and k < len(graphics) and graphics[k]:
            out.append(f'<div class="pg">{graphics[k]}</div>')
        sizes = sorted(b["size"] for b in blocks if b["t"] == "p") or [10]
        med = sizes[len(sizes) // 2]
        for b in blocks:
            if b["t"] == "p":
                tag = "h2" if b["size"] > med * 1.25 else "p"
                out.append(f"<{tag}>{html.escape(b['text'])}</{tag}>")
            else:
                rows = "".join("<tr>" + "".join(
                    f"<td{' class=\"n\"' if c and NUM.match(c) else ''}>{html.escape(c)}</td>" for c in r) + "</tr>"
                    for r in b["rows"])
                out.append(f'<div class="tw"><table>{rows}</table></div>')
        out.append("<hr>")
    return (f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"UTF-8\">"
            f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body><div class=\"doc\">"
            + "\n".join(out[:-1]) + "</div></body></html>")


# ---------------------------------------------------------------------- main

REPRESENTATIONS = [
    {"name": "wide cells", "merge_gap": 0.9},
    {"name": "tight cells", "merge_gap": 0.45},
    {"name": "word cells", "merge_gap": 0.2},
]


def load_state(path):
    if not path:
        return None
    try:
        with open(path) as f:
            return json.load(f).get("winner")
    except (OSError, ValueError):
        return None


def save_state(path, winner):
    if path:
        with open(path, "w") as f:
            json.dump({"winner": winner}, f)


def main():
    if len(sys.argv) < 2:
        print(__doc__); return 2
    state_path = None
    if "--state" in sys.argv:
        k = sys.argv.index("--state")
        state_path = sys.argv[k + 1] if k + 1 < len(sys.argv) else None
        del sys.argv[k:k + 2]
    args = [a for a in sys.argv[1:] if a not in ("--no-graphics", "--inline")]
    want_graphics = "--no-graphics" not in sys.argv
    inline_assets = "--inline" in sys.argv
    sys.argv = [sys.argv[0]] + args
    src = sys.argv[1]
    dst = sys.argv[2] if len(sys.argv) > 2 else re.sub(r"\.pdf$", "", src, flags=re.I) + ".html"
    pages = words_of(src)
    # I0 coverage: every character drawn on the page is in some word. I1 cannot
    # see this, since it counts the source with the same extraction.
    short = [(k + 1, p["chars"], sum(len(w["text"]) for w in p["words"]))
             for k, p in enumerate(pages)
             if sum(len(w["text"]) for w in p["words"]) < p["chars"]]
    if short:
        observe(**{"class": "Representation"}, boundary="text coverage",
                observation=f"{len(short)} page(s) draw characters that no word holds, "
                            f"e.g. page {short[0][0]}: {short[0][1]} drawn, {short[0][2]} in words",
                assumption="all text sits in top-level text lines",
                transformation="re-extract grouping text inside figures (all_texts)",
                outcome="re-extracted")
        pages = words_of(src, all_texts=True)
        left = [k + 1 for k, p in enumerate(pages)
                if sum(len(w["text"]) for w in p["words"]) < p["chars"]]
        if left:
            observe(**{"class": "Representation"}, boundary="text coverage",
                    observation=f"pages {left[:10]} still draw characters no word holds",
                    assumption="text inside figures groups into lines",
                    transformation="none yet", outcome="reported")
    empty = [k for k, p in enumerate(pages) if not p["words"]]
    if empty:
        observe(**{"class": "Representation"}, boundary="text layer",
                observation=f"{len(empty)} page(s) have no extractable text",
                assumption="the PDF stores text, not only an image of text",
                transformation="OCR the page images", outcome="ocr")
        ocr_pages(src, pages, empty)
    nwords = sum(len(p["words"]) for p in pages)
    if nwords == 0:
        observe(**{"class": "Representation"}, boundary="text layer",
                observation="no text even after OCR",
                assumption="the page images contain readable text",
                transformation="a model reading of the page image", outcome="stopped")
        return 3

    # I3 does not depend on representation: check the source once.
    for label, target, got, n in (r for p in pages for r in check_sums(p)):
        ok = abs(target - got) < 0.5
        print(f"  I3 {'ok  ' if ok else 'FAIL'} {label}: {n} values sum to {got:,.0f}, row says {target:,.0f}")
        if not ok:
            observe(**{"class": "Precision"}, boundary="arithmetic consistency of the source",
                    observation=f"'{label}' says {target} but the column above sums to {got}",
                    assumption="a total row sums the column above it",
                    transformation="flag the row; the document or the column reading is wrong",
                    outcome="reported")

    attempts = []
    for rep in REPRESENTATIONS:
        blocks = [represent(p, rep["merge_gap"]) for p in pages]
        viol, abstained, i4 = [], [], {"tables": 0, "abstained": 0, "fired": 0}
        for p, b in zip(pages, blocks):
            ov, ab = check_order(b)
            viol += check_conservation(p, b) + check_cells(b) + ov
            abstained += ab
            i4["tables"] += sum(1 for x in b if x["t"] == "table" and "geo" in x)
            i4["abstained"] += len(ab)
            i4["fired"] += len(ov)
        rep = dict(rep, i4=i4)
        attempts.append((len(viol), rep, blocks, viol))
        print(f"  representation '{rep['name']}': {len(viol)} violation(s)"
              + (f", I4 abstained on {len(abstained)} table(s)" if abstained else ""))
        for v in viol:
            observe(**{"class": v["cls"]}, boundary=v["boundary"], observation=v["observation"],
                    assumption=v["assumption"],
                    transformation=f"try a representation after '{rep['name']}'",
                    outcome="next representation")
        if abstained:
            observe(**{"class": "Representation"}, boundary="column order",
                    observation=f"I4 could not judge {len(abstained)} table(s) under '{rep['name']}': "
                                f"header has no single direction, e.g. {abstained[0]!r}",
                    assumption="the first row of a table is a one-line header",
                    transformation="none: abstain rather than guess", outcome="abstained")

    # Every representation is scored, so ties are visible. A tie goes to last
    # run's winner when --state names one; otherwise to list order. Either way
    # the decision is logged, and the two events that look the same in the
    # output are kept apart: the previous winner holding on a tie carries no
    # information, the previous winner losing on violations means the
    # document changed.
    low = min(a[0] for a in attempts)
    tied = [a for a in attempts if a[0] == low]
    prev = load_state(state_path)
    names = [a[1]["name"] for a in tied]
    if prev and prev in names:
        best = tied[names.index(prev)]
        if len(tied) > 1:
            observe(**{"class": "Representation"}, boundary="representation choice",
                    observation=f"tie at {low} violation(s) between {names}; previous winner '{prev}' held",
                    assumption="layout unchanged since the last document",
                    transformation="keep the previous winner", outcome="held on tie")
    else:
        best = tied[0]
        if prev:
            pv = next((a[0] for a in attempts if a[1]["name"] == prev), None)
            observe(**{"class": "Representation"}, boundary="representation choice",
                    observation=f"previous winner '{prev}' lost: {pv} violation(s) against {low} "
                                f"for '{best[1]['name']}'",
                    assumption="layout unchanged since the last document",
                    transformation=f"switch to '{best[1]['name']}'", outcome="change point")
        elif len(tied) > 1:
            observe(**{"class": "Representation"}, boundary="representation choice",
                    observation=f"tie at {low} violation(s) between {names}; no previous winner",
                    assumption="list order is a fair tie-break",
                    transformation=f"take the first, '{best[1]['name']}'", outcome="tie broken by order")
    save_state(state_path, best[1]["name"])

    # I4 coverage as a number, not an assumption: a family of documents that
    # abstains on most tables has I4 switched off while it still looks present.
    c = best[1]["i4"]
    judged = c["tables"] - c["abstained"]
    print(f"  I4 coverage: {c['tables']} table(s), {judged} checked, "
          f"{c['abstained']} abstained, {c['fired']} fired")
    observe(**{"class": "Representation"}, boundary="I4 coverage",
            observation=f"tables={c['tables']} checked={judged} abstained={c['abstained']} fired={c['fired']}",
            assumption="I4 is judging most tables",
            transformation="none: coverage report", outcome="coverage")
    with open(dst, "w") as f:
        page = render(best[2], src, graphics_layer(src, pages) if want_graphics else None)
        f.write(page if inline_assets else split_assets(page, dst))
    tables = sum(1 for bl in best[2] for b in bl if b["t"] == "table")
    print(f"wrote {dst}: {nwords} words, {tables} tables, representation '{best[1]['name']}', "
          f"{best[0]} violation(s) remaining")
    if best[0]:
        observe(**{"class": "Representation"}, boundary="all representations tried",
                observation=f"best still violates {best[0]} invariant(s)",
                assumption="one of the listed representations fits this layout",
                transformation="add a representation (region split, OCR, or a model reading)",
                outcome="output written with known violations")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
