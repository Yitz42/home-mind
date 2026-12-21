"""The Databases page (0.78.0): search and read every reference database Home Mind keeps, from one page.

Each database Home Mind downloads (knowledge.py, science.py, worldkb.py, guides.py, library.py, papers.py) already
answers the brain; this module puts the same look-ups behind a search box, without the brain's trigger words ("papers
on…", "nearest…"): the page names the database, so a plain query goes straight to it.

    GET /api/db                       the databases: name, what's in it, whether it's on this machine
    GET /api/db/search?q=&db=&n=      results from one database, or from every ready one (db empty or "all")
    GET /api/db/open?db=&id=&offset=  one result in full: a Wikipedia or Wikivoyage page, a book's text page by page

Results are the same shape for every database: {db, id, title, sub, text, facts, link, open}. `open` says whether
the page can show it in full (/api/db/open). Nothing here reads the user's own notes or files: those keep their own
pages and their own privacy rules. Every query is read-only and capped (n, characters), and a database that fails is
reported as an error for that database only.
"""
import logging
import re

log = logging.getLogger("homemind.dbsearch")

MAX_N = 25
MAX_Q = 300
OPEN_CHARS = 6000

UNITS = {"kcal": "kcal", "protein": "g protein", "carbs": "g carbs", "fat": "g fat", "fiber": "g fiber",
         "sugar": "g sugar", "sodium": "mg sodium"}

# key, name, what it holds (shown on the page)
DATABASES = (
    ("wiki", "Wikipedia", "Every English Wikipedia article, offline (Kiwix)"),
    ("food", "Food", "USDA FoodData Central: lab, as-eaten and branded foods, per 100 g"),
    ("science", "Science", "Wikidata, NIST constants and WebBook, ProofWiki theorems"),
    ("world", "Places & words", "GeoNames places, WordNet and Wiktionary words, ConceptNet common sense"),
    ("guides", "Emergency guides", "US Army survival manual, Ready.gov, CDC disaster pages"),
    ("travel", "Travel", "Wikivoyage destination guides"),
    ("places", "Nearby", "OpenStreetMap Maryland: shops, services, parks and stations"),
    ("books", "Books", "Project Gutenberg catalog and texts"),
    ("papers", "Papers", "arXiv titles, authors and abstracts"),
)
KEYS = [d[0] for d in DATABASES]
LINE = re.compile(r"^-\s*(.+?)\s*\[([^\]]+)\]:\s*(.*)$", re.S)


def clip(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + "…"


def ready(kn):
    """Which databases are on this machine."""
    lib = getattr(kn, "library", None)
    parts = lib.parts_ready() if lib is not None else {}
    world = getattr(kn, "world", None)
    return {
        "wiki": getattr(kn, "archive", None) is not None,
        "food": bool(kn.food_ready()) if hasattr(kn, "food_ready") else False,
        "science": bool(getattr(kn, "science", None) and kn.science.ready()),
        "world": bool(world and world.ready()),
        "guides": bool(getattr(kn, "guides", None) and kn.guides.ready()),
        "travel": bool(parts.get("travel")),
        "places": bool(parts.get("local")),
        "books": bool(parts.get("books")),
        "papers": bool(parts.get("papers")),
    }


def listing(kn):
    r = ready(kn)
    return [{"key": k, "name": name, "about": about, "ready": r[k]} for k, name, about in DATABASES]


def _res(db, title, text="", sub="", facts=None, id=None, link=None, can_open=False):
    return {"db": db, "id": id if id is not None else title, "title": clip(title, 200), "sub": clip(sub, 200),
            "text": clip(text, 600), "facts": facts or [], "link": link, "open": can_open}


def _from_lines(db, lines):
    out = []
    for ln in lines or []:
        m = LINE.match(ln.strip())
        if m:
            out.append(_res(db, m.group(1), m.group(3), sub=m.group(2)))
        elif ln.strip():
            out.append(_res(db, clip(ln.lstrip("- "), 80), ln.lstrip("- ")))
    return out


# ---- one function per database: (knowledge, query, n) -> [result] -------------------------------------------------

def _wiki(kn, q, n):
    return [_res("wiki", a["title"], (a.get("text") or [""])[0], sub="Wikipedia", can_open=True)
            for a in kn.search(q, n)][:n]


def _food(kn, q, n):
    out = []
    for f in kn.food(q, n):
        per = f.get("per_100g") or {}
        facts = [f"{per[c]:g} {u}" for c, u in UNITS.items() if c in per]
        portions = ", ".join(f"{p['text']} = {p['g']:g} g" for p in (f.get("portions") or [])[:4])
        out.append(_res("food", f["name"], ("Portions: " + portions) if portions else "",
                        sub=" · ".join(x for x in (f.get("brand"), f.get("source"), "per 100 g") if x), facts=facts))
    return out


def _science(kn, q, n):
    return _from_lines("science", kn.science.lines(q))[:n]


def _world(kn, q, n):
    w = kn.world
    lines = list(w.lines(q))
    if len(q.split()) <= 3:              # a bare word or place: ask for it the ways the word and place data expect
        for alt in (f"what does {q} mean", f"where is {q}"):
            lines += [x for x in w.lines(alt) if x not in lines]
    return _from_lines("world", lines)[:n]


def _guides(kn, q, n):
    return [_res("guides", f"{p['title']}: {p['section']}" if p.get("section") else p["title"], p["text"],
                 sub=p.get("source", "")) for p in kn.guides.db.search(q, n)]


def _travel(kn, q, n):
    from .library import voyage_sections
    tr = kn.library.travel
    names = [q, q.title()] + [m for m in re.findall(r"[A-Z][\w'’.-]+(?:\s+[A-Z][\w'’.-]+)*", q) if m != q]
    seen, out = set(), []
    for name in names:
        a = tr.article(name.strip())
        if not a or a[0] in seen:
            continue
        seen.add(a[0])
        secs = dict(voyage_sections(a[1]))
        intro = secs.get("Introduction") or next(iter(secs.values()), "")
        out.append(_res("travel", a[0], intro, sub="Wikivoyage · " + ", ".join(list(secs)[:6]), can_open=True))
        if len(out) >= n:
            break
    return out


def _places(kn, q, n):
    lib = kn.library
    home = lib.home
    words = q.strip()
    lines = lib.local.lines(words if re.search(r"\b(?:near|nearest|closest|where)\b", words, re.I) else f"nearest {words}",
                            home, None)
    if not lines and not home:
        return [_res("places", "Home isn't set", "Distances are measured from Home Assistant's home location, "
                     "which Home Mind hasn't read yet.", sub="OpenStreetMap")]
    return _from_lines("places", lines)[:n]


def _books(kn, q, n):
    out = []
    for b in kn.library.books.search(q, n):
        sub = " · ".join(x for x in (b.get("authors"), f"{b['downloads']:,} downloads" if b.get("downloads") else "")
                         if x)
        out.append(_res("books", b["title"], b.get("opening") or b.get("subjects") or "", sub=sub, id=b["id"],
                        link=f"https://www.gutenberg.org/ebooks/{b['id']}", can_open=bool(b.get("have")),
                        facts=[] if b.get("have") else ["catalog only (text not downloaded)"]))
    return out


def _papers(kn, q, n):
    out = []
    for p in kn.library.papers.search(q, n):
        names = [a for a in (p.get("authors") or "").split(", ") if a]
        who = names[0] + (" et al." if len(names) > 2 else f" and {names[1]}" if len(names) == 2 else "") \
            if names else ""
        out.append(_res("papers", p["title"], p.get("abstract") or "",
                        sub=" · ".join(x for x in (who, str(p.get("year") or ""), (p.get("cats") or "").split(" ")[0])
                                       if x), id=p["id"], link=f"https://arxiv.org/abs/{p['id']}"))
    return out


SEARCH = {"wiki": _wiki, "food": _food, "science": _science, "world": _world, "guides": _guides,
          "travel": _travel, "places": _places, "books": _books, "papers": _papers}


def search(kn, q, db="all", n=5):
    """{"q", "groups": [{key, name, ready, results, error?}]}: one group per database asked."""
    q = clip(q, MAX_Q)
    n = max(1, min(int(n or 5), MAX_N))
    r = ready(kn)
    keys = [k for k in KEYS if r[k]] if db in ("", "all", None) else [db] if db in KEYS else []
    names = {k: name for k, name, _ in DATABASES}
    groups = []
    for k in keys:
        g = {"key": k, "name": names[k], "ready": r[k], "results": []}
        if not q:
            pass
        elif not r[k]:
            g["error"] = "not downloaded yet"
        else:
            try:
                g["results"] = SEARCH[k](kn, q, n)[:n]
            except Exception as e:  # noqa: BLE001
                log.warning("database search %s failed: %s", k, e)
                g["error"] = "search failed"
        groups.append(g)
    return {"q": q, "groups": groups}


def open_item(kn, db, id, offset=0, chars=OPEN_CHARS):
    """One result in full: {title, sub, paras|sections|text, ...}, or None when there's nothing to show."""
    r = ready(kn)
    if db not in r or not r[db]:
        return None
    chars = max(500, min(int(chars or OPEN_CHARS), 50_000))
    if db == "wiki":
        a = kn.article(str(id))
        if not a:
            return None
        return {"db": db, "title": a["title"], "sub": "Wikipedia" + (f", {kn.wiki_date}" if getattr(kn, "wiki_date", "")
                                                                      else ""),
                "paras": [p for p in a.get("text") or [] if p.strip()][:200]}
    if db == "travel":
        from .library import voyage_sections
        a = kn.library.travel.article(str(id))
        if not a:
            return None
        return {"db": db, "title": a[0], "sub": "Wikivoyage",
                "sections": [{"name": s, "text": t} for s, t in voyage_sections(a[1])]}
    if db == "books":
        lb = kn.library.books
        try:
            bid = int(id)
        except (TypeError, ValueError):
            return None
        t = lb.text(bid, max(0, int(offset or 0)), chars)
        if t is None:
            return None
        row = lb.db.execute("SELECT title, authors FROM books WHERE id = ?", (bid,)).fetchone()
        return {"db": db, "id": bid, "title": row[0] if row else "", "sub": row[1] if row else "", **t}
    return None
