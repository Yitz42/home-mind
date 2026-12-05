"""0.66.0 and 0.66.1: the Flashforge printer and the slicer app, against a fake printer and a fake slicer on this computer.
Settings and the masked Check Code, status, files, slicing as a background job, sending without starting, starting only
with head mappings, job control, the camera frame, and that /api/print is admin only. No network.

  python tests/test_print.py
"""
import asyncio
import json
import logging
import os
import stat
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from aiohttp import web  # noqa: E402

from homemind import printing  # noqa: E402
from homemind.printing import Printing, PrintError, public_job, safe_name  # noqa: E402
from homemind.tokens import needed  # noqa: E402

FAILS = []
logging.disable(logging.CRITICAL)


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


SERIAL, CODE = "SNFF5P0001", "ab12CD34"
SEEN = {"uploads": [], "prints": [], "controls": []}
STATE = {"status": "ready"}


def ff(code=0, **k):
    # the real printer's Content-Type is misspelled, so the client must not trust it
    return web.Response(text=json.dumps({"code": code, "message": "Success" if not code else "err", **k}),
                        headers={"Content-Type": "appliation/json"})


async def authed(req):
    b = await req.json()
    if b.get("serialNumber") != SERIAL:
        return None, ff(1, message="serial number error")
    if b.get("checkCode") != CODE:
        return None, ff(1, message="check code error")
    return b, None


async def detail(req):
    b, bad = await authed(req)
    if bad:
        return bad
    return ff(detail={"status": STATE["status"], "printFileName": "cube.gcode" if STATE["status"] == "printing" else "",
                      "printProgress": 0.42, "estimatedTime": 1800, "printDuration": 600, "nozzleTemps": [210, 25, 25, 25],
                      "nozzleTargetTemps": [210, 0, 0, 0], "platTemp": 60, "chamberTemp": 31, "name": "Creator 5 Pro",
                      "matlStationInfo": {"slotInfos": [{"slotId": 1, "hasFilament": True, "materialName": "PLA",
                                                         "materialColor": "#FF0000"}, {"slotId": 2, "hasFilament": False}]},
                      "lightStatus": "open", "cameraStreamUrl": "http://x:8080/?action=stream",
                      "errorCode": STATE.get("errorCode", ""), "printLayer": STATE.get("layer", 0)})


async def gcode_list(req):
    _, bad = await authed(req)
    return bad or ff(gcodeList=["cube.gcode", "benchy.gcode"])


async def upload(req):
    if req.headers.get("serialNumber") != SERIAL or req.headers.get("checkCode") != CODE:
        return ff(1, message="check code error")
    form = await req.post()
    f = form["gcodeFile"]
    SEEN["uploads"].append({"name": f.filename, "data": f.file.read(), "printNow": req.headers.get("printNow")})
    return ff()


async def print_gcode(req):
    b, bad = await authed(req)
    if bad:
        return bad
    if b["fileName"] not in ("cube.gcode", "benchy.gcode") and b["fileName"] not in [u["name"] for u in SEEN["uploads"]]:
        return ff(3)
    SEEN["prints"].append(b)
    return ff()


async def control(req):
    b, bad = await authed(req)
    if bad:
        return bad
    SEEN["controls"].append(b["payload"])
    return ff()


PNG = b"\x89PNG\r\n\x1a\n"
SEEN["thumbs"] = []


async def gcode_thumb(req):
    b, bad = await authed(req)
    if bad:
        return bad
    SEEN["thumbs"].append(b["fileName"])
    if b["fileName"] == "old.gcode":       # a file with a picture inside, from some other slicer
        import base64
        return ff(imageData=base64.b64encode(PNG + b"FROMFILE").decode())
    return ff(3)


async def s_picture(req):
    if req.query.get("name") == "benchy.gcode":
        return web.Response(body=PNG + b"BENCHY", content_type="image/png")
    return web.json_response({"error": "no picture"}, status=404)


async def camera(_):
    return web.Response(body=b"--b\r\nContent-Type: image/jpeg\r\n\r\n\xff\xd8JPEGDATA\xff\xd9\r\n", content_type="multipart/x-mixed-replace")


SLICES = {}


async def s_health(_):
    return web.json_response({"ok": True, "orca": "2.5.3", "busy": False})


async def s_profiles(req):
    return web.json_response({"model": req.query.get("model"), "machines": [
        {"name": "Flashforge Creator 5 Pro 0.4 nozzle", "nozzle": "0.4", "extruders": 4,
         "processes": ["0.20mm Standard @FF C5"], "default_process": "0.20mm Standard @FF C5",
         "filaments": [{"name": "Flashforge PLA Basic @FF C5P", "type": "PLA", "colour": "#FFFFFF"}]}]})


async def s_slice(req):
    data = await req.read()
    if req.query.get("name", "").endswith(".bad.stl"):
        return web.json_response({"error": "the model has no volume"}, status=400)
    await asyncio.sleep(0.2)
    jid = f"{len(SLICES) + 1:032x}"     # the slicer's ids are 32 hex digits
    SLICES[jid] = {"q": dict(req.query), "bytes": len(data)}
    return web.json_response({"id": jid, "gcode_name": "cube.gcode", "time_s": 1234, "total_g": 5.6, "filament_g": [5.6],
                              "layers": 100, "tools": [0], "filament_type": ["PLA"], "filament_colour": ["#FFFFFF"],
                              "thumb": True, "machine": req.query.get("machine"), "process": req.query.get("process"),
                              "secret_path": "/tmp/orca/x"})


async def s_gcode(req):
    return web.Response(body=b"; sliced\nG1 X1\n" if req.match_info["id"] in SLICES else b"", status=200 if req.match_info["id"] in SLICES else 404)


async def s_thumb(req):
    return web.Response(body=b"\x89PNG\r\n\x1a\nJOB" + req.match_info["id"][-2:].encode(), content_type="image/png")


SAVED = {}


async def s_files(_):
    return web.json_response({"folder": "/share/slicer", "models": [{"name": n, "bytes": len(b), "modified": 1} for n, b in SAVED.items()],
                              "prints": [{"name": "two colour.gcode", "bytes": 40, "modified": 2}]})


async def s_gui(_):
    return web.json_response({"on": True, "running": True})


async def s_model(req):
    SAVED[req.query["name"]] = await req.read()
    return web.json_response({"saved": req.query["name"], "folder": "/share/slicer/models"})


async def s_get_model(req):
    n = req.match_info["name"]
    if n not in SAVED:
        return web.json_response({"error": "no such file"}, status=404)
    return web.Response(body=SAVED[n])


async def s_print(req):
    if req.match_info["name"] != "two colour.gcode":
        return web.json_response({"error": "no such file"}, status=404)
    return web.Response(body=b"; generated by OrcaSlicer\n; filament_type = PLA;PETG\n; filament_colour = #FF0000;#0000FF\nT0\nG1 X1\nT1\nG1 X2\n")


async def serve(app, port=0):
    run = web.AppRunner(app)
    await run.setup()
    site = web.TCPSite(run, "127.0.0.1", port)
    await site.start()
    return run, site._server.sockets[0].getsockname()[1]


async def main():
    pa = web.Application()
    pa.router.add_post("/detail", detail)
    pa.router.add_post("/gcodeList", gcode_list)
    pa.router.add_post("/uploadGcode", upload)
    pa.router.add_post("/printGcode", print_gcode)
    pa.router.add_post("/control", control)
    pa.router.add_post("/gcodeThumb", gcode_thumb)
    pr, pport = await serve(pa)
    ca = web.Application()
    ca.router.add_get("/", camera)
    cr, cport = await serve(ca)
    sa = web.Application(client_max_size=50 * 1024 * 1024)
    sa.router.add_get("/health", s_health)
    sa.router.add_get("/profiles", s_profiles)
    sa.router.add_post("/slice", s_slice)
    sa.router.add_get("/job/{id}/gcode", s_gcode)
    sa.router.add_get("/job/{id}/thumb.png", s_thumb)
    sa.router.add_get("/files", s_files)
    sa.router.add_get("/picture", s_picture)
    sa.router.add_get("/gui", s_gui)
    sa.router.add_post("/files/model", s_model)
    sa.router.add_get("/files/print/{name}", s_print)
    sa.router.add_get("/files/model/{name}", s_get_model)
    sr, sport = await serve(sa)
    printing.PORT, printing.CAMERA_PORT = pport, cport

    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "flashforge.json")
    P = Printing(path, {"slicer_url": f"http://127.0.0.1:{sport}/"})

    # ---- settings ----
    check("not configured at first", not P.configured and (await P.status())["configured"] is False)
    for bad, why in (("8.8.8.8", "public address"), ("printer", "not an address")):
        try:
            P.save(ip=bad)
            check(f"refuses {why}", False)
        except ValueError:
            check(f"refuses {why}", True)
    try:
        P.save(check_code="ab 12")
        check("refuses a malformed check code", False)
    except ValueError:
        check("refuses a malformed check code", True)
    s = P.save(ip="127.0.0.1", serial=SERIAL, check_code=CODE)
    check("configured after saving", P.configured and s["configured"])
    check("the check code is masked", s["check_code"] != CODE and s["check_code"].endswith(CODE[-2:]) and CODE not in json.dumps(P.settings()))
    check("settings file is private (600)", stat.S_IMODE(os.stat(path).st_mode) == 0o600)
    P.save(ip="127.0.0.1", serial=SERIAL, check_code="")
    check("an empty check code keeps the saved one", P.load()["check_code"] == CODE)
    check("slicer address from the option, no trailing slash", P.slicer_url == f"http://127.0.0.1:{sport}")

    # ---- status ----
    st = await P.status()
    check("online and ready", st["online"] and st["status_text"] == "Ready" and not st["printing"], st)
    check("four heads with temperatures", len(st["heads"]) == 4 and st["heads"][0]["temp"] == 210 and st["heads"][0]["target"] == 210)
    check("head 1 shows its loaded PLA", st["heads"][0]["material"] == "PLA" and st["heads"][0]["loaded"] is True
          and st["heads"][1]["loaded"] is False)
    check("progress as a percent, bed and chamber", st["progress"] == 42.0 and st["bed"] == 60 and st["chamber"] == 31)
    check("status never carries the check code", CODE not in json.dumps(st))
    STATE["status"] = "printing"
    st = await P.status()
    check("printing shows the file and time left", st["printing"] and st["file"] == "cube.gcode" and st["left_s"] == 1800)
    STATE["status"] = "ready"
    STATE["status"] = "downloading"
    st = await P.status()
    check("getting the file counts as starting (Cancel works), in words", st["starting"] and st["printing"]
          and st["status_text"] == "Getting the file", st)
    STATE["status"], STATE["errorCode"] = "error", "E0089"
    st = await P.status()
    check("the printer's error code is passed on", st["error_code"] == "E0089" and not st["starting"], st)
    STATE["status"], STATE["errorCode"] = "ready", ""
    st = await P.status()
    check("no error code when there is none", st["error_code"] == "", st)

    P.save(check_code="wrong123")
    st = await P.status()
    check("a wrong check code says so", st["online"] is False and "Check Code is wrong" in st["error"], st)
    P.save(check_code=CODE)

    check("files on the printer", await P.files() == ["cube.gcode", "benchy.gcode"])

    # ---- slicing ----
    h = await P.slicer_health()
    check("slicer health", h.get("ok") and h.get("orca") == "2.5.3")
    prof = await P.profiles("Flashforge Creator 5 Pro")
    check("slicer profiles for the Creator 5 Pro", prof["machines"][0]["extruders"] == 4)
    for bad_name, why in (("notes.txt", "not a model file"), ("cube.stl", "empty file")):
        try:
            P.slice_start(bad_name, b"" if why == "empty file" else b"x", {})
            check(f"slice refuses {why}", False)
        except ValueError:
            check(f"slice refuses {why}", True)
    job = P.slice_start("../../etc/My Cube!.stl", b"solid cube\nendsolid", {"machine": "Flashforge Creator 5 Pro 0.4 nozzle",
                        "process": "0.20mm Standard @FF C5", "filaments": ["Flashforge PLA Basic @FF C5P"], "supports": "1",
                        "infill": "", "evil": "x", "set": "wall_loops:3"})
    check("slice starts as a background job", job["state"] == "slicing")
    try:
        P.slice_start("b.stl", b"x", {})
        check("one slice at a time", False)
    except ValueError:
        check("one slice at a time", True)
    for _ in range(50):
        await asyncio.sleep(0.05)
        if P.jobs[job["id"]]["state"] != "slicing":
            break
    j = P.jobs[job["id"]]
    check("slice finished", j["state"] == "done", j)
    q = list(SLICES.values())[0]["q"]
    check("slicer got a safe name and only known settings", q["name"] == "My Cube_.stl" and "evil" not in q and "infill" not in q
          and q["filaments"] == "Flashforge PLA Basic @FF C5P" and q["supports"] == "1" and q["set"] == "wall_loops:3", q)
    pj = public_job(j)
    check("the tab sees time, grams and a thumbnail, not paths", pj["result"]["time_s"] == 1234 and pj["result"]["thumb"]
          and "secret_path" not in json.dumps(pj))
    check("thumbnail comes from the slicer", (await P.thumb(job["id"])).startswith(b"\x89PNG"))

    bad = P.slice_start("x.bad.stl", b"x", {})
    for _ in range(50):
        await asyncio.sleep(0.05)
        if P.jobs[bad["id"]]["state"] != "slicing":
            break
    check("a failed slice says why", P.jobs[bad["id"]]["state"] == "failed" and "no volume" in P.jobs[bad["id"]]["error"])

    # ---- send, never start ----
    try:
        await P.send(bad["id"])
        check("can't send a failed slice", False)
    except ValueError:
        check("can't send a failed slice", True)
    out = await P.send(job["id"])
    up = SEEN["uploads"][-1]
    check("send uploads the G-code", out["sent"] == "cube.gcode" and up["data"].startswith(b"; sliced"))
    check("send does not start the print", up["printNow"] == "false" and not SEEN["prints"])

    # ---- the print's picture on the printer card (0.71.5) ----
    pic = await P.picture("cube.gcode")
    check("a sent file's picture is its slice's", pic and pic.startswith(PNG + b"JOB"), pic)
    check("and is remembered by name on disk", printing.Printing(path, P.opts)._sent_jobs().get("cube.gcode") == j["result"]["id"])
    check("another slicer's file: the slicer's newest slice of that name", await P.picture("benchy.gcode") == PNG + b"BENCHY")
    check("else the picture inside the file, from the printer", await P.picture("old.gcode") == PNG + b"FROMFILE")
    n = len(SEEN["thumbs"])
    check("no picture: none", await P.picture("plain.gcode") is None and SEEN["thumbs"][-1] == "plain.gcode")
    await P.picture("plain.gcode")
    check("a file without one isn't asked about again every few seconds", len(SEEN["thumbs"]) == n + 1)
    check("no name, no picture", await P.picture("") is None and await P.picture(None) is None)

    # ---- the full window's shared folder ----
    os.environ["HOSTNAME"] = "220ab8a9-home-mind"
    check("the full window's page is the slicer app's ingress panel",
          printing.slicer_panel() == "/hassio/ingress/220ab8a9_home_mind_slicer" and P.settings()["slicer_ui"] == printing.slicer_panel())
    saved = await P.slicer_save_model("../My Part.3mf", b"PK3mf")
    check("a model goes into the slicer's Models folder under a safe name", saved["saved"] == "My Part.3mf" and SAVED["My Part.3mf"] == b"PK3mf")
    try:
        await P.slicer_save_model("run.sh", b"x")
        check("only model files go to the Models folder", False)
    except ValueError:
        check("only model files go to the Models folder", True)
    check("the plate page gets a model back from the Models folder", await P.slicer_model("My Part.3mf") == b"PK3mf")
    for bad_name, why in (("../x.stl", "a path"), ("run.sh", "not a model")):
        try:
            await P.slicer_model(bad_name)
            check(f"plate model refuses {why}", bad_name == "../x.stl")   # ../x.stl becomes x.stl, then isn't there
        except (ValueError, printing.PrintError):
            check(f"plate model refuses {why}", True)
    try:
        await P.slicer_model("gone.stl")
        check("a missing model says so", False)
    except printing.PrintError as e:
        check("a missing model says so", "isn't in" in str(e))
    check("the layer view gets a slice's G-code", (await P.gcode(job["id"])).startswith(b"; sliced"))
    check("no G-code for an unknown job", await P.gcode("nope") is None)
    f = await P.slicer_files()
    check("the tab sees the shared folder and the window", f["gui"]["running"] and f["files"]["prints"][0]["name"] == "two colour.gcode"
          and f["ui"].startswith("/hassio/ingress/"))
    n = len(SEEN["prints"])
    out = await P.send_export("two colour.gcode")
    check("an exported G-code goes to the printer without starting", SEEN["uploads"][-1]["printNow"] == "false"
          and SEEN["uploads"][-1]["data"].startswith(b"; generated") and len(SEEN["prints"]) == n)
    check("the exported file's heads and filaments come back for Start", out["tools"] == [0, 1]
          and out["filament_type"] == ["PLA", "PETG"] and out["filament_colour"][1] == "#0000FF", out)
    for bad_name in ("a;b.gcode", "x.stl", ""):
        try:
            await P.send_export(bad_name)
            check(f"send refuses {bad_name!r}", False)
        except ValueError:
            check(f"send refuses {bad_name!r}", True)
    try:
        await P.send_export("gone.gcode")
        check("a missing export says so", False)
    except PrintError as e:
        check("a missing export says so", "isn't in" in str(e))

    # ---- start only with valid mappings ----
    for maps, why in (([{"toolId": 0, "slotId": 5}], "head 5"), ([{"toolId": 4, "slotId": 1}], "tool 5"), (["x"], "not a mapping")):
        try:
            await P.start("cube.gcode", maps)
            check(f"start refuses {why}", False)
        except ValueError:
            check(f"start refuses {why}", True)
    check("nothing started by refused starts", not SEEN["prints"])
    r = await P.start("cube.gcode", [{"toolId": 0, "slotId": 1, "materialName": "PLA", "toolMaterialColor": "#FFFFFF",
                                      "slotMaterialColor": "javascript:"}], level=True)
    p = SEEN["prints"][-1]
    check("start sends the file and head mapping", p["fileName"] == "cube.gcode" and p["materialMappings"][0]["slotId"] == 1
          and p["levelingBeforePrint"] is True and r["started"] == "cube.gcode")
    check("bad colours become white", p["materialMappings"][0]["slotMaterialColor"] == "#FFFFFF")
    check("start leaves a watcher on the printer's state", P._start_watch is not None and not P._start_watch.done())
    P._start_watch.cancel()
    # the watcher logs each change after Start and stops at the first layer; it only reads
    seen_log = []
    h = logging.Handler(); h.emit = lambda rec: seen_log.append(rec.getMessage())
    logging.getLogger("homemind.printing").addHandler(h)
    logging.getLogger("homemind.printing").setLevel(logging.INFO)
    logging.disable(logging.NOTSET)
    n_prints = len(SEEN["prints"])
    STATE["status"] = "downloading"

    async def go_on():
        await asyncio.sleep(0.05)
        STATE["status"] = "printing"
        STATE["layer"] = 1
    asyncio.get_event_loop().create_task(go_on())
    await asyncio.wait_for(P._watch_start("cube.gcode", every=0.01, limit=5), 5)
    logging.getLogger("homemind.printing").removeHandler(h)
    logging.disable(logging.CRITICAL)
    STATE["status"], STATE["layer"] = "ready", 0
    check("the watcher logs getting the file, then printing, and stops", any("state downloading" in m for m in seen_log)
          and any("state printing" in m for m in seen_log), seen_log)
    check("the watcher sends nothing to the printer", len(SEEN["prints"]) == n_prints)
    try:
        await P.start("missing.gcode", [])
        check("a missing file says so", False)
    except PrintError as e:
        check("a missing file says so", "isn't on the printer" in str(e))

    # ---- control, light, camera ----
    try:
        await P.job("explode")
        check("job control refuses unknown actions", False)
    except ValueError:
        check("job control refuses unknown actions", True)
    await P.job("pause")
    await P.light(False)
    check("pause and light reach the printer", SEEN["controls"][-2]["args"]["action"] == "pause"
          and SEEN["controls"][-1] == {"cmd": "lightControl_cmd", "args": {"status": "close"}})
    jpg = await P.camera_frame()
    check("one camera frame from the MJPEG stream", jpg == b"\xff\xd8JPEGDATA\xff\xd9")
    live = await P.camera_stream()
    body = b""
    if live:
        async for chunk in live[1]:
            body += chunk
    q = P.camera_watch()
    try:
        frame = await asyncio.wait_for(q.get(), 5)
    except asyncio.TimeoutError:
        frame = None
    P.camera_unwatch(q)
    check("the shared camera reader hands out whole JPEG frames (0.71.3)", frame == b"\xff\xd8JPEGDATA\xff\xd9", frame)
    check("a picture while watching comes from the shared reader", await P.camera_frame() == b"\xff\xd8JPEGDATA\xff\xd9")
    for _ in range(50):
        if P._cam["task"].done():
            break
        await asyncio.sleep(0.2)
    check("the shared reader stops once nobody watches", P._cam["task"].done())
    check("the live camera relays the MJPEG stream (0.71.2)", bool(live) and live[0].startswith("multipart/x-mixed-replace")
          and b"\xff\xd8JPEGDATA\xff\xd9" in body, live and live[0])

    # ---- finding it ----
    found = await P.find("127.0.0")
    check("network search finds the fake printer", any(f["ip"] == "127.0.0.1" and f["lan_mode"] for f in found["found"]), found)
    try:
        await P.find("8.8.8")
        check("search refuses a public network", False)
    except ValueError:
        check("search refuses a public network", True)

    # ---- printer off ----
    P.save(ip="127.0.0.2")
    printing.PORT = 1
    st = await P.status()
    check("printer off reads as offline", st["online"] is False and "isn't answering" in st["error"])
    P.forget()
    check("forget removes the settings", not P.configured and not os.path.exists(path))

    check("safe names", safe_name("a/b/../c d!.stl") == "c d_.stl" and safe_name("x", ".gcode") == "x.gcode")
    check("/api/print is admin only", all(needed(m, p) == "admin" for m, p in (("GET", "/api/print"), ("POST", "/api/print/start"),
                                                                             ("GET", "/api/print/camera.jpg"), ("GET", "/api/print/camera.mjpg"), ("GET", "/api/print/camera.ws"), ("POST", "/api/print/settings"), ("POST", "/api/print/files/send"))))
    await P.session().close()
    for x in (pr, cr, sr):
        await x.cleanup()


asyncio.run(main())
print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
