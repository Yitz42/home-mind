"""The plate's layer view reads G2 / G3 arcs (arc fitting) as arcs, not as one straight chord, so round walls such
as a Benchy's chimney stay round in Preview (0.71.4). Runs the page's own G-code worker in node; skipped without node."""
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, "home_mind/rootfs/app/homemind/web/plate.html")
SRC = open(PAGE, encoding="utf-8").read()
FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def run(gcode):
    body = re.search(r"const WORKER = (`onmessage = e => \{.*?\};`);", SRC, re.S).group(1)
    js = ("const vm = require('vm'); const W = " + body + ";\n"
          "let out = null; const ctx = { postMessage: m => { out = m; }, Float32Array, Uint8Array, Uint32Array, Math, isFinite, parseFloat };\n"
          "vm.createContext(ctx); vm.runInContext(W, ctx);\n"
          "ctx.onmessage({ data: require('fs').readFileSync(0, 'utf8') });\n"
          "process.stdout.write(JSON.stringify({ segs: out.segs, pos: Array.from(out.pos), ends: Array.from(out.ends) }));\n")
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "w.js")
        open(f, "w").write(js)
        r = subprocess.run(["node", f], input=gcode, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(r.stderr[-2000:])
    return json.loads(r.stdout)


def points(res):
    p = res["pos"]
    return [(p[i], p[i + 1]) for i in range(0, len(p), 6)] + ([(p[-3], p[-2])] if p else [])


def main():
    if not shutil.which("node"):
        print("skip: node is not installed")
        return 0
    # a full circle of radius 3 round (50, 50), as arc fitting writes a chimney wall: start = end, centre by I/J
    full = "G90\nM83\n;LAYER_CHANGE\nG1 X53 Y50 Z0.2 F600\nG2 X53 Y50 I-3 J0 E1.2\n"
    res = run(full)
    pts = points(res)
    radii = [math.hypot(x - 50, y - 50) for x, y in pts]
    check("a full G2 circle becomes many short segments", res["segs"] >= 24, res["segs"])
    check("every point of it lies on the circle", radii and max(abs(r - 3) for r in radii) < 1e-3, radii[:6])
    xs, ys = [x for x, _ in pts], [y for _, y in pts]
    check("it spans the whole circle", max(xs) - min(xs) > 5.9 and max(ys) - min(ys) > 5.9, (min(xs), max(xs), min(ys), max(ys)))
    # a half circle from (53,50) to (47,50) round (50,50): clockwise (G2) passes under, through y = 47; counter-
    # clockwise (G3) over the top, through y = 53; neither goes straight across
    res = run("G90\nM83\nG1 X53 Y50 Z0.2\nG2 X47 Y50 I-3 J0 E0.6\n")
    ys = [y for _, y in points(res)]
    check("G2 goes clockwise (under the bottom from the right)", min(ys) < 47.1 and max(ys) < 50.01, (min(ys), max(ys)))
    res = run("G90\nM83\nG1 X53 Y50 Z0.2\nG3 X47 Y50 I-3 J0 E0.6\n")
    ys = [y for _, y in points(res)]
    check("G3 goes counter-clockwise (over the top)", max(ys) > 52.9 and min(ys) > 49.99, (min(ys), max(ys)))
    # the R form: a quarter circle of radius 3
    res = run("G90\nM83\nG1 X53 Y50 Z0.2\nG3 X50 Y53 R3 E0.4\n")
    radii = [math.hypot(x - 50, y - 50) for x, y in points(res)]
    check("an R arc keeps its radius", res["segs"] >= 4 and max(abs(r - 3) for r in radii) < 1e-3, radii[:5])
    # a travel arc (no E) draws nothing; straight lines are unchanged
    res = run("G90\nM83\nG1 X53 Y50 Z0.2\nG2 X53 Y50 I-3 J0\nG1 X60 Y50 E0.3\n")
    check("an arc without extrusion draws nothing, a line one segment", res["segs"] == 1, res["segs"])
    # relative XY: I/J stay relative to the start, X/Y move from it
    res = run("G91\nM83\nG1 X53 Y50 Z0.2\nG3 X-3 Y3 I-3 J0 E0.4\n")
    radii = [math.hypot(x - 50, y - 50) for x, y in points(res)]
    check("relative moves (G91) work for arcs", max(abs(r - 3) for r in radii) < 1e-3, radii[:5])
    print(f"\n{len(FAILS)} failure(s)" if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
