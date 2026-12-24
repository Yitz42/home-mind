"""The Bambu Lab A1 on the home network: what's loaded in its AMS lite (and the spool on the back), read-only.

The A1 talks MQTT over TLS on port 8883 to anyone with its access code (user "bblp"). Home Mind connects, subscribes
to device/<serial>/report, asks once for the full status ("pushall", which only makes the printer send what it
already reports) and reads the AMS trays out of the answer. Nothing here starts, stops or changes anything on the
printer. The access code stays in /data like the Flashforge's Check Code and never goes back to the browser.

A small MQTT 3.1.1 client is written out here (CONNECT, SUBSCRIBE, PUBLISH at QoS 0) so the add-on needs no new
library. The printer's certificate is its own self-signed one, so it isn't checked; the access code is the gate."""
import asyncio
import ipaddress
import json
import os
import re
import ssl
import time
import uuid

PORT = 8883
CACHE_S = 15
STATES = {"IDLE": "Ready", "RUNNING": "Printing", "PAUSE": "Paused", "FINISH": "Finished", "FAILED": "Failed",
          "PREPARE": "Preparing", "SLICING": "Preparing"}


class BambuError(Exception):
    pass


def _mask(code):
    return ("•" * max(0, len(code) - 2) + code[-2:]) if code else ""


def _str(s):
    b = s.encode()
    return len(b).to_bytes(2, "big") + b


def _packet(kind, body):
    n, rl = len(body), bytearray()
    while True:
        byte, n = n % 128, n // 128
        rl.append(byte | (0x80 if n else 0))
        if not n:
            break
    return bytes([kind]) + bytes(rl) + body


def connect_packet(client_id, user, password, keepalive=30):
    var = _str("MQTT") + bytes([4, 0xC2]) + keepalive.to_bytes(2, "big")   # 3.1.1, user + password + clean session
    return _packet(0x10, var + _str(client_id) + _str(user) + _str(password))


def subscribe_packet(topic, pid=1):
    return _packet(0x82, pid.to_bytes(2, "big") + _str(topic) + b"\x00")


def publish_packet(topic, payload):
    return _packet(0x30, _str(topic) + payload)


async def read_packet(reader):
    head = (await reader.readexactly(1))[0]
    mult, n = 1, 0
    for _ in range(4):
        b = (await reader.readexactly(1))[0]
        n += (b & 0x7F) * mult
        mult *= 128
        if not b & 0x80:
            break
    if n > 4 * 1024 * 1024:
        raise BambuError("the printer sent more than Home Mind reads at once")
    return head, await reader.readexactly(n)


def publish_payload(head, body):
    """(topic, payload) of a PUBLISH packet's body."""
    tl = int.from_bytes(body[:2], "big")
    topic = body[2:2 + tl].decode(errors="replace")
    at = 2 + tl + (2 if (head >> 1) & 3 else 0)
    return topic, body[at:]


def _colour(c):
    c = str(c or "").strip().lstrip("#")
    return "#" + c[:6].upper() if re.fullmatch(r"[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", c) else ""


def _tray(t, slot):
    t = t if isinstance(t, dict) else {}
    kind = str(t.get("tray_type") or "").strip()
    sub = str(t.get("tray_sub_brands") or "").strip()
    return {"head": slot, "material": kind, "name": sub or kind, "colour": _colour(t.get("tray_color")) if kind else "",
            "loaded": bool(kind), "remain": t.get("remain") if isinstance(t.get("remain"), int) and t.get("remain") >= 0 else None}


def parse_report(p):
    """What the plate shows from a push_status report: the AMS lite's 4 slots, the back spool, state and progress."""
    p = p.get("print") if isinstance(p.get("print"), dict) else p
    ams = p.get("ams") if isinstance(p.get("ams"), dict) else {}
    units = ams.get("ams") if isinstance(ams.get("ams"), list) else []
    slots = []
    for u in units[:1]:                                  # the A1 has one AMS lite
        trays = {str(t.get("id")): t for t in (u.get("tray") or []) if isinstance(t, dict)}
        slots = [_tray(trays.get(str(i)), i + 1) for i in range(4)]
    ext = _tray(p.get("vt_tray"), 0) if isinstance(p.get("vt_tray"), dict) else None
    st = str(p.get("gcode_state") or "").upper()
    prog = p.get("mc_percent")
    return {"ams": bool(units), "heads": slots, "external": ext if ext and ext["loaded"] else None,
            "status": st.lower(), "status_text": STATES.get(st, st.title() or "Unknown"),
            "progress": prog if isinstance(prog, (int, float)) else None,
            "file": str(p.get("subtask_name") or p.get("gcode_file") or "")}


class Bambu:
    def __init__(self, path):
        self.path = path
        self._last = None          # (time, result)
        self._lock = asyncio.Lock()
        self.tls = True            # the tests talk to a plain TCP stand-in
        self.port = PORT

    def load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self, ip=None, serial=None, access_code=None):
        d = self.load()
        if ip is not None:
            ip = str(ip).strip()
            try:
                a = ipaddress.ip_address(ip)
            except ValueError:
                raise ValueError("the A1's address is four numbers like 192.168.8.60 (on its screen under the network settings)")
            if not a.is_private:
                raise ValueError("the A1's address should be one on your home network (like 192.168.8.60)")
            d["ip"] = ip
        if serial is not None:
            serial = str(serial).strip().upper()
            if not re.fullmatch(r"[A-Z0-9]{8,20}", serial):
                raise ValueError("the serial number is letters and digits, as the A1 shows it under Device")
            d["serial"] = serial
        if access_code:            # empty keeps the saved one (the form never shows it)
            access_code = str(access_code).strip()
            if not re.fullmatch(r"[A-Za-z0-9]{6,12}", access_code):
                raise ValueError("the access code is the 8 characters the A1 shows with its network settings")
            d["access_code"] = access_code
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)
        self._last = None
        return self.settings()

    def forget(self):
        try:
            os.remove(self.path)
        except OSError:
            pass
        self._last = None
        return self.settings()

    @property
    def configured(self):
        d = self.load()
        return bool(d.get("ip") and d.get("serial") and d.get("access_code"))

    def settings(self):
        d = self.load()
        return {"ip": d.get("ip", ""), "serial": d.get("serial", ""), "access_code": _mask(d.get("access_code", "")),
                "configured": self.configured}

    async def _read(self, timeout):
        d = self.load()
        ctx = None
        if self.tls:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(d["ip"], self.port, ssl=ctx), timeout)
        except (OSError, asyncio.TimeoutError, ssl.SSLError):
            raise BambuError(f"couldn't reach the A1 at {d['ip']}; check it's on and the address is right")
        try:
            async def run():
                writer.write(connect_packet("homemind-" + uuid.uuid4().hex[:8], "bblp", d["access_code"]))
                await writer.drain()
                head, body = await read_packet(reader)
                if head >> 4 != 2 or len(body) < 2:
                    raise BambuError("the A1 didn't answer like a Bambu printer")
                if body[1] in (4, 5):
                    raise BambuError("the A1 turned down the access code; check it on the printer's screen")
                if body[1]:
                    raise BambuError(f"the A1 turned the connection down (code {body[1]})")
                serial = d["serial"]
                writer.write(subscribe_packet(f"device/{serial}/report"))
                writer.write(publish_packet(f"device/{serial}/request",
                                            json.dumps({"pushing": {"sequence_id": "0", "command": "pushall"}}).encode()))
                await writer.drain()
                while True:
                    head, body = await read_packet(reader)
                    if head >> 4 != 3:
                        continue
                    _, payload = publish_payload(head, body)
                    try:
                        msg = json.loads(payload)
                    except ValueError:
                        continue
                    pr = msg.get("print") if isinstance(msg, dict) else None
                    if isinstance(pr, dict) and pr.get("command") == "push_status" and ("ams" in pr or "vt_tray" in pr):
                        return parse_report(msg)
            return await asyncio.wait_for(run(), timeout)
        except asyncio.TimeoutError:
            raise BambuError("the A1 connected but sent no status; check the serial number")
        except asyncio.IncompleteReadError:
            raise BambuError("the A1 closed the connection; check the serial number and access code")
        except (OSError, ssl.SSLError) as e:
            raise BambuError(f"the connection to the A1 broke off ({type(e).__name__})")
        finally:
            try:
                writer.write(b"\xe0\x00")       # DISCONNECT
            except Exception:  # noqa: BLE001
                pass
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 2)
            except Exception:  # noqa: BLE001 - it's gone either way
                pass

    async def status(self, fresh=False, timeout=8):
        if not self.configured:
            return {"configured": False, "settings": self.settings()}
        async with self._lock:
            if not fresh and self._last and time.time() - self._last[0] < CACHE_S:
                return self._last[1]
            try:
                out = dict(await self._read(timeout), configured=True, online=True, settings=self.settings())
            except BambuError as e:
                out = {"configured": True, "online": False, "error": str(e), "settings": self.settings()}
            self._last = (time.time(), out)
            return out
