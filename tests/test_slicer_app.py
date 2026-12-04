"""Home Mind Slicer, end to end against the real app image (CI builds it and runs it on port 8100).

  python tests/test_slicer_app.py http://127.0.0.1:8100     the live service (CI)
  python tests/test_slicer_app.py unit                       G-code reading only (no image needed)
"""
import base64
import json
import os
import struct
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "home_mind_slicer"))


def cube_stl(size=20.0):
    """A closed cube as binary STL."""
    s = size
    v = [(0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0), (0, 0, s), (s, 0, s), (s, s, s), (0, s, s)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
             (3, 0, 4), (3, 4, 7)]
    out = bytearray(b"cube".ljust(80, b" ")) + struct.pack("<I", len(faces))
    for a, b, c in faces:
        out += struct.pack("<3f", 0, 0, 0)
        for i in (a, b, c):
            out += struct.pack("<3f", *v[i])
        out += b"\0\0"
    return bytes(out)


def unit():
    import slicer
    png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
    g = (f"; HEADER\n; thumbnail begin 32x32 {len(png)}\n; {png}\n; thumbnail end\n"
         "; total layer number: 100\nG28\nT0\nG1 X1 E1\nT2\nG1 X2 E1\n"
         "; estimated printing time (normal mode) = 1h 2m 3s\n; filament used [g] = 3.50, 0.00, 1.25\n"
         "; total filament used [g] = 4.75\n; filament_type = PLA;PLA;PETG\n; filament_colour = #FFFFFF;#000000;#FF0000\n")
    with tempfile.NamedTemporaryFile("w", suffix=".gcode", delete=False) as f:
        f.write(g)
    info, pic = slicer.read_gcode(f.name)
    assert info["time_s"] == 3723, info
    assert info["total_g"] == 4.75 and info["filament_g"] == [3.5, 0.0, 1.25], info
    assert info["layers"] == 100 and info["tools"] == [0, 2], info
    assert info["filament_type"][2] == "PETG" and pic.startswith(b"\x89PNG"), info
    assert slicer._dur("2d 1h") == 2 * 86400 + 3600
    assert slicer._safe_name("../../etc/passwd") == "passwd"
    assert slicer._safe_name("my model (v2).stl") == "my model _v2_.stl"
    print("unit: G-code reading ok")


def call(base, path, body=None, timeout=900):
    req = urllib.request.Request(base + path, data=body, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def live(base):
    for _ in range(60):
        try:
            st, b = call(base, "/health", timeout=5)
            if st == 200:
                print("health:", b.decode())
                break
        except OSError:
            pass
        time.sleep(2)
    else:
        raise SystemExit("the slicer app never answered /health")
    st, b = call(base, "/profiles?" + urllib.parse.urlencode({"model": "Flashforge Creator 5 Pro"}))
    prof = json.loads(b)
    assert st == 200 and prof["machines"], prof
    m04 = next(m for m in prof["machines"] if m["nozzle"] == 0.4)
    print("machines:", [m["name"] for m in prof["machines"]])
    print("0.4 qualities:", m04["processes"], "default:", m04["default_process"], "extruders:", m04["extruders"])
    print("0.4 filaments:", len(m04["filaments"]), [f["name"] for f in m04["filaments"]][:8])
    pla = next(f["name"] for f in m04["filaments"] if f["name"].startswith("Flashforge PLA Basic"))
    assert m04["default_process"] and m04["extruders"] == 4
    stl = cube_stl()
    q = {"name": "cube.stl", "machine": m04["name"], "process": m04["default_process"], "filaments": pla, "infill": "15"}
    t = time.time()
    st, b = call(base, "/slice?" + urllib.parse.urlencode(q), stl)
    print(f"slice ({time.time() - t:.0f}s):", st, b[:1500].decode(errors="replace"))
    assert st == 200, b
    job = json.loads(b)
    assert job["time_s"] and job["time_s"] > 60, job
    assert (job["total_g"] or 0) > 1, job
    assert job["tools"] == [0], job
    st, g = call(base, f"/job/{job['id']}/gcode")
    assert st == 200 and len(g) > 10000, len(g)
    head = g[:4000].decode(errors="replace")
    print("G-code head:\n" + "\n".join(x for x in head.splitlines()[:40] if not x.startswith("; thumbnail") and len(x) < 160))
    if job["thumb"]:
        st, p = call(base, f"/job/{job['id']}/thumb.png")
        assert st == 200 and p.startswith(b"\x89PNG"), p[:20]
    # two filaments: a project with one object only uses tool 0, so this checks the settings load for four tools
    q2 = dict(q, filaments="|".join([pla, pla]), supports="1")
    st, b = call(base, "/slice?" + urllib.parse.urlencode(q2), stl)
    print("two filaments:", st, b[:400].decode(errors="replace"))
    assert st == 200, b
    st, b = call(base, "/slice?" + urllib.parse.urlencode(dict(q, machine="nope")), stl)
    assert st == 400, b
    st, b = call(base, "/slice?" + urllib.parse.urlencode(dict(q, name="x.exe")), stl)
    assert st == 400, b
    print("live: ok")


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "unit"
    unit() if arg == "unit" else live(arg.rstrip("/"))
