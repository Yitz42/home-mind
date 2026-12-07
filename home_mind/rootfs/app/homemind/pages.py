"""The pages, findable like notes (0.75.0, cycle 4): recipes, medicines and habits, the medicines log, upkeep, trackers
and the causes you suspect for a symptom.

Before, the brain only saw these when a question used one of a few trigger words ("meds", "maintenance") or an item's
exact name, so "what can I make for dinner?", "did I take any painkillers today?", "how many days in a row have I
stretched?" and "what do I think makes me foggy?" found nothing. Now each item has a small search document in its own
table (pages + pages_fts: porter stemming, with keys for the words people use about it: "dinner" for a dinner recipe,
"painkiller" for ibuprofen, "night" for an evening dose, "suspect" and "cause" for a known issue). A question is
matched against them like against notes, after the store's typo repair, and each match is shown as a live line from
its page (today's check, the streak, when it's due, the recipe's ingredients), never a stored copy.

The documents live in their own table, not among the notes, so nothing that reads the notes (morning, tidy, export,
backups, the graph) sees them. They're rebuilt from the pages when those change (a cheap fingerprint per question)
and every few minutes.

Privacy is the pages' own: each document carries its scope and owner, and speakers.visible decides. Medicines,
the medicines log, trackers and suspected causes are health data: personal to their owner ("*" for the household's
own people when no one is named), never shown to an unknown voice, flagged personal so a spoken answer is held back
unless the person is alone, and left out of cloud lookups with private_to_cloud "never".
"""
import json
import logging
import re
import sqlite3
import time
from datetime import datetime

from . import reach
from .speakers import VIEWER, visible

log = logging.getLogger("homemind.pages")
TYPE_STEMS = {}

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (key TEXT PRIMARY KEY, type TEXT NOT NULL, ref TEXT NOT NULL, title TEXT,
    body TEXT, keys TEXT, meta TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(title, body, keys, content='pages', content_rowid='rowid',
    tokenize='porter unicode61');
CREATE TRIGGER IF NOT EXISTS pages_ai AFTER INSERT ON pages BEGIN
  INSERT INTO pages_fts(rowid, title, body, keys) VALUES (new.rowid, new.title, new.body, new.keys);
END;
CREATE TRIGGER IF NOT EXISTS pages_ad AFTER DELETE ON pages BEGIN
  INSERT INTO pages_fts(pages_fts, rowid, title, body, keys) VALUES ('delete', old.rowid, old.title, old.body, old.keys);
END;
CREATE TRIGGER IF NOT EXISTS pages_au AFTER UPDATE ON pages BEGIN
  INSERT INTO pages_fts(pages_fts, rowid, title, body, keys) VALUES ('delete', old.rowid, old.title, old.body, old.keys);
  INSERT INTO pages_fts(rowid, title, body, keys) VALUES (new.rowid, new.title, new.body, new.keys);
END;
"""
HEALTH = {"med", "medlog", "tracker", "issue"}
GROUP = {"recipe": "Recipes", "med": "Medicines and habits", "habit": "Medicines and habits",
         "medlog": "Medicines and habits", "upkeep": "Upkeep", "tracker": "Trackers", "issue": "Suspected causes"}
TYPE_WORDS = {"recipe": "recipe recipes", "med": "medicine medicines medication medications meds med pill pills "
               "supplement supplements vitamin vitamins prescription prescriptions",
              "habit": "habit habits routine routines", "medlog": "medicine medicines medication meds pill pills",
              "upkeep": "maintenance upkeep chore chores overdue", "tracker": "tracker trackers",
              "issue": "suspect suspects suspected cause causes trigger triggers"}
GROUP_ORDER = ["Medicines and habits", "Trackers", "Suspected causes", "Upkeep", "Recipes"]
BLOCK_TAG = "FROM YOUR PAGES ("
RESYNC = 300                       # seconds: a full rebuild at least this often, besides the fingerprint check

# words people use about a medicine that its name doesn't have
DRUG_WORDS = {
    "painkiller pain reliever nsaid headache": "ibuprofen advil motrin naproxen aleve aspirin",
    "painkiller pain reliever fever headache": "acetaminophen tylenol paracetamol excedrin",
    "sleep sleeping aid bedtime": "melatonin zzzquil unisom",
    "allergy antihistamine": "cetirizine zyrtec loratadine claritin fexofenadine allegra benadryl diphenhydramine",
    "vitamin vitamins supplement": "vitamin multivitamin",
    "supplement supplements mineral": "magnesium iron zinc calcium potassium",
    "supplement supplements": "creatine omega fish probiotic collagen biotin",
    "stomach antacid heartburn": "tums omeprazole prilosec famotidine pepcid",
}
SCHEDULE_WORDS = {
    "morning": "morning breakfast am wake up",
    "noon": "noon lunch midday afternoon",
    "afternoon": "afternoon",
    "evening": "evening night bedtime bed pm dinner",
    "night": "night bedtime bed evening pm",
    "bedtime": "bedtime bed night evening",
    "daily": "daily every day",
}
SLOT_WORDS = {"breakfast": "breakfast morning", "lunch": "lunch midday", "dinner": "dinner supper evening",
              "snack": "snack", "any": "breakfast lunch dinner supper"}
GENERIC = set("what which who when where why how is are was were do does did have has had i me my mine we our you "
              "your the a an of to in on at for and or it its this that there any some today now please tell "
              "show give get can could should would will much many".split())


def _type_stems():
    from .docs import _stem
    return {t: {_stem(w) for w in ws.split()} for t, ws in TYPE_WORDS.items()}


def _drug_words(name):
    low = (name or "").lower()
    return " ".join(k for k, names in DRUG_WORDS.items() if any(n in low for n in names.split()))


def _owner(owner, personal):
    if not personal:
        return {"scope": "household"}
    return {"scope": "personal", "owner": owner or "*"}


class Pages:
    def __init__(self, store):
        self.store = store
        self.meds = self.maintenance = self.tracking = self.recipes = self.known_issues = self.symptoms = None
        self._fp, self._synced = None, 0.0
        with store.lock:
            store.db.executescript(SCHEMA)
            store.db.commit()
        store.extra_vocab = self.words          # typo repair learns "magnesium", "lentil" (store.vocab)

    # ---- the documents -------------------------------------------------------------------------------------------
    def _docs(self):
        db, out = self.store.db, []
        if self.recipes is not None:
            for r in db.execute("SELECT * FROM recipes"):
                try:
                    ing = json.loads(r["ingredients"] or "[]")
                except ValueError:
                    ing = []
                ing_t = ", ".join(str(x.get("name") if isinstance(x, dict) else x) for x in ing)
                slot = (r["slot"] or "any").lower()
                out.append(("recipe", str(r["id"]), r["name"],
                            f"{ing_t}. {(r['steps'] or '')[:400]}",
                            f"recipe recipes cook make meal dish {SLOT_WORDS.get(slot, slot)}",
                            {"scope": r["scope"] or "household", "owner": r["owner"]}
                            if (r["scope"] or "household") == "personal" else {"scope": "household"}))
        if self.meds is not None:
            for r in db.execute("SELECT * FROM habits WHERE active=1"):
                med = r["kind"] == "med"
                sched = (r["schedule"] or "").lower()
                words = " ".join(v for k, v in SCHEDULE_WORDS.items() if k in sched)
                keys = ("medicine medicines medication meds med pill pills take taking dose " + _drug_words(r["name"])
                        if med else "habit habits streak days in a row routine do did")
                out.append(("med" if med else "habit", str(r["id"]), r["name"],
                            f"{r['kind']} {r['dose'] or ''} {r['schedule'] or ''}", f"{keys} {words}",
                            _owner(r["owner"], (r["scope"] or "personal") == "personal")))
        if self.tracking is not None:
            for r in db.execute("SELECT DISTINCT owner, LOWER(name) AS name FROM meds_log"):
                out.append(("medlog", f"{r['owner'] or ''}:{r['name']}", r["name"], f"took {r['name']}",
                            "took take taken medicine medication meds pill pills dose " + _drug_words(r["name"]),
                            _owner(r["owner"], True)))
            for r in db.execute("SELECT * FROM trackers WHERE active=1"):
                out.append(("tracker", str(r["id"]), r["name"], f"{r['kind']} tracker {r['question'] or ''}",
                            "tracker trackers tracking tracked score scores rating",
                            _owner(r["owner"], True)))
        if self.maintenance is not None:
            for r in db.execute("SELECT * FROM maintenance WHERE active=1"):
                out.append(("upkeep", str(r["id"]), r["name"],
                            f"{r['category'] or ''} {r['notes'] or ''} {r['doc_name'] or ''}",
                            "maintenance upkeep chore chores due overdue service replace warranty "
                            + (r["category"] or ""), {"scope": "household"}))
        if self.known_issues is not None:
            from .connect import ISSUES
            for owner, issues in (self.known_issues._all() or {}).items():
                for name, it in (issues or {}).items():
                    rx = it.get("words") or (ISSUES.get(name) or {}).get("words") or ""
                    words = " ".join(sorted(set(re.findall(r"[a-z]{3,}", rx.lower())) - {"bfog"}))
                    sus = "; ".join(s["what"] for s in it.get("suspects") or [])
                    title = (ISSUES.get(name) or {}).get("name") or name
                    out.append(("issue", f"{owner}:{name}", title, f"{words}. suspected: {sus}",
                                "suspect suspects suspected cause causes causing trigger triggers makes worse why",
                                _owner(None if owner == "_" else owner, True)))
        return out

    def _fingerprint(self):
        db, parts = self.store.db, []
        for t, cond in (("recipes", ""), ("habits", " WHERE active=1"), ("meds_log", ""), ("trackers", " WHERE active=1"),
                        ("maintenance", " WHERE active=1")):
            try:
                parts.append(tuple(db.execute(f"SELECT COUNT(*), MAX(rowid) FROM {t}{cond}").fetchone()))
            except sqlite3.OperationalError:
                parts.append(None)
        if self.known_issues is not None:
            parts.append(json.dumps(self.known_issues._all(), sort_keys=True, default=str))
        return tuple(parts)

    def sync(self, force=False):
        """Bring the documents up to date with the pages; cheap when nothing changed. Returns the changes made."""
        fp = self._fingerprint()
        if not force and fp == self._fp and time.time() - self._synced < RESYNC:
            return 0
        want = {f"page:{t}:{ref}": (t, ref, title or "", body or "", keys or "", json.dumps(meta))
                for t, ref, title, body, keys, meta in self._docs()}
        db, n = self.store.db, 0
        with self.store.lock:
            have = {r["key"]: (r["type"], r["ref"], r["title"], r["body"], r["keys"], r["meta"])
                    for r in db.execute("SELECT * FROM pages")}
            for k in set(have) - set(want):
                db.execute("DELETE FROM pages WHERE key=?", (k,))
                n += 1
            for k, v in want.items():
                if have.get(k) != v:
                    db.execute("INSERT OR REPLACE INTO pages (key, type, ref, title, body, keys, meta) "
                               "VALUES (?,?,?,?,?,?,?)", (k, *v))
                    n += 1
            db.commit()
        self._fp, self._synced = fp, time.time()
        if n:
            self.store._vocab_n = None          # new page words for typo repair
        return n

    def words(self):
        try:
            return [w for (t,) in self.store.db.execute("SELECT title || ' ' || body FROM pages")
                    for w in re.findall(r"[a-z]{3,}", (t or "").lower())]
        except sqlite3.OperationalError:
            return []

    # ---- finding -------------------------------------------------------------------------------------------------
    def search(self, question, k=4):
        """[(type, ref, title)] of the documents a question is about, best first, that this viewer may see."""
        try:
            self.sync()
        except Exception as e:  # noqa: BLE001
            log.warning("pages sync: %s", e)
        q = self.store.fix_typos(question or "")
        qw = [w for w in dict.fromkeys(re.findall(r"[a-z0-9]+", q.lower())) if len(w) > 1 and w not in GENERIC]
        if not qw:
            return []
        fts = " OR ".join(f'"{w}"*' for w in qw)
        try:
            rows = self.store.db.execute(
                "SELECT p.*, bm25(pages_fts, 4.0, 1.0, 2.0) AS rank FROM pages_fts JOIN pages p ON p.rowid = "
                "pages_fts.rowid WHERE pages_fts MATCH ? ORDER BY rank LIMIT 40", (fts,)).fetchall()
        except sqlite3.OperationalError:
            return []
        from .docs import _stem as stem
        if not TYPE_STEMS:
            TYPE_STEMS.update(_type_stems())
        qs = {w: stem(w) for w in qw}
        out = []
        for r in rows:
            meta = json.loads(r["meta"] or "{}")
            if not visible(meta):
                continue
            title = set(stem(w) for w in re.findall(r"[a-z0-9]+", (r["title"] or "").lower()))
            text = set(stem(w) for w in re.findall(r"[a-z0-9]+", f"{r['title']} {r['body']} {r['keys']}".lower()))
            hit = [w for w, s in qs.items() if s in text or any(t.startswith(s) for t in text if len(s) >= 4)]
            in_title = [w for w in hit if qs[w] in title or any(t.startswith(qs[w]) for t in title if len(qs[w]) >= 4)]
            # a name word, a word naming the kind of item ("upkeep", "supplements"), two of the question's words,
            # or most of a short question
            kind = [w for w in hit if qs[w] in TYPE_STEMS.get(r["type"], ())]
            if in_title or kind or len(hit) >= 2 or (hit and len(hit) >= 0.5 * len(qw)):
                out.append((-(len(in_title) * 2 + len(hit)), r["rank"], r["type"], r["ref"], r["title"]))
        out.sort()
        return [(t, ref, title) for _, _, t, ref, title in out[:k]]

    def line(self, typ, ref, now=None):
        """The live line for one document, or None when its item is gone or hidden from this viewer."""
        viewer = VIEWER.get()
        try:
            if typ == "recipe" and self.recipes is not None:
                r = self.recipes.get(int(ref))
                ing = "; ".join(" ".join(str(x.get(f)) for f in ("amount", "unit", "name") if x.get(f) not in (None, ""))
                                if isinstance(x, dict) else str(x) for x in r["ingredients"])
                bits = [f"{r['slot']}", f"serves {r['servings']:g}"] + ([f"{r['minutes']} min"] if r["minutes"] else [])
                return (f"- Recipe {r['name']} ({', '.join(bits)}): ingredients: {ing}"
                        + (f"; steps: {r['steps'][:600]}" if r["steps"] else ""))
            if typ in ("med", "habit") and self.meds is not None:
                for x in self.meds.dashboard(now=now)["items"]:
                    if str(x["id"]) == ref:
                        week = sum(1 for d in x["week"] if d)
                        return (f"- {x['name']} ({x['kind']}{', ' + x['dose'] if x['dose'] else ''}, {x['schedule']}): "
                                f"{'done' if x['done'] else 'not yet'} today; {x['streak']}-day streak; "
                                f"{week} of the last 7 days")
                return None
            if typ == "medlog" and self.tracking is not None:
                owner, _, name = ref.partition(":")
                if not reach._mine(owner or None, viewer):
                    return None
                takes = [m for m in self.tracking.meds(days=14, everyone=True)
                         if m["name"].lower() == name and (m.get("owner") or "") == owner]
                if not takes:
                    return None
                when = ", ".join(datetime.fromtimestamp(m["ts"]).strftime("%a %b %-d %-I:%M %p") for m in takes[:6])
                amt = takes[0].get("amount") or ""
                return f"- took {takes[0]['name']}{' ' + amt if amt else ''}: {when} (last 14 days)"
            if typ == "tracker" and self.tracking is not None:
                t = next((x for x in self.tracking.trackers() if str(x["id"]) == ref), None)
                if not t or not reach._mine(t.get("owner"), viewer):
                    return None
                return reach.tracker_lines(self.tracking, t["name"], viewer).split("\n", 1)[-1] or None
            if typ == "upkeep" and self.maintenance is not None:
                x = next((x for x in self.maintenance.list(now=now)["items"] if str(x["id"]) == ref), None)
                if not x:
                    return None
                return reach.maintenance_lines(self.maintenance, x["name"], now).split("\n", 1)[-1] or None
            if typ == "issue" and self.known_issues is not None:
                owner, _, name = ref.partition(":")
                it = (self.known_issues._all().get(owner) or {}).get(name)
                if not it:
                    return None
                sus = "; ".join(f"{s['what']} ({'your doctor' if s.get('source') == 'doctor' else 'you'})"
                                for s in it.get("suspects") or []) or "none named yet"
                days = ""
                if self.symptoms is not None:
                    d = self.symptoms.days(name, None if owner == "_" else owner,
                                           since=(now or time.time()) - 30 * 86400)
                    if d:
                        days = f"; mentioned on {len(d)} days in the last 30 (latest {max(d)})"
                from .connect import ISSUES
                title = (ISSUES.get(name) or {}).get("name") or name
                return f"- {title}: suspected causes: {sus}{days}"
        except (ValueError, KeyError, TypeError) as e:
            log.debug("page line %s %s: %s", typ, ref, e)
            return None
        return None

    def block(self, question, k=4, health=True, now=None):
        """(text, personal) for a question: the live lines of the documents it's about, under one heading."""
        groups, n, personal = {}, 0, False
        for typ, ref, _ in self.search(question, k + 2):
            if typ in HEALTH and not health:
                continue
            ln = self.line(typ, ref, now)
            g = groups.setdefault(GROUP[typ], [])
            if ln and ln not in g:
                g.append(ln)
                n += 1
                personal = personal or typ in HEALTH
            if n >= k:
                break
        if not n:
            return "", False
        body = "\n".join(f"{label}:\n" + "\n".join(groups[label]) for label in GROUP_ORDER if groups.get(label))
        return (BLOCK_TAG + "live from the Recipes, Body and House pages, the person's own records; not medical "
                "advice):\n" + body), personal
