"""Home Mind Slicer, end to end against the real app image (CI builds it and runs it on port 8100).

  python tests/test_slicer_app.py http://127.0.0.1:8100     the live service (CI)
  python tests/test_slicer_app.py unit                       G-code reading only (no image needed)
  python tests/test_slicer_app.py gui http://127.0.0.1:6080  the full window's noVNC page and its ingress-only socket
"""
import base64
import io
import json
import socket
import zipfile
import os
import re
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


def cube_mesh(size, ox=0.0):
    s = size
    v = [(0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0), (0, 0, s), (s, 0, s), (s, s, s), (0, s, s)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
             (3, 0, 4), (3, 4, 7)]
    vs = "".join(f'<vertex x="{x + ox}" y="{y}" z="{z}"/>' for x, y, z in v)
    ts = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces)
    return f"<mesh><vertices>{vs}</vertices><triangles>{ts}</triangles></mesh>"


CT = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
RELS = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        '</Relationships>')


def two_colour_3mf(style):
    """Two 15 mm cubes, the first on filament 1 and the second on filament 2, as a slicer project would save them.
    style "bambu": Bambu Studio / OrcaSlicer's Metadata/model_settings.config; "prusa": PrusaSlicer's Slic3r_PE_model.config."""
    app = {"bambu": "BambuStudio-01.10.00.89", "orca": "OrcaSlicer-02.05.03", "prusa": "PrusaSlicer-2.8.1"}[style]
    meta = f'<metadata name="Application">{app}</metadata>'
    if style != "prusa":
        meta += '<metadata name="BambuStudio:3mfVersion">1</metadata>'
    model = ('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
             'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
             'xmlns:slic3rpe="http://schemas.slic3r.org/3mf/2017/06">' + meta + '<resources>'
             f'<object id="1" type="model" name="red">{cube_mesh(15)}</object>'
             f'<object id="2" type="model" name="blue">{cube_mesh(15)}</object></resources><build>'
             '<item objectid="1" transform="1 0 0 0 1 0 0 0 1 85 100 0" printable="1"/>'
             '<item objectid="2" transform="1 0 0 0 1 0 0 0 1 120 100 0" printable="1"/></build></model>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("3D/3dmodel.model", model)
        if style == "prusa":
            objs = "".join(f'<object id="{i}" instances_count="1"><metadata type="object" key="name" value="{n}"/>'
                           f'<metadata type="object" key="extruder" value="{i}"/><volume firstid="0" lastid="11">'
                           f'<metadata type="volume" key="extruder" value="{i}"/></volume></object>'
                           for i, n in ((1, "red"), (2, "blue")))
            z.writestr("Metadata/Slic3r_PE_model.config", f'<?xml version="1.0" encoding="UTF-8"?><config>{objs}</config>')
        else:
            objs = "".join(f'<object id="{i}"><metadata key="name" value="{n}"/><metadata key="extruder" value="{i}"/>'
                           f'<part id="{i}" subtype="normal_part"><metadata key="name" value="{n}"/>'
                           f'<metadata key="extruder" value="{i}"/></part></object>' for i, n in ((1, "red"), (2, "blue")))
            plate = ('<plate><metadata key="plater_id" value="1"/><metadata key="plater_name" value=""/>'
                     + "".join(f'<model_instance><metadata key="object_id" value="{i}"/><metadata key="instance_id" value="0"/>'
                               f'<metadata key="identify_id" value="{100 + i}"/></model_instance>' for i in (1, 2)) + '</plate>')
            z.writestr("Metadata/model_settings.config", f'<?xml version="1.0" encoding="UTF-8"?><config>{objs}{plate}</config>')
    return buf.getvalue()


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
    d = tempfile.mkdtemp()
    slicer.FILES = d
    assert slicer.save_model("../part.3mf", b"PK")["saved"] == "part.3mf" and os.path.exists(os.path.join(d, "models", "part.3mf"))
    try:
        slicer.save_model("run.sh", b"x")
        raise AssertionError("saved a non-model file")
    except ValueError:
        pass
    os.makedirs(os.path.join(d, "prints"))
    with open(os.path.join(d, "prints", "two colour.gcode"), "w") as f:
        f.write("G1")
    fl = slicer.files()
    assert [x["name"] for x in fl["models"]] == ["part.3mf"] and [x["name"] for x in fl["prints"]] == ["two colour.gcode"], fl
    assert slicer.print_file("two colour.gcode") and not slicer.print_file("../models/part.3mf")
    # the plate page's extra settings: only known keys and values go to the command line
    assert slicer.parse_set("layer_height:0.16, wall_loops:3,sparse_infill_pattern:gyroid") == \
        [("layer_height", "0.16"), ("wall_loops", "3"), ("sparse_infill_pattern", "gyroid")]
    assert slicer.parse_set("") == [] and slicer.parse_set("top_shell_layers:5.0") == [("top_shell_layers", "5")]
    for bad in ("post_process:rm -rf", "wall_loops:2.5", "layer_height:9", "brim_type:--load x", "wall_loops"):
        try:
            slicer.parse_set(bad)
            raise AssertionError(f"took {bad!r}")
        except ValueError:
            pass
    # each filament's colour, so OrcaSlicer keeps the prime tower: two heads with one colour are told apart
    assert slicer.parse_colours("E53935,#000000", 2) == ["#E53935", "#000000"]
    assert slicer.parse_colours("ffffff,FFFFFF,ffffff", 3) == ["#FFFFFF", "#FFFFFE", "#FFFFFD"]
    assert slicer.parse_colours("000000,000000", 2) == ["#000000", "#000001"]
    assert slicer.parse_colours("", 2) == [] and slicer.parse_colours("111111,222222,333333", 2) == ["#111111", "#222222"]
    for bad in ("red", "#12345", "123456;--x"):
        try:
            slicer.parse_colours(bad, 2)
            raise AssertionError(f"took {bad!r}")
        except ValueError:
            pass
    assert not slicer.print_file("part.3mf") and not slicer.print_file("")
    assert slicer.model_file("part.3mf") and not slicer.model_file("../part.3mf") and not slicer.model_file("gone.stl")
    real_index = slicer.index
    slicer.index = lambda: {"base": {"data": {"printable_area": ["0x0", "250x0", "250x250", "0x250"], "printable_height": "250"}},
                            "C5P": {"data": {"inherits": "base"}}, "bare": {"data": {}}}
    assert slicer.bed_of("C5P") == ([0, 0, 250, 250], 250), slicer.bed_of("C5P")
    assert slicer.bed_of("bare") == (None, None)
    slicer.index = real_index
    # the full window's first settings: the Creator 5 Pro chosen, no setup wizard
    slicer.profiles = lambda model: {"machines": [
        {"name": "Flashforge Creator 5 Pro 0.4 nozzle", "nozzle": 0.4, "default_process": "0.20mm Standard @FF C5", "extruders": 4,
         "filaments": [{"name": "Flashforge PLA Basic @FF C5P"}, {"name": "Flashforge PETG Basic @FF C5P"}]},
        {"name": "Flashforge Creator 5 Pro 0.6 nozzle", "nozzle": 0.6, "default_process": "0.30mm Standard @FF C5 0.6",
         "filaments": [{"name": "Flashforge PLA Basic @FF C5P 0.6"}]}]}
    home = tempfile.mkdtemp()
    conf = slicer.seed_gui(home)
    with open(conf) as f:
        c = json.load(f)
    assert c["firstguide"]["finish"] is True and c["app"]["default_page"] == "1", c
    assert c["models"][0]["model"] == "Flashforge Creator 5 Pro" and c["models"][0]["nozzle_diameter"] == "0.4;0.6", c
    assert c["presets"]["machine"] == "Flashforge Creator 5 Pro 0.4 nozzle" and c["presets"]["filaments"] == ["Flashforge PLA Basic @FF C5P"], c
    assert len(c["filaments"]) == 3, c
    op = c["orca_presets"][0]
    assert op["filament"] == op["filament_03"] == "Flashforge PLA Basic @FF C5P" and len(op["filament_colors"].split(",")) == 4, op
    assert slicer.seed_gui(home) is None   # never over the window's own settings
    for st in ("bambu", "orca", "prusa"):
        with zipfile.ZipFile(io.BytesIO(two_colour_3mf(st))) as z:
            assert "3D/3dmodel.model" in z.namelist()
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind_slicer", "gui"))
    import screen
    assert screen.fit(412.9, 915) == (640, 914)
    assert screen.fit("824", "1700") == (824, 1700)
    assert screen.fit(99999, 1) == (2560, 480)
    # the plate's picture into the G-code (0.5.0): PNG read and write, fitted to the printer's size, in the header
    w, h = 64, 48
    px = bytearray(w * h * 4)
    for y in range(10, 38):
        for x in range(20, 44):
            px[(y * w + x) * 4:(y * w + x) * 4 + 4] = bytes((224, 110, 70, 255))
    big = slicer.png_write(w, h, bytes(px))
    assert slicer.png_read(big) == (w, h, bytes(px))
    import zlib as _z
    rgb = bytes((10, 20, 30)) * 3
    filtered = b"".join(bytes([f]) + bytes(9) if f else bytes([0]) + rgb for f in (0, 2, 2))   # Up filter rows of zero = copy
    chunk = lambda t, b_: __import__("struct").pack(">I", len(b_)) + t + b_ + __import__("struct").pack(">I", _z.crc32(t + b_) & 0xFFFFFFFF)
    rgbpng = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", __import__("struct").pack(">IIBBBBB", 3, 3, 8, 2, 0, 0, 0))
              + chunk(b"IDAT", _z.compress(filtered)) + chunk(b"IEND", b""))
    rw, rh, rpx = slicer.png_read(rgbpng)
    assert (rw, rh) == (3, 3) and rpx[:4] == bytes((10, 20, 30, 255)) and rpx[-4:] == bytes((10, 20, 30, 255)), rpx
    fit = slicer.fit_picture(w, h, bytes(px), 140, 110)
    assert len(fit) == 140 * 110 * 4
    cols = [x for x in range(140) if fit[(55 * 140 + x) * 4 + 3]]
    rows = [y for y in range(110) if fit[(y * 140 + 70) * 4 + 3]]
    assert rows[0] <= 3 and rows[-1] >= 106 and 20 < cols[0] < 30 and 110 < cols[-1] < 120, (rows[0], rows[-1], cols[0], cols[-1])
    assert fit[(55 * 140 + 70) * 4:(55 * 140 + 70) * 4 + 3] == bytes((224, 110, 70)) and fit[3] == 0
    with tempfile.NamedTemporaryFile("w", suffix=".gcode", delete=False) as f:
        f.write("; estimated printing time (normal mode) = 1m\n; HEADER_BLOCK_START\n; total layer number: 5\n"
                "; HEADER_BLOCK_END\n\nG28\nG1 X1 E1\n")
    assert slicer.add_thumbnails(f.name, big, [(140, 110), (32, 32)])
    g2 = open(f.name).read()
    assert g2.index("; HEADER_BLOCK_END") < g2.index("; thumbnail begin 140x110 ") < g2.index("G28"), g2[:400]
    assert "; thumbnail begin 32x32 " in g2 and g2.endswith("G28\nG1 X1 E1\n")
    assert not slicer.add_thumbnails(f.name, big, [(140, 110)])     # never twice
    info, pic = slicer.read_gcode(f.name)
    assert info["layers"] == 5 and slicer.png_read(pic)[:2] == (140, 110)
    jobs = tempfile.mkdtemp()
    old_jobs, slicer.JOBS = slicer.JOBS, jobs
    for jid, gname, thumb, age in (("a" * 32, "3dbenchy.gcode", True, 100), ("b" * 32, "3dbenchy.gcode", True, 10),
                                   ("c" * 32, "3dbenchy.gcode", False, 1), ("d" * 32, "cube.gcode", True, 5)):
        d = os.path.join(jobs, jid)
        os.makedirs(d)
        with open(os.path.join(d, "job.json"), "w") as jf:
            json.dump({"id": jid, "gcode_name": gname}, jf)
        if thumb:
            open(os.path.join(d, "thumb.png"), "wb").write(slicer.png_write(1, 1, bytes(4)))
        os.utime(os.path.join(d, "job.json"), (time.time() - age, time.time() - age))
    assert slicer.picture_for("3dbenchy.gcode") == os.path.join(jobs, "b" * 32, "thumb.png")   # newest one with a picture
    assert slicer.picture_for("3DBenchy.GCODE") and slicer.picture_for("nothing.gcode") is None and slicer.picture_for("") is None
    slicer.JOBS = old_jobs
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
    print("0.4 bed:", m04.get("bed"), "height:", m04.get("height"))
    assert m04.get("bed") and m04["bed"][2] - m04["bed"][0] > 100, m04.get("bed")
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
    # the plate's picture: drawn on the slicer's own virtual screen, and written into the G-code for the printer's
    # screen at the Creator profile's 140x110 (0.5.0)
    assert job["thumb"], job
    st, p = call(base, f"/job/{job['id']}/thumb.png")
    assert st == 200 and p.startswith(b"\x89PNG"), p[:20]
    st, p2 = call(base, "/picture?name=" + urllib.parse.quote(job["gcode_name"]))
    assert st == 200 and p2 == p, (st, p2[:40])     # the printer card finds it by the file's name
    assert call(base, "/picture?name=nothing.gcode")[0] == 404
    import re as _re
    m = _re.search(r"^; thumbnail begin 140x110 (\d+)$", g.decode(errors="replace"), _re.M)
    assert m and g.decode(errors="replace").index("; HEADER_BLOCK_END") < m.start(), "no 140x110 picture in the G-code's header"
    print("G-code picture: 140x110,", m.group(1), "characters of base64")
    # two filaments: a project with one object only uses tool 0, so this checks the settings load for four tools
    q2 = dict(q, filaments="|".join([pla, pla]), supports="1")
    st, b = call(base, "/slice?" + urllib.parse.urlencode(q2), stl)
    print("two filaments:", st, b[:400].decode(errors="replace"))
    assert st == 200, b
    # the plate page's extra settings reach the slicer: they're in the G-code's own list of settings
    extra = {"layer_height": "0.16", "wall_loops": "3", "top_shell_layers": "6", "bottom_shell_layers": "4",
             "sparse_infill_pattern": "gyroid", "brim_type": "outer_only", "seam_position": "back"}
    pv = m04.get("process_values", {}).get(m04["default_process"], {})
    print("default quality's values:", pv)
    assert pv.get("layer_height") and pv.get("wall_loops"), pv
    st, b = call(base, "/slice?" + urllib.parse.urlencode(dict(q, set=",".join(f"{k}:{v}" for k, v in extra.items()))), stl)
    print("extra settings:", st, b[:300].decode(errors="replace"))
    assert st == 200, b
    st, g = call(base, f"/job/{json.loads(b)['id']}/gcode")
    text = g.decode(errors="replace")
    for k, v in extra.items():
        got = re.search(rf"^; {k} = (.*)$", text, re.M)
        print(f"  {k}: asked {v}, G-code says {got.group(1) if got else None}")
        assert got and got.group(1).strip() == v, (k, v, got and got.group(1))
    st, b = call(base, "/slice?" + urllib.parse.urlencode(dict(q, set="post_process:x")), stl)
    assert st == 400, b
    st, b = call(base, "/slice?" + urllib.parse.urlencode(dict(q, machine="nope")), stl)
    assert st == 400, b
    st, b = call(base, "/slice?" + urllib.parse.urlencode(dict(q, name="x.exe")), stl)
    assert st == 400, b
    # multicolour: a 3MF whose two objects are on filaments 1 and 2 keeps them apart
    q3 = dict(q, filaments="|".join([pla, pla]))
    worked = []
    for st in ("orca", "bambu", "prusa"):
        q3["name"] = f"two colour {st}.3mf"
        t = time.time()
        code, b = call(base, "/slice?" + urllib.parse.urlencode(q3), two_colour_3mf(st))
        j = json.loads(b) if b[:1] == b"{" else {}
        print(f"two-colour 3MF ({st}, {time.time() - t:.0f}s):", code, {k: j.get(k) for k in ("tools", "filament_g", "total_g", "error")})
        if code == 200 and j.get("tools") == [0, 1] and all((g or 0) > 0 for g in (j.get("filament_g") or [])[:2]):
            worked.append(st)
    print("two-colour 3MF styles that kept both filaments:", worked)
    assert worked, "no two-colour 3MF kept its second filament"
    st, fl = call(base, "/files")
    print("files:", fl.decode())
    st, b = call(base, "/files/model?name=" + urllib.parse.quote("../cube.stl"), stl)
    assert st == 200 and json.loads(b)["saved"] == "cube.stl", b
    st, b = call(base, "/files/model/cube.stl")
    assert st == 200 and b == stl, (st, len(b))
    st, b = call(base, "/files/model/" + urllib.parse.quote("nope.stl"))
    assert st == 404, b
    st, b = call(base, "/files/print/" + urllib.parse.quote("../../etc/passwd"))
    assert st == 404, b
    st, b = call(base, "/gui")
    print("gui:", b.decode())
    assert st == 200 and json.loads(b)["on"] is True, b
    # the Bambu Lab A1: its own profiles and bed, a plain slice, and two filaments through its AMS lite
    st, b = call(base, "/profiles?" + urllib.parse.urlencode({"model": "Bambu Lab A1"}))
    a1 = json.loads(b)
    print("A1 machines:", [m["name"] for m in a1.get("machines", [])])
    a04 = next((m for m in a1.get("machines", []) if m["name"] == "Bambu Lab A1 0.4 nozzle"), None)
    assert st == 200 and a04, a1
    print("A1 0.4 bed:", a04.get("bed"), "height:", a04.get("height"), "default:", a04["default_process"],
          "filaments:", [f["name"] for f in a04["filaments"]][:6])
    assert a04.get("bed") and 250 <= a04["bed"][2] - a04["bed"][0] <= 260, a04.get("bed")
    apla = next(f["name"] for f in a04["filaments"] if f["name"].startswith("Bambu PLA Basic"))
    qa = {"name": "cube.stl", "machine": a04["name"], "process": a04["default_process"], "filaments": apla}
    t = time.time()
    st, b = call(base, "/slice?" + urllib.parse.urlencode(qa), stl)
    print(f"A1 slice ({time.time() - t:.0f}s):", st, b[:400].decode(errors="replace"))
    assert st == 200 and (json.loads(b).get("total_g") or 0) > 1, b
    qa2 = dict(qa, name="two colour orca.3mf", filaments="|".join([apla, apla]))
    t = time.time()
    st, b = call(base, "/slice?" + urllib.parse.urlencode(qa2), two_colour_3mf("orca"))
    j = json.loads(b) if b[:1] == b"{" else {}
    print(f"A1 two-colour 3MF ({time.time() - t:.0f}s):", st, {k: j.get(k) for k in ("tools", "filament_g", "total_g", "error")})
    assert st == 200 and j.get("tools") == [0, 1], b[:400]
    print("live: ok")


def ws_handshake(host, port, ingress):
    """A websocket upgrade to /websockify, the way noVNC opens it; with ingress, as Home Assistant's proxy forwards it."""
    s = socket.create_connection((host, port), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    extra = "X-Ingress-Path: /api/hassio_ingress/abc123\r\n" if ingress else ""
    s.sendall((f"GET /websockify HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: binary\r\n{extra}\r\n").encode())
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = s.recv(4096)
        if not chunk:
            break
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    status = int(head.split(b" ")[1]) if head.startswith(b"HTTP/") else 0
    payload = rest
    if status == 101:
        s.settimeout(10)
        while len(payload) < 14:
            chunk = s.recv(4096)
            if not chunk:
                break
            payload += chunk
    s.close()
    return status, head.decode(errors="replace"), payload


def gui(base):
    u = urllib.parse.urlparse(base)
    for _ in range(60):
        try:
            st, b = call(base, "/", timeout=5)
            if st == 200:
                break
        except OSError:
            pass
        time.sleep(2)
    assert b"vnc.html" in b and b"websockify" in b, b[:500]
    st, b = call(base, "/vnc.html", timeout=5)
    assert st == 200 and b"noVNC" in b, (st, b[:200])
    status, head, payload = ws_handshake(u.hostname, u.port, ingress=False)
    print("socket without ingress:", status)
    assert status != 101, head
    status, head, payload = ws_handshake(u.hostname, u.port, ingress=True)
    print("socket through ingress:", status, payload[:20])
    assert status == 101, head
    # the first websocket frame carries the VNC server's greeting
    assert b"RFB 003." in payload, payload[:40]
    st, b = call(base, "/phone.html", timeout=5)
    assert st == 200 and b"core/rfb.js" in b, (st, b[:200])
    # /screen sizes the virtual screen, only through ingress
    assert screen(base, "POST", "?w=824&h=1700", ingress=False)[0] == 403
    st, size = screen(base, "POST", "?w=824&h=1700")
    print("screen for a phone:", st, size)
    assert st == 200 and size == {"w": 824, "h": 1700}, size
    st, size = screen(base, "GET", "")
    assert st == 200 and size == {"w": 824, "h": 1700}, size
    assert screen(base, "POST", "?w=x&h=1")[0] == 400
    st, size = screen(base, "POST", "?w=99999&h=1")
    assert st == 200 and size == {"w": 2560, "h": 480}, size
    st, size = screen(base, "POST", "?w=1920&h=1080")
    assert st == 200 and size == {"w": 1920, "h": 1080}, size
    print("gui: ok")


def screen(base, method, query, ingress=True):
    headers = {"X-Ingress-Path": "/api/hassio_ingress/test/"} if ingress else {}
    req = urllib.request.Request(base + "/screen" + query, method=method, headers=headers,
                                 data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "unit"
    if arg == "unit":
        unit()
    elif arg == "gui":
        gui(sys.argv[2].rstrip("/"))
    else:
        live(arg.rstrip("/"))
