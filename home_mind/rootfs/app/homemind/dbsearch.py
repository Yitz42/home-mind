"""The Databases page (0.78.0): search and read every reference database Home Mind keeps, from one page.

Each database Home Mind downloads (knowledge.py, science.py, worldkb.py, guides.py, library.py, papers.py, and since
0.79.0 extras.py: Open Food Facts, wger exercises, NHTSA recalls, MedlinePlus) is on this page; the older ones also
answer the brain; this module puts the same look-ups behind a search box, without the brain's trigger words ("papers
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
    ("foodfacts", "Products", "Open Food Facts: US grocery products by name, brand or barcode, from their labels"),
    ("science", "Science", "Wikidata, NIST constants and WebBook, ProofWiki theorems"),
    ("world", "Places & words", "GeoNames places, WordNet and Wiktionary words, ConceptNet common sense"),
    ("guides", "Emergency guides", "US Army survival manual, Ready.gov, CDC disaster pages"),
    ("health", "Health topics", "MedlinePlus (NIH): plain-language pages on conditions, tests and treatments"),
    ("exercises", "Exercises", "wger: exercises by name, muscle or equipment, with how-to"),
    ("recalls", "Recalls", "NHTSA vehicle and equipment recalls: make, model, year, a campaign number or a VIN"),
    ("travel", "Travel", "Wikivoyage destination guides"),
    ("places", "Nearby", "OpenStreetMap Maryland: shops, services, parks and stations"),
    ("books", "Books", "Project Gutenberg catalog and texts"),
    ("papers", "Papers", "arXiv titles, authors and abstracts"),
    # the Kiwix shelf (0.90.0, shelf.py)
    ("stackexchange", "Q&A", "Stack Exchange: 3D printing, electronics, engineering, cooking, home improvement, cars, "
                             "Arduino, Raspberry Pi, robotics, ham radio"),
    ("ifixit", "Repair guides", "iFixit: step-by-step repair guides for devices, appliances, cars and tools"),
    ("libretexts", "Textbooks", "LibreTexts: open engineering textbooks"),
    ("devdocs", "Programming docs", "DevDocs: Python, JavaScript, C, C++, Bash and Git reference"),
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
        **({p: bool(v) for p, v in kn.extras.parts_ready().items()} if getattr(kn, "extras", None) is not None
           else {"foodfacts": False, "exercises": False, "recalls": False, "health": False}),
        **(kn.shelf.groups_ready() if getattr(kn, "shelf", None) is not None
           else {"stackexchange": False, "ifixit": False, "libretexts": False, "devdocs": False}),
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


def _comp(cs, k=2):
    return ", ".join(c.title().replace(":", " › ") for c in cs[:k])


def _g(v):
    return f"{v:g}" if isinstance(v, (int, float)) else ""


def _foodfacts(kn, q, n):
    out = []
    for p in kn.extras.food(q, n):
        facts = [f"{_g(p[c])} {u}" for c, u in (("kcal", "kcal"), ("protein", "g protein"), ("carbs", "g carbs"),
                                               ("fat", "g fat"), ("fiber", "g fiber"), ("sugar", "g sugar"),
                                               ("sodium_mg", "mg sodium")) if p.get(c) is not None]
        if p.get("grade") and p["grade"] in "abcde":
            facts.append("Nutri-Score " + p["grade"].upper())
        text = " · ".join(x for x in (("Allergens: " + p["allergens"]) if p.get("allergens") else "",
                                      ("May contain: " + p["traces"]) if p.get("traces") else "",
                                      ("Ingredients: " + p["ingredients"]) if p.get("ingredients") else "") if x)
        sub = " · ".join(x for x in (p.get("brands"), p.get("quantity"), f"barcode {p['code']}", "per 100 g") if x)
        out.append(_res("foodfacts", p["name"], text, sub=sub, facts=facts, id=p["code"],
                        link=f"https://world.openfoodfacts.org/product/{p['code']}", can_open=True))
    return out


def _exercises(kn, q, n):
    out = []
    for e in kn.extras.exercises(q, n):
        facts = [x for x in (e.get("category"), e.get("equipment")) if x]
        sub = " · ".join(x for x in (("Works " + e["muscles"]) if e.get("muscles") else "",
                                     ("also " + e["muscles2"]) if e.get("muscles2") else "") if x)
        out.append(_res("exercises", e["name"], e.get("description") or e.get("aliases") or "", sub=sub, facts=facts,
                        id=e["id"], link=f"https://wger.de/en/exercise/{e['id']}/view/", can_open=True))
    return out


def _health(kn, q, n):
    out = []
    for t in kn.extras.health(q, n):
        sub = " · ".join(x for x in (("Also called " + t["also"]) if t.get("also") else "", t.get("groups")) if x)
        out.append(_res("health", t["title"], t.get("summary") or "", sub=sub, id=t["id"], link=t.get("url"),
                        can_open=True))
    return out


def _recalls(kn, q, n):
    camps, vin = kn.extras.recalls(q, n)
    out = []
    if vin:
        car = " ".join(str(x) for x in (vin.get("year"), (vin.get("make") or "").title(), vin.get("model")) if x)
        note = "" if vin.get("valid") else " The check digit doesn't match: check the VIN for a typo."
        if not vin.get("make"):
            note += " Make and model come from NHTSA's online VIN decoder, which couldn't be reached."
        out.append(_res("recalls", f"VIN {vin['vin']}: {car or 'unknown vehicle'}",
                        (f"{len(camps)} recall campaign{'s' if len(camps) != 1 else ''} found for this vehicle."
                         if vin.get("make") else "") + note,
                        sub=" · ".join(x for x in (vin.get("trim"), vin.get("body"), vin.get("source")) if x),
                        id="vin:" + vin["vin"]))
    hint = getattr(kn.extras, "hint", None)
    if hint and not camps:
        make, years, listed = hint
        yrs = "/".join(str(y) for y in years)
        out.append(_res("recalls", f"No recalls listed for that {yrs + ' ' if yrs else ''}{make.title()} model",
                        ("NHTSA lists these " + (yrs + " " if yrs else "") + make.title() + " models: " +
                         ", ".join(m.title() for m in sorted(listed)[:40]) + ".") if listed else
                        f"NHTSA lists no {make.title()} recalls{' for ' + yrs if yrs else ''}.", sub="NHTSA"))
    for c in camps:
        facts = [f"Recall {c['campno']}"]
        if c.get("date") and len(c["date"]) == 8:
            facts.append(f"{c['date'][:4]}-{c['date'][4:6]}-{c['date'][6:]}")
        if c.get("affected"):
            facts.append(f"{c['affected']:,} affected")
        if c.get("do_not_drive"):
            facts.append("DO NOT DRIVE")
        if c.get("park_outside"):
            facts.append("PARK OUTSIDE")
        out.append(_res("recalls", f"{c['vehicles']}: {_comp(c['components'])}",
                        c.get("defect") or "", sub=c.get("mfr") or "", facts=facts, id=c["campno"],
                        link=f"https://www.nhtsa.gov/recalls?nhtsaId={c['campno']}", can_open=True))
    return out


def _se_link(book, path):
    from .shelf import BOOKS
    site = re.match(r"([a-z0-9]+)", BOOKS[book][2]).group(1)
    return f"https://{site}.stackexchange.com/{path.lstrip('/')}" if path.startswith(("questions/", "q/", "a/")) \
        else None


def _shelf(group):
    def run(kn, q, n):
        return [_res(group, h["title"], h["text"], sub=f"{h['book_title']} · {h['licence']}",
                     id=f"{h['book']}:{h['path']}", can_open=True,
                     link=_se_link(h["book"], h["path"]) if group == "stackexchange" else None)
                for h in kn.shelf.search(group, q, n)]
    return run


SEARCH = {"wiki": _wiki, "food": _food, "science": _science, "world": _world, "guides": _guides,
          "travel": _travel, "places": _places, "books": _books, "papers": _papers, "foodfacts": _foodfacts,
          "exercises": _exercises, "health": _health, "recalls": _recalls,
          **{g: _shelf(g) for g in ("stackexchange", "ifixit", "libretexts", "devdocs")}}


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
    if db in ("stackexchange", "ifixit", "libretexts", "devdocs"):
        book, _, path = str(id).partition(":")
        from .shelf import BOOKS
        if book not in BOOKS or BOOKS[book][0] != db or not path:
            return None
        a = kn.shelf.read(book, path)
        if not a:
            return None
        return {"db": db, "id": id, "title": a["title"],
                "sub": " · ".join(x for x in (a["book_title"], a["date"] and "Kiwix " + a["date"], a["licence"]) if x),
                "paras": a["paras"], "link": _se_link(book, path) if db == "stackexchange" else None}
    ex = getattr(kn, "extras", None)
    if db == "foodfacts":
        p = ex.product(str(id))
        if not p:
            return None
        per = [f"{lab}: {_g(p[c])} {u}" for c, lab, u in (
            ("kcal", "Energy", "kcal"), ("protein", "Protein", "g"), ("carbs", "Carbohydrates", "g"),
            ("sugar", "Sugars", "g"), ("fat", "Fat", "g"), ("fiber", "Fiber", "g"), ("sodium_mg", "Sodium", "mg"))
            if p.get(c) is not None]
        secs = [("Per 100 g", "\n".join(per))] if per else []
        secs += [(name, p[k]) for name, k in (("Serving size", "serving"), ("Allergens", "allergens"),
                                              ("May contain", "traces"), ("Ingredients", "ingredients")) if p.get(k)]
        return {"db": db, "id": p["code"], "title": p["name"],
                "sub": " · ".join(x for x in (p.get("brands"), p.get("quantity"), "barcode " + p["code"],
                                             "Open Food Facts (ODbL), from the label as entered") if x),
                "sections": [{"name": a, "text": b} for a, b in secs]}
    if db == "exercises":
        try:
            e = ex.exercise(int(id))
        except (TypeError, ValueError):
            return None
        if not e:
            return None
        secs = [(a, e[k]) for a, k in (("Main muscles", "muscles"), ("Also works", "muscles2"),
                                       ("Equipment", "equipment"), ("Other names", "aliases"),
                                       ("How to do it", "description")) if e.get(k)]
        lic = " · ".join(x for x in (e.get("license"), ("by " + e["author"]) if e.get("author") else "") if x)
        return {"db": db, "id": e["id"], "title": e["name"], "sub": " · ".join(x for x in (e.get("category"),
                                                                                             "wger", lic) if x),
                "sections": [{"name": a, "text": b} for a, b in secs], "image": e.get("image")}
    if db == "health":
        try:
            t = ex.topic(int(id))
        except (TypeError, ValueError):
            return None
        if not t:
            return None
        secs = [("Summary", t["summary"])] if t.get("summary") else []
        secs += [(a, t[k]) for a, k in (("Also called", "also"), ("Related topics", "related"),
                                        ("See also", "see"), ("From", "institute")) if t.get(k)]
        return {"db": db, "id": t["id"], "title": t["title"], "sub": "MedlinePlus · " + (t.get("groups") or ""),
                "sections": [{"name": a, "text": b} for a, b in secs], "link": t.get("url")}
    if db == "recalls":
        c = ex.campaign(str(id))
        if not c:
            return None
        secs = [(a, c[k]) for a, k in (("Vehicles", "vehicles"), ("Defect", "defect"), ("Risk", "consequence"),
                                       ("Remedy", "remedy"), ("Notes", "notes")) if c.get(k)]
        warn = [w for w, k in (("Do not drive this vehicle until it's repaired.", "do_not_drive"),
                               ("Park outside and away from buildings until it's repaired.", "park_outside")) if c.get(k)]
        if warn:
            secs.insert(0, ("Warning", " ".join(warn)))
        return {"db": db, "id": c["campno"], "title": f"Recall {c['campno']}: {_comp(c['components'], 3)}",
                "sub": " · ".join(x for x in (c.get("mfr"), f"{c['affected']:,} affected" if c.get("affected") else "",
                                             "NHTSA") if x),
                "sections": [{"name": a, "text": b} for a, b in secs],
                "link": f"https://www.nhtsa.gov/recalls?nhtsaId={c['campno']}"}
    return None
