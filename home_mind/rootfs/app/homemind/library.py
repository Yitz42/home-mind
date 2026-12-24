"""Travel, nearby places and books, offline.

Sources:
  Wikivoyage   the English travel guide as Kiwix's text-only ZIM (CC BY-SA 4.0): what to see, do, eat, how to get
               in and around, for any destination. "What is there to do in Lisbon?" gets the See/Do sections.
  OpenStreetMap  Geofabrik's free Maryland extract (shapefiles; ODbL, "© OpenStreetMap contributors"): named shops,
               services, parks, places of worship, stations and petrol stations with their position. "Where's the
               nearest pharmacy?" gets the closest three, straight-line from home (Home Assistant's home location)
               or from a town the question names.
  Project Gutenberg  the machine-readable catalog (every English book: title, author, subjects, downloads) and the
               plain text of the most downloaded few thousand, fetched through Gutenberg's own robot harvest
               (www.gutenberg.org/robot/harvest, one request every 2 seconds, as its robot policy asks). Public
               domain in the US; the Project Gutenberg header and licence are stripped, so the texts aren't
               redistributed under its trademark. "Who wrote Middlemarch?" gets the catalog line, and the texts can be
               read page by page (GET /api/library/book) by a reader app.
  arXiv        titles, authors and abstracts of every paper (CC0), harvested from arXiv's OAI-PMH one request every
               three seconds (papers.py). "Any papers on room-temperature superconductors?" gets the best three.

Everything is downloaded and compiled on this machine inside the download window; the lines go in a REFERENCE block
of their own, by voice too.
"""
import asyncio
import bz2
import gzip
import html
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import struct
import tarfile
import time
import zipfile
from urllib.parse import urljoin, urlparse
import xml.etree.ElementTree as ET

log = logging.getLogger("homemind.library")

LIBRARY_VERSION = 1
REFRESH_DAYS = 180
UA = "HomeMind/1.0 (self-hosted Home Assistant add-on; downloads reference data once for offline answers)"
VOYAGE_DIR = "https://download.kiwix.org/zim/wikivoyage/"
VOYAGE_FLAVOUR = "wikivoyage_en_all_nopic"
GEOFABRIK_INDEX = "https://download.geofabrik.de/index-v1-nogeom.json"   # where each region's extract is now
OSM_REGION = "us/maryland"
OSM_LAYERS = ("gis_osm_pois_free_1", "gis_osm_pois_a_free_1", "gis_osm_pofw_free_1", "gis_osm_pofw_a_free_1",
              "gis_osm_transport_free_1", "gis_osm_transport_a_free_1", "gis_osm_traffic_free_1",
              "gis_osm_traffic_a_free_1")
OSM_KEEP = {   # from the transport and traffic layers only these; everything from the POI layers
    "gis_osm_transport": {"railway_station", "bus_station", "airport", "airfield", "ferry_terminal"},
    "gis_osm_traffic": {"fuel", "service"},
}
GUT_CATALOG = "https://www.gutenberg.org/cache/epub/feeds/rdf-files.tar.bz2"
GUT_HARVEST = "https://www.gutenberg.org/robot/harvest?filetypes[]=txt&langs[]=en"
GUT_BOOKS = 3000
GUT_DELAY = 2.0
GUT_MAX_HARVEST_PAGES = 2000
PARTS = ("travel", "local", "books", "papers")

STOP = set("the a an of in on at to for is are was were be what who whom whose when where which how why do does did "
           "i me my we our you your there here it its this that and or near nearest closest close by around any some "
           "find get go can could should would will".split())


def norm(s):
    s = html.unescape(s or "").lower().replace("’", "'")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", s)).strip()


def _meta(db, **kw):
    db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    for k, v in kw.items():
        db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, json.dumps(v)))


def _open(path):
    db = sqlite3.connect(path, check_same_thread=False)
    meta = {k: json.loads(v) for k, v in db.execute("SELECT k, v FROM meta")}
    return db, meta


def haversine(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def bearing(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    y = math.sin(lo2 - lo1) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(lo2 - lo1)
    deg = (math.degrees(math.atan2(y, x)) + 360) % 360
    return ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"][int((deg + 22.5) // 45) % 8]


def miles(km):
    mi = km * 0.621371
    return f"{mi:.1f} mi" if mi < 10 else f"{mi:.0f} mi"


# ==== OpenStreetMap: shapefiles in, places out =========================================================================

def read_dbf(data):
    """[{field: value}] from a dBASE III file's bytes (Geofabrik's are UTF-8)."""
    n = struct.unpack("<I", data[4:8])[0]
    hlen, rlen = struct.unpack("<HH", data[8:12])
    fields, pos = [], 32
    while data[pos] != 0x0D:
        name = data[pos:pos + 11].split(b"\0", 1)[0].decode("ascii", "replace")
        fields.append((name, chr(data[pos + 11]), data[pos + 16]))
        pos += 32
    out = []
    for i in range(n):
        r = data[hlen + i * rlen: hlen + (i + 1) * rlen]
        if not r or r[:1] == b"*":
            out.append(None)
            continue
        rec, p = {}, 1
        for name, typ, size in fields:
            raw = r[p:p + size].decode("utf-8", "replace").strip()
            p += size
            if typ in "NF":
                try:
                    raw = float(raw) if "." in raw else int(raw)
                except ValueError:
                    raw = None
            rec[name] = raw
        out.append(rec)
    return out


def read_shp_points(data):
    """One (lon, lat) per record: the point itself, or the middle of a shape's bounding box."""
    out, pos = [], 100
    while pos + 8 <= len(data):
        clen = struct.unpack(">i", data[pos + 4:pos + 8])[0] * 2
        c = data[pos + 8:pos + 8 + clen]
        pos += 8 + clen
        if len(c) < 4:
            out.append(None)
            continue
        typ = struct.unpack("<i", c[:4])[0]
        if typ in (1, 11, 21):
            out.append(struct.unpack("<dd", c[4:20]))
        elif typ in (3, 5, 8, 13, 15, 18, 23, 25, 28) and len(c) >= 36:
            x0, y0, x1, y1 = struct.unpack("<4d", c[4:36])
            out.append(((x0 + x1) / 2, (y0 + y1) / 2))
        else:
            out.append(None)
    return out


def _places_db(path):
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE pois (id INTEGER PRIMARY KEY, name TEXT, fclass TEXT, lat REAL, lon REAL)")
    return db


def _places_done(db, n):
    db.execute("CREATE INDEX pois_fclass ON pois (fclass)")
    db.execute("CREATE VIRTUAL TABLE poi_names USING fts5 (name, content='pois', content_rowid='id')")
    db.execute("INSERT INTO poi_names (rowid, name) SELECT id, name FROM pois WHERE name != ''")
    _meta(db, version=LIBRARY_VERSION, built=time.time(), pois=n)
    db.commit()
    db.close()


def compile_places(pbf, path, report=None):
    """local.db from an .osm.pbf extract (what Geofabrik offers for a US state now)."""
    from . import osmpbf
    rep = report if report is not None else {}
    rows = osmpbf.read_places(pbf, rep)
    db = _places_db(path)
    db.executemany("INSERT INTO pois (name, fclass, lat, lon) VALUES (?, ?, ?, ?)", rows)
    _places_done(db, len(rows))
    rep["pois"] = len(rows)
    return rep


def compile_osm(zpath, path, report=None):
    """local.db from Geofabrik's free shapefiles, where a region still has them."""
    rep = report if report is not None else {}
    db = _places_db(path)
    n = 0
    with zipfile.ZipFile(zpath) as z:
        names = set(z.namelist())
        for layer in OSM_LAYERS:
            shp, dbf = layer + ".shp", layer + ".dbf"
            if shp not in names or dbf not in names:
                continue
            keep = next((v for k, v in OSM_KEEP.items() if layer.startswith(k)), None)
            recs, pts = read_dbf(z.read(dbf)), read_shp_points(z.read(shp))
            rows = []
            for rec, pt in zip(recs, pts):
                if not rec or not pt:
                    continue
                fc = (rec.get("fclass") or "").strip()
                if not fc or (keep is not None and fc not in keep):
                    continue
                rows.append(((rec.get("name") or "").strip(), fc, pt[1], pt[0]))
            db.executemany("INSERT INTO pois (name, fclass, lat, lon) VALUES (?, ?, ?, ?)", rows)
            rep[layer] = len(rows)
            n += len(rows)
    _places_done(db, n)
    rep["pois"] = n
    return rep


# words people use -> Geofabrik fclass values (fclass names with "_" read as words already match)
KIND_WORDS = {
    "gas station": ["fuel"], "petrol station": ["fuel"], "gas": ["fuel"], "fuel": ["fuel"],
    "grocery store": ["supermarket", "greengrocer"], "grocery": ["supermarket", "greengrocer"],
    "groceries": ["supermarket", "greengrocer"], "supermarket": ["supermarket"], "food store": ["supermarket"],
    "drugstore": ["pharmacy", "chemist"], "drug store": ["pharmacy", "chemist"], "pharmacy": ["pharmacy", "chemist"],
    "doctor": ["doctors", "clinic"], "doctors": ["doctors", "clinic"], "urgent care": ["clinic", "doctors"],
    "hospital": ["hospital"], "emergency room": ["hospital"], "clinic": ["clinic"],
    "dentist": ["dentist"], "vet": ["veterinary"], "veterinarian": ["veterinary"], "animal hospital": ["veterinary"],
    "coffee": ["cafe"], "coffee shop": ["cafe"], "cafe": ["cafe"], "café": ["cafe"],
    "restaurant": ["restaurant"], "fast food": ["fast_food"], "pizza": ["fast_food", "restaurant"],
    "bar": ["bar", "pub"], "pub": ["pub", "bar"], "brewery": ["pub", "biergarten"],
    "hardware store": ["doityourself"], "home improvement store": ["doityourself"], "hardware": ["doityourself"],
    "atm": ["atm"], "cash machine": ["atm"], "bank": ["bank"], "post office": ["post_office"],
    "mailbox": ["post_box"], "library": ["library"], "park": ["park"], "playground": ["playground"],
    "dog park": ["dog_park"], "gym": ["sports_centre"], "pool": ["swimming_pool"], "swimming pool": ["swimming_pool"],
    "hotel": ["hotel", "motel"], "motel": ["motel"], "museum": ["museum"], "movie theater": ["cinema"],
    "cinema": ["cinema"], "movies": ["cinema"], "theater": ["theatre"], "theatre": ["theatre"], "zoo": ["zoo"],
    "mall": ["mall"], "shopping center": ["mall"], "bookstore": ["bookshop"], "book store": ["bookshop"],
    "bakery": ["bakery"], "convenience store": ["convenience"], "liquor store": ["beverages"],
    "florist": ["florist"], "flower shop": ["florist"], "barber": ["hairdresser"], "hair salon": ["hairdresser"],
    "haircut": ["hairdresser"], "laundromat": ["laundry"], "laundry": ["laundry"], "car wash": ["car_wash"],
    "mechanic": ["car_repair"], "auto repair": ["car_repair"], "car repair": ["car_repair"],
    "car rental": ["car_rental"], "bike shop": ["bicycle_shop"], "bicycle shop": ["bicycle_shop"],
    "garden center": ["garden_centre"], "toy store": ["toy_shop"], "electronics store": ["computer_shop",
                                                                                         "mobile_phone_shop"],
    "phone store": ["mobile_phone_shop"], "computer store": ["computer_shop"], "pet store": ["pet_shop"],
    "optician": ["optician"], "eye doctor": ["optician"], "police station": ["police"], "police": ["police"],
    "fire station": ["fire_station"], "school": ["school"], "college": ["college", "university"],
    "university": ["university"], "train station": ["railway_station"], "station": ["railway_station"],
    "bus station": ["bus_station"], "airport": ["airport"], "ferry": ["ferry_terminal"],
    "church": ["christian", "christian_anglican", "christian_catholic", "christian_evangelical",
               "christian_lutheran", "christian_methodist", "christian_orthodox", "christian_protestant",
               "christian_baptist"],
    "synagogue": ["jewish", "jewish_orthodox", "jewish_reform", "jewish_conservative"], "shul": ["jewish",
                                                                                                  "jewish_orthodox"],
    "mosque": ["muslim", "muslim_sunni", "muslim_shia"], "temple": ["hindu", "buddhist"],
    "restroom": ["toilet"], "bathroom": ["toilet"], "toilet": ["toilet"], "rest stop": ["service"],
    "campground": ["camp_site"], "campsite": ["camp_site"], "picnic area": ["picnic_site"],
    "viewpoint": ["viewpoint"], "tourist information": ["tourist_info"], "clothing store": ["clothes"],
    "shoe store": ["shoe_shop"], "department store": ["department_store"], "nursing home": ["nursing_home"],
    "community center": ["community_centre"], "town hall": ["town_hall"], "courthouse": ["courthouse"],
}
LOCAL_CUE = re.compile(r"\b(?:nearest|closest|near (?:me|here|home|us|my|the house)|nearby|close by|around here|"
                       r"close to (?:me|home|here|my)|how far (?:is|away is|from (?:home|here|me|the house))|how (?:long|far) (?:a )?"
                       r"(?:drive|walk) (?:is|to)|where(?:'s| is| can i find| are)|"
                       r"is there an? |are there any |any [a-z ]+ (?:near|in|around)|within \d+ (?:miles?|km))",
                       re.I)


NEAR_PLACE = re.compile(r"\b(?:near|around|close to|next to|by|walking distance (?:of|from)|(?<=\w )from) (?:the )?"
                        r"((?:[A-Z][\w'’&.-]*)(?:\s+(?:of\s+)?[A-Z][\w'’&.-]*){0,5})")


def local_wanted(question):
    """"nearest pharmacy", "is there a gas station near me", and (0.75.1) a kind of place near a named one: "what
    coffee shops are near UMBC?" didn't match before (only "near me/home/here")."""
    q = question or ""
    if LOCAL_CUE.search(q):
        return True
    if re.search(r"\b(?:near|around|close to|next to|walking distance)\b", q, re.I):
        t = " " + norm(q) + " "
        return any(f" {w} " in t or f" {w}s " in t or f" {w}es " in t or
                   (w.endswith("y") and f" {w[:-1]}ies " in t) for w in KIND_WORDS)
    return False


def initials(name):
    """"University of Maryland, Baltimore County" -> "umbc"."""
    return "".join(w[0] for w in re.findall(r"[a-z0-9]+", norm(name)) if w not in ("of", "the", "and", "at", "for"))


def _forms(w):
    """pharmacy, pharmacies; bus stop, bus stops; church, churches."""
    return (w, w + "s", w + "es") + ((w[:-1] + "ies",) if w.endswith("y") else ())


class Local:
    def __init__(self, path):
        self.db, self.meta = _open(path)
        self.kinds = {r[0] for r in self.db.execute("SELECT DISTINCT fclass FROM pois")}

    def _kind(self, q):
        """(fclasses, words) for the kind of place the question asks for, longest wording first."""
        t = " " + norm(q) + " "
        best = None
        for words, fcs in KIND_WORDS.items():
            for form in _forms(words):
                if f" {form} " in t and (best is None or len(form) > len(best[1])):
                    best = ([f for f in fcs if f in self.kinds] or fcs, words)
        for fc in self.kinds:
            w = fc.replace("_", " ")
            for form in _forms(w):
                if len(w) > 3 and f" {form} " in t and (best is None or len(form) > len(best[1])):
                    best = ([fc], w)
        return best

    def nearest(self, fclasses, at, n=3, name_like=None):
        lat, lon = at
        qs = ",".join("?" * len(fclasses))
        out = []
        for dlat in (0.1, 0.3, 1.0, 3.0):                      # widen the box until enough are found
            dlon = dlat / max(math.cos(math.radians(lat)), 0.2)
            rows = self.db.execute(f"SELECT name, fclass, lat, lon FROM pois WHERE fclass IN ({qs}) AND lat BETWEEN ? "
                                   f"AND ? AND lon BETWEEN ? AND ?",
                                   (*fclasses, lat - dlat, lat + dlat, lon - dlon, lon + dlon)).fetchall()
            out = sorted(((haversine(at, (r[2], r[3])), r) for r in rows), key=lambda x: x[0])
            if len(out) >= n:
                break
        seen, keep = set(), []
        for d, r in out:
            key = (r[0].lower() or f"_{r[2]:.4f}{r[3]:.4f}")
            if key in seen:
                continue
            seen.add(key)
            keep.append((d, r))
            if len(keep) >= n:
                break
        return keep

    def by_name(self, q, at, n=2):
        """Places whose name has the question's words: all of them, else all its capitalised ones ("how far is
        Patapsco Valley State Park" - "far" isn't part of the name)."""
        words = [w for w in norm(q).split() if w not in STOP and len(w) > 2]
        caps = [norm(w) for w in re.findall(r"(?<=\s)[A-Z][A-Za-z'’.-]+", " " + (q or "").strip())[1:]
                if norm(w) not in STOP]
        rows = []
        for ws in (words, caps):
            if not ws:
                continue
            expr = " ".join(f'"{w}"' for w in ws[:6])
            try:
                rows = self.db.execute("SELECT p.name, p.fclass, p.lat, p.lon FROM poi_names JOIN pois p ON p.id = "
                                       "poi_names.rowid WHERE poi_names MATCH ? LIMIT 200", (expr,)).fetchall()
            except sqlite3.Error:
                rows = []
            if rows:
                break
        if not rows:
            return []
        return sorted(((haversine(at, (r[2], r[3])), r) for r in rows), key=lambda x: x[0])[:n]

    def anchor(self, question, at):
        """(name, fclass, lat, lon) of the named place a question asks near ("near UMBC", "around Patapsco Valley
        State Park"), from these places by name or, for an all-capitals name, by initials; None otherwise."""
        m = NEAR_PLACE.search(question or "")
        if not m:
            return None
        name = m.group(1).strip(" .?!,")
        hits = [r for d, r in self.by_name(" " + name, at, n=5) if r[0]]
        if hits:
            return hits[0]
        if re.fullmatch(r"[A-Z]{2,6}", name):
            ac = name.lower()
            rows = self.db.execute("SELECT name, fclass, lat, lon FROM pois WHERE name LIKE ? LIMIT 5000",
                                   (ac[0] + "%",)).fetchall()
            found = [r for r in rows if r[0] and initials(r[0]) == ac]
            if found:
                # the biggest-looking one: a university over a shop that happens to share the initials
                found.sort(key=lambda r: (r[1] not in ("university", "college", "hospital", "park", "stadium",
                                                       "school", "mall", "airport"), haversine(at, (r[2], r[3]))))
                return found[0]
        return None

    def lines(self, question, home=None, town=None):
        """town: (name, lat, lon) when the question names one; else distances are from home."""
        if not local_wanted(question):
            return []
        at, frm = (town[1:], f"from {town[0]}") if town else (home, "from home") if home else (None, "")
        if not at:
            return []
        anchor = self.anchor(question, at)
        if anchor:                          # "near UMBC": distances from that place, not from home
            at, frm = (anchor[2], anchor[3]), f"from {anchor[0]}"
        named = re.search(r"\s[A-Z][a-z]", question.strip()) and not re.search(r"\b(?:my|our|mine)\b", question, re.I) \
            and not (anchor and self._kind(question))     # "a pharmacy near Pikesville Dental": the pharmacy
        if named:                           # "how far is Patapsco Valley State Park?": the place itself, by name
            hits = [(d, r) for d, r in self.by_name(question, at) if r[0] and norm(r[0]) in norm(question)]
            if hits:
                return [self._name_line(d, r, at, frm) for d, r in hits[:1]]
        far = re.search(r"\bhow (?:far|close|long)\b|\bdistance\b|\bfrom (?:home|here)\b|\bnear\b", question or "", re.I)
        for ac in re.findall(r"\b([A-Z]{3,6})\b", question or "") if far and not re.search(
                r"\b(?:my|our)\b", question or "", re.I) else []:
            # "how far from home is UMBC?": a big place by its initials (a university, a hospital), as anchor()
            # finds one; not "where is the PD?" (0.75.2)
            if self._kind(question):
                break
            row = self.anchor(f"near {ac}", at)
            if row and row[1] in ("university", "college", "hospital", "park", "stadium", "school", "mall", "airport"):
                return [self._name_line(haversine(at, (row[2], row[3])), row, at, frm)]
        kind = self._kind(question)
        if kind:
            hits = self.nearest(kind[0], at)
            if not hits:
                return [f"- nearest {kind[1]} [OpenStreetMap]: none found within about 200 miles {frm}"]
            bits = [f"{r[0] or 'an unnamed ' + r[1].replace('_', ' ')}, {miles(d)} {bearing(at, (r[2], r[3]))}"
                    for d, r in hits]
            return [f"- nearest {kind[1]} [OpenStreetMap, straight-line {frm}]: " + "; ".join(bits)]
        if re.search(r"\b(?:my|our|mine)\b", question, re.I) or \
                not re.search(r"\s[A-Z][a-z]", question.strip()):
            return []                       # "where is my phone": not a place; a place name is written with capitals
        qn = norm(question)
        # every longer word of the place's name is in the question: "Supercuts Catonsville" isn't the Catonsville
        # Animal Hospital (red-team round 4)
        return [self._name_line(d, r, at, frm) for d, r in self.by_name(question, at)
                if r[0] and all(w in qn for w in re.findall(r"[a-z]{4,}", norm(r[0])))]

    @staticmethod
    def _name_line(d, r, at, frm):
        return (f"- {r[0]} [OpenStreetMap]: a {r[1].replace('_', ' ')}, {miles(d)} {bearing(at, (r[2], r[3]))} "
                f"{frm} (straight line), at {r[2]:.4f}, {r[3]:.4f}")


# ==== Wikivoyage =======================================================================================================

TRAVEL_CUE = re.compile(r"\b(?:visit|visiting|trip|travel(?:l?ing)?|vacation|holiday|things to (?:do|see)|what to "
                        r"(?:do|see|eat)|what is there to (?:do|see)|sights?|sightseeing|tourists?|attractions?|"
                        r"itinerary|get around|getting around|get to|best time to (?:go|visit)|where (?:to|should i) "
                        r"(?:stay|eat|go)|day trip|worth seeing|travel guide|neighbou?rhoods?|stay safe|"
                        r"what (?:should|can|could) (?:i|we) (?:see|visit|eat)|(?:should|can|could) (?:i|we) do in|"
                        r"places to (?:see|visit)|must[- ]see)\b", re.I)
SECTION_WORDS = [
    ("See", r"\b(?:see|sights?|sightseeing|attractions?|worth seeing|landmarks?|museums?)\b"),
    ("Do", r"\b(?:(?:things|what|is there) to do|activities|fun)\b"),
    ("Eat", r"\b(?:eat|food|restaurants?|dishes?|cuisine)\b"),
    ("Drink", r"\b(?:drink|bars?|nightlife|pubs?)\b"),
    ("Sleep", r"\b(?:stay|sleep|hotels?|lodging|accommodation)\b"),
    ("Get in", r"\b(?:get (?:to|there)|getting there|fly|airport|get in)\b"),
    ("Get around", r"\b(?:get(?:ting)? around|transit|subway|metro|bus(?:es)?)\b"),
    ("Stay safe", r"\b(?:safe|safety|dangerous|crime|scams?)\b"),
    ("Buy", r"\b(?:buy|shopping|shop|souvenirs?|money|currency)\b"),
    ("Understand", r"\b(?:best time|weather|climate|history|understand|when to go)\b"),
]


def travel_wanted(question):
    return bool(TRAVEL_CUE.search(question or ""))


def voyage_sections(raw):
    """[(heading, text)] of a Wikivoyage article: the lead as "Introduction", then each h2 section; list items read
    as "- " lines so See/Do keep their names."""
    h = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    h = re.sub(r"(?is)<(script|style|sup|table)[^>]*>.*?</\1>", " ", h)
    parts = re.split(r"(?is)<h2[^>]*>(.*?)</h2>", h)
    out = []
    for i in range(0, len(parts), 2):
        head = "Introduction" if i == 0 else re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", parts[i - 1]))).strip()
        body = parts[i]
        body = re.sub(r"(?is)<li[^>]*>", "\n- ", body)
        body = re.sub(r"(?is)</?(?:p|br|h[3-6]|div|ul|ol)[^>]*>", "\n", body)
        text = html.unescape(re.sub(r"<[^>]+>", "", body))
        lines = [re.sub(r"[ \t]+", " ", x).strip() for x in text.split("\n")]
        text = "\n".join(x for x in lines if len(x) > 2)
        if len(text) > 40:
            out.append((head, text))
    return out


class Travel:
    def __init__(self, path):
        from libzim.reader import Archive
        self.archive = Archive(path)
        m = re.search(r"(\d{4}-\d{2})", os.path.basename(path))
        self.date = m.group(1) if m else ""

    def article(self, title):
        for p in (title.replace(" ", "_"), title, "A/" + title.replace(" ", "_")):
            try:
                e = self.archive.get_entry_by_path(p)
                if e.is_redirect:
                    e = e.get_redirect_entry()
                return e.title, bytes(e.get_item().content)
            except Exception:  # noqa: BLE001
                continue
        try:
            from libzim.suggestion import SuggestionSearcher
            for p in SuggestionSearcher(self.archive).suggest(title).get_results(0, 3):
                e = self.archive.get_entry_by_path(p)
                if e.is_redirect:
                    e = e.get_redirect_entry()
                if norm(title) in norm(e.title) or norm(e.title) in norm(title):
                    return e.title, bytes(e.get_item().content)
        except Exception:  # noqa: BLE001
            pass
        return None

    def destination(self, question, places=()):
        """The article the question is about: a place name GeoNames found, else the question's capitalised words."""
        for name in places:
            a = self.article(name)
            if a:
                return a
        caps = re.findall(r"(?:[A-Z][a-zA-Z'’.-]+)(?:\s+(?:[A-Z][a-zA-Z'’.-]+|of|de|del|la|le))*", question or "")
        for c in sorted(caps, key=len, reverse=True):
            if norm(c) in STOP or c in ("I", "What", "Where", "When", "Which", "How", "Is", "Are", "Should", "Can"):
                continue
            a = self.article(c.strip())
            if a:
                return a
        return None

    def lines(self, question, places=(), chars=700):
        if not travel_wanted(question):
            return []
        a = self.destination(question, places)
        if not a:
            return []
        title, raw = a
        secs = dict(voyage_sections(raw))
        want = [name for name, rx in SECTION_WORDS if re.search(rx, question, re.I)]
        order = [w for w in want if w in secs][:2] or [w for w in ("Introduction", "See", "Do") if w in secs][:2]
        out = []
        for w in order:
            t = secs[w]
            if len(t) > chars:
                t = t[:chars].rsplit("\n", 1)[0] if "\n" in t[:chars] else t[:chars].rsplit(" ", 1)[0] + "…"
            out.append(f"- {title}, {w} [Wikivoyage]: " + t.replace("\n", " "))
        return out


async def latest_voyage_url():
    import aiohttp
    async with aiohttp.ClientSession(headers={"User-Agent": UA}) as s:
        async with s.get(VOYAGE_DIR) as r:
            page = await r.text()
    names = sorted(set(re.findall(rf'({VOYAGE_FLAVOUR}_\d{{4}}-\d{{2}}\.zim)"', page)))
    if not names:
        raise RuntimeError("no Wikivoyage file found on the Kiwix server")
    return VOYAGE_DIR + names[-1], names[-1]


# ==== Project Gutenberg ================================================================================================

NS = {"rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#", "dcterms": "http://purl.org/dc/terms/",
      "pgterms": "http://www.gutenberg.org/2009/pgterms/", "dcam": "http://purl.org/dc/dcam/"}


def parse_rdf(data):
    """One catalog record from a pgNNN.rdf: id, title, authors, language, downloads, subjects, type."""
    root = ET.fromstring(data)
    eb = root.find("pgterms:ebook", NS)
    if eb is None:
        return None
    about = eb.get(f"{{{NS['rdf']}}}about") or ""
    m = re.search(r"(\d+)$", about)
    if not m:
        return None
    title = (eb.findtext("dcterms:title", "", NS) or "").strip()
    authors = []
    for ag in eb.findall("dcterms:creator/pgterms:agent", NS):
        name = (ag.findtext("pgterms:name", "", NS) or "").strip()
        b, d = ag.findtext("pgterms:birthdate", "", NS), ag.findtext("pgterms:deathdate", "", NS)
        if name:
            authors.append(name + (f" ({b}-{d})" if b or d else ""))
    langs = [x.text for x in eb.findall("dcterms:language/rdf:Description/rdf:value", NS) if x.text]
    subj = [x.findtext("rdf:value", "", NS) for x in eb.findall("dcterms:subject/rdf:Description", NS)]
    typ = eb.findtext("dcterms:type/rdf:Description/rdf:value", "", NS)
    try:
        dl = int(eb.findtext("pgterms:downloads", "0", NS) or 0)
    except ValueError:
        dl = 0
    return {"id": int(m.group(1)), "title": re.sub(r"\s+", " ", title), "authors": authors, "langs": langs,
            "downloads": dl, "subjects": [s for s in subj if s], "type": typ}


def display_author(a):
    """"Austen, Jane (1775-1817)" -> "Jane Austen (1775-1817)"."""
    m = re.match(r"([^,(]+),\s*([^(]+?)\s*(\(.*\))?$", a)
    if not m:
        return a
    return f"{m.group(2).strip()} {m.group(1).strip()}" + (f" {m.group(3)}" if m.group(3) else "")


def compile_catalog(tar_path, path, report=None):
    """books.db from the RDF tarball: every English text, searchable by title and author."""
    rep = report if report is not None else {}
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, authors TEXT, subjects TEXT, downloads INTEGER, "
               "have INTEGER DEFAULT 0, chars INTEGER DEFAULT 0, opening TEXT DEFAULT '')")
    n = 0
    rows = []
    with tarfile.open(tar_path, "r:*") as t:
        for m in t:
            if not m.isfile() or not m.name.endswith(".rdf"):
                continue
            try:
                r = parse_rdf(t.extractfile(m).read())
            except Exception:  # noqa: BLE001 - one bad record shouldn't stop the catalog
                continue
            if not r or r["type"] != "Text" or "en" not in r["langs"] or not r["title"]:
                continue
            rows.append((r["id"], r["title"], "; ".join(display_author(a) for a in r["authors"]),
                         "; ".join(r["subjects"][:6]), r["downloads"]))
            n += 1
            if len(rows) >= 5000:
                db.executemany("INSERT OR REPLACE INTO books (id, title, authors, subjects, downloads) VALUES "
                               "(?, ?, ?, ?, ?)", rows)
                rows = []
    db.executemany("INSERT OR REPLACE INTO books (id, title, authors, subjects, downloads) VALUES (?, ?, ?, ?, ?)",
                   rows)
    db.execute("CREATE VIRTUAL TABLE book_fts USING fts5 (title, authors, content='books', content_rowid='id')")
    db.execute("INSERT INTO book_fts (rowid, title, authors) SELECT id, title, authors FROM books")
    _meta(db, version=LIBRARY_VERSION, built=time.time(), books=n)
    db.commit()
    db.close()
    rep["catalog"] = n
    return rep


START_RX = re.compile(r"\*\*\*\s*START OF (?:THE|THIS) PROJECT GUTENBERG E-?BOOK[^*]*\*\*\*", re.I)
END_RX = re.compile(r"\*\*\*\s*END OF (?:THE|THIS) PROJECT GUTENBERG E-?BOOK", re.I)


def strip_gutenberg(text):
    """The book without Project Gutenberg's header, licence and footer."""
    m = START_RX.search(text)
    if m:
        text = text[m.end():]
    e = END_RX.search(text)
    if e:
        text = text[:e.start()]
    return text.strip()


def opening(text, chars=240):
    """The first sentences of the story itself, past the title page and contents (the first paragraph that reads
    as prose)."""
    for p in re.split(r"\n\s*\n", text[:200000]):
        s = re.sub(r"\s+", " ", p).strip()
        if len(s) < 120 or s.isupper() or not re.search(r"[a-z]{3,}.*[.!?]", s) or \
                re.match(r"(?i)(?:contents|chapter|produced by|transcriber|preface|introduction|by )", s):
            continue
        if len(s) > chars:
            cut = s[:chars]
            s = cut[:cut.rfind(".") + 1] if "." in cut[60:] else cut.rsplit(" ", 1)[0] + "…"
        return s
    return ""


def harvest_links(page, base):
    """(book links [(id, url)], next page url) from one robot-harvest page."""
    links, nxt = [], None
    for href, label in re.findall(r'(?is)<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page):
        url = urljoin(base, html.unescape(href))
        if re.search(r"(?i)next", label):
            nxt = url
            continue
        m = re.search(r"/(\d+)/\1(?:-\d)?\.(?:zip|txt)$", urlparse(url).path)
        if m:
            links.append((int(m.group(1)), url))
    return links, nxt


def read_book_file(path):
    """The text of a downloaded .zip or .txt, as Unicode (UTF-8, else Latin-1 for the old -8 files)."""
    if path.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist() if n.lower().endswith(".txt")), None)
            raw = z.read(name) if name else b""
    else:
        with open(path, "rb") as f:
            raw = f.read()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


BOOK_CUE = re.compile(r"\b(?:book|books|novel|novels|wrote|written by|author|authors|poem|poems|poetry|"
                      r"chapter|first line|opening line|gutenberg)\b", re.I)


def books_wanted(question):
    return bool(BOOK_CUE.search(question or ""))


class Books:
    def __init__(self, path, text_dir):
        self.db, self.meta = _open(path)
        self.text_dir = text_dir

    def count(self):
        return self.db.execute("SELECT COUNT(*), COALESCE(SUM(have), 0) FROM books").fetchone()

    def search(self, q, n=5, have_only=False):
        words = [w for w in norm(q).split() if w not in STOP and len(w) > 1 and w not in
                 ("book", "books", "novel", "wrote", "written", "author", "read", "reading", "poem", "story",
                  "first", "line", "opening", "begin", "begins", "start", "starts", "chapter")]
        if not words:
            return []
        expr = " ".join(f'"{w}"' for w in words[:8])
        sql = ("SELECT b.id, b.title, b.authors, b.subjects, b.downloads, b.have, b.opening FROM book_fts JOIN books b "
               "ON b.id = book_fts.rowid WHERE book_fts MATCH ?" + (" AND b.have = 1" if have_only else "") +
               " ORDER BY b.downloads DESC LIMIT ?")
        try:
            rows = self.db.execute(sql, (expr, n)).fetchall()
            if not rows and len(words) > 1:      # "who wrote Middlemarch, George?" - any of the words
                rows = self.db.execute(sql, (" OR ".join(f'"{w}"' for w in words[:8]), n)).fetchall()
        except sqlite3.Error:
            return []
        return [{"id": r[0], "title": r[1], "authors": r[2], "subjects": r[3], "downloads": r[4], "have": bool(r[5]),
                 "opening": r[6]} for r in rows]

    def lines(self, question, n=2):
        if not books_wanted(question):
            return []
        out = []
        for b in self.search(question, n=n):
            bits = [f"by {b['authors']}" if b["authors"] else "author unknown"]
            if b["subjects"]:
                bits.append("subjects " + b["subjects"])
            if b["opening"]:
                bits.append(f"opens: \"{b['opening']}\"")
            bits.append("full text on this machine" if b["have"] else "full text not downloaded")
            out.append(f"- {b['title']} [Project Gutenberg #{b['id']}]: " + "; ".join(bits))
        return out

    def text_path(self, book_id):
        return os.path.join(self.text_dir, f"{int(book_id)}.txt.gz")

    def text(self, book_id, offset=0, chars=4000):
        p = self.text_path(book_id)
        if not os.path.exists(p):
            return None
        with gzip.open(p, "rt", encoding="utf-8") as f:
            t = f.read()
        return {"id": int(book_id), "offset": offset, "total": len(t), "text": t[offset:offset + chars]}


# ==== the three together ===============================================================================================

BLOCK_TAG = "REFERENCE (travel guide, nearby places and books"
DATA_NOTE = "Wikivoyage, OpenStreetMap Maryland, Project Gutenberg, arXiv abstracts"


def papers_wanted(question):
    from .papers import wanted as w
    return w(question)


def wanted(question):
    return travel_wanted(question) or local_wanted(question) or books_wanted(question) or papers_wanted(question)


def block(lines):
    if not lines:
        return ""
    return (f"{BLOCK_TAG}, and research papers: {DATA_NOTE}; general facts, not about the user; distances are "
            f"straight-line; papers are arXiv preprint abstracts):\n" + "\n".join(lines))


class Library:
    def __init__(self, kdir, opts=None, status=None, save=None, in_window=None, download=None):
        o = opts or {}
        self.dir = kdir
        self.raw = os.path.join(kdir, "library_raw")
        self.text_dir = os.path.join(kdir, "books")
        self.local_path = os.path.join(kdir, "local.db")
        self.books_path = os.path.join(kdir, "books.db")
        self.papers_path = os.path.join(kdir, "papers.db")
        self.want = {"travel": o.get("knowledge_travel", True) is not False,
                     "local": o.get("knowledge_local", True) is not False,
                     "books": o.get("knowledge_books", True) is not False,
                     "papers": o.get("knowledge_papers", True) is not False}
        self.book_count = int(o.get("knowledge_books_count") or GUT_BOOKS)
        self.status = status if status is not None else {}
        self._save = save or (lambda: None)
        self.in_window = in_window or (lambda: True)
        self.download = download
        self.travel = self.local = self.books = self.papers = None
        self.geo_src = None      # () -> worldkb.Geo, for town names in a question
        self.open()

    @property
    def st(self):
        return self.status.setdefault("library", {"state": "not started"})

    @property
    def home(self):
        h = self.st.get("home")
        return tuple(h) if h else None

    def set_home(self, lat, lon):
        try:
            h = [round(float(lat), 5), round(float(lon), 5)]
        except (TypeError, ValueError):
            return
        if self.st.get("home") != h:
            self.st["home"] = h
            self._save()

    def _voyage_files(self):
        return sorted(f for f in os.listdir(self.dir) if f.startswith(VOYAGE_FLAVOUR) and f.endswith(".zim")) \
            if os.path.isdir(self.dir) else []

    def open(self):
        for attr in ("local", "books", "papers"):
            o = getattr(self, attr)
            if o is not None:
                try:
                    o.db.close()
                except Exception:  # noqa: BLE001
                    pass
        self.travel = self.local = self.books = self.papers = None
        files = self._voyage_files()
        if files:
            try:
                self.travel = Travel(os.path.join(self.dir, files[-1]))
            except Exception as e:  # noqa: BLE001
                log.warning("wikivoyage not opened: %s", e)
        if os.path.exists(self.local_path):
            try:
                self.local = Local(self.local_path)
            except Exception as e:  # noqa: BLE001
                log.warning("local places not opened: %s", e)
        if os.path.exists(self.books_path):
            try:
                self.books = Books(self.books_path, self.text_dir)
            except Exception as e:  # noqa: BLE001
                log.warning("books not opened: %s", e)
        if os.path.exists(self.papers_path):
            from .papers import Papers
            try:
                self.papers = Papers(self.papers_path)
            except Exception as e:  # noqa: BLE001
                log.warning("papers not opened: %s", e)

    def parts_ready(self):
        return {"travel": self.travel is not None, "local": self.local is not None, "books": self.books is not None,
                "papers": self.papers is not None}

    def ready(self):
        return any(self.parts_ready().values())

    def due(self, now=None):
        if not any(self.want.values()):
            return False
        pr = self.parts_ready()
        if any(self.want[p] and not pr[p] for p in PARTS) or self.st.get("pending"):
            return True
        if self.want["papers"]:
            from .papers import due as papers_due
            if papers_due(self.papers_path, now):
                return True
        return (now or time.time()) - (self.st.get("fetched") or 0) > REFRESH_DAYS * 86400

    def _town(self, question):
        """(name, lat, lon) of a town the question names, from GeoNames."""
        geo = self.geo_src() if self.geo_src else None
        if geo is None:
            return None, []
        try:
            found = geo._names(question)
        except Exception:  # noqa: BLE001
            return None, []
        names, town = [], None
        for kind, ref, text, _, rows in found:
            if kind == "place":
                p = geo.place(ref)
                if p:
                    names.append(p[1])
                    if town is None:
                        town = (p[1], p[4], p[5])
            elif kind == "country":
                names.append(geo.cname(ref))
            elif kind == "region":
                r = geo.db.execute("SELECT name FROM regions WHERE code = ?", (ref,)).fetchone()
                if r:
                    names.append(r[0])
        return town, names

    def lines(self, question):
        q = question or ""
        out = []
        need_geo = travel_wanted(q) or local_wanted(q)
        town, names = self._town(q) if need_geo else (None, [])
        try:
            # "are there any papers on dark energy?" reads like "are there any <place> near..." too: a question that
            # asks for papers gets them first, and a place only when no paper matches
            if self.papers is not None and papers_wanted(q):
                out = self.papers.lines(q)
                if out:
                    return out[:4]
            if self.local is not None and local_wanted(q):
                out += self.local.lines(q, self.home, town)
            if self.travel is not None and travel_wanted(q) and not (out and local_wanted(q) and not names):
                out += self.travel.lines(q, names)
            if self.books is not None and books_wanted(q) and not out:
                out += self.books.lines(q)
        except Exception as e:  # noqa: BLE001
            log.warning("library lines failed: %s", e)
        return out[:4]

    def _part(self, name, **kw):
        p = self.st.setdefault("parts", {}).setdefault(name, {})
        if kw.get("state") in ("ready", "downloading") and "error" not in kw:
            p.pop("error", None)            # an earlier try's error no longer holds
        p.update(kw)
        self._save()

    async def _get(self, s, url):
        for attempt in range(4):
            async with s.get(url, headers={"User-Agent": UA}) as r:
                if r.status in (429, 503) and attempt < 3:
                    await asyncio.sleep(min(int(r.headers.get("Retry-After", "60") or 60), 300))
                    continue
                if r.status != 200:
                    raise RuntimeError(f"{url}: HTTP {r.status}")
                return await r.read()
        raise RuntimeError(f"{url}: gave up")

    async def _dl(self, url, dest, rw):
        return await self.download(url, dest, "library_dl", respect_window=rw, headers={"User-Agent": UA})

    @staticmethod
    def _check_archive(path, kind):
        """A download that isn't the archive it should be (an error page served with 200): say what came, and
        delete it so the next try downloads again."""
        ok = zipfile.is_zipfile(path) if kind == "zip" else tarfile.is_tarfile(path)
        if ok:
            return
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(120).decode("utf-8", "replace")
        os.remove(path)
        head = re.sub(r"\s+", " ", head)[:80]
        raise RuntimeError(f"the download isn't a {kind} file ({size} bytes, starts {head!r})")

    async def _travel(self, rw):
        url, name = await latest_voyage_url()
        dest = os.path.join(self.dir, name)
        if not os.path.exists(dest):
            if not await self._dl(url, dest, rw):
                return False
            for old in self._voyage_files():
                if old != name:
                    os.remove(os.path.join(self.dir, old))
        self._part("travel", state="ready", file=name)
        return True

    async def _osm_url(self):
        """The region's extract from Geofabrik's index: its .osm.pbf, or its free shapefiles if that's all there is."""
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as s:
            idx = json.loads(await self._get(s, GEOFABRIK_INDEX))
        for feat in idx.get("features", []):
            props = feat.get("properties") or {}
            if props.get("id") == OSM_REGION or props.get("id") == OSM_REGION.split("/")[-1] and \
                    "/us/" in (props.get("urls") or {}).get("pbf", ""):
                urls = props.get("urls") or {}
                if urls.get("pbf"):
                    return urls["pbf"], "pbf"
                if urls.get("shp"):
                    return urls["shp"], "shp"
        raise RuntimeError(f"{OSM_REGION} isn't in Geofabrik's index")

    async def _local(self, rw):
        for old in ("maryland-free.shp.zip",):          # 0.55.0/0.55.1 fetched an error page under this name
            if os.path.exists(os.path.join(self.raw, old)):
                os.remove(os.path.join(self.raw, old))
        url, kind = await self._osm_url()
        dest = os.path.join(self.raw, os.path.basename(urlparse(url).path))
        if not os.path.exists(dest) and not await self._dl(url, dest, rw):
            return False
        tmp = self.local_path + ".tmp"
        if kind == "shp":
            self._check_archive(dest, "zip")
            rep = await asyncio.to_thread(compile_osm, dest, tmp)
        else:
            with open(dest, "rb") as f:
                head = f.read(16)
            if head[4:7] != b"\n\tO":                    # a BlobHeader starts: type "OSMHeader"
                os.remove(dest)
                raise RuntimeError(f"the download isn't an .osm.pbf file (starts {head!r})")
            rep = await asyncio.to_thread(compile_places, dest, tmp)
        if not rep.get("pois"):
            raise RuntimeError("no places read from the extract")
        if self.local is not None:
            self.local.db.close()
            self.local = None
        os.replace(tmp, self.local_path)
        os.remove(dest)                     # hundreds of MB; local.db keeps what's used
        self._part("local", state="ready", source=os.path.basename(dest), **rep)
        return True

    async def _catalog(self, rw):
        dest = os.path.join(self.raw, "rdf-files.tar.bz2")
        if os.path.exists(dest) and not tarfile.is_tarfile(dest):
            os.remove(dest)
        if not os.path.exists(dest) and not await self._dl(GUT_CATALOG, dest, rw):
            return False
        self._check_archive(dest, "tar")
        tmp = self.books_path + ".tmp"
        rep = await asyncio.to_thread(compile_catalog, dest, tmp)
        if not rep.get("catalog"):
            raise RuntimeError("no books read from the Gutenberg catalog")
        if self.books is not None:
            self.books.db.close()
            self.books = None
        os.replace(tmp, self.books_path)
        os.remove(dest)
        self.books = Books(self.books_path, self.text_dir)
        self._mark_have()
        self._part("books", catalog=rep["catalog"])
        return True

    def _mark_have(self):
        """Books whose text is already here count as had (after a catalog rebuild)."""
        if self.books is None or not os.path.isdir(self.text_dir):
            return
        ids = [int(f.split(".")[0]) for f in os.listdir(self.text_dir) if f.endswith(".txt.gz")]
        self.books.db.executemany("UPDATE books SET have = 1 WHERE id = ?", [(i,) for i in ids])
        self.books.db.commit()

    def _wanted_ids(self):
        rows = self.books.db.execute("SELECT id FROM books WHERE downloads > 0 ORDER BY downloads DESC LIMIT ?",
                                     (self.book_count,)).fetchall()
        return [r[0] for r in rows]

    async def _texts(self, rw):
        """The most downloaded books' text: the robot harvest's links for English .txt files, then each wanted
        book's file, one request every 2 seconds. Resumable: the link map and finished books stay on disk."""
        import aiohttp
        if self.books is None:
            return True             # no catalog yet: its own step says why
        os.makedirs(self.text_dir, exist_ok=True)
        want = set(self._wanted_ids())
        have = {int(f.split(".")[0]) for f in os.listdir(self.text_dir) if f.endswith(".txt.gz")}
        todo = want - have
        if not todo:
            self._part("books", state="ready", texts=len(have & want))
            return True
        mpath = os.path.join(self.raw, "harvest.json")
        try:
            with open(mpath) as f:
                hv = json.load(f)
        except (OSError, ValueError):
            hv = {"links": {}, "next": GUT_HARVEST, "pages": 0, "done": False}
        timeout = aiohttp.ClientTimeout(total=300, sock_read=120)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            while not hv["done"] and not todo <= {int(k) for k in hv["links"]} and hv["pages"] < GUT_MAX_HARVEST_PAGES:
                if rw and not self.in_window():
                    self._part("books", state="paused until the download window")
                    return False
                page = (await self._get(s, hv["next"])).decode("utf-8", "replace")
                links, nxt = harvest_links(page, hv["next"])
                for bid, url in links:
                    if bid in want:
                        # prefer the UTF-8 (-0) file, then plain, then Latin-1 (-8)
                        cur = hv["links"].get(str(bid))
                        rank = lambda u: 0 if re.search(r"-0\.(?:zip|txt)$", u) else 2 if re.search(r"-8\.", u) else 1
                        if cur is None or rank(url) < rank(cur):
                            hv["links"][str(bid)] = url
                hv["pages"] += 1
                hv["next"], hv["done"] = (nxt, False) if nxt else (hv["next"], True)
                with open(mpath, "w") as f:
                    json.dump(hv, f)
                if hv["pages"] % 20 == 0:
                    self._part("books", state="listing", harvest_pages=hv["pages"], links=len(hv["links"]))
                await asyncio.sleep(GUT_DELAY)
            got, failed = 0, 0
            for bid in sorted(todo, key=lambda b: self._rank(b)):
                url = hv["links"].get(str(bid))
                if not url:
                    continue
                if rw and not self.in_window():
                    self._part("books", state="paused until the download window", texts=len(have) + got)
                    return False
                try:
                    raw = await self._get(s, url)
                    tmp = os.path.join(self.raw, f"{bid}{os.path.splitext(urlparse(url).path)[1]}")
                    with open(tmp, "wb") as f:
                        f.write(raw)
                    text = strip_gutenberg(read_book_file(tmp))
                    os.remove(tmp)
                    if len(text) < 500:
                        raise RuntimeError("empty text")
                    with gzip.open(self.books.text_path(bid) + ".tmp", "wt", encoding="utf-8") as f:
                        f.write(text)
                    os.replace(self.books.text_path(bid) + ".tmp", self.books.text_path(bid))
                    self.books.db.execute("UPDATE books SET have = 1, chars = ?, opening = ? WHERE id = ?",
                                          (len(text), opening(text), bid))
                    got += 1
                    if got % 25 == 0:
                        self.books.db.commit()
                        self._part("books", state="downloading", texts=len(have) + got)
                except Exception as e:  # noqa: BLE001 - a missing file: skip the book
                    failed += 1
                    log.info("book %s skipped: %s", bid, e)
                await asyncio.sleep(GUT_DELAY)
            self.books.db.commit()
        self._part("books", state="ready", texts=len(have) + got, failed=failed,
                   not_listed=len([b for b in todo if str(b) not in hv["links"]]))
        return True

    async def _papers(self, rw):
        """arXiv's titles, authors and abstracts (papers.py): a month of datestamps at a time the first time, what
        changed since the last run after that."""
        import aiohttp
        from .papers import Harvester, state

        async def get(url):
            async with s.get(url, headers={"User-Agent": UA}) as r:
                return r.status, dict(r.headers), await r.read()

        def progress(**kw):
            if "records" in kw:            # every page: keep the status write for the month boundaries
                return
            if "waiting" in kw and (self.st.get("parts", {}).get("papers", {}).get("waiting") == kw["waiting"]):
                return
            self._part("papers", **kw)
            if self.papers is None and kw.get("papers"):
                self.open()                 # answer from what's in while the rest comes

        timeout = aiohttp.ClientTimeout(total=600, sock_connect=30, sock_read=180)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            h = Harvester(self.papers_path, get, (lambda: self.in_window()) if rw else (lambda: True), progress)
            ok = await h.run()
        st = await asyncio.to_thread(state, self.papers_path)
        if ok:
            self._part("papers", state="ready", papers=st["papers"], since=st["full"], month=None, months_left=0,
                       waiting=None)
        else:
            self._part("papers", state="paused until the download window", papers=st["papers"])
        if self.papers is None and st["papers"]:
            self.open()
        return ok

    def _rank(self, bid):
        r = self.books.db.execute("SELECT downloads FROM books WHERE id = ?", (bid,)).fetchone()
        return -(r[0] if r else 0)

    async def build(self, force_window=False):
        os.makedirs(self.raw, exist_ok=True)
        st = self.st
        refresh = st.get("fetched") and (time.time() - st["fetched"]) > REFRESH_DAYS * 86400
        st.update(state="downloading", pending=True, error="", tried=time.time())
        self._save()
        rw = not force_window
        finished = True
        pr = self.parts_ready()
        steps = []
        if self.want["local"] and (refresh or not pr["local"]):
            steps.append(("local", lambda: self._local(rw)))
        if self.want["travel"] and (refresh or not pr["travel"]):
            steps.append(("travel", lambda: self._travel(rw)))
        if self.want["books"]:
            if refresh or not pr["books"]:
                steps.append(("books", lambda: self._catalog(rw)))
            steps.append(("books_text", lambda: self._texts(rw)))
        if self.want["papers"]:
            from .papers import due as papers_due
            if papers_due(self.papers_path):
                steps.append(("papers", lambda: self._papers(rw)))
        for name, step in steps:
            try:
                self._part(name, state="downloading")
                ok = await step()
                if not ok:
                    self._part(name, state="download paused")
                finished = finished and ok
            except Exception as e:  # noqa: BLE001 - one source down shouldn't hold back the others
                log.exception("library %s", name)
                self._part(name, state="error", error=str(e)[:200])
                finished = False
        self.open()
        st.update(pending=not finished, state="ready" if self.ready() else "failed", finished=time.time(),
                  version=LIBRARY_VERSION)
        if finished:
            st["fetched"] = time.time()
        if self.books is not None:
            n, h = self.books.count()
            st["books"] = {"catalog": n, "texts": h}
        self._save()
        return self.ready()
