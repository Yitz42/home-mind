"""Travel, nearby places and books (library.py): Maryland shapefiles read into places, the nearest-place lines from
home or a named town, a Wikivoyage ZIM's sections, the Gutenberg catalog, the robot-harvest links, a book's text
with its header and licence off, which questions get which lines, and the answer prompt."""
import asyncio
import gzip
import io
import json
import os
import struct
import sys
import tarfile
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import library as L  # noqa: E402
from homemind.knowledge import Knowledge  # noqa: E402
from homemind.mind import general_question, LOW_MATCH, LIBRARY_TAG  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got!r}"))
    if not ok:
        FAILS.append(name)


# ---- shapefiles --------------------------------------------------------------------------------------------------

def dbf(records):
    fields = [("osm_id", "C", 12), ("code", "N", 4), ("fclass", "C", 28), ("name", "C", 100)]
    rlen = 1 + sum(f[2] for f in fields)
    hlen = 32 + 32 * len(fields) + 1
    out = bytearray(struct.pack("<BBBBIHH20x", 3, 126, 1, 1, len(records), hlen, rlen))
    for name, typ, size in fields:
        out += struct.pack("<11sc4xB15x", name.encode(), typ.encode(), size)
    out += b"\x0D"
    for i, (fc, nm) in enumerate(records):
        out += b" " + str(i).ljust(12).encode() + b"2001" + fc.ljust(28).encode() + nm.encode("utf-8").ljust(100)
    return bytes(out + b"\x1A")


def shp(shapes):
    body = bytearray()
    for i, s in enumerate(shapes, 1):
        if s[0] == "pt":
            c = struct.pack("<idd", 1, s[1], s[2])
        else:   # polygon: bounding box, one part, 4 points
            x0, y0, x1, y1 = s[1:]
            pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y0)]
            c = struct.pack("<i4dii", 5, x0, y0, x1, y1, 1, len(pts)) + struct.pack("<i", 0) + \
                b"".join(struct.pack("<dd", *p) for p in pts)
        body += struct.pack(">ii", i, len(c) // 2) + c
    head = struct.pack(">i20xi", 9994, (100 + len(body)) // 2) + struct.pack("<ii32x32x", 1000, 1)
    return head + bytes(body)


HOME = (39.2720, -76.7320)          # a made-up point near Catonsville


def make_osm(path):
    pois = [("pharmacy", "CVS Pharmacy", (-76.7320, 39.2800)),        # ~0.55 mi north
            ("pharmacy", "Walgreens", (-76.7100, 39.2720)),           # ~1.2 mi east
            ("pharmacy", "Rite Aid", (-76.8000, 39.2720)),            # ~3.6 mi west
            ("pharmacy", "Far Pharmacy", (-77.5000, 39.6000)),
            ("supermarket", "Giant", (-76.7330, 39.2650)),
            ("cafe", "Starbucks", (-76.6100, 39.2900)),                # Baltimore-ish
            ("park", "Patapsco Valley State Park", (-76.7800, 39.2500)),
            ("university", "University of Maryland, Baltimore County", (-76.7110, 39.2550)),
            ("cafe", "True Grit Coffee", (-76.7120, 39.2560))]                 # on the UMBC campus
    pois_a = [("doityourself", "The Home Depot", (-76.7500, 39.2900, -76.7480, 39.2920))]
    pofw = [("jewish_orthodox", "Shomrei Emunah", (-76.7050, 39.3600))]
    traffic = [("fuel", "Shell", (-76.7300, 39.2730)), ("crossing", "", (-76.7310, 39.2725))]
    with zipfile.ZipFile(path, "w") as z:
        for layer, rows, kind in (("gis_osm_pois_free_1", pois, "pt"), ("gis_osm_pois_a_free_1", pois_a, "poly"),
                                  ("gis_osm_pofw_free_1", pofw, "pt"), ("gis_osm_traffic_free_1", traffic, "pt")):
            z.writestr(layer + ".dbf", dbf([(fc, nm) for fc, nm, _ in rows]))
            z.writestr(layer + ".shp", shp([(kind, *xy) for _, _, xy in rows]))
            z.writestr(layer + ".cpg", "UTF-8")
        z.writestr("gis_osm_roads_free_1.dbf", b"not read")


# ---- a tiny .osm.pbf, written by hand (protobuf) ------------------------------------------------------------------

def _vi(n):
    n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _zz(n):
    return (n << 1) ^ (n >> 63)


def _f(num, val):
    if isinstance(val, int):
        return _vi(num << 3) + _vi(val)
    return _vi(num << 3 | 2) + _vi(len(val)) + val


def _packed(vals, signed=False):
    return b"".join(_vi(_zz(v) if signed else v) for v in vals)


def _blob(kind, payload):
    import zlib as _z
    blob = _f(2, len(payload)) + _f(3, _z.compress(payload))
    head = _f(1, kind.encode()) + _f(3, len(blob))
    return struct.pack(">I", len(head)) + head + blob


def make_pbf(path):
    """Dense nodes (two pharmacies, a synagogue, an untagged corner), a plain node (a fuel station) and a way (a
    hardware store drawn as an outline, placed at its first corner, which is a dense node)."""
    strings = ["", "amenity", "pharmacy", "name", "CVS Pharmacy", "Walgreens", "place_of_worship", "religion",
               "jewish", "denomination", "orthodox", "Shomrei Emunah", "fuel", "Shell", "shop", "hardware",
               "The Home Depot", "building", "yes", "highway", "crossing", "parking"]
    si = {t: i for i, t in enumerate(strings)}
    gran = 100

    def raw(deg):
        return round(deg * 1e9 / gran)

    nodes = [(1, 39.2800, -76.7320, [("amenity", "pharmacy"), ("name", "CVS Pharmacy")]),
             (2, 39.2720, -76.7100, [("amenity", "pharmacy"), ("name", "Walgreens")]),
             (3, 39.3600, -76.7050, [("amenity", "place_of_worship"), ("religion", "jewish"),
                                     ("denomination", "orthodox"), ("name", "Shomrei Emunah")]),
             (4, 39.2725, -76.7310, [("highway", "crossing")]),
             (10, 39.2900, -76.7500, []),
             (11, 39.2920, -76.7480, []),
             (12, 39.2700, -76.7000, [("amenity", "parking")])]
    ids, lats, lons, kv = [], [], [], []
    prev = (0, 0, 0)
    for nid, lat, lon, tags in nodes:
        ids.append(nid - prev[0])
        lats.append(raw(lat) - prev[1])
        lons.append(raw(lon) - prev[2])
        prev = (nid, raw(lat), raw(lon))
        for k, v in tags:
            kv += [si[k], si[v]]
        kv.append(0)
    dense = _f(1, _packed(ids, True)) + _f(8, _packed(lats, True)) + _f(9, _packed(lons, True)) + _f(10, _packed(kv))
    plain = (_f(1, _zz(20)) + _f(2, _packed([si["amenity"], si["name"]])) + _f(3, _packed([si["fuel"], si["Shell"]]))
             + _f(8, _zz(raw(39.2730))) + _f(9, _zz(raw(-76.7300))))
    way = (_f(1, 100) + _f(2, _packed([si["shop"], si["name"], si["building"]]))
           + _f(3, _packed([si["hardware"], si["The Home Depot"], si["yes"]])) + _f(8, _packed([10, 1, -1, 0], True)))
    st = b"".join(_f(1, t.encode()) for t in strings)
    block = _f(1, st) + _f(2, _f(2, dense)) + _f(2, _f(1, plain)) + _f(2, _f(3, way)) + _f(17, gran)
    header = _f(4, b"OsmSchema-V0.6") + _f(4, b"DenseNodes")
    with open(path, "wb") as f:
        f.write(_blob("OSMHeader", header) + _blob("OSMData", block))


# ---- Gutenberg ---------------------------------------------------------------------------------------------------

def rdf(bid, title, author, born, died, downloads, lang="en", typ="Text", subjects=()):
    subj = "".join(f'<dcterms:subject><rdf:Description rdf:nodeID="s{i}"><dcam:memberOf '
                   f'rdf:resource="http://purl.org/dc/terms/LCSH"/><rdf:value>{s}</rdf:value></rdf:Description>'
                   f'</dcterms:subject>' for i, s in enumerate(subjects))
    return f"""<?xml version="1.0" encoding="utf-8"?>
<rdf:RDF xml:base="http://www.gutenberg.org/" xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
  xmlns:dcterms="http://purl.org/dc/terms/" xmlns:pgterms="http://www.gutenberg.org/2009/pgterms/"
  xmlns:dcam="http://purl.org/dc/dcam/">
  <pgterms:ebook rdf:about="ebooks/{bid}">
    <dcterms:creator><pgterms:agent rdf:about="2009/agents/68"><pgterms:name>{author}</pgterms:name>
      <pgterms:birthdate>{born}</pgterms:birthdate><pgterms:deathdate>{died}</pgterms:deathdate></pgterms:agent>
    </dcterms:creator>
    <dcterms:title>{title}</dcterms:title>
    <dcterms:language><rdf:Description rdf:nodeID="l"><rdf:value>{lang}</rdf:value></rdf:Description></dcterms:language>
    <pgterms:downloads>{downloads}</pgterms:downloads>
    {subj}
    <dcterms:type><rdf:Description rdf:nodeID="t"><dcam:memberOf rdf:resource="http://purl.org/dc/terms/DCMIType"/>
      <rdf:value>{typ}</rdf:value></rdf:Description></dcterms:type>
  </pgterms:ebook>
</rdf:RDF>""".encode()


def make_catalog(path):
    recs = {1342: rdf(1342, "Pride and Prejudice", "Austen, Jane", 1775, 1817, 70000, subjects=["Courtship -- Fiction"]),
            145: rdf(145, "Middlemarch", "Eliot, George", 1819, 1880, 9000, subjects=["Domestic fiction"]),
            2000: rdf(2000, "Don Quijote", "Cervantes Saavedra, Miguel de", 1547, 1616, 8000, lang="es"),
            10: rdf(10, "The King James Version of the Bible", "Anonymous", "", "", 5000, typ="Sound"),
            84: rdf(84, "Frankenstein; Or, The Modern Prometheus", "Shelley, Mary Wollstonecraft", 1797, 1851, 60000)}
    with tarfile.open(path, "w:bz2") as t:
        for bid, data in recs.items():
            ti = tarfile.TarInfo(f"cache/epub/{bid}/pg{bid}.rdf")
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))


BOOK = """The Project Gutenberg eBook of Pride and Prejudice

This eBook is for the use of anyone anywhere in the United States and most other parts of the world.

*** START OF THE PROJECT GUTENBERG EBOOK PRIDE AND PREJUDICE ***

PRIDE AND PREJUDICE

By Jane Austen

CONTENTS

Chapter 1

It is a truth universally acknowledged, that a single man in possession of a good fortune, must be in want of a
wife. However little known the feelings or views of such a man may be on his first entering a neighbourhood, this
truth is so well fixed in the minds of the surrounding families.

""" + ("More of the story goes on here, page after page. " * 30) + """

*** END OF THE PROJECT GUTENBERG EBOOK PRIDE AND PREJUDICE ***

Updated editions will replace the previous one.
"""

HARVEST1 = """<html><body>
<a href="http://aleph.gutenberg.org/1/3/4/1342/1342-8.zip">1342-8.zip</a>
<a href="http://aleph.gutenberg.org/1/3/4/1342/1342-0.zip">1342-0.zip</a>
<a href="http://aleph.gutenberg.org/1/4/145/145.zip">145.zip</a>
<a href="harvest?offset=40&amp;filetypes[]=txt&amp;langs[]=en">Next Page</a>
</body></html>"""
HARVEST2 = """<html><body><a href="http://aleph.gutenberg.org/8/84/84-0.zip">84-0.zip</a></body></html>"""


def zipped(text, name):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(name, text.encode("utf-8"))
    return b.getvalue()


# ---- Wikivoyage --------------------------------------------------------------------------------------------------

def make_voyage(path):
    from libzim.writer import Creator, Item, StringProvider, Hint

    class Page(Item):
        def __init__(self, p, title, body):
            super().__init__()
            self.p, self.t, self.b = p, title, body

        def get_path(self):
            return self.p

        def get_title(self):
            return self.t

        def get_mimetype(self):
            return "text/html"

        def get_contentprovider(self):
            return StringProvider(f"<html><head><title>{self.t}</title></head><body>{self.b}</body></html>")

        def get_hints(self):
            return {Hint.FRONT_ARTICLE: True}

    with Creator(path).config_indexing(True, "eng") as c:
        c.set_mainpath("Lisbon")
        c.add_metadata("Title", "test")
        c.add_metadata("Language", "eng")
        c.add_item(Page("Lisbon", "Lisbon",
                        "<p>Lisbon is the capital of Portugal, a city of hills, trams and tiled facades on the Tagus "
                        "estuary.</p><h2>Get in</h2><p>Humberto Delgado Airport is 7 km north of the centre; the red "
                        "metro line runs to it.</p><h2>Get around</h2><p>Tram 28 climbs through Alfama; buy a Viva "
                        "Viagem card for metro, trams and buses.</p><h2>See</h2><ul><li><b>Belém Tower</b>, a 16th "
                        "century fortress on the river.</li><li><b>Jerónimos Monastery</b>, Manueline cloisters."
                        "</li></ul><h2>Do</h2><p>Hear fado in a small Alfama tavern; take the ferry to Cacilhas "
                        "for the view back.</p><h2>Eat</h2><p>Try pastéis de nata in Belém and grilled sardines in "
                        "June.</p>"))


# ---- a stand-in for worldkb.Geo ----------------------------------------------------------------------------------

class FakeGeo:
    PLACES = {"baltimore": (1, "Baltimore", "US", "MD", 39.2904, -76.6122, 585708, 10, "America/New_York", "PPL"),
              "lisbon": (2, "Lisbon", "PT", "14", 38.7167, -9.1333, 517802, 45, "Europe/Lisbon", "PPLC")}

    def _names(self, q):
        out = []
        for k, p in self.PLACES.items():
            if p[1] in (q or ""):
                out.append(("place", p[0], k, 0, []))
        return out

    def place(self, pid):
        return next((p for p in self.PLACES.values() if p[0] == pid), None)

    def cname(self, iso):
        return iso


def main():
    tmp = tempfile.mkdtemp()

    # --- places ---------------------------------------------------------------------------------------------------
    z = os.path.join(tmp, "md.shp.zip")
    make_osm(z)
    rep = L.compile_osm(z, os.path.join(tmp, "local.db"))
    check("osm: every POI read, the traffic layer only for fuel", rep.get("pois") == 12 and
          rep.get("gis_osm_traffic_free_1") == 1, rep)
    loc = L.Local(os.path.join(tmp, "local.db"))
    lines = loc.lines("Where's the nearest pharmacy?", HOME)
    check("nearest pharmacy: closest three in order, with distance and direction",
          len(lines) == 1 and lines[0].startswith("- nearest pharmacy [OpenStreetMap, straight-line from home]: "
                                                  "CVS Pharmacy, 0.6 mi north; Walgreens, 1.2 mi east; Rite Aid"),
          lines)
    check("nearest pharmacy: the far one left out", "Far Pharmacy" not in lines[0], lines)
    lines = loc.lines("Is there a hardware store near me?", HOME)
    check("hardware store: a building's middle counts as its place", lines and "The Home Depot" in lines[0], lines)
    lines = loc.lines("closest gas station", HOME)
    check("gas station: from the traffic layer", lines and "Shell" in lines[0] and "mi" in lines[0], lines)
    lines = loc.lines("Where is the closest synagogue?", HOME)
    check("synagogue: places of worship by religion", lines and "Shomrei Emunah" in lines[0], lines)
    lines = loc.lines("Where's the nearest coffee shop in Baltimore?", HOME, ("Baltimore", 39.2904, -76.6122))
    check("a named town: distances from there", lines and "from Baltimore" in lines[0] and
          lines[0].index("Starbucks") < 80, lines)
    lines = loc.lines("How far is Patapsco Valley State Park?", HOME)
    check("a place by name: its kind and distance", lines and lines[0].startswith("- Patapsco Valley State Park "
                                                                                  "[OpenStreetMap]: a park"), lines)
    lines = loc.lines("What coffee shops are near UMBC?", HOME)       # 0.75.1: "near <a named place>", by initials
    check("coffee near UMBC: distances from the campus, the campus cafe first", lines and
          "from University of Maryland, Baltimore County" in lines[0] and lines[0].index("True Grit") < 120, lines)
    check("near a place by its full name too", "from University of Maryland" in
          (loc.lines("any cafes near University of Maryland Baltimore County?", HOME) or [""])[0])
    check("near + a kind of place is a places question", L.local_wanted("pharmacies around Catonsville")
          and not L.local_wanted("we sat near the window at dinner"))
    check("where is my phone: not a place", loc.lines("Where is my phone?", HOME) == [])
    check("no home and no town: nothing", loc.lines("Where's the nearest pharmacy?", None) == [])
    check("not a place question: nothing", loc.lines("How do I make pancakes?", HOME) == [])

    pbf = os.path.join(tmp, "md.osm.pbf")
    make_pbf(pbf)
    rep = L.compile_places(pbf, os.path.join(tmp, "local_pbf.db"))
    check("pbf: tagged nodes, a plain node and a way read; corners, crossings and parking left out",
          rep.get("pois") == 5 and rep.get("ways") == 1, rep)
    lp = L.Local(os.path.join(tmp, "local_pbf.db"))
    lines = lp.lines("Where's the nearest pharmacy?", HOME)
    check("pbf: nearest pharmacy with distance and direction",
          lines and lines[0].startswith("- nearest pharmacy [OpenStreetMap, straight-line from home]: "
                                        "CVS Pharmacy, 0.6 mi north; Walgreens, 1.2 mi east"), lines)
    lines = lp.lines("Is there a hardware store near me?", HOME)
    check("pbf: a way placed at its first corner", lines and "The Home Depot" in lines[0], lines)
    lines = lp.lines("closest gas station", HOME)
    check("pbf: a plain node", lines and "Shell" in lines[0], lines)
    lines = lp.lines("Where is the closest synagogue?", HOME)
    check("pbf: a synagogue by religion and denomination", lines and "Shomrei Emunah" in lines[0], lines)
    lp.db.close()

    # --- Wikivoyage -----------------------------------------------------------------------------------------------
    zim = os.path.join(tmp, "wikivoyage_en_all_nopic_2026-11.zim")
    make_voyage(zim)
    tr = L.Travel(zim)
    lines = tr.lines("What is there to do in Lisbon?", ["Lisbon"])
    check("travel: the Do section first", lines and lines[0].startswith("- Lisbon, Do [Wikivoyage]: Hear fado"),
          lines)
    lines = tr.lines("What should I see when I visit Lisbon?")
    check("travel: See keeps the sight names, found from the capitalised word",
          lines and lines[0].startswith("- Lisbon, See [Wikivoyage]:") and "Belém Tower" in lines[0], lines)
    q = "What should I see in Lisbon?"
    lines = tr.lines(q) if L.travel_wanted(q) else []
    check("travel: 'what should I see in' is a travel question", lines and lines[0].startswith("- Lisbon, See"), lines)
    check("travel: 'what should I do during a tornado' isn't", not L.travel_wanted("What should I do during a tornado?"))
    lines = tr.lines("How do I get around Lisbon on my trip?", ["Lisbon"])
    check("travel: Get around", lines and "Tram 28" in lines[0], lines)
    lines = tr.lines("Planning a trip to Lisbon", ["Lisbon"])
    check("travel: with no section asked, the introduction", lines and "Introduction" in lines[0], lines)
    check("travel: a non-travel question gets nothing", tr.lines("What is the capital of Portugal?", ["Lisbon"]) == [])

    # --- Gutenberg ------------------------------------------------------------------------------------------------
    tb = os.path.join(tmp, "rdf-files.tar.bz2")
    make_catalog(tb)
    rep = L.compile_catalog(tb, os.path.join(tmp, "books.db"))
    check("catalog: English texts only", rep.get("catalog") == 3, rep)
    bk = L.Books(os.path.join(tmp, "books.db"), os.path.join(tmp, "books"))
    lines = bk.lines("Who wrote Middlemarch?")
    check("who wrote: the author with dates, read the right way round",
          lines and lines[0].startswith("- Middlemarch [Project Gutenberg #145]: by George Eliot (1819-1880)"), lines)
    lines = bk.lines("Who is the author of Frankenstein?")
    check("title words found in a longer title", lines and "Mary Wollstonecraft Shelley" in lines[0], lines)
    check("not a book question: nothing", bk.lines("What is the weather in Middlemarch?") == [])
    text = L.strip_gutenberg(BOOK)
    check("text: header, licence and footer off", text.startswith("PRIDE AND PREJUDICE") and
          "Updated editions" not in text and "Project Gutenberg" not in text, text[:80])
    check("text: the opening is the story's first prose",
          L.opening(text).startswith("It is a truth universally acknowledged"), L.opening(text))
    links, nxt = L.harvest_links(HARVEST1, "https://www.gutenberg.org/robot/harvest?filetypes[]=txt&langs[]=en")
    check("harvest: book links and the next page",
          [b for b, _ in links] == [1342, 1342, 145] and nxt.startswith("https://www.gutenberg.org/robot/harvest?"
                                                                       "offset=40"), (links, nxt))

    # --- the whole library, through Knowledge ---------------------------------------------------------------------
    kroot = os.path.join(tmp, "k")
    kd = os.path.join(kroot, "knowledge")
    os.makedirs(kd)
    os.replace(zim, os.path.join(kd, os.path.basename(zim)))
    os.replace(os.path.join(tmp, "local.db"), os.path.join(kd, "local.db"))
    bk.db.close()
    os.replace(os.path.join(tmp, "books.db"), os.path.join(kd, "books.db"))
    opts = {"knowledge_food": False, "knowledge_wikipedia": False, "knowledge_science": False,
            "knowledge_world": False, "knowledge_guides": False, "knowledge_books_count": 2}
    k = Knowledge(kroot, opts)
    lib = k.library
    lib.geo_src = lambda: FakeGeo()
    lib.set_home(*HOME)
    check("all three parts open (no papers harvested here)",
          lib.parts_ready() == {"travel": True, "local": True, "books": True, "papers": False},
          lib.parts_ready())
    check("home kept in the status", k.status["library"]["home"] == [39.272, -76.732], k.status.get("library"))

    pages = {"https://www.gutenberg.org/robot/harvest?filetypes[]=txt&langs[]=en": HARVEST1,
             "https://www.gutenberg.org/robot/harvest?offset=40&filetypes[]=txt&langs[]=en": HARVEST2,
             "http://aleph.gutenberg.org/1/3/4/1342/1342-0.zip": zipped(BOOK, "1342-0.txt"),
             "http://aleph.gutenberg.org/8/84/84-0.zip": zipped(BOOK.replace("PRIDE AND PREJUDICE", "FRANKENSTEIN"),
                                                                "84-0.txt")}
    asked = []

    async def fake_get(s, url):
        asked.append(url)
        v = pages[url]
        return v.encode() if isinstance(v, str) else v

    lib._get = fake_get
    L.GUT_DELAY = 0
    os.makedirs(lib.raw, exist_ok=True)
    ok = asyncio.run(lib._texts(False))
    check("books: the two most downloaded fetched, the UTF-8 file preferred",
          ok and "http://aleph.gutenberg.org/1/3/4/1342/1342-0.zip" in asked and
          "http://aleph.gutenberg.org/1/4/145/145.zip" not in asked and
          os.path.exists(lib.books.text_path(84)), asked)
    check("books: the harvest stops once every wanted book has a link", len([u for u in asked if "harvest" in u]) == 2,
          asked)
    with gzip.open(lib.books.text_path(1342), "rt") as f:
        check("books: stored without Gutenberg's header", f.read().startswith("PRIDE AND PREJUDICE"))
    t = lib.books.text(1342, 0, 30)
    check("books: read a page at a time", t and t["text"] == "PRIDE AND PREJUDICE\n\nBy Jane A" and t["total"] > 1000,
          t)
    lines = k.library_lines("What's the first line of Pride and Prejudice?")
    check("first line: the opening and that the text is here",
          lines and "opens: \"It is a truth universally acknowledged" in lines[0] and
          "full text on this machine" in lines[0], lines)
    asked.clear()
    asyncio.run(lib._texts(False))
    check("books: nothing fetched again once they're here", asked == [], asked)

    pages[L.GEOFABRIK_INDEX] = json.dumps({"features": [
        {"properties": {"id": "maryland", "urls": {"pbf": "https://download.geofabrik.de/russia/maryland.osm.pbf"}}},
        {"properties": {"id": "us/maryland", "parent": "us",
                        "urls": {"pbf": "https://download.geofabrik.de/north-america/us/maryland-latest.osm.pbf"}}}]})
    url, kind = asyncio.run(lib._osm_url())
    check("places: the extract's address from Geofabrik's index",
          (url, kind) == ("https://download.geofabrik.de/north-america/us/maryland-latest.osm.pbf", "pbf"), url)

    lines = k.library_lines("What's the nearest pharmacy to me?")
    check("knowledge: nearest pharmacy from home", lines and "CVS Pharmacy" in lines[0], lines)
    lines = k.library_lines("What is there to do in Lisbon?")
    check("knowledge: travel from a town GeoNames names", lines and "[Wikivoyage]" in lines[0], lines)
    check("knowledge: never for codes", k.library_lines("What's the wifi password near me?") == [])
    ref = k.reference_lines("Where's the nearest pharmacy?")
    check("reference block of its own", LIBRARY_TAG in ref and "CVS Pharmacy" in ref, ref)
    check("a question that says 'me' is still a general one with the block in hand",
          general_question("What's the nearest pharmacy to me?", LOW_MATCH + "\n\n" + ref))
    check("a plain question about the user isn't", not general_question("What's my pharmacy's phone number?",
                                                                       LOW_MATCH + "\n\n" + ref))
    check("summary names the parts", k.summary()["library_ready"]["books"] is True)

    off = Knowledge(os.path.join(tmp, "k2"), {**opts, "knowledge_travel": False, "knowledge_local": False,
                                               "knowledge_books": False, "knowledge_papers": False, "knowledge_foodfacts": False, "knowledge_exercises": False, "knowledge_recalls": False, "knowledge_medlineplus": False, "knowledge_shelf": []})
    check("switched off: nothing due", not off.library.due())
    check("due while a part is missing", Knowledge(os.path.join(tmp, "k3"), opts).library.due())

    bad = os.path.join(tmp, "bad.zip")
    with open(bad, "w") as f:
        f.write("<html><body>Too many requests</body></html>")
    try:
        L.Library._check_archive(bad, "zip")
        msg = ""
    except RuntimeError as e:
        msg = str(e)
    check("an error page instead of the archive: said what came, deleted to try again",
          "isn't a zip file" in msg and "Too many requests" in msg and not os.path.exists(bad), msg)
    L.Library._check_archive(tb, "tar")
    check("a real tarball passes", os.path.exists(tb))

    if FAILS:
        print("FAILED:", FAILS)
        sys.exit(1)
    print("LIBRARY OK")


if __name__ == "__main__":
    main()
