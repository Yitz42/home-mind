"""Home Mind's pages in the sidebar: the bridge registers one app panel per page (3D Print among them), and the
web page knows each of those addresses. A fake frontend module stands in for Home Assistant."""
import importlib.util
import os
import re
import sys
import types

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
BR = os.path.join(ROOT, "home_mind", "rootfs", "app", "bridge", "home_mind_bridge")
WEB = os.path.join(ROOT, "home_mind", "rootfs", "app", "homemind", "web", "index.html")
FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


reg, removed = {}, []
fe = types.ModuleType("homeassistant.components.frontend")
fe.async_register_built_in_panel = lambda hass, comp, **k: reg.__setitem__(k["frontend_url_path"], (comp, k))
fe.async_remove_panel = lambda hass, path: removed.append(path)
ha = types.ModuleType("homeassistant")
comps = types.ModuleType("homeassistant.components")
comps.frontend = fe
sys.modules.update({"homeassistant": ha, "homeassistant.components": comps, "homeassistant.components.frontend": fe})

spec = importlib.util.spec_from_file_location("panels", os.path.join(BR, "panels.py"))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

check("slug from host name", P.addon_slug({"url": "http://220ab8a9-home-mind:8099"}) == "220ab8a9_home_mind")
check("slug written by the app wins", P.addon_slug({"url": "http://x:8099", "addon": "local_home_mind"}) == "local_home_mind")
added = P.add(None, {"url": "http://220ab8a9-home-mind:8099", "token": "t"})
paths = [p for p, _, _ in P.PAGES]
check("every page registered", added == paths, added)
comp, k = reg["hm-print"]
check("3D Print is an app panel for the add-on", comp == "app" and k["config"] == {"addon": "220ab8a9_home_mind"}
      and k["sidebar_title"] == "3D Print" and k["require_admin"] and k["update"], (comp, k))
comp, k = reg["hm-slicer"]
check("Slicer opens Home Mind Slicer's own page", k["config"] == {"addon": "220ab8a9_home_mind_slicer"}, k["config"])
check("no slug, no panels", P.add(None, {"token": "t"}) == [])
hio = types.ModuleType("homeassistant.components.hassio")
hio.get_addons_info = lambda hass: {"220ab8a9_home_mind": {}}
sys.modules["homeassistant.components.hassio"] = hio
check("no Slicer item when Home Mind Slicer isn't installed",
      "hm-slicer" not in P.add(None, {"url": "http://220ab8a9-home-mind:8099"}))
del sys.modules["homeassistant.components.hassio"]
P.remove(None, added)
check("removed on unload", removed == paths, removed)

html = open(WEB).read()
m = re.search(r"const HOST_PAGES = \{(.*?)\};", html, re.S)
keys = re.findall(r"(\w+)\s*:", m.group(1)) if m else []
own = [p for p in paths if p != "hm-slicer"]   # the Slicer item opens the slicer add-on, not a Home Mind page
check("web page knows every sidebar page", m and sorted("hm-" + k for k in keys) == sorted(own), keys)
check("no Slicer item in the order: the slicer opens inside 3D Print", "'hm-slicer'" not in re.search(r"HOST_ORDER = \[[^\]]*\]", html).group(0))
check("the old Slicer item is hidden once", "slicer_in_print" in html and "hostWithSlicer(order) { return order.filter(k => k !== 'hm-slicer')" in html)
check("the full slicer opens in a frame under 3D Print", 'id="pr_full_frame"' in html and "supervisor/api" in html)
check("with HA's bar hidden, the frame takes the full height", "f.style.setProperty('height', '100%', 'important')" in html)
check("Overview stays last in the order", re.search(r"HOST_ORDER = \[[^\]]*'lovelace'\]", html) is not None)

import json  # noqa: E402
man = json.load(open(os.path.join(BR, "manifest.json")))
check("bridge version bumped so it gets copied", tuple(map(int, man["version"].split("."))) >= (0, 4, 1), man["version"])
init = open(os.path.join(BR, "__init__.py")).read()
check("bridge adds and removes the pages", "panels.add(" in init and "panels.remove(" in init)

print("\n" + ("all passed" if not FAILS else f"{len(FAILS)} failed: {FAILS}"))
sys.exit(1 if FAILS else 0)
