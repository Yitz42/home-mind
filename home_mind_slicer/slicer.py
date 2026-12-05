"""Home Mind Slicer: OrcaSlicer's command line behind a small HTTP service, for Home Mind's Print tab.

  GET  /health                      {"ok": true, "orca": "2.5.3", "busy": false}
  GET  /profiles?model=<printer>    the printer's nozzles, and for each nozzle its qualities and filaments
  POST /slice?name=&machine=&process=&filaments=a|b&supports=0&infill=&orient=0&project=0&set=key:value,…
       body = the model file (STL, 3MF, OBJ, STEP). Slices plate 1 and answers with the job: print time, filament
       per tool, layers, the tools it uses, the filament types and colours, warnings, and whether it has a picture.
  GET  /job/<id>/gcode              the sliced G-code
  GET  /job/<id>/thumb.png          the slicer's picture of the plate (also written into the G-code's header, at the
                                    size the printer's profile asks for, so the printer's screen shows it)
  GET  /files                       the shared slicer folder: models waiting to be opened in the full window, and the
                                    G-code the full window exported (newest first)
  POST /files/model?name=           body = a model file; saves it into the folder's models/ for the full window
  GET  /files/print/<name>          an exported G-code from the folder's prints/
  GET  /files/model/<name>          a model from the folder's models/ (for Home Mind's plate page)
  GET  /gui                         whether the full OrcaSlicer window is on (option full_window) and running

Only Home Mind calls it, on the internal network (no port is published). One slice runs at a time. Jobs older than
keep_hours are deleted. Standard library only.
"""
import base64
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import uuid
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

OPTIONS = os.environ.get("OPTIONS", "/data/options.json")
JOBS = os.environ.get("JOBS_DIR", "/data/jobs")
ORCA = os.environ.get("ORCA_DIR", "/opt/orca")
PORT = int(os.environ.get("PORT", "8100"))
MODEL_TYPES = (".stl", ".3mf", ".obj", ".step", ".stp", ".amf")
MAX_UPLOAD = 200 * 1024 * 1024
LOCK = threading.Lock()
ID_RE = re.compile(r"^[0-9a-f]{32}$")
FILES = os.environ.get("FILES_DIR", "/share/slicer")   # shared with the full window (see gui.sh)
PRINT_TYPES = (".gcode",)


def options():
    try:
        with open(OPTIONS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def orca_version():
    try:
        with open(os.path.join(ORCA, "VERSION")) as f:
            return f.read().strip()
    except OSError:
        return "unknown"


def orca_cmd():
    """The slicer program and the library path it runs with (found when the image was built)."""
    try:
        with open(os.path.join(ORCA, "BIN")) as f:
            binary = f.read().strip()
        with open(os.path.join(ORCA, "LIBS")) as f:
            libs = f.read().strip()
    except OSError:
        binary, libs = os.path.join(ORCA, "AppRun"), ""
    return binary, libs


# --- profiles -----------------------------------------------------------------------------------------------------

_INDEX = {}
_INDEX_LOCK = threading.Lock()


UNPACKED = os.environ.get("PROFILES_DIR", "/opt/orca-profiles")   # this version's profile JSON (see the Dockerfile)


def profiles_root():
    """OrcaSlicer's own profiles folder (vendor folders, or since 2.5 one packed .opc file per vendor)."""
    for c in (os.path.join(ORCA, "resources", "profiles"), os.path.join(ORCA, "usr", "share", "OrcaSlicer", "profiles")):
        if os.path.isdir(c):
            return c
    hits = glob.glob(os.path.join(ORCA, "**", "profiles", "Flashforge*"), recursive=True)
    return os.path.dirname(hits[0]) if hits else os.path.join(ORCA, "resources", "profiles")


def profile_dirs():
    """Where the profile JSON files are. Since 2.5 the release packs each vendor's profiles into one .opc file, so the
    image also checks out the same version's profile JSON from OrcaSlicer's own repository into PROFILES_DIR."""
    dirs = [d for d in (UNPACKED, profiles_root()) if os.path.isdir(d)]
    return dirs


def index():
    """name -> (path, vendor) for every machine, process and filament profile in every vendor folder."""
    with _INDEX_LOCK:
        if _INDEX:
            return _INDEX
        for root in profile_dirs():
            for path in sorted(glob.glob(os.path.join(root, "*", "**", "*.json"), recursive=True)):
                folder = os.path.relpath(path, root).split(os.sep)
                kind = next((k for k in ("machine", "process", "filament") if k in folder[1:-1]), None)
                try:
                    with open(path, encoding="utf-8") as f:
                        d = json.load(f)
                except (OSError, ValueError):
                    continue
                if not isinstance(d, dict):
                    continue
                t = d.get("type") or kind
                name = d.get("name")
                if t in ("machine", "process", "filament") and name and name not in _INDEX:
                    _INDEX[name] = {"path": path, "type": t, "data": d}
        return _INDEX


def value(name, key, depth=0):
    """A profile's setting, following inherits like the slicer does."""
    p = index().get(name)
    if not p or depth > 12:
        return None
    d = p["data"]
    if key in d:
        return d[key]
    return value(d["inherits"], key, depth + 1) if d.get("inherits") else None


def first(v):
    return v[0] if isinstance(v, list) and v else v


def bed_of(machine):
    """The printable area as [x0, y0, x1, y1] in mm (from printable_area, e.g. ["0x0", "220x0", "220x220", "0x220"]),
    and the printable height."""
    pts = []
    for p in value(machine, "printable_area") or []:
        try:
            x, y = str(p).split("x")
            pts.append((float(x), float(y)))
        except ValueError:
            pass
    try:
        h = float(first(value(machine, "printable_height")))
    except (TypeError, ValueError):
        h = None
    if not pts:
        return None, h
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)], h


def nozzle_of(machine):
    v = first(value(machine, "nozzle_diameter"))
    try:
        return float(v)
    except (TypeError, ValueError):
        m = re.search(r"(\d+(?:\.\d+)?)\s*nozzle", machine, re.I)
        return float(m.group(1)) if m else None


# Print settings the phone's plate page can change on top of the quality profile: key -> the values it takes (a list),
# or (low, high, whole numbers only) for a number. Each goes to OrcaSlicer's command line as --key-with-dashes=value.
SETTABLE = {
    "layer_height": (0.04, 0.6, False),
    "wall_loops": (0, 20, True),
    "top_shell_layers": (0, 50, True),
    "bottom_shell_layers": (0, 50, True),
    "sparse_infill_pattern": ["zig-zag", "grid", "triangles", "cubic", "gyroid", "honeycomb", "lightning"],
    "support_type": ["normal(auto)", "tree(auto)"],
    "brim_type": ["auto_brim", "outer_only", "brim_ears", "no_brim"],
    "seam_position": ["aligned", "nearest", "back", "random"],
    "enable_prime_tower": ["0", "1"],
}


def parse_set(text):
    """'layer_height:0.16,wall_loops:3' -> [(key, value)], refusing anything not in SETTABLE."""
    out = []
    for part in [x for x in (text or "").split(",") if x.strip()]:
        key, _, val = part.partition(":")
        key, val = key.strip(), val.strip()
        rule = SETTABLE.get(key)
        if rule is None:
            raise ValueError(f"the plate can't change {key!r}")
        if isinstance(rule, list):
            if val not in rule:
                raise ValueError(f"{key} can't be {val!r}")
        else:
            lo, hi, whole = rule
            try:
                num = float(val)
            except ValueError:
                raise ValueError(f"{key} needs a number")
            if not lo <= num <= hi or (whole and num != int(num)):
                raise ValueError(f"{key} must be {'a whole number ' if whole else ''}from {lo:g} to {hi:g}")
            val = str(int(num)) if whole else f"{num:g}"
        out.append((key, val))
    return out


def parse_colours(text, count):
    """'E53935,000000' -> ['#E53935', '#000000'], one per filament, no two alike.

    OrcaSlicer's command line reads a 3MF like the plate's as one of its own projects, and when every filament is the
    same preset (PLA Basic in each head) it decides they are all one filament and turns the prime tower off, unless the
    colours it is given differ. So the plate sends each head's colour, and two heads that hold the same colour are
    told apart by one step of blue, which no print can show."""
    out = []
    for part in [x.strip().lstrip("#") for x in (text or "").split(",") if x.strip()][:count]:
        if not re.fullmatch(r"[0-9A-Fa-f]{6}", part):
            raise ValueError(f"{part!r} isn't a colour")
        rgb = int(part, 16)
        while f"#{rgb:06X}" in out:
            rgb = rgb - 1 if rgb & 0xFF else rgb + 1
        out.append(f"#{rgb:06X}")
    return out


def process_values(process):
    """What a quality profile sets for each SETTABLE key, as text ('15%' for infill)."""
    out = {k: first(value(process, k)) for k in list(SETTABLE) + ["sparse_infill_density", "enable_support"]}
    return {k: str(v) for k, v in out.items() if v not in (None, "")}


def profiles(model):
    """The machines whose printer_model is `model` (e.g. "Flashforge Creator 5 Pro"), with what fits each."""
    idx = index()
    machines = sorted(n for n, p in idx.items() if p["type"] == "machine" and p["data"].get("instantiation") == "true"
                      and (value(n, "printer_model") == model or n.startswith(model + " ")))
    out = {"model": model, "machines": []}
    for m in machines:
        fits = lambda p: m in (p["data"].get("compatible_printers") or [])
        procs = sorted(n for n, p in idx.items() if p["type"] == "process" and p["data"].get("instantiation") == "true" and fits(p))
        fils = []
        for n, p in sorted(idx.items()):
            if p["type"] == "filament" and p["data"].get("instantiation") == "true" and fits(p):
                fils.append({"name": n, "type": first(value(n, "filament_type")) or "",
                             "colour": first(value(n, "default_filament_colour")) or first(value(n, "filament_colour")) or ""})
        dflt = value(m, "default_print_profile")
        bed, height = bed_of(m)
        out["machines"].append({"name": m, "nozzle": nozzle_of(m), "extruders": len(value(m, "nozzle_diameter") or [1]),
                                "bed": bed, "height": height,
                                "processes": procs, "default_process": dflt if dflt in procs else (procs[0] if procs else None),
                                "process_values": {p: process_values(p) for p in procs},
                                "filaments": fils})
    out["machines"] = sorted((m for m in out["machines"] if m["filaments"] and m["processes"]), key=lambda x: (x["nozzle"] or 0))
    return out


# --- G-code reading -----------------------------------------------------------------------------------------------

def _dur(s):
    total = 0
    for n, u in re.findall(r"(\d+)\s*([dhms])", s or ""):
        total += int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u]
    return total or None


def _floats(s):
    out = []
    for x in re.split(r"[,;]", s or ""):
        try:
            out.append(round(float(x.strip()), 2))
        except ValueError:
            pass
    return out


def read_gcode(path):
    """Print time, filament, layers, tools and the largest PNG picture from Orca's G-code comments."""
    info = {"time_s": None, "filament_g": [], "filament_mm": [], "total_g": None, "layers": None, "tools": [],
            "filament_type": [], "filament_colour": [], "filament_settings": []}
    thumbs, cur, tools = [], None, set()
    tool_re = re.compile(r"^T(\d)\b")
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith(";"):
                s = line[1:].strip()
                if cur is not None:
                    if re.match(r"thumbnail(?:_PNG)? end", s):
                        thumbs.append(cur)
                        cur = None
                    else:
                        cur["data"].append(s)
                    continue
                m = re.match(r"thumbnail(?:_PNG)? begin (\d+)x(\d+)", s)
                if m:
                    cur = {"w": int(m.group(1)), "h": int(m.group(2)), "data": []}
                    continue
                if "=" in s or ":" in s:
                    k, _, v = s.partition("=") if "=" in s else s.partition(":")
                    k, v = k.strip().lower(), v.strip()
                    if k.startswith("estimated printing time") and "normal" in k:
                        info["time_s"] = _dur(v)
                    elif k == "model printing time" and not info["time_s"]:
                        info["time_s"] = _dur(v)
                    elif k == "total filament used [g]" or k == "total filament weight [g]":
                        info["total_g"] = (_floats(v) or [None])[0]
                    elif k == "filament used [g]":
                        info["filament_g"] = _floats(v)
                    elif k == "filament used [mm]":
                        info["filament_mm"] = _floats(v)
                    elif k in ("total layer number", "total layers count", "total_layer_count"):
                        try:
                            info["layers"] = int(float(v))
                        except ValueError:
                            pass
                    elif k == "filament_type":
                        info["filament_type"] = [x.strip() for x in v.split(";")]
                    elif k == "filament_colour":
                        info["filament_colour"] = [x.strip() for x in v.split(";")]
                    elif k == "filament_settings_id":
                        info["filament_settings"] = [x.strip().strip('"') for x in v.split(";")]
                continue
            m = tool_re.match(line)
            if m:
                tools.add(int(m.group(1)))
    g = info["filament_g"]
    used = sorted({i for i, x in enumerate(g) if x and x > 0} | ({0} if not tools and (info["total_g"] or 0) > 0 else set()) | tools)
    info["tools"] = [t for t in used if t < 16]
    if info["total_g"] is None and g:
        info["total_g"] = round(sum(g), 2)
    png = None
    if thumbs:
        best = max(thumbs, key=lambda t: t["w"] * t["h"])
        try:
            png = base64.b64decode("".join(best["data"]))
        except ValueError:
            png = None
    return info, png


# --- the plate's picture ----------------------------------------------------------------------------------------------
# OrcaSlicer draws the plate's pictures with OpenGL, and its command line only does so with a screen to draw on. So
# each slice runs on a private virtual screen (Xvfb, apart from the full window's), and the picture it puts in the
# exported 3MF is scaled to the size the printer's profile asks for ("thumbnails": "140x110/PNG" on the Creator 5) and
# written into the G-code's header in the usual "; thumbnail begin WxH len" form, which the printer's screen reads.

CLI_DISPLAY = os.environ.get("CLI_DISPLAY", ":9")
_XVFB = None
_XVFB_LOCK = threading.Lock()


def cli_display():
    """The virtual screen the command line draws its pictures on, started on first use; None without Xvfb."""
    global _XVFB
    with _XVFB_LOCK:
        if _XVFB is not None and _XVFB.poll() is None:
            return CLI_DISPLAY
        if not shutil.which("Xvfb"):
            return None
        sock = "/tmp/.X11-unix/X" + CLI_DISPLAY.lstrip(":")
        try:
            _XVFB = subprocess.Popen(["Xvfb", CLI_DISPLAY, "-screen", "0", "1024x768x24", "+extension", "GLX", "+render",
                                      "-nolisten", "tcp", "-noreset"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return None
        for _ in range(50):
            if os.path.exists(sock) or _XVFB.poll() is not None:
                break
            time.sleep(0.1)
        return CLI_DISPLAY if _XVFB.poll() is None else None


def png_read(data):
    """An 8-bit RGB or RGBA PNG (not interlaced) -> (width, height, RGBA bytes)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, head = 8, [], None
    while pos + 8 <= len(data):
        n, typ = struct.unpack(">I", data[pos:pos + 4])[0], data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if typ == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
    if not head:
        raise ValueError("no PNG header")
    w, h, depth, ctype, _, _, inter = head
    if depth != 8 or ctype not in (2, 6) or inter:
        raise ValueError("a kind of PNG this doesn't read")
    bpp = 4 if ctype == 6 else 3
    raw, stride = zlib.decompress(b"".join(idat)), w * bpp
    prev, out, i = bytearray(stride), bytearray(), 0
    for _ in range(h):
        f, line = raw[i], bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        if f == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif f == 2:
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 255
        elif f == 3:
            for x in range(stride):
                line[x] = (line[x] + ((line[x - bpp] if x >= bpp else 0) + prev[x]) // 2) & 255
        elif f == 4:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                b, c = prev[x], (prev[x - bpp] if x >= bpp else 0)
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        if bpp == 3:
            rgba = bytearray(w * 4)
            rgba[0::4], rgba[1::4], rgba[2::4], rgba[3::4] = line[0::3], line[1::3], line[2::3], b"\xff" * w
            out += rgba
        else:
            out += line
        prev = line
    return w, h, bytes(out)


def png_write(w, h, rgba):
    rows = b"".join(b"\0" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
    chunk = lambda t, b: struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def fit_picture(w, h, rgba, tw, th, pad=2):
    """The picture's drawn part (alpha > 0), scaled to fit tw x th (centred, see-through around it), averaging."""
    xs, ys = [], []
    for y in range(h):
        row = rgba[y * w * 4 + 3:(y + 1) * w * 4:4]
        if any(row):
            ys.append(y)
            xs.append(next(i for i, a in enumerate(row) if a))
            xs.append(w - 1 - next(i for i, a in enumerate(reversed(row)) if a))
    if not ys:
        x0, y0, x1, y1 = 0, 0, w - 1, h - 1
    else:
        x0, y0, x1, y1 = min(xs), ys[0], max(xs), ys[-1]
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    s = min((tw - 2 * pad) / bw, (th - 2 * pad) / bh)
    ow, oh = max(1, round(bw * s)), max(1, round(bh * s))
    ox, oy = (tw - ow) // 2, (th - oh) // 2
    out = bytearray(tw * th * 4)
    for j in range(oh):
        sy0 = y0 + int(j * bh / oh)
        sy1 = max(sy0 + 1, y0 + int((j + 1) * bh / oh))
        for i in range(ow):
            sx0 = x0 + int(i * bw / ow)
            sx1 = max(sx0 + 1, x0 + int((i + 1) * bw / ow))
            r = g = b = a = n = 0
            for yy in range(sy0, sy1):
                base = yy * w * 4
                for xx in range(sx0, sx1):
                    k = base + xx * 4
                    al = rgba[k + 3]
                    r += rgba[k] * al
                    g += rgba[k + 1] * al
                    b += rgba[k + 2] * al
                    a += al
                    n += 1
            o = ((oy + j) * tw + ox + i) * 4
            if a:
                out[o:o + 4] = bytes((r // a, g // a, b // a, a // n))
    return bytes(out)


def thumbnail_sizes(machine):
    """The PNG sizes the printer's profile asks for in the G-code ("140x110/PNG", or a list of them)."""
    v = value(machine, "thumbnails")
    text = ",".join(v) if isinstance(v, list) else str(v or "")
    fmt = str(first(value(machine, "thumbnails_format")) or "PNG").upper()
    out = []
    for m in re.finditer(r"(\d+)\s*x\s*(\d+)(?:\s*/\s*(\w+))?", text):
        if (m.group(3) or fmt).upper() == "PNG" and 0 < int(m.group(1)) <= 512 and 0 < int(m.group(2)) <= 512:
            out.append((int(m.group(1)), int(m.group(2))))
    return out[:3]


def plate_picture(three_mf):
    """The plate's picture from the slicer's exported 3MF (PNG bytes), or None."""
    try:
        with zipfile.ZipFile(three_mf) as z:
            names = z.namelist()
            for want in ("Metadata/plate_1.png", "Metadata/plate_no_light_1.png"):
                if want in names:
                    return z.read(want)
    except (OSError, zipfile.BadZipFile):
        pass
    return None


def add_thumbnails(gcode, png, sizes):
    """Write the picture into the G-code's header at each size, unless the slicer already put one there."""
    with open(gcode, "r", encoding="utf-8", errors="replace") as f:
        head = f.read(65536)
    if re.search(r"^;\s*thumbnail(?:_PNG)? begin", head, re.M):
        return False
    w, h, rgba = png_read(png)
    block = ["\n; THUMBNAIL_BLOCK_START\n"]
    for tw, th in sizes:
        b64 = base64.b64encode(png_write(tw, th, fit_picture(w, h, rgba, tw, th))).decode()
        block.append(f";\n; thumbnail begin {tw}x{th} {len(b64)}\n")
        block += [f"; {b64[i:i + 78]}\n" for i in range(0, len(b64), 78)]
        block.append("; thumbnail end\n;\n")
    block.append("; THUMBNAIL_BLOCK_END\n\n")
    tmp = gcode + ".tmp"
    done = False
    with open(gcode, "r", encoding="utf-8", errors="replace", newline="") as src, open(tmp, "w", encoding="utf-8", newline="") as dst:
        for line in src:
            dst.write(line)
            if not done and line.strip() == "; HEADER_BLOCK_END":
                dst.write("".join(block))
                done = True
    if not done:   # no header block: put it first
        with open(tmp, "r", encoding="utf-8", newline="") as src, open(gcode + ".tmp2", "w", encoding="utf-8", newline="") as dst:
            dst.write("".join(block).lstrip("\n"))
            shutil.copyfileobj(src, dst)
        os.replace(gcode + ".tmp2", tmp)
    os.replace(tmp, gcode)
    return True


# --- slicing --------------------------------------------------------------------------------------------------------

def _safe_name(name):
    base = os.path.basename(name or "model.stl")
    base = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .") or "model.stl"
    return base[:80]


def slice_model(body, q):
    name = _safe_name(q.get("name", "model.stl"))
    ext = os.path.splitext(name)[1].lower()
    if ext not in MODEL_TYPES:
        raise ValueError(f"the slicer takes {', '.join(MODEL_TYPES)} files, not {ext or 'this kind of file'}")
    project = q.get("project") == "1" and ext == ".3mf"
    idx = index()
    machine, process = q.get("machine", ""), q.get("process", "")
    fils = [x for x in (q.get("filaments") or "").split("|") if x]
    extra = parse_set(q.get("set", ""))
    colours = parse_colours(q.get("colours", ""), len(fils))
    if not project:
        if idx.get(machine, {}).get("type") != "machine":
            raise ValueError(f"unknown printer profile {machine!r}")
        if idx.get(process, {}).get("type") != "process":
            raise ValueError(f"unknown quality profile {process!r}")
        if not fils:
            raise ValueError("pick at least one filament")
        for fl in fils:
            if idx.get(fl, {}).get("type") != "filament":
                raise ValueError(f"unknown filament profile {fl!r}")
    jid = uuid.uuid4().hex
    jdir = os.path.join(JOBS, jid)
    out = os.path.join(jdir, "out")
    os.makedirs(out, exist_ok=True)
    model = os.path.join(jdir, name)
    with open(model, "wb") as f:
        f.write(body)
    binary, libs = orca_cmd()
    # --export-3mf takes a name inside --outputdir (a full path ends up under the folder again and isn't written)
    cmd = [binary, "--slice", "1", "--outputdir", out, "--export-3mf", "sliced.3mf"]
    if not project:
        cmd += ["--load-settings", f"{idx[machine]['path']};{idx[process]['path']}",
                "--load-filaments", ";".join(idx[fl]["path"] for fl in fils)]
        if ext != ".3mf":
            cmd += ["--arrange", "1"]
        if q.get("orient") == "1":
            cmd += ["--orient", "1"]
        if q.get("supports") in ("0", "1"):
            cmd += [f"--enable-support={q['supports']}"]
        infill = q.get("infill", "")
        if re.fullmatch(r"\d{1,3}", infill or "") and 0 <= int(infill) <= 100:
            cmd += [f"--sparse-infill-density={int(infill)}%"]
        cmd += [f"--{k.replace('_', '-')}={v}" for k, v in extra]
        if len(colours) == len(fils):
            cmd += ["--filament-colour=" + ";".join(colours)]
    if ext == ".3mf":
        cmd += ["--allow-newer-file"]   # a bool: a value after it would be read as an input file
    cmd += [model]
    env = dict(os.environ, HOME=os.environ.get("HOME", "/data/home"))
    if libs:
        env["LD_LIBRARY_PATH"] = libs + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    os.makedirs(env["HOME"], exist_ok=True)
    disp = cli_display()      # a screen to draw the plate's picture on; without one the slice has no picture
    if disp:
        env["DISPLAY"] = disp
    else:
        env.pop("DISPLAY", None)
    limit = int(options().get("max_minutes", 20)) * 60
    started = time.time()
    try:
        r = subprocess.run(cmd, cwd=jdir, env=env, capture_output=True, text=True, timeout=limit)
        code, log = r.returncode, (r.stdout or "")[-4000:] + (r.stderr or "")[-4000:]
    except subprocess.TimeoutExpired:
        code, log = -1, f"stopped after {limit // 60} minutes"
    result = {}
    try:
        with open(os.path.join(out, "result.json")) as f:
            result = json.load(f)
    except (OSError, ValueError):
        pass
    gcode = _find_gcode(out)
    if not gcode:
        err = result.get("error_string") or _last_error(log) or f"the slicer stopped (code {code})"
        with open(os.path.join(jdir, "error.log"), "w") as f:
            f.write(" ".join(cmd) + "\n\n" + log)
        raise RuntimeError(err)
    final = os.path.join(jdir, "plate.gcode")
    shutil.move(gcode, final)
    picture = plate_picture(os.path.join(out, "sliced.3mf"))
    if picture and not project:
        try:
            add_thumbnails(final, picture, thumbnail_sizes(machine))
        except (ValueError, OSError, zlib.error) as e:
            print(f"Home Mind Slicer: no picture in the G-code ({e})", flush=True)
    info, png = read_gcode(final)
    png = picture or png      # the slicer's full-size picture for Home Mind; the G-code's small one otherwise
    if png:
        with open(os.path.join(jdir, "thumb.png"), "wb") as f:
            f.write(png)
    stem = os.path.splitext(name)[0]
    meta = dict(info, id=jid, name=name, gcode_name=f"{stem}.gcode", machine=machine, process=process, settings=dict(extra),
                filaments=fils, project=project, seconds=round(time.time() - started, 1), thumb=bool(png),
                bytes=os.path.getsize(final),
                warnings=[w.get("msg") if isinstance(w, dict) else str(w) for w in (result.get("warnings") or [])][:10])
    with open(os.path.join(jdir, "job.json"), "w") as f:
        json.dump(meta, f)
    try:
        os.remove(model)
    except OSError:
        pass
    shutil.rmtree(out, ignore_errors=True)
    return meta


def _find_gcode(out):
    hits = sorted(glob.glob(os.path.join(out, "**", "*.gcode"), recursive=True))
    if hits:
        return hits[0]
    t = os.path.join(out, "sliced.3mf")
    if os.path.exists(t):
        try:
            with zipfile.ZipFile(t) as z:
                names = sorted(n for n in z.namelist() if re.search(r"plate_\d+\.gcode$", n))
                if names:
                    dest = os.path.join(out, "plate_from_3mf.gcode")
                    with z.open(names[0]) as src, open(dest, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    return dest
        except zipfile.BadZipFile:
            pass
    return None


def _last_error(log):
    lines = [x.strip() for x in (log or "").splitlines() if x.strip()]
    for x in reversed(lines):
        if re.search(r"error|fail|invalid|can not|cannot|not found", x, re.I):
            return x[:300]
    return lines[-1][:300] if lines else ""


def picture_for(name):
    """The picture of the newest slice whose G-code has this name (a file on the printer), for Home Mind's card."""
    stem = os.path.splitext(os.path.basename(str(name)))[0].strip().lower()
    if not stem:
        return None
    best = None
    for jf in glob.glob(os.path.join(JOBS, "*", "job.json")):
        thumb = os.path.join(os.path.dirname(jf), "thumb.png")
        if not os.path.exists(thumb):
            continue
        try:
            with open(jf) as f:
                meta = json.load(f)
            when = os.path.getmtime(jf)
        except (OSError, ValueError):
            continue
        g = os.path.splitext(str(meta.get("gcode_name") or ""))[0].strip().lower() if isinstance(meta, dict) else ""
        if g == stem and (best is None or when > best[0]):
            best = (when, thumb)
    return best and best[1]


def tidy():
    keep = int(options().get("keep_hours", 48)) * 3600
    now = time.time()
    for d in glob.glob(os.path.join(JOBS, "*")):
        try:
            if now - os.path.getmtime(d) > keep:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


# --- the shared folder and the full window ----------------------------------------------------------------------------

def _listing(sub, types):
    d = os.path.join(FILES, sub)
    out = []
    for p in glob.glob(os.path.join(d, "*")):
        n = os.path.basename(p)
        if os.path.isfile(p) and n.lower().endswith(types) and not n.startswith("."):
            st = os.stat(p)
            out.append({"name": n, "bytes": st.st_size, "modified": int(st.st_mtime)})
    return sorted(out, key=lambda x: -x["modified"])[:100]


def files():
    return {"folder": FILES, "models": _listing("models", MODEL_TYPES), "prints": _listing("prints", PRINT_TYPES)}


def save_model(name, body):
    name = _safe_name(name)
    if not name.lower().endswith(MODEL_TYPES):
        raise ValueError(f"the full window opens {', '.join(MODEL_TYPES)} files")
    d = os.path.join(FILES, "models")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name), "wb") as f:
        f.write(body)
    return {"saved": name, "folder": d}


def model_file(name):
    """A saved model's path, or None. Only a plain name in models/ (no folders)."""
    if not name or name != _safe_name(name) or not name.lower().endswith(MODEL_TYPES):
        return None
    p = os.path.join(FILES, "models", name)
    return p if os.path.isfile(p) else None


def print_file(name):
    """An exported file's path, or None. Only a plain name in prints/ (no folders)."""
    if not name or name != _safe_name(name) or not name.lower().endswith(PRINT_TYPES):
        return None
    p = os.path.join(FILES, "prints", name)
    return p if os.path.isfile(p) else None


def gui():
    on = bool(options().get("full_window", True))
    running = False
    if on:
        for c in glob.glob("/proc/[0-9]*/cmdline"):
            try:
                with open(c, "rb") as f:
                    args = f.read().split(b"\0")
            except OSError:
                continue
            if os.path.basename(args[0]).lower().startswith(b"orca") and b"--slice" not in args:
                running = True
                break
    return {"on": on, "running": running}


GUI_HOME = os.environ.get("GUI_HOME", "/data/gui-home")
GUI_PRINTER = "Flashforge Creator 5 Pro"


def seed_gui(home=None, model=GUI_PRINTER):
    """The full window's first start: OrcaSlicer's own settings with the Creator 5 Pro (all its nozzles and
    filaments) already chosen, so it opens on the Prepare page instead of its setup wizard, whose pages are web views
    that stay blank on this box. Written only when there are no settings yet; the window's own changes are kept."""
    conf = os.path.join(home or GUI_HOME, ".config", "OrcaSlicer", "OrcaSlicer.conf")
    if os.path.exists(conf):
        return None
    machines = profiles(model).get("machines") or []
    if not machines:
        return None
    first = next((m for m in machines if m.get("nozzle") == 0.4), machines[0])
    vendor = (index().get(first["name"], {}).get("path") or "").split(os.sep)
    vendor = vendor[vendor.index("machine") - 1] if "machine" in vendor else model.split(" ")[0]
    fils = sorted({f["name"] for m in machines for f in m.get("filaments", [])})
    pla = next((f["name"] for f in first.get("filaments", []) if "PLA Basic" in f["name"]),
               (first.get("filaments") or [{}])[0].get("name", ""))
    nozzles = ";".join(sorted({f"{m['nozzle']:g}" for m in machines if m.get("nozzle")}))
    data = {
        "app": {"version": orca_version(), "default_page": "1", "stealth_mode": True},
        "firstguide": {"finish": True, "privacyuse": False},
        "models": [{"vendor": vendor, "model": model, "nozzle_diameter": nozzles}],
        "filaments": fils,
        "presets": {"machine": first["name"], "process": first.get("default_process") or "", "filaments": [pla] if pla else []},
    }
    if pla:   # the printer's own choices: its quality and PLA on every head, in four colours to tell them apart
        heads = max(1, int(first.get("extruders") or 1))
        chosen = {"machine": first["name"], "process": first.get("default_process") or "", "filament": pla,
                  "filament_colors": ",".join(["#FFFFFF", "#000000", "#E53935", "#1E88E5"][:heads])}
        chosen.update({f"filament_{i:02d}": pla for i in range(1, heads)})
        data["orca_presets"] = [chosen]
    os.makedirs(os.path.dirname(conf), exist_ok=True)
    with open(conf, "w") as f:
        json.dump(data, f, indent=1)
    return conf


# --- HTTP -------------------------------------------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "HomeMindSlicer/0.2"

    def log_message(self, fmt, *args):
        if os.environ.get("SLICER_LOG"):
            super().log_message(fmt, *args)

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, ctype):
        try:
            size = os.path.getsize(path)
        except OSError:
            return self._json({"error": "not found"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile)

    def _query(self):
        u = urlparse(self.path)
        return u.path, {k: v[-1] for k, v in parse_qs(u.query, keep_blank_values=True).items()}

    def do_GET(self):
        path, q = self._query()
        if path == "/health":
            return self._json({"ok": True, "orca": orca_version(), "busy": LOCK.locked()})
        if path == "/profiles":
            return self._json(profiles(q.get("model") or "Flashforge Creator 5 Pro"))
        if path == "/files":
            return self._json(files())
        if path == "/gui":
            return self._json(gui())
        m = re.fullmatch(r"/files/model/([^/]+)", path)
        if m:
            from urllib.parse import unquote
            p = model_file(unquote(m.group(1)))
            if not p:
                return self._json({"error": "no such file in the models folder"}, 404)
            return self._file(p, "application/octet-stream")
        m = re.fullmatch(r"/files/print/([^/]+)", path)
        if m:
            from urllib.parse import unquote
            p = print_file(unquote(m.group(1)))
            if not p:
                return self._json({"error": "no such file in the prints folder"}, 404)
            return self._file(p, "application/octet-stream")
        if path == "/picture":
            p = picture_for(q.get("name") or "")
            if not p:
                return self._json({"error": "no picture for that file"}, 404)
            return self._file(p, "image/png")
        m = re.fullmatch(r"/job/([0-9a-f]{32})/(gcode|thumb\.png|info)", path)
        if m:
            jdir = os.path.join(JOBS, m.group(1))
            if m.group(2) == "gcode":
                return self._file(os.path.join(jdir, "plate.gcode"), "text/x-gcode")
            if m.group(2) == "thumb.png":
                return self._file(os.path.join(jdir, "thumb.png"), "image/png")
            return self._file(os.path.join(jdir, "job.json"), "application/json")
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        path, q = self._query()
        if path not in ("/slice", "/files/model"):
            return self._json({"error": "not found"}, 404)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return self._json({"error": "send the model file as the request body"}, 400)
        if n > MAX_UPLOAD:
            return self._json({"error": "the model file is larger than 200 MB"}, 413)
        body = self.rfile.read(n)
        if path == "/files/model":
            try:
                return self._json(save_model(q.get("name", ""), body))
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
        if not LOCK.acquire(timeout=1):
            return self._json({"error": "another slice is running; try again when it's done"}, 409)
        try:
            tidy()
            return self._json(slice_model(body, q))
        except ValueError as e:
            return self._json({"error": str(e)}, 400)
        except RuntimeError as e:
            return self._json({"error": str(e)}, 422)
        finally:
            LOCK.release()


def main():
    os.makedirs(JOBS, exist_ok=True)
    for sub in ("models", "prints"):
        try:
            os.makedirs(os.path.join(FILES, sub), exist_ok=True)
        except OSError:
            pass
    if options().get("full_window", True) and os.path.exists("/gui.sh"):
        try:
            seed_gui()
        except Exception as e:   # the window still opens, with OrcaSlicer's own setup wizard
            print(f"Home Mind Slicer: couldn't preset the full window ({e})", flush=True)
        subprocess.Popen(["sh", "/gui.sh"])   # the full OrcaSlicer window, opened from the app's page in Home Assistant
    threading.Thread(target=index, daemon=True).start()   # warm the profile index
    print(f"Home Mind Slicer: OrcaSlicer {orca_version()} on port {PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    if sys.argv[1:] == ["--count"]:
        print(f"{len(index())} profiles in {', '.join(profile_dirs())}")
    else:
        main()
