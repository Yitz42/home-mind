"""Pictures of Health > Trends on a phone and a desktop, against the real app with an invented daily record.

  python tests/trends_shots.py /tmp/trends
"""
import json
import math
import os
import random
import sys
import threading
import time
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pages_shots as P  # noqa: E402  (starts the app's environment: an empty data folder)
from homemind.patterns import Patterns  # noqa: E402

FAILS = P.FAILS
check = P.check
real = Patterns.rows


def invented(n=70, seed=4):
    rnd, out = random.Random(seed), []
    for i in range(n, -1, -1):
        d = date.today() - timedelta(days=i)
        cold = 55 - 0.35 * (n - i) + 8 * math.sin(i / 3.0) + rnd.gauss(0, 3)
        odd = rnd.gauss(0, 1)
        r = {"day": d.isoformat(), "temp_min": round(cold), "temp_max": round(cold + 14 + rnd.gauss(0, 3)), "pressure": round(30 + rnd.gauss(0, .2), 2),
             "room_night_temp": round(70 + 1.6 * odd, 1), "room_night_hum": round(42 + rnd.gauss(0, 4)), "room_night_voc": round(abs(rnd.gauss(.4, .2)), 3),
             "away_h": round(max(0, rnd.gauss(8, 3)), 1)}
        if rnd.random() < .7:
            r["sleep_h"], r["bedtime"] = round(7 - .7 * odd + rnd.gauss(0, .3), 1), round(24 + rnd.gauss(0, .7), 2)
        if rnd.random() < .85:
            r["steps_prev"] = round(rnd.gauss(7000, 2500))
        if 20 < i < 30:
            for k in ("sleep_h", "bedtime", "steps_prev"):
                r.pop(k, None)
        out.append(r)
    return out


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/trends"
    os.makedirs(out, exist_ok=True)
    data = invented()
    Patterns.rows = lambda self, days=120: [json.loads(json.dumps(r)) for r in data if r["day"] >= (date.today() - timedelta(days=days)).isoformat()]
    ready = threading.Event()
    threading.Thread(target=P.serve, args=(ready,), daemon=True).start()
    if not ready.wait(120):
        print("FAIL the app didn't start")
        sys.exit(1)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        for name, size, scheme in (("phone", (390, 844), "light"), ("phone", (390, 844), "dark"), ("desktop", (1280, 860), "light")):
            phone = name == "phone"
            ctx = b.new_context(viewport={"width": size[0], "height": size[1]}, device_scale_factor=2 if phone else 1, is_mobile=phone,
                                has_touch=phone, color_scheme=scheme)
            pg, errs = ctx.new_page(), []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(P.ORIGIN)
            pg.wait_for_function("typeof go === 'function'")
            pg.evaluate("go('trends')")
            pg.wait_for_selector("#tr_plots svg path")
            time.sleep(1)
            tag = f"{name}-{scheme}"
            check(f"{tag}: two measures in °F share one chart", pg.locator("#tr_plots svg").count() == 1)
            pg.screenshot(path=f"{out}/{tag}-1.png")
            pg.select_option("#tr_a", "sleep_h")
            pg.select_option("#tr_b", "steps")
            check(f"{tag}: two units, two charts", pg.locator("#tr_plots svg").count() == 2)
            box = pg.locator("#tr_plots").bounding_box()
            pg.mouse.move(box["x"] + box["width"] * .8, box["y"] + 60)
            time.sleep(.3)
            check(f"{tag}: pointing at a day shows it", "to" not in pg.inner_text("#tr_when").split(), pg.inner_text("#tr_when"))
            pg.screenshot(path=f"{out}/{tag}-2.png")
            fit = pg.evaluate("(() => { const s = document.querySelector('#tr_plots svg'); return s.viewBox.baseVal.width - s.getBoundingClientRect().width; })()")
            check(f"{tag}: the chart is drawn at its real size", abs(fit) < 2, fit)
            wide = pg.evaluate("document.documentElement.scrollWidth - innerWidth")
            check(f"{tag}: nothing sticks out sideways", wide <= 0, wide)
            gaps = pg.evaluate("document.querySelector('#tr_plots path').getAttribute('d').split('M').length - 1")
            check(f"{tag}: days without a reading break the line", gaps > 3, gaps)
            pairs = pg.inner_text("#tr_pairs")
            check(f"{tag}: the pair that moves together is offered", "bedroom temperature" in pairs and "sleep tends to be shorter" in pairs, pairs)
            pg.locator("#tr_pairs button").first.click()
            check(f"{tag}: tapping it charts both", {pg.input_value("#tr_a"), pg.input_value("#tr_b")} == {"sleep_h", "room_night_temp"})
            pg.focus("#tr_plots")
            pg.keyboard.press("ArrowLeft")
            check(f"{tag}: the arrow keys work", "average" not in pg.inner_text("#tr_leg"))
            check(f"{tag}: no script errors", not errs, errs[:3])
            ctx.close()
        b.close()
    print("FAILED: " + ", ".join(FAILS) if FAILS else "all ok", flush=True)
    os._exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
