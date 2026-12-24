"""3D printing: the Flashforge on the home network (LAN mode) and slicing through the Home Mind Slicer app.

The printer (Creator 5 / 5 Pro, Adventurer 5M family, AD5X) speaks HTTP on port 8898 with its serial number and the
Check Code from its screen (Settings > Network > LAN mode) on every request. Both are typed into the Print tab once
and kept in /data/flashforge.json, never in memory, notes or answers; the Check Code is never sent back to a browser.

Printing goes in three steps, each a press in the Print tab:
  1. Slice: the model file goes to the Home Mind Slicer app (OrcaSlicer, option slicer_url), which slices it with the
     printer's own profiles and answers with the print time, the filament per head and a picture of the plate.
  2. Send: the G-code is uploaded to the printer without starting (printNow false), so it waits there.
  3. Start: starts a file that is on the printer, with each slicer filament mapped to a print head. Nothing here
     starts a print on its own: no automation, voice command or model can reach /api/print (admin, and not a tool).
Pause, resume, cancel and the light work while it prints. The camera picture comes from the printer's MJPEG stream,
relayed live (camera.mjpg) or as one frame (camera.jpg).
"""
import asyncio
import base64
import ipaddress
import json
import logging
import os
import re
import time
import uuid
from urllib.parse import quote

import aiohttp

log = logging.getLogger("homemind.printing")

PORT = 8898
CAMERA_PORT = 8080
STATUS_WORDS = {"ready": "Ready", "busy": "Busy", "printing": "Printing", "paused": "Paused", "pausing": "Pausing",
                "completed": "Finished", "cancel": "Cancelled", "error": "Error", "heating": "Heating",
                "downloading": "Getting the file", "sending": "Getting the file", "unzipping": "Unpacking the file",
                "cloud_slicing": "Preparing the file", "loading": "Loading filament", "canceling": "Cancelling"}
# What the printer passes through between Start and the first layer (0.71.4): it can stop in one of these.
STARTING = ("downloading", "sending", "unzipping", "cloud_slicing", "loading")
MODEL_TYPES = (".stl", ".3mf", ".obj", ".step", ".stp", ".amf")
SLICE_JOBS_KEEP = 20
PNG_SIG = b"\x89PNG\r\n\x1a\n"


class PrintError(Exception):
    pass


def _mask(code):
    return ("•" * max(0, len(code) - 2) + code[-2:]) if code else ""


def _json(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def default_slicer_url():
    """The slicer app from the same app repository as Home Mind: hostname 220ab8a9-home-mind -> 220ab8a9-home-mind-slicer."""
    host = os.environ.get("HOSTNAME", "")
    if host.endswith("-home-mind"):
        return f"http://{host}-slicer:8100"
    return "http://local-home-mind-slicer:8100"


def slicer_panel():
    """The slicer app's own page in Home Assistant (its full OrcaSlicer window): /hassio/ingress/<its slug>."""
    host = os.environ.get("HOSTNAME", "")
    slug = (host + "-slicer").replace("-", "_") if host.endswith("-home-mind") else "local_home_mind_slicer"
    return f"/hassio/ingress/{slug}"


class Printing:
    def __init__(self, path, opts=None, ha=None):
        self.path = path
        self.opts = opts or {}
        self.ha = ha
        self._session = None
        self.jobs = {}            # slice jobs: id -> {state, name, result | error, started}
        self._found = None        # last network search
        self._cam = {"frame": None, "at": 0.0, "subs": set(), "task": None}   # one shared camera reader (0.71.3)
        self._start_watch = None   # logs what the printer does after Start (0.71.4)
        self._pics = {}            # file name on the printer -> (when looked up, PNG or None) (0.71.5)

    # --- settings ---------------------------------------------------------------------------------------------

    def load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self, ip=None, serial=None, check_code=None, name=None):
        d = self.load()
        if ip is not None:
            ip = str(ip).strip()
            try:
                a = ipaddress.ip_address(ip)
            except ValueError:
                raise ValueError("the printer's address is four numbers like 192.168.8.50 (on its screen under Network)")
            if not a.is_private:
                raise ValueError("the printer's address should be one on your home network (like 192.168.8.50)")
            d["ip"] = ip
        if serial is not None:
            serial = str(serial).strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{4,40}", serial):
                raise ValueError("the serial number is letters and digits, as the printer shows it")
            d["serial"] = serial
        if check_code:                 # empty keeps the saved one (the form never shows it)
            check_code = str(check_code).strip()
            if not re.fullmatch(r"[A-Za-z0-9]{4,16}", check_code):
                raise ValueError("the Check Code is the 8 characters under Settings › Network › LAN mode")
            d["check_code"] = check_code
        if name is not None:
            d["name"] = str(name).strip()[:40]
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)
        return self.settings()

    def forget(self):
        try:
            os.remove(self.path)
        except OSError:
            pass
        return self.settings()

    def settings(self):
        d = self.load()
        return {"ip": d.get("ip", ""), "serial": d.get("serial", ""), "name": d.get("name", ""),
                "check_code": _mask(d.get("check_code", "")), "configured": self.configured,
                "slicer_url": self.slicer_url, "slicer_ui": slicer_panel()}

    @property
    def configured(self):
        d = self.load()
        return bool(d.get("ip") and d.get("serial") and d.get("check_code"))

    @property
    def slicer_url(self):
        return (self.opts.get("slicer_url") or default_slicer_url()).rstrip("/")

    # --- printer HTTP -----------------------------------------------------------------------------------------

    def session(self):
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def stop(self):
        if self._session is not None and not self._session.closed:
            await self._session.close()

    def _auth(self):
        d = self.load()
        if not (d.get("ip") and d.get("serial") and d.get("check_code")):
            raise PrintError("set up the printer first: its address, serial number and Check Code")
        return d, {"serialNumber": d["serial"], "checkCode": d["check_code"]}

    async def _post(self, path, extra=None, timeout=8):
        d, body = self._auth()
        body.update(extra or {})
        try:
            async with self.session().post(f"http://{d['ip']}:{PORT}{path}", json=body,
                                           timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                data = _json(await r.text())
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            raise PrintError(f"the printer at {d['ip']} isn't answering (is it on, and on the same network?)")
        return self._check(data)

    @staticmethod
    def _check(data):
        if not isinstance(data, dict):
            raise PrintError("the printer answered with something that isn't its API")
        code = data.get("code")
        msg = str(data.get("message") or "")
        if code == -2:
            raise PrintError("LAN mode is off on the printer (Settings › Network › LAN mode)")
        if code == 1:
            if "access code" in msg.lower() or "check" in msg.lower():
                raise PrintError("the printer says the Check Code is wrong (it changes when LAN mode is turned off and on)")
            raise PrintError("the printer says the serial number is wrong")
        if code == 2:
            raise PrintError("the printer is busy")
        if code == 3:
            raise PrintError("that file isn't on the printer")
        if code not in (0, None):
            raise PrintError(f"the printer refused: {msg or code}")
        return data

    async def detail(self):
        data = await self._post("/detail")
        return data.get("detail") if isinstance(data.get("detail"), dict) else data

    async def status(self):
        """What the Print tab shows: state, progress, temperatures, heads and their filament, files on the printer."""
        if not self.configured:
            return {"configured": False, "settings": self.settings()}
        try:
            d = await self.detail()
        except PrintError as e:
            return {"configured": True, "online": False, "error": str(e), "settings": self.settings()}
        st = str(d.get("status") or "").lower()
        prog = d.get("printProgress")
        try:
            prog = round(float(prog) * 100, 1) if prog is not None else None
        except (TypeError, ValueError):
            prog = None
        heads = []
        temps, targets = d.get("nozzleTemps") or [], d.get("nozzleTargetTemps") or []
        ms = d.get("matlStationInfo") or {}
        slots = {s.get("slotId"): s for s in (ms.get("slotInfos") or []) if isinstance(s, dict)}
        n = max(len(temps), len(slots), 1 if d.get("rightTemp") is not None else 0)
        for i in range(n):
            s = slots.get(i + 1) or {}
            heads.append({"head": i + 1, "temp": _num(temps[i] if i < len(temps) else d.get("rightTemp")),
                          "target": _num(targets[i] if i < len(targets) else d.get("rightTargetTemp")),
                          "material": s.get("materialName") or "", "colour": s.get("materialColor") or "",
                          "loaded": bool(s.get("hasFilament")) if s else None})
        chamber = _num(d.get("chamberTemp"))
        return {"configured": True, "online": True, "settings": self.settings(),
                "status": st, "status_text": STATUS_WORDS.get(st, st.title() or "Unknown"),
                "printing": st in ("printing", "paused", "pausing", "heating", "busy") + STARTING,
                "starting": st in STARTING, "error_code": str(d.get("errorCode") or "").strip(),
                "file": d.get("printFileName") or "", "progress": prog,
                "left_s": _int(d.get("estimatedTime")), "elapsed_s": _int(d.get("printDuration")),
                "layer": _int(d.get("printLayer")), "layers": _int(d.get("targetPrintLayer")),
                "bed": _num(d.get("platTemp") if d.get("platTemp") is not None else d.get("platform")),
                "bed_target": _num(d.get("platTargetTemp")),
                "chamber": chamber if chamber is not None and chamber > -50 else None,
                "door": d.get("doorStatus") or "", "light": d.get("lightStatus") or "",
                "heads": heads, "name": d.get("name") or self.load().get("name") or "",
                "model": d.get("model") or "", "firmware": d.get("firmwareVersion") or "",
                "camera": bool(d.get("cameraStreamUrl")) or True}

    async def files(self):
        data = await self._post("/gcodeList")
        out = data.get("gcodeList") or [x.get("gcodeFileName") for x in (data.get("gcodeListDetail") or []) if isinstance(x, dict)]
        return [str(x) for x in out if x]

    async def upload(self, name, data, start=False):
        """Put a G-code file on the printer. start=False leaves it waiting there (the Print tab's Send)."""
        d, auth = self._auth()
        name = safe_name(name, ".gcode")
        headers = {"serialNumber": auth["serialNumber"], "checkCode": auth["checkCode"], "fileSize": str(len(data)),
                   "printNow": "true" if start else "false", "levelingBeforePrint": "false",
                   "flowCalibration": "false", "timeLapseVideo": "false"}
        form = aiohttp.FormData()
        form.add_field("gcodeFile", data, filename=name, content_type="application/octet-stream")
        try:
            async with self.session().post(f"http://{d['ip']}:{PORT}/uploadGcode", data=form, headers=headers,
                                           expect100=True, timeout=aiohttp.ClientTimeout(total=600)) as r:
                res = _json(await r.text())
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            raise PrintError(f"sending to the printer at {d['ip']} failed (is it on?)")
        self._check(res)
        return {"sent": name, "bytes": len(data)}

    async def start(self, name, mappings=None, level=False):
        """Start a file that is already on the printer. mappings: [{toolId, slotId, materialName, toolMaterialColor,
        slotMaterialColor}], one per slicer filament (head = slotId)."""
        if not name:
            raise ValueError("which file?")
        maps = []
        for m in (mappings or [])[:4]:
            if not isinstance(m, dict):
                raise ValueError("each mapping is {toolId, slotId, ...}")
            tool, slot = int(m.get("toolId", 0)), int(m.get("slotId", 1))
            if not (0 <= tool <= 3 and 1 <= slot <= 4):
                raise ValueError("each filament goes to print head 1 to 4")
            col = lambda c: c if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(c or "")) else "#FFFFFF"
            maps.append({"toolId": tool, "slotId": slot, "materialName": str(m.get("materialName") or "PLA")[:20],
                         "toolMaterialColor": col(m.get("toolMaterialColor")),
                         "slotMaterialColor": col(m.get("slotMaterialColor") or m.get("toolMaterialColor"))})
        log.info("print start: %s, levelling %s, heads %s", name, "on" if level else "off",
                 ", ".join(f"{m['toolId'] + 1}->{m['slotId']}" for m in maps) or "printer's own")
        await self._post("/printGcode", {"fileName": name, "levelingBeforePrint": bool(level), "flowCalibration": False,
                                         "timeLapseVideo": False, "materialMappings": maps}, timeout=15)
        if self._start_watch and not self._start_watch.done():
            self._start_watch.cancel()
        self._start_watch = asyncio.create_task(self._watch_start(name))
        return {"started": name, "mappings": maps}

    async def _watch_start(self, name, every=3.0, limit=600):
        """For ten minutes after Start, write each change of the printer's state to the log (state, progress, error
        code), so a print that stops before its first layer leaves a trail. Ends at the first layer or when the
        printer is back to Ready. Reads only; it never sends a command. (0.71.4)"""
        last, seen_busy, t0 = None, False, time.time()
        try:
            while time.time() - t0 < limit:
                try:
                    d = await self.detail()
                except PrintError as e:
                    d = {"status": "offline", "errorCode": str(e)[:80]}
                st = str(d.get("status") or "").lower()
                now = (st, d.get("printProgress"), d.get("errorCode") or "", d.get("printFileName") or "")
                if now != last:
                    log.info("print start %s: %ds state %s, progress %s, error %s, file %s", name, time.time() - t0,
                             st or "?", now[1], now[2] or "none", now[3] or "none")
                    last = now
                if st != "ready":
                    seen_busy = True
                if st == "printing" and _int(d.get("printLayer")):
                    return
                if st in ("ready", "error", "completed", "cancel") and (seen_busy or time.time() - t0 > 90):
                    return
                await asyncio.sleep(every)
            log.info("print start %s: still %s after %d minutes", name, last[0] if last else "?", limit // 60)
        except asyncio.CancelledError:
            pass

    async def job(self, action):
        if action not in ("pause", "continue", "cancel"):
            raise ValueError("pause, continue or cancel")
        await self._post("/control", {"payload": {"cmd": "jobCtl_cmd", "args": {"jobID": "", "action": action}}})
        return {"done": action}

    async def light(self, on):
        await self._post("/control", {"payload": {"cmd": "lightControl_cmd", "args": {"status": "open" if on else "close"}}})
        return {"light": bool(on)}

    async def camera_frame(self):
        """One JPEG from the printer's MJPEG stream, or None. While someone is watching live, the shared reader's
        newest frame (0.71.3)."""
        if self._cam["frame"] and time.time() - self._cam["at"] < 2:
            return self._cam["frame"]
        d = self.load()
        if not d.get("ip"):
            return None
        for url in (f"http://{d['ip']}:{CAMERA_PORT}/?action=stream", f"http://{d['ip']}:{CAMERA_PORT}/stream"):
            try:
                async with self.session().get(url, timeout=aiohttp.ClientTimeout(total=6)) as r:
                    if r.status != 200:
                        continue
                    buf = b""
                    async for chunk in r.content.iter_chunked(16384):
                        buf += chunk
                        a = buf.find(b"\xff\xd8")
                        b = buf.find(b"\xff\xd9", a + 2) if a >= 0 else -1
                        if a >= 0 and b > a:
                            return buf[a:b + 2]
                        if len(buf) > 3_000_000:
                            break
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                continue
        return None

    async def camera_stream(self):
        """The printer's live MJPEG stream: (content type, async chunk iterator), or None when it doesn't answer.

        The caller relays the chunks as they come, so the picture moves (0.71.2). The response stays open until the
        caller stops reading; close() on the iterator ends it."""
        d = self.load()
        if not d.get("ip"):
            return None
        for url in (f"http://{d['ip']}:{CAMERA_PORT}/?action=stream", f"http://{d['ip']}:{CAMERA_PORT}/stream"):
            try:
                r = await self.session().get(url, timeout=aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=15))
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                continue
            ctype = r.headers.get("Content-Type", "")
            if r.status != 200 or not ctype.lower().startswith("multipart/"):
                r.release()
                continue

            async def chunks(r=r):
                try:
                    async for chunk in r.content.iter_any():
                        yield chunk
                except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                    return
                finally:
                    r.release()
            return ctype, chunks()
        return None

    def camera_watch(self):
        """Start watching the printer's camera live: a queue that always holds its newest JPEG (a slow reader skips
        frames). Call camera_unwatch(queue) when done. (0.71.3)

        Home Assistant's app page strips the boundary from a multipart reply, so a browser can't show the printer's
        MJPEG stream through it; the page gets these frames over a WebSocket instead. All viewers share one reader
        of the printer's stream, which stops soon after the last viewer leaves."""
        q = asyncio.Queue(maxsize=1)
        cam = self._cam
        cam["subs"].add(q)
        if cam["frame"] and time.time() - cam["at"] < 2:
            q.put_nowait(cam["frame"])
        if not cam["task"] or cam["task"].done():
            cam["task"] = asyncio.ensure_future(self._camera_reader())
        return q

    def camera_unwatch(self, q):
        self._cam["subs"].discard(q)

    async def _camera_reader(self):
        cam, idle = self._cam, 0
        while cam["subs"] or idle < 3:
            live = await self.camera_stream()
            if not live:
                idle = idle + 1 if not cam["subs"] else 0
                await asyncio.sleep(2)
                continue
            buf = b""
            try:
                async for chunk in live[1]:
                    buf += chunk
                    while True:
                        a = buf.find(b"\xff\xd8")
                        b = buf.find(b"\xff\xd9", a + 2) if a >= 0 else -1
                        if a < 0 or b < 0:
                            break
                        frame, buf = buf[a:b + 2], buf[b + 2:]
                        cam["frame"], cam["at"] = frame, time.time()
                        for q in list(cam["subs"]):
                            if q.full():
                                try:
                                    q.get_nowait()
                                except asyncio.QueueEmpty:
                                    pass
                            q.put_nowait(frame)
                    if len(buf) > 3_000_000:
                        buf = b""
                    if not cam["subs"]:
                        idle += 1
                        if idle >= 3:
                            break
                    else:
                        idle = 0
            finally:
                await live[1].aclose()
            if cam["subs"]:
                await asyncio.sleep(1)

    # --- finding it on the network --------------------------------------------------------------------------------

    async def subnets(self):
        """/24 networks to search: from addresses Home Assistant already knows (device IP sensors), else none."""
        nets = []
        if self.ha and getattr(self.ha, "available", False):
            try:
                txt = await self.ha.render("{{ states.sensor | selectattr('entity_id', 'search', 'ip_address') "
                                           "| map(attribute='state') | list | join(' ') }}")
                for ip in re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", txt or ""):
                    try:
                        a = ipaddress.ip_address(ip)
                    except ValueError:
                        continue
                    if a.is_private:
                        n = str(ipaddress.ip_network(f"{ip}/24", strict=False))
                        if n not in nets:
                            nets.append(n)
            except Exception:
                log.debug("couldn't read device addresses from Home Assistant", exc_info=True)
        return nets[:4]

    async def find(self, subnet=None):
        """Search /24 networks for something answering the Flashforge API on port 8898."""
        nets = [subnet] if subnet else await self.subnets()
        if not nets:
            raise ValueError("type the first three numbers of your network (like 192.168.8) to search it")
        hosts = []
        for n in nets:
            n = str(n).strip()
            if re.fullmatch(r"(\d{1,3}\.){2}\d{1,3}", n):
                n += ".0/24"
            try:
                net = ipaddress.ip_network(n, strict=False)
            except ValueError:
                raise ValueError(f"{n} isn't a network like 192.168.8")
            if not net.is_private or net.num_addresses > 1024:
                raise ValueError("search one home network at a time (like 192.168.8)")
            hosts += [str(h) for h in net.hosts()]
        sem = asyncio.Semaphore(64)

        async def probe(ip):
            async with sem:
                try:
                    async with self.session().post(f"http://{ip}:{PORT}/detail", json={"serialNumber": "", "checkCode": ""},
                                                   timeout=aiohttp.ClientTimeout(total=1.5)) as r:
                        data = _json(await r.text())
                except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                    return None
                if isinstance(data, dict) and "code" in data:
                    return {"ip": ip, "lan_mode": data.get("code") != -2}
                return None

        found = [x for x in await asyncio.gather(*(probe(h) for h in hosts)) if x]
        self._found = {"at": time.time(), "searched": nets, "found": found}
        return self._found

    # --- slicing -------------------------------------------------------------------------------------------------

    async def slicer_health(self):
        try:
            async with self.session().get(self.slicer_url + "/health", timeout=aiohttp.ClientTimeout(total=4)) as r:
                return await r.json(content_type=None) if r.status == 200 else {"ok": False}
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
            return {"ok": False, "error": "the Home Mind Slicer app isn't running (install it from the Home Mind repository)"}

    async def profiles(self, model):
        try:
            async with self.session().get(self.slicer_url + "/profiles", params={"model": model},
                                          timeout=aiohttp.ClientTimeout(total=30)) as r:
                data = await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
            raise PrintError("the Home Mind Slicer app isn't running")
        return data

    def slice_start(self, name, data, params):
        name = safe_name(name)
        ext = os.path.splitext(name)[1].lower()
        if ext not in MODEL_TYPES:
            raise ValueError(f"the slicer takes STL, 3MF, OBJ or STEP files, not {ext or 'this'}")
        if not data:
            raise ValueError("the file is empty")
        if any(j["state"] == "slicing" for j in self.jobs.values()):
            raise ValueError("a slice is already running; wait for it to finish")
        jid = uuid.uuid4().hex[:12]
        q = {k: str(v) for k, v in (params or {}).items()
             if k in ("machine", "process", "supports", "infill", "orient", "project", "set", "colours") and v not in (None, "")}
        fl = params.get("filaments") if params else None
        if isinstance(fl, (list, tuple)):
            fl = "|".join(str(x) for x in fl if x)
        if fl:
            q["filaments"] = str(fl)
        q["name"] = name
        self.jobs[jid] = {"id": jid, "state": "slicing", "name": name, "started": time.time()}
        for old in sorted(self.jobs, key=lambda k: self.jobs[k]["started"])[:-SLICE_JOBS_KEEP]:
            self.jobs.pop(old, None)
        asyncio.get_event_loop().create_task(self._slice(jid, data, q))
        return self.jobs[jid]

    async def _slice(self, jid, data, q):
        job = self.jobs[jid]
        try:
            async with self.session().post(self.slicer_url + "/slice", params=q, data=data,
                                           timeout=aiohttp.ClientTimeout(total=60 * 60)) as r:
                res = await r.json(content_type=None)
            if r.status != 200 or not isinstance(res, dict) or res.get("error"):
                raise PrintError((res or {}).get("error") if isinstance(res, dict) else f"the slicer answered {r.status}")
            job.update(state="done", result=res, finished=time.time())
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            job.update(state="failed", error="the Home Mind Slicer app isn't reachable", finished=time.time())
        except (PrintError, ValueError) as e:
            job.update(state="failed", error=str(e) or "the slice failed", finished=time.time())

    async def _slicer_get(self, path):
        async with self.session().get(self.slicer_url + path, timeout=aiohttp.ClientTimeout(total=300)) as r:
            if r.status != 200:
                return None
            return await r.read()

    async def thumb(self, jid):
        job = self.jobs.get(jid) or {}
        res = job.get("result") or {}
        if not res.get("thumb"):
            return None
        return await self._slicer_get(f"/job/{res['id']}/thumb.png")

    async def send(self, jid, name=None):
        """Upload a finished slice to the printer without starting it."""
        job = self.jobs.get(jid) or {}
        res = job.get("result")
        if job.get("state") != "done" or not res:
            raise ValueError("slice it first")
        g = await self._slicer_get(f"/job/{res['id']}/gcode")
        if not g:
            raise PrintError("the sliced file is gone from the slicer (slice it again)")
        out = await self.upload(name or res.get("gcode_name") or "model.gcode", g, start=False)
        job["sent"] = out["sent"]
        if res.get("thumb"):
            self._remember_sent(out["sent"], res.get("id"))
        return out

    # --- the picture of a print (0.71.5): for the printer card while it prints ----------------------------------

    def _sent_path(self):
        return os.path.join(os.path.dirname(self.path) or ".", "print_pictures.json")

    def _sent_jobs(self):
        try:
            with open(self._sent_path()) as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _remember_sent(self, name, slicer_id):
        """Which slice a file on the printer came from, so its picture outlives a restart (the last 40)."""
        if not (name and slicer_id and re.fullmatch(r"[0-9a-f]{32}", str(slicer_id))):
            return
        d = self._sent_jobs()
        d.pop(name, None)
        d[name] = slicer_id
        d = dict(list(d.items())[-40:])
        try:
            tmp = self._sent_path() + ".tmp"
            with open(tmp, "w") as f:
                json.dump(d, f)
            os.replace(tmp, self._sent_path())
        except OSError:
            pass
        self._pics.pop(name, None)

    async def picture(self, name):
        """A PNG of the print for a file on the printer, or None: from the slice it was sent from, else the slicer's
        newest slice of that name, else the picture in the file itself (the printer's /gcodeThumb)."""
        name = str(name or "").strip()
        if not name or len(name) > 200:
            return None
        hit = self._pics.get(name)
        if hit and time.time() - hit[0] < (3600 if hit[1] else 60):
            return hit[1]
        png = None
        sid = self._sent_jobs().get(name)
        tries = ([f"/job/{sid}/thumb.png"] if sid else []) + ["/picture?name=" + quote(name)]
        for path in tries:
            try:
                png = await self._slicer_get(path)
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                png = None
            if png and png.startswith(PNG_SIG):
                break
            png = None
        if not png and self.configured:
            try:
                data = await self._post("/gcodeThumb", {"fileName": name})
                img = data.get("imageData")
                png = base64.b64decode(img) if isinstance(img, str) and img else None
            except (PrintError, ValueError):
                png = None
            if png and not png.startswith(PNG_SIG):
                png = None
        self._pics[name] = (time.time(), png)
        for old in list(self._pics)[:-20]:
            self._pics.pop(old, None)
        return png


    # --- the full window's shared folder (Home Mind Slicer 0.2) ------------------------------------------------

    async def slicer_files(self):
        """The slicer's shared folder (models to open in the full window, G-code it exported) and the window's state."""
        try:
            async with self.session().get(self.slicer_url + "/files", timeout=aiohttp.ClientTimeout(total=8)) as r:
                files = await r.json(content_type=None) if r.status == 200 else None
            async with self.session().get(self.slicer_url + "/gui", timeout=aiohttp.ClientTimeout(total=8)) as r:
                gui = await r.json(content_type=None) if r.status == 200 else None
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            raise PrintError(f"the slicer app didn't answer ({e.__class__.__name__}); is Home Mind Slicer running?")
        if files is None:
            raise PrintError("this slicer app has no shared folder yet; update Home Mind Slicer to 0.2 or later")
        return {"files": files, "gui": gui or {"on": False, "running": False}, "ui": slicer_panel()}

    async def slicer_save_model(self, name, data):
        """Put a model into the slicer's shared folder, for the full window to open."""
        name = safe_name(name)
        if not name.lower().endswith(MODEL_TYPES):
            raise ValueError(f"the slicer opens {', '.join(MODEL_TYPES)} files")
        if not data:
            raise ValueError("send the model file as the request body")
        try:
            async with self.session().post(self.slicer_url + "/files/model", params={"name": name}, data=data,
                                           timeout=aiohttp.ClientTimeout(total=120)) as r:
                out = await r.json(content_type=None)
                if r.status != 200:
                    raise PrintError((out or {}).get("error") or f"the slicer app answered {r.status}")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            raise PrintError(f"the slicer app didn't answer ({e.__class__.__name__})")
        return dict(out, ui=slicer_panel())

    async def slicer_model(self, name):
        """A model from the slicer's Models folder (for the plate page), as bytes."""
        name = os.path.basename(str(name or ""))
        if not name or name != safe_name(name) or not name.lower().endswith(MODEL_TYPES):
            raise ValueError("pick a model from the slicer's Models folder")
        from urllib.parse import quote
        try:
            async with self.session().get(self.slicer_url + "/files/model/" + quote(name),
                                          timeout=aiohttp.ClientTimeout(total=300)) as r:
                if r.status == 404:
                    raise PrintError(f"{name} isn't in the slicer's Models folder any more")
                if r.status != 200:
                    raise PrintError(f"the slicer app answered {r.status}; update Home Mind Slicer to 0.3 or later")
                return await r.read()
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            raise PrintError(f"the slicer app didn't answer ({e.__class__.__name__})")

    async def gcode(self, jid):
        """A finished slice's G-code (for the plate page's layer view), or None."""
        res = (self.jobs.get(jid) or {}).get("result") or {}
        if not res.get("id"):
            return None
        return await self._slicer_get(f"/job/{res['id']}/gcode")

    async def send_export(self, name):
        """Upload a G-code file the full window exported (prints/ in the shared folder), without starting it."""
        name = os.path.basename(str(name or ""))
        if not name or name != safe_name(name) or not name.lower().endswith(".gcode"):
            raise ValueError("pick a G-code file from the slicer's prints folder")
        from urllib.parse import quote
        try:
            async with self.session().get(self.slicer_url + "/files/print/" + quote(name),
                                          timeout=aiohttp.ClientTimeout(total=300)) as r:
                if r.status == 404:
                    raise PrintError(f"{name} isn't in the slicer's prints folder any more")
                if r.status != 200:
                    raise PrintError(f"the slicer app answered {r.status}")
                g = await r.read()
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            raise PrintError(f"the slicer app didn't answer ({e.__class__.__name__})")
        out = await self.upload(name, g, start=False)
        return dict(out, **gcode_tools(g))


def gcode_tools(g):
    """The heads a G-code file uses, and its filament types and colours, from the slicer's comments."""
    tools = sorted({int(x) for x in re.findall(rb"^T(\d)\b", g, re.M)})
    def field(key):
        m = re.search(rb"^; " + key + rb" = (.*)$", g, re.M)
        return [x.strip() for x in m.group(1).decode("utf-8", "replace").split(";")] if m else []
    return {"tools": tools or [0], "filament_type": field(rb"filament_type"), "filament_colour": field(rb"filament_colour")}


def safe_name(name, ext=None):
    base = os.path.basename(str(name or "model"))
    base = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .") or "model"
    if ext and not base.lower().endswith(ext):
        base = os.path.splitext(base)[0] + ext
    return base[:80]


def _num(v):
    try:
        f = float(v)
        return round(f, 1)
    except (TypeError, ValueError):
        return None


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def public_job(job):
    """A slice job as the Print tab sees it (no internal paths)."""
    out = {k: job.get(k) for k in ("id", "state", "name", "error", "sent", "started", "finished")}
    res = job.get("result") or {}
    if res:
        out["result"] = {k: res.get(k) for k in ("gcode_name", "time_s", "total_g", "filament_g", "layers", "tools",
                                                  "filament_type", "filament_colour", "filament_settings", "filaments",
                                                  "machine", "process", "warnings", "thumb", "seconds", "bytes")}
    return out
