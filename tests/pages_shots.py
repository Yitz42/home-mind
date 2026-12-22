"""Pictures of Home Mind's sidebar pages (Files, Fitness, Food, Health, House, System) on a phone, against the real app.

Starts Home Mind with an empty data folder and a few files in its Files folder, opens each page the way Home
Assistant's sidebar does (the app inside a frame under /hm-<page>), and saves phone-sized pictures. No Home Assistant.

  python tests/pages_shots.py /tmp/pages
"""
import asyncio
import os
import sys
import tempfile
import threading
import time

os.environ["HOME_MIND_DATA"] = tempfile.mkdtemp()
os.environ["HOME_MIND_OPTIONS"] = os.path.join(os.environ["HOME_MIND_DATA"], "options.json")
DOCS = os.path.join(os.environ["HOME_MIND_DATA"], "docs")
with open(os.environ["HOME_MIND_OPTIONS"], "w") as _fh:
    _fh.write('{"docs_folder": "%s"}' % DOCS)
os.environ["HOME_MIND_OPEN"] = "1"
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "home_mind", "rootfs", "app"))
from homemind import main as M  # noqa: E402

PORT = 8187
ORIGIN = f"http://127.0.0.1:{PORT}/"
FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""), flush=True)
    if not cond:
        FAILS.append(name)


def seed():
    files = {"Prints/Desk/Cable clip.stl": b"solid c\nendsolid c\n", "Prints/Shelf bracket.3mf": b"PK\x03\x04",
             "Receipts/Couch receipt.pdf": b"%PDF-1.4 receipt", "House/Lease.txt": b"Lease for the apartment.",
             "Cube.obj": b"v 0 0 0\n"}
    for rel, data in files.items():
        p = os.path.join(DOCS, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data)
        old = time.time() - 3600 * (len(rel) % 7 + 1)     # settled files (a file still being written waits a scan)
        os.utime(p, (old, old))


def serve(ready):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    async def run():
        from aiohttp import web
        A = M.App()
        await A.on_start(None)
        for t in A.tasks:
            t.cancel()
        runner = web.AppRunner(M.build(A))
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", PORT).start()
        ready.set()
        while True:
            await asyncio.sleep(3600)
    loop.run_until_complete(run())


def innerw(fr):
    return fr.evaluate("innerWidth")


def files_checks(pg, fr, out):
    """0.71: the drive ring, a folder dragged to the Trash (and Undo), a download with its progress bar."""
    try:
        fr.wait_for_function("document.querySelector('#fl_store .fl-ring .fl-used')", timeout=10000)
        pct = fr.evaluate("document.querySelector('#fl_store .fl-ring').innerText")
        check("files: the ring shows how much of the drive is used", "%" in pct and "used" in pct, pct)
    except Exception as e:  # noqa: BLE001
        check("files: the ring shows how much of the drive is used", False, str(e)[:120])
    try:
        fr.wait_for_function("document.querySelector('#fl_folders [data-folder=\"Prints\"]')", timeout=10000)
        box = fr.evaluate("(() => { const r = document.querySelector('#fl_folders [data-folder=\"Prints\"]').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
        pg.mouse.move(*box)
        pg.mouse.down()
        pg.mouse.move(box[0] + 20, box[1] + 20, steps=4)
        pg.wait_for_timeout(400)     # the Trash zone slides up over .18 s: measure it once it's in place
        tz = fr.evaluate("(() => { const r = document.querySelector('#fl_tz').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
        pg.mouse.move(*tz, steps=8)
        pg.screenshot(path=os.path.join(out, "page-files-drag-folder.jpg"), quality=80)
        pg.mouse.up()
        fr.wait_for_function("!document.querySelector('#fl_folders [data-folder=\"Prints\"]')", timeout=10000)
        bar = fr.evaluate("document.querySelector('#hm_bar') ? document.querySelector('#hm_bar').innerText : document.body.innerText")
        check("files: a folder dragged to the Trash goes, with its files", "Prints" in bar and "Trash" in bar, bar[:200])
        bw = fr.evaluate("document.querySelector('#hm_bar').getBoundingClientRect().width")
        check("files: the Undo bar uses the screen's width, not half of it", bw > innerw(fr) * 0.6, bw)
        pg.wait_for_timeout(400)     # let the Trash zone slide away
        clash = fr.evaluate("""(() => { const a = document.querySelector('#hm_bar').getBoundingClientRect(), f = document.querySelector('#ask_fab');
          if (!f || f.classList.contains('hide')) return false; const b = f.getBoundingClientRect();
          return !(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top); })()""")
        check("files: the Undo bar stays clear of the mic button", not clash)
        pg.screenshot(path=os.path.join(out, "page-files-folder-trashed.jpg"), quality=80)
        fr.evaluate("flUndo()")
        fr.wait_for_function("document.querySelector('#fl_folders [data-folder=\"Prints\"]')", timeout=10000)
        check("files: Undo puts the folder back", True)
    except Exception as e:  # noqa: BLE001
        check("files: a folder dragged to the Trash goes, and Undo puts it back", False, str(e)[:160])
    try:
        fid = fr.evaluate("Object.keys(FL.files)[0]")
        fr.evaluate(f"flDownload(null, {fid})")
        fr.wait_for_function("document.querySelector('#fl_xfer') && /Downloaded|ready/.test(document.querySelector('#fl_xfer').innerText)", timeout=10000)
        pg.screenshot(path=os.path.join(out, "page-files-downloaded.jpg"), quality=80)
        check("files: a download shows its progress and when it's done", True)
        fr.evaluate("flXClose()")
    except Exception as e:  # noqa: BLE001
        check("files: a download shows its progress and when it's done", False, str(e)[:160])


DEMO_DEVS = """{
  heater: {id: 'heater', kind: 'climate', entity: 'climate.bedroom_temp', on: true, action: 'heating', current: 66, level: 70, min: 60, max: 80,
           preset: 'comfort', presets: ['none', 'away', 'comfort', 'home', 'sleep']},
  humid: {id: 'humid', kind: 'humidifier', entity: 'humidifier.humidifier_bedroom', on: true, current: 38, level: 45, min: 30, max: 70},
  purifier: {id: 'purifier', kind: 'fan', entity: 'fan.purifier', on: true, level: 40, min: 0, max: 100, preset: 'auto',
             presets: ['auto', 'manual'], night: false}
}"""


def comfort_shot(pg, fr, out, scheme):
    """0.71: the bedroom comfort rows (layout C: a name line with a picker and a switch, then a thin slider), with stand-in devices."""
    try:
        n = fr.evaluate(f"""(() => {{ const D = {DEMO_DEVS};
          document.body.insertAdjacentHTML('beforeend', '<div id="cf_demo" style="position:fixed;inset:0;z-index:100;background:var(--bg);padding:16px;overflow:auto"><div class="card" style="padding:16px"><div class="cf-rows">' + comfortRows(id => D[id], 'house') + '</div></div></div>');
          const rows = [...document.querySelectorAll('#cf_demo .cf-row')];
          return rows.map(r => {{ const s = r.querySelector('.cf-sl').getBoundingClientRect(); const i = r.querySelector('.cf-sl input'), c = getComputedStyle(i), p = r.querySelector('.cf-pick select').getBoundingClientRect(); return [s.width > s.height * 3, r.querySelectorAll('select option').length, c.borderTopWidth === '0px', p.height < 34]; }}); }})()""")
        check(f"house: three comfort rows with wide sliders and options ({scheme})",
              len(n) == 3 and all(w and k >= 2 and flat and low for w, k, flat, low in n), n)
        moved = fr.evaluate("""(() => { const i = document.querySelector('#cf_demo .cf-sl input'); i.value = 75; i.dispatchEvent(new Event('input'));
          return [i.parentNode.style.getPropertyValue('--pc'), document.querySelector('#cfv_house_heater').textContent]; })()""")
        check(f"house: sliding the heat moves its bar and its number ({scheme})", moved[0].startswith('75') and moved[1] == '75°', moved)
        fr.evaluate("CFBUSY = 0; HBUSY = 0")
        pg.wait_for_timeout(300)
        pg.screenshot(path=os.path.join(out, f"page-house-comfort-{scheme}.jpg"), quality=80)
        fr.evaluate("document.querySelector('#cf_demo').remove()")
    except Exception as e:  # noqa: BLE001
        check(f"house: three comfort rows with wide sliders and options ({scheme})", False, str(e)[:160])


def main(out):
    os.makedirs(out, exist_ok=True)
    seed()
    ready = threading.Event()
    threading.Thread(target=serve, args=(ready,), daemon=True).start()
    if not ready.wait(120):
        print("FAIL the app didn't start")
        sys.exit(1)
    from playwright.sync_api import sync_playwright
    frame = ('<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"></head>'
             '<body style="margin:0"><iframe src="/" style="border:0;width:100vw;height:100vh;display:block">'
             '</iframe></body></html>')
    with sync_playwright() as p:
        b = p.chromium.launch()
        for scheme in ("light", "dark"):
            ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True,
                                has_touch=True, color_scheme=scheme)
            ctx.route("**/hm-*", lambda r: r.fulfill(status=200, content_type="text/html", body=frame))
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pages = ("files", "data", "fitness", "food", "health", "house", "system") if scheme == "light" else ("files", "food")
            for name in pages:
                pg.goto(ORIGIN + "hm-" + name)
                fr = None
                for _ in range(100):
                    fr = next((f for f in pg.frames if f != pg.main_frame), None)
                    if fr and fr.evaluate("document.body && document.body.classList.contains('solo')"):
                        break
                    time.sleep(0.1)
                ok = bool(fr) and fr.evaluate(f"document.body.classList.contains('solo-{name}')")
                check(f"{name}: the page opens on its own, as under the sidebar ({scheme})", ok)
                if name == "files" and fr:
                    try:
                        fr.wait_for_function("document.body.innerText.includes('Cable clip.stl') || "
                                             "document.body.innerText.includes('Prints')", timeout=10000)
                        check("files: the folders and recent files show", True)
                    except Exception as e:  # noqa: BLE001
                        check("files: the folders and recent files show", False, str(e)[:120])
                    if scheme == "light":
                        files_checks(pg, fr, out)
                if fr and scheme == "light" and name in ("files", "food"):
                    gap = fr.evaluate("""(() => { const b = document.querySelector('#ask_fab'); if (!b || b.classList.contains('hide')) return null;
                      const r = b.getBoundingClientRect(); return [innerWidth - r.right, innerHeight - r.bottom]; })()""")
                    check(f"{name}: the mic sits as far from the bottom as from the side", gap and abs(gap[0] - gap[1]) < 1.5, gap)
                pg.wait_for_timeout(1500)
                pg.screenshot(path=os.path.join(out, f"page-{name}-{scheme}.jpg"), quality=80)
                if fr and name == "house":
                    comfort_shot(pg, fr, out, scheme)
            check(f"no script errors ({scheme})", not errs, "; ".join(errs[:3]))
            ctx.close()
        b.close()
    print("FAILED: " + ", ".join(FAILS) if FAILS else "all ok", flush=True)
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/pages")
