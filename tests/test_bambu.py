"""The A1's AMS lite reader (0.70.1), against a stand-in MQTT broker on plain TCP: it logs in as bblp with the access
code, subscribes to the report topic, asks for pushall and reads the 4 slots; a wrong code is turned down."""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "home_mind", "rootfs", "app"))
from homemind import bambu as B  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got!r}"))
    if not ok:
        FAILS.append(name)


REPORT = {"print": {"command": "push_status", "gcode_state": "IDLE", "mc_percent": 0,
                    "ams": {"ams": [{"id": "0", "tray": [
                        {"id": "0", "tray_type": "PLA", "tray_sub_brands": "PLA Basic", "tray_color": "FF0000FF", "remain": 80},
                        {"id": "1"},
                        {"id": "2", "tray_type": "PETG", "tray_sub_brands": "PETG HF", "tray_color": "00AE42FF", "remain": -1},
                        {"id": "3", "tray_type": "PLA", "tray_sub_brands": "", "tray_color": "zz"}]}]},
                    "vt_tray": {"id": "254", "tray_type": ""}}}
SEEN = {}


async def broker(reader, writer):
    head, body = await B.read_packet(reader)
    # CONNECT: protocol name, level, flags, keepalive, then client id, user, password
    at = 2 + 4 + 1 + 1 + 2
    def s():
        nonlocal at
        n = int.from_bytes(body[at:at + 2], "big"); v = body[at + 2:at + 2 + n].decode(); at += 2 + n; return v
    s(); user, pw = s(), s()
    SEEN["login"] = (user, pw)
    if pw != "12345678":
        writer.write(b"\x20\x02\x00\x05"); await writer.drain(); writer.close(); return
    writer.write(b"\x20\x02\x00\x00"); await writer.drain()
    head, body = await B.read_packet(reader)                         # SUBSCRIBE
    SEEN["sub"] = body[4:4 + int.from_bytes(body[2:4], "big")].decode()
    head, body = await B.read_packet(reader)                         # PUBLISH pushall
    SEEN["req"] = B.publish_payload(head, body)
    writer.write(B.publish_packet("device/X/report", json.dumps({"print": {"command": "push_status", "mc_percent": 5}}).encode()))
    writer.write(B.publish_packet("device/X/report", json.dumps(REPORT).encode()))
    await writer.drain()
    try:
        await reader.read(10)
    except Exception:  # noqa: BLE001
        pass


async def main():
    srv = await asyncio.start_server(broker, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    d = tempfile.mkdtemp()
    a = B.Bambu(os.path.join(d, "a1.json"))
    a.tls, a.port = False, port
    st = await a.status()
    check("not set up says so", st == {"configured": False, "settings": a.settings()} and not st["settings"]["configured"], st)
    for bad in [dict(ip="8.8.8.8"), dict(ip="nope"), dict(serial="a b"), dict(access_code="!!")]:
        try:
            a.save(**bad); check(f"rejects {bad}", False)
        except ValueError:
            check(f"rejects {bad}", True)
    a.save("127.0.0.1", "03919a4b1234567", "12345678")
    check("access code masked", a.settings()["access_code"] == "••••••78", a.settings())
    check("file is private", oct(os.stat(a.path).st_mode & 0o777) == "0o600")
    st = await a.status(fresh=True)
    check("online", st.get("online") is True, st)
    check("logs in as bblp with the code", SEEN.get("login") == ("bblp", "12345678"), SEEN.get("login"))
    check("subscribes to its report topic", SEEN.get("sub") == "device/03919A4B1234567/report", SEEN.get("sub"))
    topic, payload = SEEN.get("req") or ("", b"")
    check("asks for pushall on its request topic", topic == "device/03919A4B1234567/request"
          and json.loads(payload)["pushing"]["command"] == "pushall", SEEN.get("req"))
    hs = st.get("heads") or []
    check("4 slots", len(hs) == 4, hs)
    check("slot 1 red PLA Basic, 80% left", hs and hs[0] == {"head": 1, "material": "PLA", "name": "PLA Basic", "colour": "#FF0000", "loaded": True, "remain": 80}, hs[:1])
    check("slot 2 empty", len(hs) > 1 and hs[1]["loaded"] is False and hs[1]["colour"] == "", hs[1:2])
    check("slot 3 PETG HF green, unknown remain", len(hs) > 2 and hs[2]["name"] == "PETG HF" and hs[2]["colour"] == "#00AE42" and hs[2]["remain"] is None, hs[2:3])
    check("slot 4 bad colour dropped, name falls back to type", len(hs) > 3 and hs[3]["colour"] == "" and hs[3]["name"] == "PLA", hs[3:4])
    check("empty back spool not shown", st.get("external") is None, st.get("external"))
    check("state", st.get("status_text") == "Ready", st.get("status_text"))
    check("access code never in the answer", "12345678" not in json.dumps(st))
    a.save(access_code="87654321")
    st = await a.status(fresh=True)
    check("wrong code: offline with a plain reason", st.get("online") is False and "access code" in (st.get("error") or ""), st)
    a.port = 1
    st = await a.status(fresh=True)
    check("unreachable: offline", st.get("online") is False and "reach" in (st.get("error") or ""), st)
    a.forget()
    check("forget clears it", not a.configured and not os.path.exists(a.path))
    srv.close()


asyncio.run(main())
print("\n" + ("all passed" if not FAILS else f"{len(FAILS)} failed: {FAILS}"))
sys.exit(1 if FAILS else 0)
