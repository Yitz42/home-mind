"""The Databases page (dbsearch.py): which databases are ready, one result shape for all of them, a failing database
reported alone, reading a page in full, and the routes in the app."""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import dbsearch as D  # noqa: E402
from homemind.knowledge import Knowledge  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got!r}"))
    if not ok:
        FAILS.append(name)


class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


VOYAGE = (b"<p>Lisbon is the capital of Portugal, on seven hills.</p><h2>See</h2><ul><li>Belem Tower, a fortress on the river</li><li>Jeronimos Monastery</li></ul>")


class FakeKn:
    wiki_date = "2026-10"

    def __init__(self, broken=()):
        self.archive = object()
        self.broken = broken
        self.science = Obj(ready=lambda: True, lines=self._science)
        self.world = Obj(ready=lambda: True, lines=lambda q: ["- Spain [GeoNames]: country in Europe; capital Madrid"]
                         if "spain" in q.lower() else [])
        self.guides = Obj(ready=lambda: True, db=Obj(search=lambda q, n: [
            {"source": "Ready.gov", "title": "Power outages", "section": "During", "text": "Keep the fridge shut."}]))
        books = Obj(search=lambda q, n: [
            {"id": 145, "title": "Middlemarch", "authors": "Eliot, George", "subjects": "", "downloads": 9000,
             "have": True, "opening": "Miss Brooke had that kind of beauty"},
            {"id": 7, "title": "Middlemarch notes", "authors": "", "subjects": "", "downloads": 0, "have": False,
             "opening": ""}][:n],
            text=lambda bid, off, ch: {"id": bid, "offset": off, "total": 20000, "text": "x" * min(ch, 20000 - off)}
            if bid == 145 else None,
            db=Obj(execute=lambda sql, args: Obj(fetchone=lambda: ("Middlemarch", "Eliot, George"))))
        papers = Obj(search=lambda q, n: [{"id": "2401.00001", "title": "Room-temperature superconductors",
                                           "authors": "A. One, B. Two, C. Three", "year": 2024, "cats": "cond-mat.supr-con x",
                                           "abstract": "We look."}])
        travel = Obj(article=lambda t: ("Lisbon", VOYAGE) if t.lower() == "lisbon" else None)
        local = Obj(lines=lambda q, home, town: ["- CVS Pharmacy [OpenStreetMap]: pharmacy, 0.8 mi north"]
                    if "pharmacy" in q else [])
        self.library = Obj(parts_ready=lambda: {"travel": True, "local": True, "books": True, "papers": True},
                           books=books, papers=papers, travel=travel, local=local, home=(39.27, -76.73))

    def food_ready(self):
        return True

    def _science(self, q):
        if "science" in self.broken:
            raise RuntimeError("db locked")
        return ["- aluminium [Wikidata]: density 2.7 g/cm³"] if "alumin" in q else []

    def search(self, q, n):
        return [{"title": "Cookie dough", "path": "A/Cookie_dough", "text": ["Cookie dough is uncooked dough."]}]

    def article(self, t):
        return {"title": "Cookie dough", "text": ["Cookie dough is uncooked dough.", "", "Eating it raw is risky."]} \
            if t == "Cookie dough" else None

    def food(self, q, n):
        return [{"name": "Apples, raw", "brand": None, "source": "USDA lab",
                 "per_100g": {"kcal": 52.0, "protein": 0.3, "sodium": 1.0},
                 "portions": [{"text": "1 medium", "g": 182.0}]}] if "apple" in q else []


kn = FakeKn()

# ---- the list ------------------------------------------------------------------------------------------------------
lst = D.listing(kn)
check("every database is listed with a name and what it holds", [d["key"] for d in lst] == D.KEYS and
      all(d["name"] and d["about"] for d in lst), lst)
OLD = ["wiki", "food", "science", "world", "guides", "travel", "places", "books", "papers"]  # extras: test_extras.py
check("all ready in the fake", all(d["ready"] for d in lst if d["key"] in OLD) and
      not any(d["ready"] for d in lst if d["key"] not in OLD), lst)

# an empty machine: nothing downloaded, nothing crashes
with tempfile.TemporaryDirectory() as tmp:
    empty = Knowledge(tmp, {})
    r = D.ready(empty)
    check("a fresh machine has no databases ready", not any(r.values()), r)
    s = D.search(empty, "apple")
    check("searching all on a fresh machine gives no groups", s["groups"] == [], s)
    s = D.search(empty, "apple", "food")
    check("a database asked by name that isn't downloaded says so", s["groups"][0].get("error") == "not downloaded yet", s)
    check("nothing opens on a fresh machine", D.open_item(empty, "wiki", "Cookie dough") is None)

# ---- one shape for every database ------------------------------------------------------------------------------------
KEYSET = {"db", "id", "title", "sub", "text", "facts", "link", "open"}
for db, q, want in (("wiki", "cookie dough", "Cookie dough"), ("food", "apple", "Apples, raw"),
                    ("science", "aluminum density", "aluminium"), ("world", "Spain", "Spain"),
                    ("guides", "power outage", "Power outages: During"), ("travel", "lisbon", "Lisbon"),
                    ("places", "pharmacy", "CVS Pharmacy"), ("books", "middlemarch", "Middlemarch"),
                    ("papers", "superconductor", "Room-temperature superconductors")):
    g = D.search(kn, q, db)["groups"]
    res = g[0]["results"] if g else []
    check(f"{db}: '{q}' finds {want}", res and res[0]["title"] == want and set(res[0]) == KEYSET, g)

food = D.search(kn, "apple", "food")["groups"][0]["results"][0]
check("food facts are per 100 g with units", food["facts"] == ["52 kcal", "0.3 g protein", "1 mg sodium"], food)
check("food portions are shown", "1 medium = 182 g" in food["text"], food)
sci = D.search(kn, "aluminum density", "science")["groups"][0]["results"][0]
check("a reference line splits into title, source and text", (sci["sub"], sci["text"]) == ("Wikidata", "density 2.7 g/cm³"), sci)
pp = D.search(kn, "superconductor", "papers")["groups"][0]["results"][0]
check("a paper links to arXiv and names its authors short", pp["link"] == "https://arxiv.org/abs/2401.00001" and
      pp["sub"].startswith("A. One et al. · 2024 · cond-mat.supr-con"), pp)
bk = D.search(kn, "middlemarch", "books")["groups"][0]["results"]
check("a downloaded book can be read; a catalog-only one can't", bk[0]["open"] and not bk[1]["open"] and
      bk[1]["facts"], bk)

# ---- all at once, and one database failing ------------------------------------------------------------------------
allg = D.search(kn, "apple")["groups"]
check("All searches every ready database", [g["key"] for g in allg] == [k for k in D.KEYS if k in OLD],
      [g["key"] for g in allg])
bad = D.search(FakeKn(broken=("science",)), "aluminum")["groups"]
by = {g["key"]: g for g in bad}
check("a database that fails is reported alone", by["science"].get("error") == "search failed" and
      by["wiki"]["results"], by["science"])
check("an unknown database gives nothing", D.search(kn, "apple", "secrets")["groups"] == [])
check("an empty query searches nothing", all(not g["results"] for g in D.search(kn, "")["groups"]))
check("n is capped", D.search(kn, "apple", "food", 10_000) is not None)
check("a very long query is cut", len(D.search(kn, "a" * 5000)["q"]) <= D.MAX_Q + 1)

# ---- reading in full ------------------------------------------------------------------------------------------------
w = D.open_item(kn, "wiki", "Cookie dough")
check("a Wikipedia page opens with its paragraphs (blank ones dropped)", w and w["paras"] ==
      ["Cookie dough is uncooked dough.", "Eating it raw is risky."] and "2026-10" in w["sub"], w)
t = D.open_item(kn, "travel", "Lisbon")
check("a Wikivoyage page opens by section", t and [s["name"] for s in t["sections"]] == ["Introduction", "See"], t)
b = D.open_item(kn, "books", "145", 6000, 6000)
check("a book opens a page at a time", b and b["offset"] == 6000 and len(b["text"]) == 6000 and b["total"] == 20000 and
      b["title"] == "Middlemarch", b)
check("a book that isn't here doesn't open", D.open_item(kn, "books", "7") is None)
check("a bad book id doesn't open", D.open_item(kn, "books", "abc") is None)
check("databases without a full view don't open", D.open_item(kn, "food", "Apples, raw") is None)


# ---- the routes ----------------------------------------------------------------------------------------------------
async def routes():
    os.environ["HOME_MIND_DATA"] = tempfile.mkdtemp()
    os.environ["HOME_MIND_OPTIONS"] = os.path.join(os.environ["HOME_MIND_DATA"], "options.json")
    with open(os.environ["HOME_MIND_OPTIONS"], "w") as fh:
        fh.write("{}")
    os.environ["HOME_MIND_OPEN"] = "1"
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from homemind import main as M
    A = M.App()
    async with TestClient(TestServer(M.build(A))) as c:     # the app's own start runs here
        for t in A.tasks:
            t.cancel()
        A.knowledge = kn
        r = await (await c.get("/api/db")).json()
        check("GET /api/db lists the databases", len(r["databases"]) == len(D.KEYS), r)
        r = await (await c.get("/api/db/search", params={"q": "apple", "db": "food"})).json()
        check("GET /api/db/search finds a food", bool(r.get("groups")) and r["groups"][0]["results"][:1] and r["groups"][0]["results"][0]["title"] == "Apples, raw", r)
        r = await (await c.get("/api/db/open", params={"db": "wiki", "id": "Cookie dough"})).json()
        check("GET /api/db/open reads an article", r.get("title") == "Cookie dough", r)
        resp = await c.get("/api/db/open", params={"db": "wiki", "id": "Nope"})
        check("GET /api/db/open of something missing is a 404", resp.status == 404)
        resp = await c.get("/api/db/search", params={"q": "x", "n": "lots"})
        check("a bad n is a 400", resp.status == 400, resp.status)
    _ = web

asyncio.run(routes())

# ---- the page and the sidebar -----------------------------------------------------------------------------------------
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app")
html = open(os.path.join(ROOT, "homemind", "web", "index.html"), encoding="utf-8").read()
check("the page has a Databases section and menu item", 'id="data"' in html and 'data-t="data"' in html)
check("the sidebar item opens it", "data: ['data']" in html and "'hm-data'" in html)
panels = open(os.path.join(ROOT, "bridge", "home_mind_bridge", "panels.py"), encoding="utf-8").read()
check("the bridge adds a Databases sidebar item", '("hm-data", "Databases"' in panels)

print("\n" + ("all passed" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}"))
sys.exit(1 if FAILS else 0)
