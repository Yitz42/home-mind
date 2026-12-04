"""Pictures of the slicer's phone layout, the way a phone shows it (CI only; needs Playwright's Chromium).

    python tests/phone_shots.py http://127.0.0.1:6080 /tmp/shots

Opens the app's page as a phone would, through a stand-in for Home Assistant's ingress header, in portrait and
landscape, and saves what the phone shows; the virtual screen is put back to 1920x1080 at the end."""
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

INGRESS = {"X-Ingress-Path": "/api/hassio_ingress/ci/"}


def main(base, out):
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name, (w, h) in (("portrait", (412, 915)), ("landscape", (915, 412))):
            ctx = browser.new_context(viewport={"width": w, "height": h}, screen={"width": w, "height": h},
                                      device_scale_factor=2, is_mobile=True, has_touch=True,
                                      extra_http_headers=INGRESS)
            page = ctx.new_page()
            page.on("console", lambda m: m.type in ("error", "warning") and errors.append(f"{name}: {m.text}"))
            page.on("pageerror", lambda e: errors.append(f"{name}: {e}"))
            page.goto(base + "/")
            page.wait_for_url("**/phone.html", timeout=20000)
            page.wait_for_selector("#msg.hide", state="attached", timeout=90000)
            print(name, "connected; screen", screen(base))
            time.sleep(25)      # OrcaSlicer re-lays out its window for the new size
            page.screenshot(path=f"{out}/phone-{name}.jpg", type="jpeg", quality=82)
            if name == "portrait":
                page.click("#b_tools")
                time.sleep(1)
                page.screenshot(path=f"{out}/phone-tools.jpg", type="jpeg", quality=82)
                page.click("#b_tools")
                page.click("#b_zoom")
                time.sleep(3)
                page.screenshot(path=f"{out}/phone-zoom.jpg", type="jpeg", quality=82)
            ctx.close()
        browser.close()
    print("console:", *errors[:30], sep="\n  ")
    req = urllib.request.Request(base + "/screen?w=1920&h=1080", method="POST", data=b"", headers=INGRESS)
    print("back to", urllib.request.urlopen(req, timeout=20).read().decode())


def screen(base):
    req = urllib.request.Request(base + "/screen", headers=INGRESS)
    return urllib.request.urlopen(req, timeout=20).read().decode()


if __name__ == "__main__":
    main(sys.argv[1].rstrip("/"), sys.argv[2])
