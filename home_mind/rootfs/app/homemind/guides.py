"""Survival and emergency guides, offline: what to do in a power outage, how to make water safe, how to treat
frostbite or build a shelter, from public-domain government guides kept on this machine.

Sources (all US government works, public domain):
  US Army FM 21-76   the Army survival manual (1992): water, food, shelter, fire, first aid, navigation, signals,
                     dangerous animals and plants. archive.org's text of the scan.
  Ready.gov          FEMA's "Are You Ready? An In-Depth Guide to Citizen Preparedness" (PDF): kits, plans, and what
                     to do before, during and after each kind of disaster.
  CDC                the pages of CDC's Natural Disasters and Severe Weather section (found from its site index, one
                     page every 2 seconds; CDC's robots.txt allows them): floods, hurricanes, winter weather, heat,
                     power outages, carbon monoxide, safe water and food.

Each source is cut into passages of a few hundred characters under their section heading and indexed with SQLite
full-text search (guides.db). A question about an emergency, a disaster or surviving outdoors gets the best two or
three passages in a REFERENCE block of their own, by voice too. Medical articles (WikiMed) are already in the full
offline Wikipedia, so they aren't downloaded twice.
"""
import asyncio
import json
import logging
import os
import re
import shutil
import sqlite3
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

log = logging.getLogger("homemind.guides")

GUIDES_VERSION = 1
REFRESH_DAYS = 365
UA = "HomeMind/1.0 (self-hosted Home Assistant add-on; downloads reference data once for offline answers)"
ARMY_URL = ("https://archive.org/download/fm-21-76-us-army-survival-manual/"
            "FM%2021-76%20US%20ARMY%20SURVIVAL%20MANUAL_djvu.txt")
READY_URLS = ["https://www.ready.gov/sites/default/files/2021-03/are-you-ready-guide.pdf"]
CDC_INDEX = "https://www.cdc.gov/natural-disasters/site.html"
CDC_PREFIX = "/natural-disasters/"
CDC_MAX_PAGES = 200
CDC_DELAY = 2.0
SOURCE_NAMES = {"army": "US Army Survival Manual FM 21-76", "ready": "Ready.gov Are You Ready?",
                "cdc": "CDC Natural Disasters and Severe Weather"}
PARTS = ("army", "ready", "cdc")
BLOCK_TAG = "REFERENCE (survival and emergency guides"
PASSAGE = 700                      # characters per passage, about

# what makes a question one for these guides
CUE = re.compile(
    r"\b(?:surviv\w*|emergenc\w*|disaster\w*|hurricane\w*|tornado\w*|cyclone|typhoon|flood\w*|earthquake\w*|"
    r"wildfire\w*|wild ?fire|forest fire|smoke|evacuat\w*|blizzard\w*|snow ?storm|ice storm|winter storm|"
    r"heat ?wave|heat ?stroke|heat exhaustion|hypothermi\w*|frost ?bite|frostbitten|trench foot|dehydrat\w*|"
    r"power(?:'s| has| is)? (?:been )?(?:outage|cut|failure|out|went out|gone)|the power(?:'s| is)? down|blackout|no power|lost power|"
    r"without power|power (?:came|comes) back|generator|carbon monoxide|"
    r"co detector|boil (?:\w+ ){0,2}water|boil advisory|creek water|stream water|river water|lake water|purif\w*|(?:safe|clean|drinking) water|water (?:safe|filter|"
    r"purification|treatment)|bleach|snake ?bites?|bitten by|stings?|stung|bleed\w*|tourniquet|splint|"
    r"broken bone|fracture|burns?\b|first aid|cpr|chok\w*|shock\b|shelter|lost in the (?:woods|wild\w*|forest|"
    r"desert)|stranded|in the wild\w*|wilderness|start (?:a|the) fire|make (?:a|the) fire|fire without|"
    r"signal (?:for help|fire|mirror)|rescue|compass|navigat\w*|north without|edible|wild plants?|"
    r"mushrooms? (?:safe|edible)|snare|trap (?:an|a) animal|go[- ]bag|bug[- ]out|emergency kit|"
    r"supply kit|ready kit|tsunami|landslide|mudslide|volcano|lightning|thunderstorm|hail)\b", re.I)
STOP = set("the a an of in on at to for is are was were be been what who when where which how why does do did can "
           "could should would will and or but if then than so as it its that this these those there their they "
           "them we you your i me my our with from by about into out up down not no yes all any some very just "
           "also only too get got have has had make take know need want like one way thing things".split())


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", (s or "").lower())).strip()


def words(s):
    return [w for w in norm(s).replace("'", " ").split() if w not in STOP and len(w) > 1]


def wanted(question):
    return bool(CUE.search(question or ""))


# ---- turning each source into sections -----------------------------------------------------------------------------
ARMY_NOISE = re.compile(r"^(?:page \d+ of \d+|fm 21-76 us army survival manual|fm 21-76|\d{1,3})$", re.I)


def _heading(line):
    """A short line in capitals ("WATER PURIFICATION", "CHAPTER 6 - WATER PROCUREMENT") is a heading."""
    t = line.strip()
    letters = re.sub(r"[^A-Za-z]", "", t)
    return 3 <= len(t) <= 70 and len(letters) >= 3 and letters.isupper() and not t.endswith(",")


def army_sections(text):
    """archive.org's OCR text: paragraphs split by blank lines, page furniture dropped, capital-letter headings kept."""
    out, title, buf = [], "", []
    chapter = ""

    def flush():
        body = " ".join(buf).strip()
        if len(body) > 40:
            out.append((" - ".join(x for x in (chapter, title) if x) or "Survival", body))
        buf.clear()
    para = []
    for raw in text.replace("\r", "").split("\n"):
        line = raw.strip()
        if ARMY_NOISE.match(line):
            continue
        if not line:
            if para:
                buf.append(" ".join(para))
                para = []
            continue
        if _heading(line):
            if para:
                buf.append(" ".join(para))
                para = []
            flush()
            h = line.title()
            m = re.match(r"chapter \d+\s*[-:.]?\s*(.*)", h, re.I)
            if m:
                chapter, title = (m.group(1) or h).strip(), ""
            elif h.lower() not in ("contents", "table of contents", "index", "glossary"):
                title = h
            continue
        para.append(line)
    if para:
        buf.append(" ".join(para))
    flush()
    return [(t, re.sub(r"(\w)- (\w)", r"\1\2", b)) for t, b in out if "...." not in b]


def pdf_sections(path, report=None):
    """The Ready.gov guide: pages read with pypdf, then the same capital-heading split; table-of-contents lines and
    page furniture fall away. A PDF whose headings don't read as headings is cut page by page instead."""
    from pypdf import PdfReader
    reader = PdfReader(path)
    pages = []
    for page in reader.pages:
        try:
            t = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - one odd page shouldn't stop the guide
            t = ""
        keep = []
        for line in t.split("\n"):
            s = line.strip()
            if not s or re.fullmatch(r"\d{1,3}|are you ready\?.*|www\.ready\.gov.*", s, re.I) or \
                    re.search(r"\.{4,}|(?:\. ){4,}", s):
                continue
            keep.append(s)
        pages.append(keep)
    if report is not None:
        report.update(ready_pages=len(pages), ready_chars=sum(len(x) for p in pages for x in p))
    out, title, buf = [], "", []

    def flush():
        body = " ".join(buf).strip()
        if len(body) > 60:
            out.append((title or "Preparedness", body))
        buf.clear()
    for keep in pages:
        for s in keep:
            if _heading(s) or (len(s) < 60 and re.match(r"^(?:Before|During|After) (?:a|an|the) ", s)):
                flush()
                title = s.title() if s.isupper() else s
                continue
            buf.append(s)
    flush()
    if len(out) < 10:                    # no headings found: a passage per page, named by its first short line
        out = []
        for n, keep in enumerate(pages, 1):
            body = " ".join(keep).strip()
            if len(body) > 60:
                head = next((x for x in keep[:3] if len(x) < 60), f"page {n}")
                out.append((head, body))
    return [(t, re.sub(r"(\w)- (\w)", r"\1\2", b)) for t, b in out]


class _Page(HTMLParser):
    """The main text of a CDC page, cut at its h2/h3 headings; list items as "- " lines; links collected. Only what
    is inside <main> counts when the page has one."""
    SKIP = {"script", "style", "nav", "header", "footer", "noscript", "svg", "form", "button", "aside"}
    VOID = {"br", "img", "hr", "input", "meta", "link", "source", "wbr", "area", "base", "col", "embed", "param",
            "track"}

    def __init__(self, has_main=False):
        super().__init__(convert_charrefs=True)
        self.links, self.title, self.sections = [], "", []
        self.has_main = has_main
        self._skip, self._main, self._in_h, self._in_title = 0, 0, 0, False
        self._head, self._htext, self._buf = "", [], []
        self._in_a, self._atext, self._anchors = 0, [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag == "a":
            self._in_a += 1
            self._atext = []
        if tag in self.VOID:
            if tag == "br":
                self._buf.append("\n")
            return
        if tag == "main":
            self._main += 1
        if tag in self.SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag in ("h1", "h2", "h3"):
            self._flush()
            self._in_h += 1
            self._htext = []
        if tag in ("p", "li", "div", "tr", "ul", "ol", "table", "section"):
            self._buf.append("\n")
        if tag == "li":
            self._buf.append("- ")

    def handle_endtag(self, tag):
        if tag == "a" and self._in_a:
            self._in_a -= 1
            t = " ".join("".join(self._atext).split())
            if t:
                self._anchors.append(t)
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag == "main" and self._main:
            self._main -= 1
        if tag == "title":
            self._in_title = False
        if tag in ("h1", "h2", "h3") and self._in_h:
            self._in_h -= 1
            h = " ".join("".join(self._htext).split())
            if tag == "h1" and h:
                self.title = h
            if h:
                self._head = h
        if tag in ("p", "li", "div"):
            self._buf.append("\n")

    def handle_data(self, data):
        if self._in_title and not self.title:
            self.title = data.strip().split("|")[0].strip()
            return
        if self._skip or (self.has_main and not self._main):
            return
        if self._in_a:
            self._atext.append(data)
        (self._htext if self._in_h else self._buf).append(data)

    def _flush(self):
        text = "".join(self._buf)
        lines = [" ".join(x.split()) for x in text.split("\n")]
        out = []
        anchors = sorted(set(self._anchors), key=len, reverse=True)
        for x in lines:
            rest = x
            for a in anchors:
                rest = rest.replace(a, " ")
            if not x or x == "-" or not re.sub(r"[\s\-|•·,.]+", "", rest):
                continue                      # a line of bare links ("Use a generator safely  Boil  Travel")
            if out and not x.startswith("- ") and not out[-1].startswith("- ") and not re.search(r"[.!?:]$", out[-1]):
                out[-1] += " " + x            # an inline tag split a sentence
            else:
                out.append(x)
        body = "\n".join(out)
        if len(body) > 60:
            self.sections.append((self._head, body))
        self._buf = []

    def close(self):
        super().close()
        self._flush()


CDC_JUNK = re.compile(r"^(?:on this page|related pages?|sources?|resources?|print|share|español|"
                      r"page last reviewed.*|content source.*|view all.*|minus|plus|keep reading.*)$", re.I)


def cdc_sections(page_html):
    p = _Page(has_main=bool(re.search(r"<main[\s>]", page_html or "", re.I)))
    try:
        p.feed(page_html)
        p.close()
    except Exception:  # noqa: BLE001
        return "", [], []
    title = p.title or "CDC"
    out = []
    for head, body in p.sections:
        lines = [x for x in body.split("\n") if not CDC_JUNK.match(x.strip("- ").strip())]
        body = "\n".join(lines).strip()
        if len(body) < 60 or (head or "").lower() in ("related pages", "resources", "sources", "on this page"):
            continue
        sec = title if not head or head == title else f"{title} - {head}"
        out.append((sec, body))
    return title, out, p.links


def cdc_links(page_html, base):
    _, _, links = cdc_sections(page_html)
    out = []
    for href in links:
        u = urljoin(base, href.split("#")[0])
        pu = urlparse(u)
        if pu.scheme == "https" and pu.netloc in ("www.cdc.gov", "cdc.gov") and pu.path.startswith(CDC_PREFIX) and \
                pu.path.endswith(".html") and not pu.query:
            u = "https://www.cdc.gov" + pu.path
            if u not in out:
                out.append(u)
    return out


def chunks(section, body, size=PASSAGE):
    """Passages of about `size` characters, cut between sentences or list lines."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"(])|\n", body)
    out, cur = [], ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if cur and len(cur) + len(p) + 1 > size:
            out.append(cur)
            cur = ""
        cur = (cur + ("\n" if p.startswith("- ") else " ") + p).strip() if cur else p
    if cur:
        if out and len(cur) < size // 4:
            out[-1] += " " + cur
        else:
            out.append(cur)
    return [(section, c) for c in out]


# ---- compiling --------------------------------------------------------------------------------------------------
def compile_guides(raw, path):
    """The raw files in raw/ -> guides.db (passages plus a full-text index)."""
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE passages (id INTEGER PRIMARY KEY, source TEXT, title TEXT, section TEXT, text TEXT)")
    db.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")
    report = {}
    rows = []
    a = os.path.join(raw, "army.txt")
    if os.path.exists(a):
        with open(a, encoding="utf-8", errors="replace") as f:
            secs = army_sections(f.read())
        n = len(rows)
        for sec, body in secs:
            rows += [("army", SOURCE_NAMES["army"], s, c) for s, c in chunks(sec, body)]
        report["army"] = len(rows) - n
    r = os.path.join(raw, "ready.pdf")
    if os.path.exists(r):
        n = len(rows)
        try:
            for sec, body in pdf_sections(r, report):
                rows += [("ready", SOURCE_NAMES["ready"], s, c) for s, c in chunks(sec, body)]
        except Exception as e:  # noqa: BLE001
            log.warning("Ready.gov guide not read: %s", e)
        report["ready"] = len(rows) - n
    cdir = os.path.join(raw, "cdc")
    if os.path.isdir(cdir):
        n = len(rows)
        seen = set()
        for fn in sorted(os.listdir(cdir)):
            if not fn.endswith(".html"):
                continue
            with open(os.path.join(cdir, fn), encoding="utf-8", errors="replace") as f:
                title, secs, _ = cdc_sections(f.read())
            for sec, body in secs:
                for s, c in chunks(sec, body):
                    key = norm(c)[:200]
                    if key in seen:          # the same advice on several pages: keep it once
                        continue
                    seen.add(key)
                    rows.append(("cdc", SOURCE_NAMES["cdc"], s, c))
        report["cdc"] = len(rows) - n
    db.executemany("INSERT INTO passages (source, title, section, text) VALUES (?,?,?,?)", rows)
    try:
        db.execute("CREATE VIRTUAL TABLE pfts USING fts5(section, text, content='passages', content_rowid='id', "
                   "tokenize='porter unicode61')")
        db.execute("INSERT INTO pfts(pfts) VALUES ('rebuild')")
        report["fts"] = True
    except sqlite3.OperationalError:
        report["fts"] = False
    for k, v in dict(version=GUIDES_VERSION, built=time.time(), passages=len(rows), **report).items():
        db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, json.dumps(v)))
    db.commit()
    db.execute("VACUUM")
    db.close()
    return dict(report, passages=len(rows))


# ---- reading ------------------------------------------------------------------------------------------------------
class GuideDB:
    def __init__(self, path):
        self.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        self.meta = {k: json.loads(v) for k, v in self.db.execute("SELECT k, v FROM meta").fetchall()}

    def search(self, question, n=3):
        ws = list(dict.fromkeys(words(question)))
        if not ws:
            return []
        if self.meta.get("fts"):
            q = " OR ".join('"' + w.replace('"', "") + '"' for w in ws[:12])
            try:
                rows = self.db.execute(
                    "SELECT p.id, p.source, p.title, p.section, p.text, bm25(pfts, 2.0, 1.0) FROM pfts "
                    "JOIN passages p ON p.id = pfts.rowid WHERE pfts MATCH ? ORDER BY bm25(pfts, 2.0, 1.0) LIMIT 40",
                    (q,)).fetchall()
            except sqlite3.OperationalError:
                rows = []
        else:
            like = " OR ".join("lower(text) LIKE ?" for _ in ws[:8])
            rows = self.db.execute(f"SELECT id, source, title, section, text, 0 FROM passages WHERE {like} LIMIT 400",
                                   [f"%{w}%" for w in ws[:8]]).fetchall()
        # how many of the question's words each passage holds decides; bm25 breaks ties
        stems = {w: w[:5] for w in ws}
        # two of the question's words side by side in the passage ("emergency kit", "a kit of emergency supplies",
        # "emergency supply kit") count as a phrase: the passage is about that, not about each word apart
        pairs = [re.compile(rf"\b{re.escape(stems[a])}\w*(?:\W+\w+){{0,2}}?\W+{re.escape(stems[b])}|"
                            rf"\b{re.escape(stems[b])}\w*(?:\W+\w+){{0,2}}?\W+{re.escape(stems[a])}")
                 for a, b in zip(ws, ws[1:])]
        scored = []
        for pid, src, title, sec, text, rank in rows:
            low = (sec + " " + text).lower()
            hit = sum(1 for w in ws if stems[w] in low)
            in_sec = sum(1 for w in ws if stems[w] in sec.lower())
            phrase = sum(1 for rx in pairs if rx.search(low))
            scored.append((hit + 0.5 * in_sec + phrase, -rank, pid, src, title, sec, text))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        need = 1 if len(ws) <= 2 else 2
        out, per_src = [], {}
        for hit, _, pid, src, title, sec, text in scored:
            if hit < need:
                break
            if per_src.get(src, 0) >= 2:
                continue
            per_src[src] = per_src.get(src, 0) + 1
            out.append({"source": src, "title": title, "section": sec, "text": text})
            if len(out) >= n:
                break
        return out


def block(passages):
    if not passages:
        return ""
    return (f"{BLOCK_TAG}: US Army FM 21-76, Ready.gov, CDC; general safety advice, not about the user; in a real "
            f"emergency call 911):\n" + "\n".join(f"- {p['title']}, {p['section']}: {p['text']}" for p in passages))


# ---- fetching -----------------------------------------------------------------------------------------------------
class Guides:
    def __init__(self, kdir, opts=None, status=None, save=None, in_window=None, download=None):
        o = opts or {}
        self.dir = kdir
        self.raw = os.path.join(kdir, "guides_raw")
        self.path = os.path.join(kdir, "guides.db")
        self.want = o.get("knowledge_guides", True) is not False
        self.status = status if status is not None else {}
        self._save = save or (lambda: None)
        self.in_window = in_window or (lambda: True)
        self.download = download
        self.db = None
        self.open()

    @property
    def st(self):
        return self.status.setdefault("guides", {"state": "not started"})

    def open(self):
        if self.db is not None:
            try:
                self.db.db.close()
            except Exception:  # noqa: BLE001
                pass
            self.db = None
        if os.path.exists(self.path):
            try:
                self.db = GuideDB(self.path)
            except Exception as e:  # noqa: BLE001
                log.warning("guides db not opened: %s", e)

    def ready(self):
        return self.db is not None

    def due(self, now=None):
        if not self.want:
            return False
        if not self.ready() or self.st.get("pending") or \
                (self.db and self.db.meta.get("version") != GUIDES_VERSION):
            return True
        return (now or time.time()) - (self.st.get("fetched") or 0) > REFRESH_DAYS * 86400

    def lines(self, question, n=2):
        if not self.ready() or not wanted(question):
            return []
        try:
            return self.db.search(question, n)
        except Exception as e:  # noqa: BLE001
            log.warning("guides search failed: %s", e)
            return []

    def _part(self, name, **kw):
        self.st.setdefault("parts", {}).setdefault(name, {}).update(kw)
        self._save()

    async def _fetch(self, url, dest, rw):
        if os.path.exists(dest):
            return True
        return await self.download(url, dest, "guides_dl", respect_window=rw)

    async def _get(self, s, url):
        for attempt in range(4):
            async with s.get(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml",
                                           "Accept-Language": "en-US,en;q=0.8"}) as r:
                if r.status in (429, 503) and attempt < 3:
                    await asyncio.sleep(min(int(r.headers.get("Retry-After", "30") or 30), 120))
                    continue
                if r.status != 200:
                    raise RuntimeError(f"{url}: HTTP {r.status}")
                return await r.text(errors="replace")
        raise RuntimeError(f"{url}: gave up")

    async def _crawl_cdc(self, rw):
        """The section's site index, then each page it links under /natural-disasters/, one every 2 seconds."""
        import aiohttp
        d = os.path.join(self.raw, "cdc")
        os.makedirs(d, exist_ok=True)
        done = {fn for fn in os.listdir(d) if fn.endswith(".html")}
        timeout = aiohttp.ClientTimeout(total=60)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            index = await self._get(s, CDC_INDEX)
            todo = [CDC_INDEX] + cdc_links(index, CDC_INDEX)
            seen, n_new, failed = set(), 0, 0
            while todo and len(seen) < CDC_MAX_PAGES:
                url = todo.pop(0)
                if url in seen:
                    continue
                seen.add(url)
                fn = re.sub(r"[^a-z0-9]+", "-", urlparse(url).path.lower()).strip("-") + ".html"
                if fn in done and url != CDC_INDEX:
                    continue
                if rw and not self.in_window():
                    self._part("cdc", state="paused until the download window", pages=len(done))
                    return False
                try:
                    page = index if url == CDC_INDEX else await self._get(s, url)
                except Exception as e:  # noqa: BLE001 - a moved page: skip it
                    failed += 1
                    log.info("cdc page skipped: %s", e)
                    continue
                with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
                    f.write(page)
                done.add(fn)
                n_new += 1
                for u in cdc_links(page, url):
                    if u not in seen and u not in todo:
                        todo.append(u)
                if n_new % 10 == 0:
                    self._part("cdc", state="downloading", pages=len(done))
                await asyncio.sleep(CDC_DELAY)
        self._part("cdc", state="downloaded", pages=len(done), failed=failed)
        return True

    async def build(self, force_window=False):
        os.makedirs(self.raw, exist_ok=True)
        st = self.st
        refresh = st.get("fetched") and (time.time() - st["fetched"]) > REFRESH_DAYS * 86400
        if refresh:
            for fn in os.listdir(self.raw):
                p = os.path.join(self.raw, fn)
                shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)
        st.update(state="downloading", pending=True, error="", tried=time.time())
        self._save()
        rw = not force_window
        finished = True
        steps = (("army", lambda: self._fetch(ARMY_URL, os.path.join(self.raw, "army.txt"), rw)),
                 ("ready", lambda: self._fetch_first(READY_URLS, os.path.join(self.raw, "ready.pdf"), rw)),
                 ("cdc", lambda: self._crawl_cdc(rw)))
        for name, step in steps:
            try:
                self._part(name, state="downloading")
                ok = await step()
                self._part(name, state="downloaded" if ok else "download paused")
                finished = finished and ok
            except Exception as e:  # noqa: BLE001 - one source down shouldn't hold back the others
                log.exception("guides %s", name)
                self._part(name, state="error", error=str(e)[:200])
                finished = False
        await self.compile()
        st.update(pending=not finished, state="ready" if self.ready() else "failed", finished=time.time())
        if finished:
            st["fetched"] = time.time()
        self._save()
        return self.ready()

    async def _fetch_first(self, urls, dest, rw):
        err = None
        for u in urls:
            try:
                return await self._fetch(u, dest, rw)
            except Exception as e:  # noqa: BLE001
                err = e
        raise err or RuntimeError("no source")

    async def compile(self):
        """Rebuild guides.db from whatever raw files are here."""
        if not os.path.isdir(self.raw):
            return False
        tmp = self.path + ".tmp"
        rep = await asyncio.to_thread(compile_guides, self.raw, tmp)
        if not rep.get("passages"):
            if os.path.exists(tmp):
                os.remove(tmp)
            return False
        if self.db is not None:
            self.db.db.close()
            self.db = None
        os.replace(tmp, self.path)
        self.open()
        self.st.update(version=GUIDES_VERSION, built=time.time(), **{"counts": rep})
        self._save()
        return True

