"""More reference databases (0.79.0), shown on the Databases page (dbsearch.py):

    foodfacts  Open Food Facts, US products only: barcode, brand, ingredients, allergens and label nutrition. ODbL;
               one export of every product (about 0.9 GB gzipped), filtered while it streams, refreshed monthly.
    exercises  wger's exercise wiki: English names, muscles, equipment and how-to text. Each exercise carries its own
               Creative Commons licence and author, kept with it. wger's API, one page every 2 seconds, monthly.
    recalls    NHTSA vehicle and equipment recalls (public domain): make, model, year, component, defect, risk and
               remedy. The two flat files (before and since 2010, about 21 MB zipped), weekly. A VIN in the search box
               is decoded (model year and check digit here; make and model from NHTSA's free vPIC service when online,
               kept after) and its recalls are listed.
    health     MedlinePlus health topics (NIH, public domain): plain-language summaries, other names, related topics.
               The newest English and Spanish XML (about 5 MB zipped), English kept, weekly.

Each part downloads inside the knowledge download window into kdir/extras_raw, is parsed into its own SQLite file with
a full-text index (built in a .tmp file and moved into place, so a half-built database is never read), and is reported
on its own: one source down doesn't hold the others back. Nothing here is personal data.
"""
import asyncio
import csv
import gzip
import html
import io
import json
import logging
import os
import re
import sqlite3
import time
import zipfile
from xml.etree import ElementTree as ET

log = logging.getLogger("homemind.extras")

UA = "HomeMind/0.79 (Home Assistant add-on; offline reference copy; github.com/Yitz42/home-mind)"
PARTS = ("foodfacts", "exercises", "recalls", "health")
REFRESH_DAYS = {"foodfacts": 30, "exercises": 30, "recalls": 7, "health": 7}
VERSION = {"foodfacts": 1, "exercises": 1, "recalls": 1, "health": 1}

OFF_CSV = "https://static.openfoodfacts.org/data/en.openfoodfacts.org.products.csv.gz"
WGER_API = "https://wger.de/api/v2/exerciseinfo/?limit=100&offset={}"
WGER_EN = 2                                  # wger's language id for English
RCL_ZIPS = ("https://static.nhtsa.gov/odi/ffdd/rcl/FLAT_RCL_POST_2010.zip",
            "https://static.nhtsa.gov/odi/ffdd/rcl/FLAT_RCL_PRE_2010.zip")
VPIC = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{}?format=json"
MPLUS_INDEX = "https://medlineplus.gov/xml.html"
MPLUS_ZIP = re.compile(r'href="((?:https://medlineplus\.gov)?/xml/mplus_topics_compressed_(\d{4}-\d{2}-\d{2})\.zip)"')

# the recall flat file's fields, in order (NHTSA's RCL.txt); later fields are optional
RCL_FIELDS = ("record_id", "campno", "make", "model", "year", "mfgcampno", "component", "mfr", "begin", "end",
              "type", "affected", "odate", "influenced", "mfgtxt", "rcdate", "datea", "rpno", "fmvss", "defect",
              "consequence", "remedy", "notes", "cmpt_id", "mfr_comp_name", "mfr_comp_desc", "mfr_comp_ptno",
              "do_not_drive", "park_outside")
CAMPNO = re.compile(r"^\d{2}[A-Z]\d{6}$")
VIN = re.compile(r"\b([A-HJ-NPR-Z0-9]{17})\b", re.I)
VIN_YEARS = "ABCDEFGHJKLMNPRSTVWXY123456789"     # position 10, from 1980 (A) in 30-year cycles
VIN_VAL = {**{str(d): d for d in range(10)}, **dict(zip("ABCDEFGH", range(1, 9))), **dict(zip("JKLMN", range(1, 6))),
           "P": 7, "R": 9, **dict(zip("STUVWXYZ", range(2, 10)))}
VIN_W = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)
STOP = {"the", "a", "an", "of", "for", "and", "or", "in", "on", "to", "with", "my", "any", "is", "are", "what", "recall",
        "recalls", "how", "do", "i"}


def strip_html(s):
    s = re.sub(r"(?i)<\s*(br|/p|/li|/h\d)\s*/?>", "\n", s or "")
    s = re.sub(r"(?i)<li[^>]*>", "• ", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", s)).strip()


def fts_query(q, prefix=True):
    """A safe FTS5 query: the query's words, each quoted (and the last a prefix), all required."""
    words = [w for w in re.findall(r"[\w'’-]+", (q or "").lower()) if w not in STOP]
    words = [w.replace('"', "") for w in words][:8]
    if not words:
        return ""
    parts = [f'"{w}"' for w in words]
    if prefix and len(words[-1]) >= 3:
        parts[-1] += "*"
    return " ".join(parts)


def num(v):
    try:
        f = float(v)
        return f if f == f and abs(f) < 1e7 else None   # NaN and nonsense out
    except (TypeError, ValueError):
        return None


# ---- VINs ------------------------------------------------------------------------------------------------------------

def vin_check(vin):
    """True when the VIN's check digit (position 9) is right: required in North America since 1981."""
    v = vin.upper()
    if len(v) != 17 or any(c not in VIN_VAL for c in v):
        return False
    total = sum(VIN_VAL[c] * w for c, w in zip(v, VIN_W)) % 11
    return v[8] == ("X" if total == 10 else str(total))


def vin_year(vin, now_year=None):
    """The model year from position 10: the latest year that code means, not after next year."""
    c = vin.upper()[9]
    if c not in VIN_YEARS:
        return None
    y = 1980 + VIN_YEARS.index(c)
    limit = (now_year or time.localtime().tm_year) + 1
    while y + 30 <= limit:
        y += 30
    return y


# ---- the databases -------------------------------------------------------------------------------------------------

class DB:
    """One read-only SQLite database, opened if it's there."""
    def __init__(self, path):
        self.path = path
        self.db = None
        self.meta = {}
        self.open()

    def open(self):
        self.close()
        if os.path.exists(self.path):
            try:
                self.db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
                self.meta = dict(self.db.execute("SELECT k, v FROM meta").fetchall())
            except sqlite3.Error as e:
                log.warning("%s not opened: %s", self.path, e)
                self.db = None

    def close(self):
        if self.db is not None:
            try:
                self.db.close()
            except sqlite3.Error:
                pass
        self.db = None

    def q(self, sql, args=()):
        return self.db.execute(sql, args).fetchall()


def _new_db(path, schema, meta):
    tmp = path + ".tmp"
    for p in (tmp, tmp + "-journal"):
        if os.path.exists(p):
            os.remove(p)
    db = sqlite3.connect(tmp)
    db.execute("PRAGMA journal_mode=OFF")
    db.execute("PRAGMA synchronous=OFF")
    db.executescript("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);" + schema)
    db.executemany("INSERT INTO meta VALUES (?, ?)", [(k, str(v)) for k, v in meta.items()])
    return db, tmp


def _finish_db(db, tmp, path, fts):
    db.execute(f"INSERT INTO {fts}({fts}) VALUES ('rebuild')")
    db.commit()
    db.execute("VACUUM")
    db.close()
    os.replace(tmp, path)


# Open Food Facts --------------------------------------------------------------------------------------------------

OFF_SCHEMA = """
CREATE TABLE products (code TEXT PRIMARY KEY, name TEXT, brands TEXT, quantity TEXT, serving TEXT, ingredients TEXT,
  allergens TEXT, traces TEXT, kcal REAL, protein REAL, carbs REAL, fat REAL, fiber REAL, sugar REAL, sodium_mg REAL,
  grade TEXT);
CREATE VIRTUAL TABLE products_fts USING fts5(name, brands, content='products', content_rowid='rowid',
  tokenize='unicode61 remove_diacritics 2');
"""


def _tags(s):
    """'en:milk,en:soybeans' -> 'milk, soybeans'."""
    return ", ".join(t.split(":", 1)[-1].replace("-", " ") for t in (s or "").split(",") if t.strip())


def parse_off(src, path, country="en:united-states", limit=None):
    """Stream the gzipped tab-separated export into path, keeping one country's named products. Returns the count."""
    csv.field_size_limit(1 << 24)
    db, tmp = _new_db(path, OFF_SCHEMA, {"version": VERSION["foodfacts"], "source": "Open Food Facts (ODbL)",
                                         "built": int(time.time())})
    n, batch = 0, []
    opener = gzip.open if src.endswith(".gz") else open
    with opener(src, "rt", encoding="utf-8", errors="replace", newline="") as f:
        rows = csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        head = next(rows)
        ix = {h: i for i, h in enumerate(head)}

        def col(r, *names):
            for nm in names:
                i = ix.get(nm)
                if i is not None and i < len(r) and r[i].strip():
                    return r[i].strip()
            return ""
        need = ix.get("countries_tags")
        if need is None or "code" not in ix:
            raise RuntimeError("Open Food Facts export: the columns changed (no code or countries_tags)")
        for r in rows:
            if len(r) <= need or country not in r[need]:
                continue
            code, name = col(r, "code"), col(r, "product_name_en", "product_name")
            if not code or not name:
                continue
            kcal = num(col(r, "energy-kcal_100g"))
            if kcal is None and num(col(r, "energy_100g")) is not None:
                kcal = round(num(col(r, "energy_100g")) / 4.184, 1)
            sod = num(col(r, "sodium_100g"))
            batch.append((code, name[:300], col(r, "brands")[:200], col(r, "quantity")[:80], col(r, "serving_size")[:80],
                          col(r, "ingredients_text_en", "ingredients_text")[:4000],
                          _tags(col(r, "allergens_tags")) or col(r, "allergens_en", "allergens")[:400],
                          _tags(col(r, "traces_tags")) or col(r, "traces_en", "traces")[:400],
                          kcal, num(col(r, "proteins_100g")), num(col(r, "carbohydrates_100g")), num(col(r, "fat_100g")),
                          num(col(r, "fiber_100g")), num(col(r, "sugars_100g")),
                          round(sod * 1000, 1) if sod is not None else None,
                          col(r, "nutriscore_grade", "nutrition_grade_fr")[:2]))
            if len(batch) >= 5000:
                db.executemany("INSERT OR REPLACE INTO products VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", batch)
                n += len(batch)
                batch = []
                if limit and n >= limit:
                    break
    if batch:
        db.executemany("INSERT OR REPLACE INTO products VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", batch)
        n += len(batch)
    db.execute("INSERT OR REPLACE INTO meta VALUES ('products', ?)", (str(n),))
    if not n:
        db.close()
        os.remove(tmp)
        raise RuntimeError("Open Food Facts export: no US products found")
    _finish_db(db, tmp, path, "products_fts")
    return n


def barcode_forms(q):
    """A barcode as typed, and the forms it's stored under (UPC-A 12 digits is EAN-13 with a leading 0)."""
    d = re.sub(r"\D", "", q or "")
    if not 8 <= len(d) <= 14:
        return []
    forms = {d, d.lstrip("0"), d.zfill(13), d.zfill(12) if len(d) <= 12 else d}
    return [f for f in forms if f]


# wger exercises ---------------------------------------------------------------------------------------------------

EX_SCHEMA = """
CREATE TABLE exercises (id INTEGER PRIMARY KEY, name TEXT, aliases TEXT, category TEXT, muscles TEXT, muscles2 TEXT,
  equipment TEXT, description TEXT, license TEXT, author TEXT, image TEXT);
CREATE VIRTUAL TABLE exercises_fts USING fts5(name, aliases, category, muscles, equipment, description,
  content='exercises', content_rowid='id');
"""


def wger_rows(page):
    """One API page -> rows for the English exercises in it."""
    out = []
    for e in page.get("results") or []:
        tr = next((t for t in e.get("translations") or [] if t.get("language") == WGER_EN), None)
        if not tr or not (tr.get("name") or "").strip():
            continue
        names = lambda ms: ", ".join(dict.fromkeys((m.get("name_en") or m.get("name") or "").strip()  # noqa: E731
                                                   for m in ms or [] if (m.get("name_en") or m.get("name"))))
        lic = e.get("license") or {}
        img = next((i.get("image") for i in e.get("images") or [] if i.get("is_main")), None) or \
            next((i.get("image") for i in e.get("images") or []), None)
        out.append((e["id"], tr["name"].strip()[:200],
                    ", ".join(a.get("alias", "") for a in tr.get("aliases") or [] if a.get("alias"))[:300],
                    ((e.get("category") or {}).get("name") or "")[:60], names(e.get("muscles")),
                    names(e.get("muscles_secondary")),
                    ", ".join(q.get("name", "") for q in e.get("equipment") or [] if q.get("name")),
                    strip_html(tr.get("description") or "")[:6000],
                    lic.get("short_name") or "",
                    (tr.get("license_author") or e.get("license_author") or "")[:200], img))
    return out


def write_exercises(path, rows):
    db, tmp = _new_db(path, EX_SCHEMA, {"version": VERSION["exercises"], "source": "wger.de", "built": int(time.time())})
    db.executemany("INSERT OR REPLACE INTO exercises VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    db.execute("INSERT OR REPLACE INTO meta VALUES ('exercises', ?)", (str(len(rows)),))
    _finish_db(db, tmp, path, "exercises_fts")
    return len(rows)


# NHTSA recalls ----------------------------------------------------------------------------------------------------

RCL_SCHEMA = """
CREATE TABLE recalls (id INTEGER PRIMARY KEY, campno TEXT, make TEXT, model TEXT, year INTEGER, component TEXT,
  mfr TEXT, type TEXT, affected INTEGER, report_date TEXT, defect TEXT, consequence TEXT, remedy TEXT, notes TEXT,
  do_not_drive INTEGER, park_outside INTEGER);
CREATE INDEX recalls_mmy ON recalls(make, model, year);
CREATE INDEX recalls_camp ON recalls(campno);
CREATE VIRTUAL TABLE recalls_fts USING fts5(make, model, component, defect, content='recalls', content_rowid='id');
"""


def rcl_rows(lines):
    """Lines of a recall flat file -> (rows, skipped). A line whose campaign number isn't one is skipped."""
    out, skipped = [], 0
    for ln in lines:
        f = ln.rstrip("\r\n").split("\t")
        if len(f) < 23 or not CAMPNO.match(f[1].strip()):
            skipped += 1
            continue
        d = dict(zip(RCL_FIELDS, (x.strip() for x in f)))
        yr = int(d["year"]) if d["year"].isdigit() and d["year"] != "9999" else None
        try:
            aff = int(d.get("affected") or 0)
        except ValueError:
            aff = 0
        out.append((d["campno"], d["make"].upper(), d["model"].upper(), yr, d["component"], d["mfr"], d["type"], aff,
                    d.get("rcdate") or d.get("odate") or "", d["defect"], d["consequence"], d["remedy"], d["notes"],
                    1 if (d.get("do_not_drive") or "").upper().startswith("Y") else 0,
                    1 if (d.get("park_outside") or "").upper().startswith("Y") else 0))
    return out, skipped


def parse_recalls(zips, path):
    db, tmp = _new_db(path, RCL_SCHEMA, {"version": VERSION["recalls"], "source": "NHTSA", "built": int(time.time())})
    n = bad = 0
    for z in zips:
        with zipfile.ZipFile(z) as zf:
            for name in zf.namelist():
                if not name.lower().endswith(".txt"):
                    continue
                with zf.open(name) as fh:
                    text = io.TextIOWrapper(fh, encoding="cp1252", errors="replace", newline="")
                    chunk = []
                    for ln in text:
                        chunk.append(ln)
                        if len(chunk) >= 20000:
                            rows, sk = rcl_rows(chunk)
                            db.executemany("INSERT INTO recalls VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                            n, bad, chunk = n + len(rows), bad + sk, []
                    rows, sk = rcl_rows(chunk)
                    db.executemany("INSERT INTO recalls VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                    n, bad = n + len(rows), bad + sk
    if not n or bad > n:
        db.close()
        os.remove(tmp)
        raise RuntimeError(f"NHTSA recall files: {n} rows read, {bad} not understood (has the layout changed?)")
    camps = db.execute("SELECT COUNT(DISTINCT campno) FROM recalls").fetchone()[0]
    db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", [("rows", str(n)), ("campaigns", str(camps))])
    _finish_db(db, tmp, path, "recalls_fts")
    return camps


# MedlinePlus ------------------------------------------------------------------------------------------------------

MP_SCHEMA = """
CREATE TABLE topics (id INTEGER PRIMARY KEY, title TEXT, url TEXT, also TEXT, groups TEXT, summary TEXT, see TEXT,
  related TEXT, institute TEXT);
CREATE VIRTUAL TABLE topics_fts USING fts5(title, also, summary, content='topics', content_rowid='id',
  tokenize='porter unicode61');
"""


def mplus_rows(fh):
    """MedlinePlus health-topic XML -> rows for the English topics."""
    out = []
    for _, el in ET.iterparse(fh, events=("end",)):
        if el.tag != "health-topic":
            continue
        if el.get("language", "English") == "English":
            txt = lambda tag: [(x.text or "").strip() for x in el.findall(tag) if (x.text or "").strip()]  # noqa: E731
            inst = el.find("primary-institute")
            out.append((int(el.get("id") or 0) or None, el.get("title", ""), el.get("url", ""),
                        ", ".join(txt("also-called")), ", ".join(txt("group")),
                        strip_html(el.findtext("full-summary") or "")[:20000], ", ".join(txt("see-reference")),
                        ", ".join(r.text.strip() for r in el.findall("related-topic") if (r.text or "").strip()),
                        (inst.text or "").strip() if inst is not None else ""))
        el.clear()
    return [r for r in out if r[0] and r[1]]


def parse_mplus(src, path, date=""):
    with zipfile.ZipFile(src) as zf:
        name = next((n for n in zf.namelist() if n.lower().endswith(".xml")), None)
        if not name:
            raise RuntimeError("MedlinePlus zip: no XML inside")
        with zf.open(name) as fh:
            rows = mplus_rows(fh)
    if not rows:
        raise RuntimeError("MedlinePlus XML: no English topics")
    db, tmp = _new_db(path, MP_SCHEMA, {"version": VERSION["health"], "source": "MedlinePlus", "date": date,
                                        "built": int(time.time()), "topics": len(rows)})
    db.executemany("INSERT OR REPLACE INTO topics VALUES (?,?,?,?,?,?,?,?,?)", rows)
    _finish_db(db, tmp, path, "topics_fts")
    return len(rows)


# ---- the part manager -------------------------------------------------------------------------------------------

class Extras:
    def __init__(self, kdir, opts=None, status=None, save=None, in_window=None, download=None):
        o = opts or {}
        self.dir = kdir
        self.raw = os.path.join(kdir, "extras_raw")
        self.want = {"foodfacts": o.get("knowledge_foodfacts", True) is not False,
                     "exercises": o.get("knowledge_exercises", True) is not False,
                     "recalls": o.get("knowledge_recalls", True) is not False,
                     "health": o.get("knowledge_medlineplus", True) is not False}
        self.status = status if status is not None else {}
        self._save = save or (lambda: None)
        self.in_window = in_window or (lambda: True)
        self.download = download
        self.path = {p: os.path.join(kdir, f"{p}.db") for p in PARTS}
        self.db = {p: DB(self.path[p]) for p in PARTS}
        self.vin_cache_path = os.path.join(kdir, "vin_cache.json")
        self.online = True                           # tests turn the vPIC look-up off

    @property
    def st(self):
        return self.status.setdefault("extras", {"state": "not started"})

    def _part(self, name, **kw):
        self.st.setdefault("parts", {}).setdefault(name, {}).update(kw)
        self._save()

    def parts_ready(self):
        return {p: self.db[p].db is not None for p in PARTS}

    def ready(self):
        return any(self.parts_ready().values())

    def _stale(self, p, now=None):
        d = self.db[p]
        if d.db is None or str(d.meta.get("version")) != str(VERSION[p]):
            return True
        fetched = (self.st.get("parts", {}).get(p, {}).get("fetched")) or int(d.meta.get("built") or 0)
        return (now or time.time()) - fetched > REFRESH_DAYS[p] * 86400

    def due(self, now=None):
        return any(self.want[p] and self._stale(p, now) for p in PARTS)

    async def build(self, force_window=False):
        os.makedirs(self.raw, exist_ok=True)
        st = self.st
        st.update(state="downloading", error="", tried=time.time())
        self._save()
        rw = not force_window
        steps = {"recalls": self._recalls, "health": self._health, "exercises": self._exercises,
                 "foodfacts": self._foodfacts}          # small ones first
        finished = True
        for name, step in steps.items():
            if not (self.want[name] and self._stale(name)):
                continue
            if rw and not self.in_window():
                finished = False
                break
            try:
                self._part(name, state="downloading", error="")
                n = await step(rw)
                if n is False:
                    self._part(name, state="download paused")
                    finished = False
                    continue
                self.db[name].open()
                if name == "recalls":
                    self._make_set = self._all_make_list = None
                self._part(name, state="ready", count=n, fetched=time.time())
            except Exception as e:  # noqa: BLE001 - one source down shouldn't hold back the others
                log.exception("extras %s", name)
                self._part(name, state="error", error=str(e)[:200])
        st.update(state="ready" if finished else "paused until the download window")
        self._save()
        return finished

    async def _fetch(self, url, dest, rw):
        """Download fresh (a previous copy is replaced)."""
        if os.path.exists(dest):
            os.remove(dest)
        return await self.download(url, dest, "extras_dl", respect_window=rw, headers={"User-Agent": UA})

    async def _recalls(self, rw):
        zips = []
        for i, url in enumerate(RCL_ZIPS):
            dest = os.path.join(self.raw, f"recalls_{i}.zip")
            if not await self._fetch(url, dest, rw):
                return False
            zips.append(dest)
        n = await asyncio.to_thread(parse_recalls, zips, self.path["recalls"])
        for z in zips:
            os.remove(z)
        return n

    async def _health(self, rw):
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
            async with s.get(MPLUS_INDEX, headers={"User-Agent": UA}) as r:
                if r.status != 200:
                    raise RuntimeError(f"MedlinePlus: HTTP {r.status}")
                page = await r.text()
        found = sorted(MPLUS_ZIP.findall(page), key=lambda m: m[1])
        if not found:
            raise RuntimeError("MedlinePlus: no topic file listed on its XML page")
        href, date = found[-1]
        from urllib.parse import urljoin
        url = urljoin(MPLUS_INDEX, href)
        dest = os.path.join(self.raw, "mplus.zip")
        if not await self._fetch(url, dest, rw):
            return False
        n = await asyncio.to_thread(parse_mplus, dest, self.path["health"], date)
        os.remove(dest)
        return n

    async def _exercises(self, rw):
        import aiohttp
        rows, url, pages = [], WGER_API.format(0), 0
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as s:
            while url and pages < 200:
                if rw and not self.in_window():
                    return False
                for attempt in range(4):
                    async with s.get(url, headers={"User-Agent": UA, "Accept": "application/json"}) as r:
                        if r.status in (429, 503) and attempt < 3:
                            await asyncio.sleep(30)
                            continue
                        if r.status != 200:
                            raise RuntimeError(f"wger: HTTP {r.status}")
                        page = await r.json()
                        break
                rows += wger_rows(page)
                url, pages = page.get("next"), pages + 1
                self._part("exercises", state=f"downloading (page {pages})")
                if url:
                    await asyncio.sleep(2)
        if not rows:
            raise RuntimeError("wger: no English exercises")
        return await asyncio.to_thread(write_exercises, self.path["exercises"], rows)

    async def _foodfacts(self, rw):
        dest = os.path.join(self.raw, "off.csv.gz")
        part = dest + ".part"
        if not os.path.exists(part) and os.path.exists(dest):
            os.remove(dest)                             # a finished copy from last month: start fresh
        if not await self.download(OFF_CSV, dest, "extras_dl", respect_window=rw, headers={"User-Agent": UA}):
            return False
        n = await asyncio.to_thread(parse_off, dest, self.path["foodfacts"])
        os.remove(dest)
        return n

    # ---- look-ups -------------------------------------------------------------------------------------------------
    FOOD_COLS = "code, name, brands, quantity, serving, ingredients, allergens, traces, kcal, protein, carbs, fat, " \
                "fiber, sugar, sodium_mg, grade"

    def product(self, code):
        """The product with exactly this code (one barcode can be filed under more than one form of it), or None."""
        r = self.db["foodfacts"].q(f"SELECT {self.FOOD_COLS} FROM products WHERE code = ? LIMIT 1", (str(code),))
        return dict(zip([c.strip() for c in self.FOOD_COLS.split(",")], r[0])) if r else None

    def food(self, q, n=5):
        d = self.db["foodfacts"]
        cols = self.FOOD_COLS
        codes = barcode_forms(q)
        rows = []
        if codes and re.fullmatch(r"[\d\s-]+", q.strip()):
            rows = d.q(f"SELECT {cols} FROM products WHERE code IN ({','.join('?' * len(codes))}) LIMIT 1", codes)
        if not rows:
            fq = fts_query(q)
            if fq:
                rows = d.q(f"SELECT {', '.join('p.' + c.strip() for c in cols.split(','))} FROM products_fts f "
                           "JOIN products p ON p.rowid = f.rowid WHERE products_fts MATCH ? "
                           "ORDER BY bm25(products_fts, 4.0, 1.0) LIMIT ?", (fq, n))
        keys = [c.strip() for c in cols.split(",")]
        return [dict(zip(keys, r)) for r in rows]

    def exercises(self, q, n=5):
        fq = fts_query(q)
        if not fq:
            return []
        keys = ("id", "name", "aliases", "category", "muscles", "muscles2", "equipment", "description", "license",
                "author", "image")
        rows = self.db["exercises"].q(
            f"SELECT {', '.join('e.' + k for k in keys)} FROM exercises_fts f JOIN exercises e ON e.id = f.rowid "
            "WHERE exercises_fts MATCH ? ORDER BY bm25(exercises_fts, 6.0, 4.0, 2.0, 2.0, 2.0, 1.0) LIMIT ?", (fq, n))
        return [dict(zip(keys, r)) for r in rows]

    def exercise(self, eid):
        keys = ("id", "name", "aliases", "category", "muscles", "muscles2", "equipment", "description", "license",
                "author", "image")
        r = self.db["exercises"].q(f"SELECT {', '.join(keys)} FROM exercises WHERE id = ?", (eid,))
        return dict(zip(keys, r[0])) if r else None

    def health(self, q, n=5):
        fq = fts_query(q)
        if not fq:
            return []
        keys = ("id", "title", "url", "also", "groups", "summary", "see", "related", "institute")
        d = self.db["health"]
        low = q.strip().lower()
        exact = d.q(f"SELECT {', '.join(keys)} FROM topics WHERE lower(title) = ? OR "
                    "(',' || replace(lower(also), ', ', ',') || ',') LIKE ? LIMIT 1", (low, f"%,{low},%"))
        rows = exact + [r for r in d.q(
            f"SELECT {', '.join('t.' + k for k in keys)} FROM topics_fts f JOIN topics t ON t.id = f.rowid "
            "WHERE topics_fts MATCH ? ORDER BY bm25(topics_fts, 8.0, 4.0, 1.0) LIMIT ?", (fq, n)) if r not in exact]
        return [dict(zip(keys, r)) for r in rows[:n]]

    def topic(self, tid):
        keys = ("id", "title", "url", "also", "groups", "summary", "see", "related", "institute")
        r = self.db["health"].q(f"SELECT {', '.join(keys)} FROM topics WHERE id = ?", (tid,))
        return dict(zip(keys, r[0])) if r else None

    # recalls
    def _vin_cache(self):
        try:
            with open(self.vin_cache_path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def decode_vin(self, vin):
        """{vin, valid, year, make?, model?, source}: model year and check digit here, make and model from NHTSA."""
        vin = vin.upper()
        out = {"vin": vin, "valid": vin_check(vin), "year": vin_year(vin), "source": "VIN"}
        cache = self._vin_cache()
        if vin in cache:
            out.update(cache[vin])
            return out
        if not self.online:
            return out
        try:
            import urllib.request
            req = urllib.request.Request(VPIC.format(vin), headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=10) as r:
                res = (json.load(r).get("Results") or [{}])[0]
            got = {k: (res.get(src) or "").strip() for k, src in (("make", "Make"), ("model", "Model"),
                                                                   ("trim", "Trim"), ("body", "BodyClass"))}
            if res.get("ModelYear", "").isdigit():
                got["year"] = int(res["ModelYear"])
            if got.get("make"):
                got["source"] = "NHTSA vPIC"
                cache[vin] = got
                try:
                    with open(self.vin_cache_path + ".tmp", "w") as f:
                        json.dump(dict(list(cache.items())[-500:]), f)
                    os.replace(self.vin_cache_path + ".tmp", self.vin_cache_path)
                except OSError:
                    pass
                out.update(got)
        except Exception as e:  # noqa: BLE001 - offline is fine: the year and check digit still stand
            log.info("vPIC decode failed: %s", e)
        return out

    def _all_makes(self):
        if getattr(self, "_all_make_list", None) is None:
            try:
                self._all_make_list = sorted((m for (m,) in self.db["recalls"].q("SELECT DISTINCT make FROM recalls")
                                              if m and len(m) >= 2), key=len, reverse=True)
            except Exception:  # noqa: BLE001
                self._all_make_list = []
        return self._all_make_list

    def find_make(self, q):
        """(make, the query without it): the longest make NHTSA lists that the query names, as a whole word."""
        up = (q or "").upper()
        for mk in self._all_makes():
            m = re.search(rf"(?<![A-Z0-9]){re.escape(mk)}(?![A-Z0-9])", up)
            if m:
                return mk, (q[:m.start()] + " " + q[m.end():])
        return None, q

    def models_for(self, make, years, text):
        """(matching models, every model NHTSA lists for the make in those years). Spaces and dashes don't count
        ("RX 450h" is RX450H), a hybrid's "h" matches "Hybrid" either way (RX450H and RX HYBRID), and a model's
        start matches its versions ("RX" finds RX350 and RX HYBRID)."""
        sql, args = "SELECT DISTINCT model FROM recalls WHERE make = ?", [make]
        if years:
            sql += f" AND year IN ({','.join('?' * len(years))})"
            args += years
        listed = [m for (m,) in self.db["recalls"].q(sql, args) if m]
        words = re.sub(r"\b(?:recalls?|recalled|any|are|there|is|on|for|of|my|a|an|the|car|truck|suv|vehicle|van|"
                       r"open|check|model|year|what|which|has|have|had|been|ever|me|show|list|find)\b", " ", text or "",
                       flags=re.I)
        key = re.sub(r"[^A-Z0-9]", "", words.upper())
        if not key:
            return listed, listed
        hy = re.fullmatch(r"([A-Z]+)(\d+)H", key)
        hyw = re.fullmatch(r"([A-Z]+?)(\d*)HYBRID", key)
        out = []
        for m in listed:
            mk = re.sub(r"[^A-Z0-9]", "", m.upper())
            if mk == key or (len(key) >= 2 and mk.startswith(key) and not key[-1].isdigit()) or \
                    (len(key) >= 2 and key[-1].isdigit() and re.fullmatch(re.escape(key) + r"[A-Z]{0,4}", mk)) or \
                    (hy and mk in (hy.group(1) + "HYBRID", hy.group(1) + hy.group(2) + "HYBRID")) or \
                    (hyw and re.fullmatch(re.escape(hyw.group(1)) + (re.escape(hyw.group(2)) if hyw.group(2) else r"\d+")
                                          + "H", mk)):
                out.append(m)
        return out, listed

    def recalls(self, q, n=5):
        """(campaigns, vin): campaigns grouped from the rows; vin is the decoded VIN when the query held one. When the
        query names a make and a model NHTSA doesn't list for it, self.hint holds (make, years, the models it does)."""
        d = self.db["recalls"]
        vin = None
        self.hint = None
        m = VIN.search(q or "")
        where, args = [], []
        if m and re.search(r"\d", m.group(1)) and re.search(r"[A-Z]", m.group(1), re.I):
            vin = self.decode_vin(m.group(1))
            if not vin.get("make"):
                return [], vin
            years = [vin["year"]] if vin.get("year") else []
            models, listed = self.models_for(vin["make"].upper(), years, vin.get("model", ""))
            if not models:
                self.hint = (vin["make"].upper(), years, listed)
                return [], vin
            where += ["make = ?", f"model IN ({','.join('?' * len(models))})"]
            args += [vin["make"].upper()] + models
            if years:
                where.append("year = ?")
                args.append(years[0])
        else:
            years = [int(y) for y in re.findall(r"\b(19[5-9]\d|20[0-4]\d)\b", q or "")]
            rest = re.sub(r"\b(19[5-9]\d|20[0-4]\d)\b", " ", q or "")
            make, after = self.find_make(rest) if not re.fullmatch(r"\s*\d{2}[A-Za-z]\d{6}\s*", rest) else (None, rest)
            if make:
                models, listed = self.models_for(make, years, after)
                fq = fts_query(after, prefix=False) if not models else ""
                if models:
                    where += ["make = ?", f"model IN ({','.join('?' * len(models))})"]
                    args += [make] + models
                elif fq and d.q("SELECT 1 FROM recalls WHERE make = ? AND id IN (SELECT rowid FROM recalls_fts WHERE "
                                "recalls_fts MATCH ?)" + (f" AND year IN ({','.join('?' * len(years))})" if years else "")
                                + " LIMIT 1", [make, fq] + years):
                    # "honda airbag inflator": the words aren't a model, so they're searched within the make
                    where += ["make = ?", "id IN (SELECT rowid FROM recalls_fts WHERE recalls_fts MATCH ?)"]
                    args += [make, fq]
                else:
                    self.hint = (make, years, listed)
                    return [], None
            elif re.fullmatch(r"\s*\d{2}[A-Za-z]\d{6}\s*", rest):
                where.append("campno = ?")
                args.append(rest.strip().upper())
            else:
                fq = fts_query(rest, prefix=False)
                if not fq:
                    return [], None
                where.append("id IN (SELECT rowid FROM recalls_fts WHERE recalls_fts MATCH ?)")
                args.append(fq)
            if years:
                where.append(f"year IN ({','.join('?' * len(years))})")
                args += years
        rows = d.q("SELECT campno, make, model, year, component, mfr, type, affected, report_date, defect, consequence, "
                   "remedy, notes, do_not_drive, park_outside FROM recalls WHERE " + " AND ".join(where) +
                   " ORDER BY report_date DESC LIMIT 2000", args)
        camps = {}
        for r in rows:
            c = camps.setdefault(r[0], {"campno": r[0], "vehicles": {}, "components": [], "mfr": r[5], "type": r[6],
                                        "affected": r[7], "date": r[8], "defect": r[9], "consequence": r[10],
                                        "remedy": r[11], "notes": r[12], "do_not_drive": bool(r[13]),
                                        "park_outside": bool(r[14])})
            c["vehicles"].setdefault((r[1], r[2]), set()).add(r[3])
            if r[4] and r[4] not in c["components"]:
                c["components"].append(r[4])
        out = []
        for c in list(camps.values())[:n]:
            veh = []
            for (mk, md), ys in list(c["vehicles"].items())[:4]:
                ys = sorted(y for y in ys if y)
                span = "" if not ys else str(ys[0]) if len(ys) == 1 else f"{ys[0]}–{ys[-1]}"
                veh.append(" ".join(x for x in (span, mk.title(), md.title()) if x))
            more = len(c["vehicles"]) - 4
            c["vehicles"] = ", ".join(veh) + (f" and {more} more" if more > 0 else "")
            out.append(c)
        return out, vin

    def campaign(self, campno):
        found, _ = self.recalls(campno, 1)
        return found[0] if found else None


# ---- for Jeeves' answers (0.80.0) ------------------------------------------------------------------------------------
# Each database answers only when the question plainly asks for it: "do you recall…" isn't a car recall, and "what is
# my blood pressure" is the user's own number, not MedlinePlus'.
RECALL_CUE = re.compile(r"\brecall(?:s|ed)?\b", re.I)
VEHICLE = re.compile(r"\b(?:car|cars|vehicle|truck|suv|van|minivan|motorcycle|tires?|car seat|airbags?|my ride)\b", re.I)
MY_CAR = re.compile(r"\bmy (?:car|vehicle|truck|suv|van|minivan|ride)\b", re.I)
BARCODE_CUE = re.compile(r"\b(?:barcode|bar code|upc|ean|scanned|scan)\b", re.I)
PRODUCT_CUE = re.compile(r"\b(?:ingredients?|allergens?|contains?|nutri-?score)\b.*?\b(?:in|of|does)\b\s+(.+)", re.I)
EXERCISE_CUE = re.compile(
    r"\b(?:how (?:do (?:i|you)|to) (?:do|perform)(?: an?)?|proper form (?:for|on)|what muscles? (?:does|do|is worked by)"
    r"|muscles? (?:worked|used) (?:by|in)|exercises? (?:for|that work|to work|targeting))\s+(?:the\s+)?(.+)", re.I)
HEALTH_CUE = re.compile(
    r"\b(?:what (?:is|are)(?: an?)?|what causes|symptoms of|signs of|treatments? for|how is .+? treated|tell me about)"
    r"\s+(.+)", re.I)
TRAIL = re.compile(r"(?:[\s?.!]|\b(?:exercises?|please|again|exactly|work|works|hit|hits|target|targets|use|uses)\b)+$",
                   re.I)


def _tail(m):
    return re.sub(r"^(?:an?|the)\s+", "", TRAIL.sub("", m.group(1)).strip(" ,;:'\""), flags=re.I) if m else ""


def block(lines):
    if not lines:
        return ""
    return ("REFERENCE DATA (Open Food Facts product labels, wger exercises, NHTSA recalls and MedlinePlus health "
            "topics; general facts, not about the user. Name the source when you use it; a recall's remedy is free at "
            "a dealer, and a Do Not Drive warning comes first):\n" + "\n".join(lines))


def _lines(self, question, my_car=""):
    q = question or ""
    pr = self.parts_ready()
    out = []
    # recalls: the word, and a vehicle, year, make, VIN or campaign number with it
    if pr["recalls"] and RECALL_CUE.search(q) and not re.search(r"\b(?:do|can|did) (?:you|i) recall\b|\brecall (?:what|when|that|if|how|the time)\b", q, re.I):
        target = q
        has_vin = VIN.search(q) and re.search(r"\d", VIN.search(q).group(1))
        makes = self._makes()
        named = has_vin or re.search(r"\b\d{2}[A-Z]\d{6}\b", q) or (
            re.search(r"\b(?:19[5-9]\d|20[0-4]\d)\b", q) and (re.search(r"\b[A-Z][a-z]+\b", q) or
                                                       self.find_make(q)[0])) or any(
            re.search(rf"\b{re.escape(m)}\b", q, re.I) for m in makes)
        if not named and MY_CAR.search(q) and my_car:
            target, named = my_car, True
        if named or VEHICLE.search(q):
            words = RECALL_CUE.sub(" ", MY_CAR.sub(" ", target))
            words = re.sub(r"\b(?:any|are there|is there|open|on|for|my|a|the|car|vehicle|check)\b", " ", words, flags=re.I)
            camps, vin = self.recalls(words if not has_vin else target, 3)
            if vin and vin.get("make"):
                out.append(f"- VIN {vin['vin']} [NHTSA vPIC]: {vin.get('year') or ''} {vin['make'].title()} "
                           f"{vin.get('model', '')}".rstrip())
            for c in camps:
                warn = " DO NOT DRIVE until repaired." if c["do_not_drive"] else \
                    " Park outside until repaired." if c["park_outside"] else ""
                date = f", {c['date'][:4]}-{c['date'][4:6]}-{c['date'][6:]}" if len(c.get("date") or "") == 8 else ""
                out.append(f"- {c['vehicles']}: {', '.join(c['components'][:2]).title().replace(':', ' › ')} "
                           f"[NHTSA recall {c['campno']}{date}]:{warn} {c['defect'][:300]} Risk: "
                           f"{c['consequence'][:200]} Remedy: {c['remedy'][:200]}")
            if named and not camps and not (vin and not vin.get("make")):
                h = getattr(self, "hint", None)
                also = f" (NHTSA's {h[0].title()} models{' for ' + '/'.join(map(str, h[1])) if h[1] else ''}: " \
                    f"{', '.join(m.title() for m in sorted(h[2])[:25])})" if h and h[2] else ""
                out.append(f"- [NHTSA recalls]: no recall campaigns found for {target.strip()[:60]}{also}")
    # a product by barcode, or the ingredients/allergens of a named product
    if pr["foodfacts"]:
        codes = re.findall(r"\b\d{8,14}\b", q)
        if codes and (BARCODE_CUE.search(q) or len(q.split()) <= 3):
            prods = self.food(codes[0], 1)
        else:
            m = PRODUCT_CUE.search(q)
            name = _tail(m)
            prods = [p for p in self.food(name, 3) if _overlap(name, p["name"] + " " + (p.get("brands") or ""))][:1] \
                if name and len(name.split()) >= 2 else []
        for p in prods:
            per = ", ".join(f"{v:g} {u}" for v, u in ((p["kcal"], "kcal"), (p["protein"], "g protein"),
                                                       (p["sodium_mg"], "mg sodium")) if v is not None)
            out.append(f"- {p['name']} ({p.get('brands') or 'no brand'}, barcode {p['code']}) [Open Food Facts label]: "
                       + "; ".join(x for x in (("allergens " + p["allergens"]) if p.get("allergens") else "",
                                               ("may contain " + p["traces"]) if p.get("traces") else "",
                                               ("per 100 g " + per) if per else "",
                                               ("ingredients " + p["ingredients"][:300]) if p.get("ingredients") else "")
                                   if x))
    # an exercise by name or muscle
    if pr["exercises"]:
        name = _tail(EXERCISE_CUE.search(q))
        if name and not re.search(r"\b(?:my|i did|i've done|did i)\b", name, re.I):
            for e in self.exercises(name, 2):
                how = (e.get("description") or "").replace("\n", " ")[:300]
                out.append(f"- {e['name']} [wger, {e.get('license') or 'CC'}]: works {e.get('muscles') or '?'}"
                           + (f"; also {e['muscles2']}" if e.get("muscles2") else "")
                           + (f"; equipment {e['equipment']}" if e.get("equipment") else "")
                           + (f". How: {how}" if how else ""))
    # a health topic, only by its exact name or other name, and never about the user's own numbers or symptoms
    if pr["health"] and not re.search(r"\b(?:my|mine|i have|i've|i am|i'm)\b", q, re.I):
        name = _tail(HEALTH_CUE.search(q))
        if name:
            t = next((t for t in self.health(name, 1) if _named(name, t)), None)
            if t:
                out.append(f"- {t['title']} [MedlinePlus, NIH]: {t['summary'][:600]}")
    return out[:5]


def _overlap(a, b):
    wa = {w for w in re.findall(r"[a-z0-9']+", a.lower()) if w not in STOP}
    wb = set(re.findall(r"[a-z0-9']+", b.lower()))
    return wa and len(wa & wb) >= max(1, (len(wa) + 1) // 2)


def _named(name, t):
    n = re.sub(r"^(?:an?|the)\s+", "", name.lower()).strip()
    names = [t["title"].lower()] + [x.strip().lower() for x in (t.get("also") or "").split(",") if x.strip()]
    return n in names or n.rstrip("s") in names or (n + "s") in names


def _makes(self):
    if not hasattr(self, "_make_set") or self._make_set is None:
        try:
            self._make_set = {m for (m,) in self.db["recalls"].q(
                "SELECT make FROM recalls GROUP BY make HAVING COUNT(*) >= 20") if len(m) >= 3 and m.isascii()}
        except Exception:  # noqa: BLE001
            self._make_set = set()
    return self._make_set


Extras.lines = _lines
Extras._makes = _makes
