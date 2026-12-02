"""Research papers, offline: arXiv's titles, authors and abstracts.

Source: arXiv's own OAI-PMH interface (https://oaipmh.arxiv.org/oai, metadata format "arXiv"). arXiv's descriptive
metadata (title, authors, abstract, identifiers, categories) is CC0 1.0 public domain, and its Terms of Use for arXiv
APIs ask for no more than one request every three seconds over a single connection; this harvester keeps to that and
waits as long as a 503's Retry-After asks. Only the metadata is kept, never the papers themselves.

The first harvest walks the archive a month of datestamps at a time (about 3.2 million papers), inside the download
window, over a night or two: a month that's done is noted, so a harvest cut off by the window carries on from the next
month (resumption tokens expire daily, so a half-done month starts again). After that, a weekly run asks for what
changed since the last one. The papers go in an SQLite table with a full-text index on title, abstract and authors.

"Are there any papers on room-temperature superconductors?" gets the best three titles with their year, arXiv id and
the start of the abstract.
"""
import asyncio
import datetime as dt
import logging
import os
import re
import sqlite3
import time
import xml.etree.ElementTree as ET

log = logging.getLogger("homemind.papers")

OAI = "https://oaipmh.arxiv.org/oai"
EARLIEST = dt.date(2005, 9, 16)   # Identify's earliestDatestamp: arXiv answers "start date too early" before it
DELAY = 3.0                    # one request every three seconds, as the Terms of Use for arXiv APIs ask
UPDATE_DAYS = 7
NS = {"o": "http://www.openarchives.org/OAI/2.0/", "a": "http://arxiv.org/OAI/arXiv/"}

PAPER_CUE = re.compile(
    r"\b(arxiv|pre-?prints?|(?:research|scientific|academic|science|physics|maths?|mathematics|computer science|"
    r"machine learning|ml|ai|biology|astronomy) papers?|papers? (?:on|about|by|that|which|in|from|into|showing|"
    r"proving)\b|(?:latest|recent|new|current|newest|any|published) (?:research|studies|work|papers|findings|results) "
    r"(?:on|about|in|into|by)\b|research (?:on|about|into)\b|what (?:does|do|did) (?:the )?(?:research|studies|"
    r"science|scientists|physicists|mathematicians|researchers) (?:say|show|find|know)|studies (?:on|about|of|show|"
    r"suggest|into)\b|has \w+(?: \w+)? published|published (?:on|about)\b|(?:what|which) (?:papers|preprints)\b)",
    re.I)

STOP = set("the a an of in on at to for is are was were be what who whom when where which how why do does did i me "
           "my we our you your there here it its this that and or any some find get can could should would will has "
           "have had about into from by with than then so not no yes tell show give list".split()) | \
    {"arxiv", "preprint", "preprints", "paper", "papers", "research", "researchers", "study", "studies", "scientific",
     "academic", "latest", "recent", "new", "newest", "current", "published", "publish", "say", "says", "show",
     "shows", "find", "finds", "know", "work", "findings", "results", "science", "scientists", "physicists",
     "mathematicians", "suggest", "proving", "showing", "near", "nearby", "anything", "something"}


OWN_PAPER = re.compile(r"\b(?:write|writing|wrote|draft|drafting|edit|editing|grade|grading|print|printing|submit|"
                       r"finish|my|our|his|her|their) (?:a |an |the |my |our |this )?(?:research |term |essay |final )?"
                       r"papers?\b", re.I)


def wanted(question):
    q = question or ""
    if OWN_PAPER.search(q) and not re.search(r"\barxiv\b", q, re.I):   # "help me write a paper on WWII"
        return False
    return bool(PAPER_CUE.search(q))


def months(until=None):
    """[(from, until)] date strings, one per month from arXiv's earliest datestamp to today. arXiv refuses a from
    before its earliest datestamp ("start date too early") and an until after today ("until date too late")."""
    today = until or dt.date.today()
    y, m = EARLIEST.year, EARLIEST.month
    out = []
    while (y, m) <= (today.year, today.month):
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        first = max(dt.date(y, m, 1), EARLIEST)
        last = min(dt.date(ny, nm, 1) - dt.timedelta(days=1), today)
        out.append((first.isoformat(), last.isoformat()))
        y, m = ny, nm
    return out


def _text(el, path):
    t = el.find(path, NS)
    return re.sub(r"\s+", " ", t.text).strip() if t is not None and t.text else ""


def parse_page(data):
    """(records, deleted ids, resumption token or None, error code or None) from one ListRecords response."""
    root = ET.fromstring(data)
    err = root.find("o:error", NS)
    if err is not None:
        return [], [], None, err.get("code") or "error"
    lr = root.find("o:ListRecords", NS)
    recs, gone = [], []
    if lr is None:
        return recs, gone, None, None
    for r in lr.findall("o:record", NS):
        h = r.find("o:header", NS)
        if h is None:
            continue
        ident = _text(h, "o:identifier")
        aid = ident.rsplit(":", 1)[-1] if ident.startswith("oai:arXiv.org:") else ident
        if h.get("status") == "deleted":
            gone.append(aid)
            continue
        m = r.find("o:metadata/a:arXiv", NS)
        if m is None:
            continue
        aid = _text(m, "a:id") or aid
        names = []
        for a in m.findall("a:authors/a:author", NS):
            fore, key = _text(a, "a:forenames"), _text(a, "a:keyname")
            names.append(f"{fore} {key}".strip())
        created = _text(m, "a:created")
        recs.append({"id": aid, "title": _text(m, "a:title"), "authors": ", ".join(n for n in names if n),
                     "year": int(created[:4]) if created[:4].isdigit() else None,
                     "cats": _text(m, "a:categories"), "abstract": _text(m, "a:abstract"),
                     "doi": _text(m, "a:doi"), "journal": _text(m, "a:journal-ref")})
    tok = lr.find("o:resumptionToken", NS)
    token = tok.text.strip() if tok is not None and tok.text and tok.text.strip() else None
    return recs, gone, token, None


SCHEMA = [
    "PRAGMA journal_mode=WAL",
    "CREATE TABLE IF NOT EXISTS papers (n INTEGER PRIMARY KEY, id TEXT UNIQUE, title TEXT, authors TEXT, year INTEGER, "
    "cats TEXT, abstract TEXT, doi TEXT, journal TEXT)",
    "CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(title, abstract, authors, content='papers', "
    "content_rowid='n', tokenize='porter unicode61')",
    "CREATE TRIGGER IF NOT EXISTS papers_ai AFTER INSERT ON papers BEGIN INSERT INTO papers_fts(rowid, title, "
    "abstract, authors) VALUES (new.n, new.title, new.abstract, new.authors); END",
    "CREATE TRIGGER IF NOT EXISTS papers_ad AFTER DELETE ON papers BEGIN INSERT INTO papers_fts(papers_fts, rowid, "
    "title, abstract, authors) VALUES ('delete', old.n, old.title, old.abstract, old.authors); END",
    "CREATE TRIGGER IF NOT EXISTS papers_au AFTER UPDATE ON papers BEGIN INSERT INTO papers_fts(papers_fts, rowid, "
    "title, abstract, authors) VALUES ('delete', old.n, old.title, old.abstract, old.authors); INSERT INTO "
    "papers_fts(rowid, title, abstract, authors) VALUES (new.n, new.title, new.abstract, new.authors); END",
    "CREATE TABLE IF NOT EXISTS done (span TEXT PRIMARY KEY, records INTEGER, at REAL)",
    "CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)",
]


def open_db(path):
    db = sqlite3.connect(path, check_same_thread=False, timeout=30)
    for s in SCHEMA:
        db.execute(s)
    db.commit()
    return db


def store(db, recs, gone):
    with db:
        db.executemany(
            "INSERT INTO papers (id, title, authors, year, cats, abstract, doi, journal) VALUES "
            "(:id, :title, :authors, :year, :cats, :abstract, :doi, :journal) ON CONFLICT(id) DO UPDATE SET "
            "title = excluded.title, authors = excluded.authors, year = excluded.year, cats = excluded.cats, "
            "abstract = excluded.abstract, doi = excluded.doi, journal = excluded.journal", recs)
        if gone:
            db.executemany("DELETE FROM papers WHERE id = ?", [(g,) for g in gone])


def _get_meta(db, k, default=None):
    r = db.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    return r[0] if r else default


def _set_meta(db, k, v):
    with db:
        db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, str(v)))


class Harvester:
    """Fills papers.db from arXiv's OAI-PMH. get(url) -> (status, headers, bytes); sleep and clock can be swapped
    for tests. Returns True when everything due is in, False when the window closed first."""

    def __init__(self, path, get, in_window=lambda: True, progress=lambda **kw: None, sleep=asyncio.sleep,
                 clock=time.monotonic, today=None):
        self.path = path
        self.get = get
        self.in_window = in_window
        self.progress = progress
        self.sleep = sleep
        self.clock = clock
        self.today = today or dt.date.today
        self._last = None

    async def _fetch(self, url):
        for attempt in range(8):
            if self._last is not None:
                wait = DELAY - (self.clock() - self._last)
                if wait > 0:
                    await self.sleep(wait)
            try:
                status, headers, body = await self.get(url)
            except (OSError, asyncio.TimeoutError) as e:
                self._last = self.clock()
                why = f"{type(e).__name__}: {e}".strip(": ")[:120]
                log.warning("arXiv didn't answer (try %d): %s", attempt + 1, why)
                if attempt >= 4:
                    raise RuntimeError(f"arXiv didn't answer: {why}") from e
                self.progress(waiting=f"no answer from arXiv ({why}); trying again")
                await self.sleep(30 * (attempt + 1))
                continue
            self._last = self.clock()
            if status in (429, 503):
                try:
                    ra = int((headers or {}).get("Retry-After") or 60)
                except ValueError:
                    ra = 60
                ra = min(max(ra, DELAY), 3600)
                log.info("arXiv answered %d, waiting %d s as it asks", status, ra)
                self.progress(waiting=f"arXiv asked to wait {int(ra)} s")
                await self.sleep(ra)
                continue
            self.progress(waiting=None)
            if status != 200:
                raise RuntimeError(f"arXiv answered HTTP {status}")
            return body
        raise RuntimeError("arXiv kept asking to wait")

    async def _span(self, db, frm, until):
        """Every record with a datestamp in [frm, until] (until None: up to now). True when done."""
        url = f"{OAI}?verb=ListRecords&metadataPrefix=arXiv&from={frm}" + (f"&until={until}" if until else "")
        n = 0
        restarts = 0
        while url:
            if not self.in_window():
                return False, n
            body = await self._fetch(url)
            recs, gone, token, err = await asyncio.to_thread(parse_page, body)
            if err == "noRecordsMatch":
                return True, n
            if err == "badResumptionToken" and restarts < 2:   # tokens expire daily: start the span over
                restarts += 1
                url = f"{OAI}?verb=ListRecords&metadataPrefix=arXiv&from={frm}" + (f"&until={until}" if until else "")
                continue
            if err:
                raise RuntimeError(f"arXiv said {err}")
            await asyncio.to_thread(store, db, recs, gone)
            n += len(recs)
            self.progress(records=n)
            url = f"{OAI}?verb=ListRecords&resumptionToken={token}" if token else None
        return True, n

    async def run(self):
        db = await asyncio.to_thread(open_db, self.path)
        try:
            done = {r[0] for r in db.execute("SELECT span FROM done")}
            spans = months(self.today())
            full = _get_meta(db, "full")
            if not full:
                todo = [s for s in spans if f"{s[0]}..{s[1]}" not in done]
                for i, (frm, until) in enumerate(todo):
                    self.progress(state="harvesting", month=frm[:7], months_left=len(todo) - i,
                                  papers=self.count(db))
                    ok, n = await self._span(db, frm, until)
                    if not ok:
                        return False
                    with db:
                        db.execute("INSERT OR REPLACE INTO done VALUES (?, ?, ?)", (f"{frm}..{until}", n, time.time()))
                started = self.today().isoformat()
                # the month in progress was harvested up to today; carry on from a day before it next time
                _set_meta(db, "full", started)
                _set_meta(db, "since", (self.today() - dt.timedelta(days=1)).isoformat())
                _set_meta(db, "updated", time.time())
                return True
            since = _get_meta(db, "since") or full
            self.progress(state="updating", since=since, papers=self.count(db))
            ok, n = await self._span(db, since, None)
            if not ok:
                return False
            _set_meta(db, "since", (self.today() - dt.timedelta(days=1)).isoformat())
            _set_meta(db, "updated", time.time())
            return True
        finally:
            await asyncio.to_thread(db.close)

    @staticmethod
    def count(db):
        return db.execute("SELECT COUNT(*) FROM papers").fetchone()[0]


def state(path):
    """{"papers": n, "full": date or None, "updated": epoch or None} of a papers.db, without changing it."""
    if not os.path.exists(path):
        return {"papers": 0, "full": None, "updated": None}
    db = sqlite3.connect(path, check_same_thread=False, timeout=30)
    try:
        n = db.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
        full = _get_meta(db, "full")
        up = _get_meta(db, "updated")
        return {"papers": n, "full": full, "updated": float(up) if up else None}
    except sqlite3.Error:
        return {"papers": 0, "full": None, "updated": None}
    finally:
        db.close()


def due(path, now=None):
    s = state(path)
    if not s["full"]:
        return True
    return (now or time.time()) - (s["updated"] or 0) > UPDATE_DAYS * 86400


class Papers:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.db.execute("SELECT 1 FROM papers LIMIT 1")

    def count(self):
        return self.db.execute("SELECT COUNT(*) FROM papers").fetchone()[0]

    @staticmethod
    def words(q):
        ws = re.findall(r"[a-z0-9][a-z0-9\-']*", (q or "").lower().replace("’", "'"))
        return [w.strip("'-") for w in ws if w.strip("'-") not in STOP and len(w.strip("'-")) > 1][:10]

    def search(self, q, n=3):
        words = self.words(q)
        if not words:
            return []
        sql = ("SELECT p.id, p.title, p.authors, p.year, p.cats, p.abstract FROM papers_fts JOIN papers p ON "
               "p.n = papers_fts.rowid WHERE papers_fts MATCH ? ORDER BY bm25(papers_fts, 4.0, 1.0, 2.0) LIMIT ?")
        quoted = [f'"{w}"' for w in words]
        try:
            rows = self.db.execute(sql, (" ".join(quoted), n)).fetchall()
            if not rows and len(words) > 1:      # most of the words, best first, when no paper has them all
                rows = self.db.execute(sql, (" OR ".join(quoted), n)).fetchall()
        except sqlite3.Error:
            return []
        return [{"id": r[0], "title": r[1], "authors": r[2], "year": r[3], "cats": r[4], "abstract": r[5]}
                for r in rows]

    def lines(self, question, n=3, chars=420):
        if not wanted(question):
            return []
        out = []
        for p in self.search(question, n=n):
            names = [a for a in (p["authors"] or "").split(", ") if a]
            who = names[0] + (" et al." if len(names) > 2 else f" and {names[1]}" if len(names) == 2 else "") \
                if names else "unknown authors"
            ab = p["abstract"] or ""
            if len(ab) > chars:
                ab = ab[:chars].rsplit(" ", 1)[0] + "..."
            out.append(f"- {p['title']} ({who}, {p['year'] or 'year unknown'}) [arXiv {p['id']}, "
                       f"{(p['cats'] or '').split(' ')[0]}]: {ab}")
        return out
