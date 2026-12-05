"""Home Mind's phone plate page (web/plate.html) in a phone-sized Chromium, against the real slicer app.

The page is served from the repository; Home Mind's /api/print calls are answered here, passing the slicing calls to
the running Home Mind Slicer container. It takes pictures (empty plate, models, filament and settings sheets, the
layer view, dark mode) and checks that the plate it sends slices with both filaments and the objects where they were
put on the plate.

    python tests/plate_shots.py http://127.0.0.1:8100 /tmp/shots
"""
import base64
import json
import math
import os
import re
import struct
import sys
import time
import urllib.parse
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WEB = os.path.join(ROOT, "home_mind", "rootfs", "app", "homemind", "web")
ORIGIN = "http://hm.test/"
FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""), flush=True)
    if not cond:
        FAILS.append(name)


def stl(tris):
    out = [b"\0" * 80, struct.pack("<I", len(tris))]
    for t in tris:
        out.append(struct.pack("<3f", 0, 0, 0) + b"".join(struct.pack("<3f", *p) for p in t) + b"\0\0")
    return b"".join(out)


def box(w, d, h):
    v = [(x, y, z) for z in (0, h) for y in (0, d) for x in (0, w)]
    f = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    return stl([[v[a], v[b], v[c]] for a, b, c in f])


def cylinder(r, h, n=48):
    tris = []
    for i in range(n):
        a, b = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
        p, q = (r * math.cos(a), r * math.sin(a)), (r * math.cos(b), r * math.sin(b))
        tris += [[(0, 0, 0), (q[0], q[1], 0), (p[0], p[1], 0)], [(0, 0, h), (p[0], p[1], h), (q[0], q[1], h)],
                 [(p[0], p[1], 0), (q[0], q[1], 0), (q[0], q[1], h)], [(p[0], p[1], 0), (q[0], q[1], h), (p[0], p[1], h)]]
    return stl(tris)


def http(base, path, body=None, timeout=1200):
    req = urllib.request.Request(base + path, data=body, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def extrusions(g):
    """(x, y, tool) of every extruding move 3 to 12 mm up."""
    pts, x, y, zz, tool, absxy = [], 0.0, 0.0, 0.0, 0, True
    for line in g.decode(errors="replace").splitlines():
        w = line.split(";")[0].split()
        if not w:
            continue
        if re.fullmatch(r"T\d", w[0]):
            tool = int(w[0][1])
        elif w[0] == "G90":
            absxy = True
        elif w[0] == "G91":
            absxy = False
        elif w[0] in ("G0", "G1", "G2", "G3"):
            e = None
            for a in w[1:]:
                try:
                    v = float(a[1:])
                except ValueError:
                    continue
                if a[0] == "X":
                    x = v if absxy else x + v
                elif a[0] == "Y":
                    y = v if absxy else y + v
                elif a[0] == "Z":
                    zz = v if absxy else zz + v
                elif a[0] == "E":
                    e = v
            if w[0] != "G0" and e and e > 0 and 3 < zz < 12:
                pts.append((x, y, tool))
    return pts


def tower(g, boxes, margin=3):
    """The prime tower: OrcaSlicer's own feature marks in the G-code, and the extruding moves 3-12 mm up outside every model."""
    text = g.decode(errors="replace")
    marked = len(re.findall(r"^;\s*(?:TYPE|FEATURE):\s*(?:Prime|Wipe) tower", text, re.M | re.I))
    on = re.search(r"^; enable_prime_tower = (\d)", text, re.M)
    pts = [p for p in extrusions(g) if not any(x0 - margin <= p[0] <= x1 + margin and y0 - margin <= p[1] <= y1 + margin
                                              for x0, y0, x1, y1 in boxes)]
    box = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)) if pts else None
    print(f"  prime tower: setting {on.group(1) if on else '?'}, {marked} marked sections, {len(pts)} moves outside the models, at {box}", flush=True)
    return marked, pts, box


def diagnose(g, three_mf):
    """What the slicer did with the plate: the 3MF's own extents, the G-code's per tool, and its bed settings."""
    import io
    import zipfile
    try:
        model = zipfile.ZipFile(io.BytesIO(three_mf)).read("3D/3dmodel.model").decode()
        for i, obj in enumerate(re.findall(r"<object .*?</object>", model, re.S)):
            xs = [float(v) for v in re.findall(r'<vertex x="([-\d.]+)"', obj)]
            ys = [float(v) for v in re.findall(r' y="([-\d.]+)"', obj)]
            print(f"  3MF object {i + 1}: x {min(xs):.1f}-{max(xs):.1f}  y {min(ys):.1f}-{max(ys):.1f}", flush=True)
    except Exception as e:  # noqa: BLE001
        print("  3MF not read:", e)
    pts = extrusions(g)
    for t in sorted({p[2] for p in pts}):
        q = [p for p in pts if p[2] == t]
        print(f"  G-code T{t} 3-12 mm up: x {min(p[0] for p in q):.1f}-{max(p[0] for p in q):.1f}  "
              f"y {min(p[1] for p in q):.1f}-{max(p[1] for p in q):.1f}  ({len(q)} moves)", flush=True)
    text = g.decode(errors="replace")
    for key in ("printable_area", "bed_shape", "bed_custom", "wipe_tower_x", "wipe_tower_y", "enable_prime_tower",
                "prime_tower_width", "machine_start_gcode", "printer_model", "best_object_pos", "center"):
        for m in re.finditer(rf"^; {key}[^\n]*", text, re.M):
            print("  " + m.group(0)[:300], flush=True)
    for m in re.finditer(r"^(G92[^\n]*|M206[^\n]*|G10 [^\n]*)", text, re.M):
        print("  " + m.group(0)[:120], flush=True)


def main(slicer, out):
    os.makedirs(out, exist_ok=True)
    state = {"jobs": {}, "posted": None}
    heads = [{"head": 1, "material": "PLA", "colour": "#F4F4F4"}, {"head": 2, "material": "PLA", "colour": "#E53935"},
             {"head": 3, "material": "PETG", "colour": "#1E88E5"}, {"head": 4, "material": "PLA", "colour": "#2B2B2B"}]

    def route(r):
        u = urllib.parse.urlparse(r.request.url)
        path, q = u.path, urllib.parse.parse_qs(u.query)
        js = lambda o, st=200: r.fulfill(status=st, content_type="application/json", body=json.dumps(o))
        if path in ("/plate", "/plate.html"):
            return r.fulfill(path=os.path.join(WEB, "plate.html"), content_type="text/html")
        if path.startswith("/vendor/"):
            return r.fulfill(path=os.path.join(WEB, "vendor", os.path.basename(path)), content_type="text/javascript")
        if path == "/api/print":
            return js({"settings": {"configured": True, "slicer_ui": "/hassio/ingress/x_home_mind_slicer"},
                       "printer": {"configured": True, "online": True, "heads": heads}})
        if path == "/api/print/a1":     # the A1's AMS lite, as Home Mind reads it (0.70.1)
            return js({"configured": True, "online": True, "status": "idle", "status_text": "Ready", "progress": 0,
                       "heads": [{"head": 1, "material": "PLA", "name": "PLA Basic", "colour": "#E53935", "loaded": True, "remain": 80},
                                 {"head": 2, "material": "PLA", "name": "PLA Basic", "colour": "#FFFFFF", "loaded": True, "remain": None},
                                 {"head": 3, "material": "", "name": "", "colour": "", "loaded": False, "remain": None},
                                 {"head": 4, "material": "PETG", "name": "PETG HF", "colour": "#00AE42", "loaded": True, "remain": 35}]})
        if path == "/api/print/slicer":
            st, h = http(slicer, "/health")
            st2, p = http(slicer, "/profiles?model=" + urllib.parse.quote("Flashforge Creator 5 Pro"))
            prof = json.loads(p)       # as Home Mind serves it: the Creator, then the A1 (slicing only)
            prof["machines"] = [dict(m, model="Flashforge Creator 5 Pro", send=True) for m in prof["machines"]]
            st3, a = http(slicer, "/profiles?model=" + urllib.parse.quote("Bambu Lab A1"))
            prof["machines"] += [dict(m, model="Bambu Lab A1", send=False, slots=4) for m in json.loads(a)["machines"]
                                 if re.fullmatch(r"Bambu Lab A1 [\d.]+ ?(mm )?nozzle", m["name"], re.I)]
            return js({"health": json.loads(h), "profiles": prof})
        if path == "/api/print/slicer/files":
            return js({"files": {"models": [{"name": "bracket.stl", "bytes": 81234}, {"name": "gear set.3mf", "bytes": 431000}],
                                 "prints": []}, "gui": {"on": True, "running": True}})
        if path == "/api/files" and q.get("ext"):
            return js({"files": [{"id": 7, "name": "Cable clip.stl", "folder": "Prints/Desk", "size_text": "84 KB"},
                                 {"id": 8, "name": "Shelf bracket.3mf", "folder": "Prints", "size_text": "1.2 MB"}]})
        if path == "/api/files/7/raw":
            return r.fulfill(status=200, content_type="application/octet-stream", body=box(20, 8, 6))
        if path == "/api/print/slice":
            body = r.request.post_data_buffer
            state["posted"] = (dict((k, v[0]) for k, v in q.items()), body)
            t = time.time()
            st, b = http(slicer, "/slice?" + u.query, body)
            print(f"real slice of the page's plate ({time.time() - t:.0f}s):", st, b[:600].decode(errors="replace"), flush=True)
            res = json.loads(b) if b[:1] == b"{" else {"error": b[:200].decode(errors="replace")}
            if st != 200 or res.get("error"):
                return js({"error": res.get("error") or f"slicer answered {st}"}, 502)
            state["jobs"]["p1"] = res
            return js({"id": "p1", "state": "slicing", "name": q.get("name", ["plate.3mf"])[0]})
        m = re.fullmatch(r"/api/print/job/(\w+)(/gcode|/send)?", path)
        if m:
            res = state["jobs"].get(m.group(1))
            if not res:
                return js({"error": "no such slice"}, 404)
            if m.group(2) == "/gcode":
                st, g = http(slicer, f"/job/{res['id']}/gcode")
                state["gcode"] = g
                return r.fulfill(status=st, content_type="text/plain", body=g)
            if m.group(2) == "/send":
                return js({"sent": res.get("gcode_name") or "plate.gcode"})
            return js({"id": m.group(1), "state": "done", "name": "plate.3mf", "result": res})
        return r.fulfill(status=404, body="not here")

    args = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--enable-webgl"]
    with sync_playwright() as p:
        b = p.chromium.launch(args=args)
        ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
                            color_scheme="light")
        ctx.route(ORIGIN + "**", route)
        pg = ctx.new_page()
        logs = []
        pg.on("console", lambda m: logs.append(f"{m.type}: {m.text}"))
        pg.on("pageerror", lambda e: logs.append(f"pageerror: {e}"))
        pg.goto(ORIGIN + "plate")
        try:
            pg.wait_for_function("window.PLATE && window.PLATE.state().SET.machine", timeout=60000)
        finally:
            print("\n".join(logs[-30:]), flush=True)
        st = pg.evaluate("PLATE.state()")
        print("settings:", st["SET"], "bed:", st["BED"], flush=True)
        check("the Creator 5 Pro is chosen with its own bed", "Creator 5" in st["SET"]["machine"] and st["BED"][2] - st["BED"][0] > 100, st)
        gl = pg.evaluate("(() => { const c = document.querySelector('#view canvas'); return !!c && c.width > 0; })()")
        check("the 3D view is drawn", gl)
        fit = pg.evaluate("""(() => { const w = document.documentElement.clientWidth;
          return [...document.querySelectorAll('#tools .tb, #tabs button, #head button')].every(x => { const r = x.getBoundingClientRect();
            return r.left >= 0 && r.right <= w + 0.5 && r.width >= 30; }); })()""")
        check("every tab and tool button fits on a phone's screen", fit)
        tabs = pg.evaluate("[...document.querySelectorAll('#tabs button')].map(b => b.textContent.trim())")
        check("the Prepare, Preview and Device tabs are there", tabs == ["Prepare", "Preview", "Device"], tabs)
        acc = pg.evaluate("document.querySelector('#file').getAttribute('accept')")
        check("the phone's file picker isn't limited by type (iOS greys out .stl otherwise)", not acc, acc)
        pg.wait_for_timeout(800)
        pg.screenshot(path=os.path.join(out, "plate-1-empty.jpg"), quality=80)

        def load(name, data):
            pg.evaluate("([n, b]) => PLATE.loadFile(n, Uint8Array.from(atob(b), c => c.charCodeAt(0)).buffer)",
                        [name, base64.b64encode(data).decode()])

        load("Phone stand.stl", box(40, 30, 18))
        load("Pen cup.stl", cylinder(14, 30))
        pg.wait_for_timeout(300)
        n = pg.evaluate("PLATE.objects.length")
        check("two models on the plate", n == 2, n)
        # the pen cup on filament 2, through the filament sheet
        pg.click("#b_fil")
        pg.wait_for_selector("#sheet:not(.hide)")
        pg.wait_for_timeout(300)
        pg.screenshot(path=os.path.join(out, "plate-3-filament.jpg"), quality=80)
        pg.click("#sheet [data-f='2']")
        fils = pg.evaluate("PLATE.objects.map(o => o.userData.fil)")
        check("the picked model moves to filament 2", fils == [1, 2], fils)
        pg.click("#b_arrange")
        pg.wait_for_timeout(600)
        pg.screenshot(path=os.path.join(out, "plate-2-models.jpg"), quality=80)
        rows = pg.evaluate("document.querySelectorAll('#objs [data-rm]').length")
        check("the plate list shows both models with Remove", rows == 2, rows)
        # Add a model: the slicer's Models folder, then Home Mind's Files
        pg.click("#b_add")
        pg.wait_for_selector("#s_hm button[data-h]", timeout=10000)
        pg.wait_for_timeout(300)
        hm = pg.evaluate("[...document.querySelectorAll('#s_hm button[data-h]')].map(b => b.textContent)")
        check("Add a model lists Home Mind's Files with their folders",
              len(hm) == 2 and "Cable clip.stl" in hm[0] and "Prints/Desk" in hm[0], hm)
        pg.screenshot(path=os.path.join(out, "plate-2c-add.jpg"), quality=80)
        pg.click("#s_hm button[data-h='0']")
        pg.wait_for_function("PLATE.objects.length === 3", timeout=10000)
        names = pg.evaluate("PLATE.objects.map(o => o.userData.name)")
        check("a model from Home Mind's Files opens on the plate", "Cable clip.stl" in names, names)
        pg.evaluate("PLATE.undo()")
        pg.wait_for_timeout(200)
        n = pg.evaluate("PLATE.objects.length")
        check("undo takes it off again", n == 2, n)
        top0 = pg.evaluate("document.querySelector('#stage').getBoundingClientRect().top")
        pg.evaluate("document.querySelector('#main').scrollTop = 99999")
        pg.wait_for_timeout(300)
        r = pg.evaluate("(() => { const b = document.querySelector('#stage').getBoundingClientRect(); return [b.top, b.bottom, innerHeight, document.querySelector('#main').scrollTop]; })()")
        check("scrolling the lists leaves the 3D view in place", r[3] > 0 and abs(r[0] - top0) < 1 and r[1] <= r[2], (top0, r))
        pg.screenshot(path=os.path.join(out, "plate-2b-presets.jpg"), quality=80)
        pg.evaluate("document.querySelector('#main').scrollTop = 0")
        # undo takes back the arrange, redo puts it back
        before = pg.evaluate("PLATE.objects.map(o => [o.position.x, o.position.y])")
        pg.evaluate("PLATE.undo()")
        pg.evaluate("PLATE.redo()")
        after = pg.evaluate("PLATE.objects.map(o => [o.position.x, o.position.y])")
        check("undo then redo leaves the plate as it was", before == after, (before, after))
        pg.click("#b_set")
        pg.wait_for_selector("#sheet:not(.hide)")
        pg.wait_for_timeout(300)
        pg.screenshot(path=os.path.join(out, "plate-4-settings.jpg"), quality=80)
        pg.fill("#x_wall_loops", "3")
        pg.select_option("#x_seam_position", "back")
        pg.evaluate("document.querySelector('#sheet').scrollTop = 99999")
        pg.wait_for_timeout(300)
        pg.screenshot(path=os.path.join(out, "plate-4b-settings-more.jpg"), quality=80)
        pg.click("#s_ok")
        pg.click("#b_menu")
        pg.wait_for_timeout(300)
        pg.screenshot(path=os.path.join(out, "plate-5-menu.jpg"), quality=80)
        pg.click("#shade")
        boxes = pg.evaluate("PLATE.objects.map(o => { const T = o.geometry.boundingBox.clone().applyMatrix4(o.matrixWorld); return [T.min.x, T.min.y, T.max.x, T.max.y]; })")
        print("objects on the plate (mm):", boxes, flush=True)
        pg.click("#go")
        try:
            pg.wait_for_function("PLATE.state().GC", timeout=20 * 60000)
        finally:
            print("\n".join(logs[-20:]), flush=True)
        pg.wait_for_timeout(800)
        pg.screenshot(path=os.path.join(out, "plate-6-layers.jpg"), quality=80)
        job = state["jobs"]["p1"]
        check("the plate slices with both filaments", job.get("tools") == [0, 1], job.get("tools"))
        q, body = state["posted"]
        check("the plate goes as a 3MF with the chosen settings", body[:2] == b"PK" and q["name"].endswith(".3mf")
              and q["machine"] == st["SET"]["machine"] and len(q["filaments"].split("|")) == 2, q)
        check("the extra settings go with the slice", set((q.get("set") or "").split(",")) == {"wall_loops:3", "seam_position:back"}, q)
        g0 = (state.get("gcode") or b"").decode(errors="replace")
        check("the slicer used them", re.search(r"^; wall_loops = 3$", g0, re.M) and re.search(r"^; seam_position = back$", g0, re.M), "")
        check("a finished slice opens the Preview tab", pg.evaluate("PLATE.state().TAB") == "preview")
        # every model is printed where it sits on the plate: extrusions inside each one's outline, a few mm up
        g = state.get("gcode") or b""
        open(os.path.join(out, "plate.gcode"), "wb").write(g)
        open(os.path.join(out, "plate.3mf"), "wb").write(body)
        diagnose(g, body)
        check("each filament's colour goes with the slice", q.get("colours") == "f4f4f4,e53935", q.get("colours"))
        marked, tpts, tbox = tower(g, boxes)
        check("a two-filament plate gets a prime tower", re.search(r"^; enable_prime_tower = 1$", g0, re.M) and marked > 10 and len(tpts) > 50,
              (marked, len(tpts)))
        check("the prime tower stands on the bed", tbox and tbox[0] >= 0 and tbox[1] >= 0 and tbox[2] <= 256 and tbox[3] <= 256, tbox)
        pts = extrusions(g)
        for i, (x0, y0, x1, y1) in enumerate(boxes):
            inside = [p for p in pts if x0 - 1 <= p[0] <= x1 + 1 and y0 - 1 <= p[1] <= y1 + 1]
            tools = sorted({p[2] for p in inside})
            check(f"model {i + 1} is printed where it was put, with filament {i + 1}", len(inside) > 50 and tools == [i], (len(inside), tools))
        # the pen cup is round in the layer view, also where the slicer wrote its walls as arcs (G2 / G3) (0.71.4)
        print("arc moves (G2/G3) in the Creator G-code:", len(re.findall(rb"^G[23] ", g, re.M)), flush=True)
        x0, y0, x1, y1 = boxes[1]
        span = pg.evaluate("""([x0, y0, x1, y1]) => { const G = PLATE.gc(), p = G.pos; let a = 1e9, b = -1e9, c = 1e9, d = -1e9, n = 0;
          for (let i = 0; i < p.length; i += 3) { const x = p[i], y = p[i + 1], z = p[i + 2];
            if (z > 3 && z < 12 && x > x0 - 1 && x < x1 + 1 && y > y0 - 1 && y < y1 + 1) { a = Math.min(a, x); b = Math.max(b, x); c = Math.min(c, y); d = Math.max(d, y); n++; } }
          return [b - a, d - c, n]; }""", [x0, y0, x1, y1])
        check("the pen cup's walls are round in the layer view (as wide as the cup both ways)",
              span[2] > 100 and span[0] > (x1 - x0) - 3 and span[1] > (y1 - y0) - 3, (span, x1 - x0, y1 - y0))
        # one model alone near a corner: does it stay there?
        pg.evaluate("(() => { const o = PLATE.objects[1]; PLATE.select(o); o.position.x = 40; o.position.y = 40; o.updateMatrixWorld(true); })()")
        pg.evaluate("(() => { const o = PLATE.objects[0]; o.position.x = 200; o.position.y = 190; o.updateMatrixWorld(true); PLATE.select(null); PLATE.changed(); })()")
        boxes2 = pg.evaluate("PLATE.objects.map(o => { const T = o.geometry.boundingBox.clone().applyMatrix4(o.matrixWorld); return [T.min.x, T.min.y, T.max.x, T.max.y]; })")
        print("moved apart (mm):", boxes2, flush=True)
        state["jobs"].pop("p1", None)
        state["gcode"] = None
        pg.evaluate("PLATE.slice()")
        pg.wait_for_function("PLATE.state().GC", timeout=20 * 60000)
        g2 = state.get("gcode") or b""
        open(os.path.join(out, "plate-moved.gcode"), "wb").write(g2)
        diagnose(g2, state["posted"][1])
        marked2, tpts2, tbox2 = tower(g2, boxes2)
        check("moved apart, the prime tower is still there and on the bed", marked2 > 10 and tbox2 and tbox2[0] >= 0 and tbox2[1] >= 0
              and tbox2[2] <= 256 and tbox2[3] <= 256, (marked2, tbox2))
        pts2 = extrusions(g2)
        for i, (x0, y0, x1, y1) in enumerate(boxes2):
            inside = [p for p in pts2 if x0 - 1 <= p[0] <= x1 + 1 and y0 - 1 <= p[1] <= y1 + 1]
            check(f"moved apart, model {i + 1} is printed where it was put", len(inside) > 50 and sorted({p[2] for p in inside}) == [i],
                  (len(inside), sorted({p[2] for p in inside})))
        st7 = pg.evaluate("PLATE.state()")
        check("the layer view draws the lines as solid beads", st7["BEADS"] > 100 and not st7["LINES"], st7)
        pg.evaluate("PLATE.layer(Math.round(document.querySelector('#l_range').max * 0.4))")
        pg.wait_for_timeout(500)
        st8 = pg.evaluate("PLATE.state()")
        check("going down the layers draws fewer beads", 0 < st8["BEADS"] < st7["BEADS"], (st8["BEADS"], st7["BEADS"]))
        pg.screenshot(path=os.path.join(out, "plate-7-layer-40.jpg"), quality=80)
        # print profiles (0.71.5): Standard, then Fast, sliced for real; Fast has to be clearly quicker
        times = {}
        for key in ("standard", "fast"):
            pg.evaluate("PLATE.tab('prepare')")
            pg.wait_for_selector(f"#presets [data-prof='{key}']")
            pg.click(f"#presets [data-prof='{key}']")
            on = pg.evaluate("[...document.querySelectorAll('#presets [data-prof].on')].map(b => b.dataset.prof)")
            check(f"tapping {key.title()} marks it as the profile", on == [key], on)
            if key == "fast":
                pg.screenshot(path=os.path.join(out, "plate-7b-profile-fast.jpg"), quality=80)
            state["jobs"].pop("p1", None)
            state["gcode"] = None
            pg.evaluate("PLATE.slice()")
            pg.wait_for_function("PLATE.state().GC", timeout=20 * 60000)
            times[key] = (state["jobs"]["p1"].get("time_s") or 0, dict(state["posted"][0]), (state.get("gcode") or b"").decode(errors="replace"))
            print(f"{key}: {times[key][0]} s, process {times[key][1].get('process')}, set {times[key][1].get('set')}, infill {times[key][1].get('infill')}", flush=True)
        q = times["standard"][1]
        check("Standard slices with the printer's own default preset and nothing on top",
              q.get("process") == "0.20mm Standard @FF C5" and not q.get("set") and not q.get("infill"), q)
        q, gf = times["fast"][1], times["fast"][2]
        check("Fast slices with the 0.24 mm preset at 0.28 mm layers, 4 top layers and 10% infill",
              q.get("process") == "0.24mm Standard @FF C5" and set((q.get("set") or "").split(",")) == {"layer_height:0.28", "top_shell_layers:4"}
              and q.get("infill") == "10", q)
        check("the slicer used Fast's settings", re.search(r"^; layer_height = 0.28$", gf, re.M) and re.search(r"^; sparse_infill_density = 10%$", gf, re.M), "")
        check("Fast is clearly quicker than Standard", 0 < times["fast"][0] < 0.85 * times["standard"][0],
              (times["fast"][0], times["standard"][0]))
        txt = pg.inner_text("#go")
        check("after slicing the button sends to the printer", txt == "Send to printer", txt)
        pg.click("#go")
        pg.wait_for_function("document.querySelector('#go').textContent === 'Start…'", timeout=10000)
        pg.wait_for_timeout(300)
        check("sending opens the Device tab", pg.evaluate("PLATE.state().TAB") == "device")
        pg.screenshot(path=os.path.join(out, "plate-8-sent.jpg"), quality=80)
        # Start goes back to the 3D Print tab, which asks the head questions; the plate itself never starts a print
        pg.click("#go")
        pg.wait_for_timeout(500)
        hand = pg.evaluate("sessionStorage.getItem('hm_print_start')")
        check("Start hands over to the 3D Print tab", hand and json.loads(hand)["tools"] == [0, 1], hand)
        # the plate is still there after reopening the page (kept in this browser)
        pg.goto(ORIGIN + "plate")
        pg.wait_for_function("window.PLATE && PLATE.objects.length === 2", timeout=30000)
        check("the plate is kept between visits", True)
        # the Bambu Lab A1: picked under Presets, it slices for its own bed and downloads the G-code instead of sending
        pg.wait_for_function("PLATE.state().SET.machine", timeout=60000)
        pg.click("#pr_printer")
        pg.wait_for_selector("#sheet:not(.hide)")
        pg.wait_for_timeout(300)
        pg.screenshot(path=os.path.join(out, "plate-10-printers.jpg"), quality=80)
        pg.click("#sheet button.item:has-text('Bambu Lab A1 · 0.4')")
        pg.wait_for_timeout(500)
        st = pg.evaluate("PLATE.state()")
        check("the A1 is picked, with its 256 mm bed", st["SET"]["machine"] == "Bambu Lab A1 0.4 nozzle" and
              255 <= st["BED"][2] - st["BED"][0] <= 257, (st["SET"]["machine"], st["BED"]))
        check("the A1 has four filament slots (AMS lite)", len(st["SET"]["fils"]) == 4, st["SET"]["fils"])
        check("the Fast profile carries over as the A1's own fastest preset", st["SET"]["process"].startswith("0.28mm")
              and st["SET"]["infill"] == "10", (st["SET"]["process"], st["SET"]["infill"]))
        fils = st["SET"]["fils"]
        check("the A1's slots follow its AMS lite", fils[0].startswith("Bambu PLA Basic") and fils[1].startswith("Bambu PLA Basic")
              and fils[3].startswith("Bambu PETG HF"), fils)   # the plate's two models use slots 1 and 2: PLA with PETG won't slice
        cols = pg.evaluate("[...document.querySelectorAll('#presets [data-slot] small')].map(x => x.textContent)")
        check("the slot rows say what's loaded", cols[:4] == ["Loaded: PLA Basic", "Loaded: PLA Basic", "Empty", "Loaded: PETG HF"], cols)
        pg.evaluate("PLATE.arrange()")
        state["jobs"].pop("p1", None)
        pg.evaluate("PLATE.slice()")
        pg.wait_for_function("PLATE.state().GC", timeout=20 * 60000)
        check("an A1 plate slices with the A1's own profile", state["posted"][0].get("machine") == "Bambu Lab A1 0.4 nozzle",
              state["posted"][0])
        ga = state.get("gcode") or b""
        check("the A1's red and white plate gets a prime tower too", state["posted"][0].get("colours") == "e53935,ffffff"
              and re.search(rb"^; enable_prime_tower = 1$", ga, re.M) and tower(ga, [])[0] > 10, state["posted"][0].get("colours"))
        txt = pg.inner_text("#go")
        check("after slicing for the A1 the button downloads the G-code, nothing is sent", txt == "Download G-code", txt)
        pg.evaluate("PLATE.tab('device')")
        pg.wait_for_timeout(400)
        pg.screenshot(path=os.path.join(out, "plate-11-a1-device.jpg"), quality=80)
        ctx.close()
        # dark mode, as a phone set to dark shows it; head 2 holds black PLA, which the layer view must still show
        heads[1]["colour"] = "#000000"
        ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
                            color_scheme="dark")
        ctx.route(ORIGIN + "**", route)
        pg = ctx.new_page()
        pg.goto(ORIGIN + "plate")
        pg.wait_for_function("window.PLATE && PLATE.state().SET.machine", timeout=60000)
        pg.evaluate("PLATE.objects.length && PLATE.objects.splice(0).forEach(o => o.parent.remove(o))")
        load("Phone stand.stl", box(40, 30, 18))
        pg.wait_for_timeout(800)
        pg.screenshot(path=os.path.join(out, "plate-9-dark.jpg"), quality=80)
        load("Pen cup.stl", cylinder(14, 30))
        pg.evaluate("(() => { PLATE.objects[1].userData.fil = 2; PLATE.arrange(); PLATE.changed(); })()")
        state["jobs"].pop("p1", None)
        pg.evaluate("PLATE.slice()")
        pg.wait_for_function("PLATE.state().GC", timeout=20 * 60000)
        pg.wait_for_timeout(800)
        pg.screenshot(path=os.path.join(out, "plate-12-dark-tower.jpg"), quality=80)
        check("the black filament goes as black", (state["posted"][0].get("colours") or "").endswith(",000000"), state["posted"][0])
        lift = pg.evaluate("""(() => { const c = PLATE.segColours(), t = PLATE.gc().tools; let m = 1;
          for (let s = 0; s < t.length; s++) if (t[s] === 1) m = Math.min(m, Math.max(c[3 * s], c[3 * s + 1], c[3 * s + 2]));
          return m; })()""")
        check("black filament is drawn dark grey on the dark theme, not lost in the background", 0.2 < lift < 0.5, lift)
        b.close()
    print("\nall passed" if not FAILS else f"\n{len(FAILS)} failed: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1].rstrip("/"), sys.argv[2]))
