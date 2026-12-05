"""Home Mind's 3D Print tab (web/index.html) in a phone-sized Chromium (0.71.5): the printer card shows the print's
picture beside its name, the tab has a back button to the plate when it was opened from the plate (and only then),
and the Slice a model card lists the Flashforge's nozzles, not the A1's. The picture is a real one from the slicer app.

    python tests/print_card_shots.py http://127.0.0.1:8100 /tmp/shots
"""
import os
import re
import sys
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


def main(slicer, out):
    with urllib.request.urlopen(slicer.rstrip("/") + "/picture?name=cube.gcode", timeout=30) as r:
        png = r.read()
    check("the slicer has a picture for cube.gcode", png.startswith(b"\x89PNG"))
    asked = []
    printer = {"settings": {"configured": True, "ip": "192.168.1.5", "serial": "SN"},
               "printer": {"configured": True, "online": True, "status": "printing", "status_text": "Printing",
                           "printing": True, "file": "cube.gcode", "progress": 23.5, "left_s": 2460, "bed": 60,
                           "chamber": 31, "light": "open",
                           "heads": [{"head": 1, "temp": 220, "target": 220, "material": "PLA", "colour": "#FF7A00"}]}}
    machines = [{"name": "Flashforge Creator 5 Pro 0.4 nozzle", "nozzle": "0.4", "send": True, "extruders": 4,
                 "processes": ["0.20mm Standard @FF C5"], "default_process": "0.20mm Standard @FF C5", "filaments": []},
                {"name": "Bambu Lab A1 0.4 nozzle", "nozzle": "0.4", "send": False, "extruders": 4,
                 "processes": ["0.20mm Standard @BBL A1"], "default_process": "0.20mm Standard @BBL A1", "filaments": []}]

    def handle(route):
        path = route.request.url[len(ORIGIN):].split("?")[0]
        if path == "api/print":
            return route.fulfill(json=printer)
        if path == "api/print/picture":
            asked.append(route.request.url)
            return route.fulfill(body=png, content_type="image/png", headers={"Cache-Control": "private, max-age=600"})
        if path == "api/models":
            return route.fulfill(json=[])
        if path == "api/print/files":
            return route.fulfill(json=["cube.gcode"])
        if path == "api/print/slicer":
            return route.fulfill(json={"health": {"orca": "2.5.3"}, "profiles": {"machines": machines}})
        if path.startswith("api/"):
            return route.fulfill(json={})
        f = os.path.join(WEB, path or "index.html")
        if os.path.isfile(f):
            return route.fulfill(path=f)
        return route.fulfill(status=404, body="")

    with sync_playwright() as p:
        b = p.chromium.launch()
        for from_plate in (True, False):
            pg = b.new_page(viewport={"width": 400, "height": 860}, device_scale_factor=2)
            errs = []
            # the rest of the app gets empty answers here, so only errors from 3D Print's own code count
            pg.on("pageerror", lambda e: errs.append(f"{e}: {(e.stack or '')[:300]}")
                  if re.search(r"\b(pr[A-Z]\w*|homeTab|fromPlate)\b", e.stack or "") else None)
            pg.route(ORIGIN + "**", handle)
            if from_plate:
                pg.add_init_script("if (!sessionStorage.getItem('seen')) { sessionStorage.setItem('hm_from', 'plate'); sessionStorage.setItem('seen', '1') }")
            pg.goto(ORIGIN)
            pg.wait_for_timeout(1500)
            pg.evaluate("go('house'); homeTab('p')")
            pg.wait_for_timeout(2000)
            if from_plate:
                check("the printer card shows the print's picture", pg.locator("#pr_pic img.pr-pic").count() == 1)
                nat = pg.eval_on_selector("#pr_pic img", "i => i.naturalWidth") if pg.locator("#pr_pic img").count() else 0
                check("and it loaded", nat > 0, nat)
                check("asked once for that file's picture", len(asked) == 1 and "name=cube.gcode" in asked[0], asked)
                opts = pg.eval_on_selector_all("#pr_machine option", "o => o.map(x => x.textContent)")
                check("Slice a model lists the Flashforge's nozzle only", opts == ["0.4 mm nozzle"], opts)
                check("and its quality is the Flashforge's", pg.eval_on_selector("#pr_process", "s => s.value") == "0.20mm Standard @FF C5")
                check("a back button, opened from the plate", pg.is_visible("#ho_back"))
                pg.screenshot(path=os.path.join(out, "print-card.jpg"), quality=80, type="jpeg")
                pg.evaluate("homeTab('c')")
                check("no back button on Live Controls", not pg.is_visible("#ho_back"))
                pg.evaluate("homeTab('p')")
                pg.evaluate("prLoad()")
                pg.wait_for_timeout(800)
                check("the picture isn't fetched again on each refresh", len(asked) == 1, asked)
                pg.click("#ho_back")
                pg.wait_for_timeout(1500)
                check("back goes to the plate", pg.url.endswith("/plate"), pg.url)
            else:
                check("no back button when 3D Print wasn't opened from the plate", not pg.is_visible("#ho_back"))
            check("no page errors in 3D Print", not errs, errs[:3])
            pg.close()
        b.close()
    print("\nall passed" if not FAILS else f"\n{len(FAILS)} FAILED")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
