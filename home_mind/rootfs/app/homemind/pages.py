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
import contextvars as _cv
HIDDEN = _cv.ContextVar("pages_hidden", default=None)   # {'n': private matches held back}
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
TYPE_WORDS = {"recipe": "recipe recipes", "med": "medicine medicines medication medications meds med pill "
               "pills supplement supplements vitamin vitamins prescription prescriptions dose doses",
              "habit": "habit habits routine routines streak", "medlog": "medicine medicines medication meds pill "
              "pills dose doses",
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
    "antidepressant ssri mood": "sertraline zoloft fluoxetine prozac escitalopram lexapro citalopram celexa bupropion "
                                "wellbutrin",
    "anxiety": "lorazepam ativan alprazolam xanax buspirone",
    "adhd stimulant focus": "adderall ritalin methylphenidate vyvanse",
}
SCHEDULE_WORDS = {
    "morning": "morning breakfast am wake up",
    "noon": "noon lunch midday afternoon",
    "afternoon": "afternoon",
    "evening": "evening night bedtime bed pm",
    "night": "night bedtime bed evening pm",
    "bedtime": "bedtime bed night evening",
    "daily": "daily every day",
}
SLOT_WORDS = {"breakfast": "breakfast morning", "lunch": "lunch midday", "dinner": "dinner supper evening tonight",
              "snack": "snack", "any": "breakfast lunch dinner supper tonight"}
GENERIC = set("what which who when where why how is are was were do does did have has had i me my mine we our you "
              "your the a an of to in on at for and or it its this that there any some today now please tell "
              "show give get can could should would will much many play turn off out need want put go going come "
              "coming doing done good up over back down here then with from about into onto than".split())
SCHED_ONLY = set(" ".join(SCHEDULE_WORDS.values()).split())   # alone, a time of day says nothing about medicine
NO_TITLE = {"take", "took", "taken", "make", "made", "do", "did"}  # verbs: "Take out recycling" isn't about pills
# "did I take my vitamin D", "what do I take at night": taking a medicine; "take out the trash", "take a walk": not
TAKE_MED = re.compile(r"\b(?:take|took|taken|taking)\b(?!\s+(?:out|off|down|up|over|apart|back|care|place|turns|"
                      r"the (?:trash|garbage|recycling|dog|car|bus|train|kids)|a (?:walk|nap|shower|bath|break|"
                      r"picture|photo|look|seat|call|day)|me\b|us\b|him\b|her\b|them\b|it\b|an? (?:umbrella|jacket|coat|bag|"
                      r"sweater|taxi|uber|cab|ride|test|class|exam|course)|the (?:umbrella|stairs|elevator|highway|"
                      r"test|exam|class)))", re.I)
ABOUT_ME = re.compile(r"\b(?:i|i'm|im|i've|i'd|me|mine|myself)\b|\bmy\b(?!\s+(?:friend|friends|mom|mother|dad|father|"
                      r"brother|sister|wife|husband|partner|son|daughter|kid|kids|boss|coworker|roommate|neighbor|"
                      r"grandma|grandpa|grandmother|grandfather|great-\w+|late|cousin|aunt|uncle|doctor|teacher|dog|cat)\b)", re.I)
OTHER_PERSON = re.compile(r"\bmy\s+(?:friend|friends|mom|mother|dad|father|brother|sister|wife|husband|partner|son|"
                          r"daughter|kid|kids|boss|coworker|roommate|neighbor|grandma|grandpa|grandmother|grandfather|great-\w+|"
                          r"late \w+|cousin|aunt|uncle)\b"
                          r"(?:\s+\w+){0,3}\s+(?:takes|take|took|is taking|was taking|was on|uses|used|has|had)\b", re.I)


def _type_stems():
    from .docs import _stem
    return {t: {_stem(w) for w in ws.split()} for t, ws in TYPE_WORDS.items()}


def _drug_words(name):
    """The group words and the other names of the same medicine ("advil" for an ibuprofen dose)."""
    low = (name or "").lower()
    return " ".join(f"{k} {names}" for k, names in DRUG_WORDS.items() if any(n in low for n in names.split()))


# a thing somewhere else or someone else's: "the printer at work", "my coworker's thermostat" - not this home's
# devices or upkeep. Only when the place or owner is attached to the thing itself: "I'm at work, is the garage door
# open?" and "my mom's coming, is the door locked?" are about home (0.75.2)
HOME_THING = (r"(?:thermostat|printer|furnace|heater|heat|ac|air conditioner|fridge|freezer|tv|router|wifi|light|lights|"
              r"lamp|door|garage|garage door|stove|oven|washer|dryer|dishwasher|computer|sink|toilet|water heater|"
              r"alarm|lock|camera|doorbell|vacuum|fan|plants?|filter|coffee maker|microwave)")
_ROLE_POS = (r"(?:co-?worker|colleague|boss|friend|neighbou?r|mom|dad|mother|father|sister|brother|grandma|grandpa|"
             r"aunt|uncle|cousin|roommate|landlord|parents)(?:'s|s'|')")
_AWAY = (r"(?:work|the office|school|the gym|my (?:office|job|work|school)|(?:my |the )?" + _ROLE_POS +
         r"(?: (?:place|house|apartment))?|(?:my )?parents'? (?:place|house))")
ELSEWHERE = [
    re.compile(rf"\b(?:[A-Z][a-z]+|(?i:my|our) \w+) (?:said|says|told me|mentioned|thinks|thought|claims|complained)\b"
               rf"[^.?!]*?\b(?:her|his|their) (?:\w+ )?((?i:{HOME_THING[3:-1]}))\b"),
    re.compile(rf"\b{_ROLE_POS}\s+(?:\w+\s+)?({HOME_THING})\b", re.I),
    re.compile(rf"\b({HOME_THING})\s+(?:at|in|from)\s+{_AWAY}", re.I),
    re.compile(rf"\b(?:office|work|school|gym)\s+({HOME_THING})\b", re.I),
]
AT_HOME = re.compile(r"\b(?:at home|my house|our house|my place|our place|here at|in the house)\b", re.I)


# food words in a figure of speech: "a recipe for disaster", "food for thought" (0.75.2)
IDIOMS = re.compile(r"\brecipe for (?:disaster|success|failure|trouble|chaos)\b|\bfood for thought\b|"
                    r"\bspill(?:ed)? the beans\b|\bbig cheese\b|\bon eggshells\b|\bbring(?:s)? home the bacon\b|"
                    r"\bcool as a cucumber\b|\bapple of my eye\b|\bwalk in the park\b|\bcouch potato\b|"
                    r"\b(?:that's|it's|is|was) (?:a )?piece of cake\b|\b(?:that's|it's) bananas\b|\btough cookie\b|"
                    r"\bsour grapes\b|\bcherry on top\b|\bnot my cup of tea\b", re.I)
_FOOD_ASK = re.compile(r"\b(?:calories?|protein|carbs?|fat|fiber|sugar|nutrition|recipes? (?:for|with)\s+\w+\s+(?:and|with)|"
                       r"fridge|freezer|pantry|bake|baking|cook|cooking|eat|ate|ingredients?)\b", re.I)


_PLAIN_ING = set("water salt pepper olive boil boiling heat minutes serve stir cook cooked bake sugar flour butter "
                 "milk".split())
_DISH_CUE = re.compile(r"\b(?:cook|make|making|recipe|dish|meal|dinner|lunch|breakfast|how long does it take|thing "
                       r"with|the one with|eat|serves?|ingredients?)\b", re.I)


JOKES = re.compile(r"\bwhy did the chicken cross the road\b|\bknock,? knock\b|\ban apple a day\b|"
                   r"\bwalks into a bar\b", re.I)
_WORK = r"(?:book|movie|film|song|album|novel|series|musical|episode|podcast|cartoon|comic|tv show|sitcom)"
_RUN = r"((?:[A-Z][a-z']+)(?: (?:[A-Z][a-z']+|of|the|and|a|in|on)){0,6}(?: [A-Z][a-z']+)?)"
_TITLES = [
    re.compile(r"[\"“]([^\"”]{2,60})[\"”]"),                                    # "quoted"
    re.compile(rf"\b(?i:the|a|that|this) (?i:{_WORK}) {_RUN}"),                    # the book Eat Pray Love
    re.compile(rf"(?:^|(?<=[\s,]))(?!(?:I|My|The|A)\b){_RUN} (?:(?:was|is) (?:\w+ ){{0,3}}(?:as an?|than the) "
               rf"(?i:{_WORK})|(?i:by) [A-Z][a-z]+)\b"),                         # Eat Pray Love was better as a book
]


def no_titles(q):
    """'Eat Pray Love was better as a book': a title is a name, not words to act on (0.75.2). Only a quoted title
    or one the question frames as a book, film or song; "Play The Kitchen Light Scene" is left alone."""
    q = q or ""
    q = JOKES.sub(" ", q)
    for rx in _TITLES:
        q = rx.sub(lambda m: m.group(0).replace(m.group(1), " "), q)
    return re.sub(r"\s{2,}", " ", q)


def no_idioms(q):
    """The question without figures of speech made of food words, unless it asks about food anyway."""
    q = no_titles(q or "")
    if _FOOD_ASK.search(IDIOMS.sub(" ", q)):
        return q
    return IDIOMS.sub(" ", q)


HOUSEHOLD = set()       # names of people who live here (filled by mind from "Noa is my partner"-style notes)


def elsewhere(q):
    """The home things a question puts somewhere else ({"printer"} for "the printer at work is jammed"), else set()."""
    q = q or ""
    out = set()
    for i, rx in enumerate(ELSEWHERE):
        for m in rx.finditer(q):
            if i == 0 and (re.search(r"\b(?:ours|our|mine|we|us|is it|are they)\b", q[m.end():], re.I) or
                           m.group(0).split()[0].lower() in HOUSEHOLD):
                continue    # "Dana said her garage door is broken, is ours closed?"; Noa lives here (red-team r5)
            out.add(m.group(1).lower().split()[-1].rstrip("s") if m.group(1).lower() not in ("ac",) else "ac")
    return set() if AT_HOME.search(q) else out


def _away_title(title, away):
    t = (title or "").lower()
    return any(re.search(rf"\b{re.escape(a)}s?\b", t) for a in away)


def _owner(owner, personal):
    if not personal:
        return {"scope": "household"}
    return {"scope": "personal", "owner": owner or "*"}


class Pages:
    def __init__(self, store):
        self.store = store
        self.meds = self.maintenance = self.tracking = self.recipes = self.known_issues = self.symptoms = None
        self._fp, self._synced = None, 0.0
        self._ml_names, self._ml_max = set(), 0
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
                            "tracker trackers tracking tracked score scores rating feeling feel felt",
                            _owner(r["owner"], True)))
        if self.maintenance is not None:
            for r in db.execute("SELECT * FROM maintenance WHERE active=1"):
                out.append(("upkeep", str(r["id"]), r["name"],
                            f"{r['category'] or ''} {r['notes'] or ''} {r['doc_name'] or ''}",
                            "maintenance upkeep chore chores job jobs house home fix repair due overdue service "
                            "replace warranty "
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
                                "suspect suspects suspected cause causes causing trigger triggers makes worse why "
                                + words,
                                dict(_owner(None if owner == "_" else owner, True), trig=words)))
        return out

    def _fingerprint(self):
        # the searchable fields themselves, not only counts: renaming a recipe or changing a dose shows at the next
        # question (these tables hold dozens of rows; hashing them is well under a millisecond)
        db, parts = self.store.db, []
        for t, cols, cond in (("recipes", "name, slot, ingredients, steps, scope, owner", ""),
                              ("habits", "name, kind, dose, schedule, scope, owner, active", ""),

                              ("trackers", "name, kind, question, owner, active", ""),
                              ("maintenance", "name, category, notes, doc_name, active", "")):
            try:
                rows = db.execute(f"SELECT rowid, {cols} FROM {t}{cond}").fetchall()
                parts.append(hash(tuple(tuple(r) for r in rows)))
            except sqlite3.OperationalError:
                parts.append(None)
        try:            # the medicines log grows with every dose: only a new name matters, read incrementally
            top = db.execute("SELECT MAX(rowid) FROM meds_log").fetchone()[0] or 0
            if top != self._ml_max:
                if top < self._ml_max:
                    self._ml_names, self._ml_max = set(), 0
                for o, nm in db.execute("SELECT owner, LOWER(name) FROM meds_log WHERE rowid > ?", (self._ml_max,)):
                    self._ml_names.add((o or "", nm))
                self._ml_max = top
            parts.append(len(self._ml_names))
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
            self._title_df = None
            self.store._vocab_n = None          # new page words for typo repair, and forget repairs made without them
            self.store._fix_memo = None
        return n

    def words(self):
        try:
            # the names only (medicines, recipes, upkeep): steps and ingredients would turn spoken names into food
            return [w for (t,) in self.store.db.execute("SELECT title FROM pages")
                    for w in re.findall(r"[a-z]{3,}", (t or "").lower())]
        except sqlite3.OperationalError:
            return []

    # ---- finding -------------------------------------------------------------------------------------------------
    def search(self, question, k=4, with_meta=False):
        """[(type, ref, title)] of the documents a question is about, best first, that this viewer may see."""
        try:
            self.sync()
        except Exception as e:  # noqa: BLE001
            log.warning("pages sync: %s", e)
        q = no_idioms(self.store.fix_typos(question or ""))
        qw = [w for w in dict.fromkeys(re.findall(r"[a-z0-9]+", q.lower())) if len(w) > 1 and w not in GENERIC]
        if not qw:
            return []
        # what people call a dish by: "noodles" for the spaghetti, "pasta" for the penne (0.75.2)
        for a, bs in (("noodle", ("pasta", "spaghetti")), ("noodles", ("pasta", "spaghetti")),
                      ("pasta", ("spaghetti", "penne", "noodles", "macaroni")), ("stew", ("soup", "chili")),
                      ("eggs", ("frittata", "omelet")), ("shake", ("smoothie",))):
            if a in qw:
                qw = list(qw) + [b for b in bs if b not in qw]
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
        title_df = getattr(self, "_title_df", None)
        if title_df is None:
            title_df = {}
            for (t,) in self.store.db.execute("SELECT title FROM pages"):
                for x in {stem(w) for w in re.findall(r"[a-z0-9]+", (t or "").lower())}:
                    title_df[x] = title_df.get(x, 0) + 1
            self._title_df = title_df
        sched = {stem(w) for w in SCHED_ONLY}
        no_title = {stem(w) for w in NO_TITLE}
        out, shared, any_distinct, hidden, shared_all = [], [], False, 0, []
        away = elsewhere(q)
        for r in rows:
            meta = json.loads(r["meta"] or "{}")
            shown = visible(meta)
            if away and r["type"] == "upkeep" and _away_title(r["title"], away):
                continue

            def toks(text):
                return {stem(w) for w in re.findall(r"[a-z0-9]+", (text or "").lower())}
            title, keys, body = toks(r["title"]), toks(r["keys"]), toks(r["body"])
            t_hit = [w for w, x in qs.items() if x not in no_title and (
                x in title or (len(x) >= 4 and any(t.startswith(x) for t in title)))]
            k_hit = [w for w, x in qs.items() if x in keys]
            kind = [w for w in k_hit if qs[w] in TYPE_STEMS.get(r["type"], ())]
            if r["type"] in ("med", "medlog") and TAKE_MED.search(q):
                kind.append("take")
            if r["type"] == "issue" and meta.get("trig") and {qs[w] for w in qs} & toks(meta["trig"]) and \
                    re.search(r"\b(?:i'?m|i am|i feel|i've been|i was|my (?:head|brain|mind)|me)\b", q, re.I) and \
                    not re.search(r"\b(?:outside|road|roads|drive|driving|windshield|mirror|window|weather|"
                                  r"visibility|code|lens|glasses)\b", q, re.I):
                kind.append("trig")        # "I'm foggy today": the symptom itself names its suspected causes (0.75.2)
            if r["type"] in HEALTH and (not ABOUT_ME.search(q) or OTHER_PERSON.search(q)):
                continue                       # "how much does the cat weigh": not the person's own weight tracker
            strong = [w for w in k_hit if qs[w] not in sched]
            b_hit = [w for w, x in qs.items() if x in body] if (t_hit or k_hit) else []
            hit = set(t_hit) | set(k_hit) | set(b_hit)
            # the item's name, a word for its kind ("supplements", "upkeep", "take"), or two of the question's words
            # one of them a key that isn't only a time of day ("good night" isn't about the melatonin)
            # a title word shared by several items ("filter": Furnace filter, Dishwasher filter) isn't enough alone
            distinct = [w for w in t_hit if title_df.get(qs[w], 0) <= 1]
            row = (-(len(t_hit) * 2 + len(kind) + len(hit)), r["rank"], r["type"], r["ref"], r["title"], meta)
            ing = [w for w, x in qs.items() if x in body and len(x) >= 4 and w not in _PLAIN_ING] \
                if r["type"] == "recipe" and _DISH_CUE.search(q) else []
            # "the thing with the noodles and garlic": two of its ingredients name a recipe (0.75.2)
            accepted = distinct or kind or (strong and len(hit) >= 2) or len(ing) >= 2
            if not shown:
                # a private record that passes the same test, by whole words: the answer is told, not left to guess
                # ("good night" or "oil" isn't a match for the melatonin or the fish oil) (0.75.2)
                if accepted and r["type"] in HEALTH:
                    hidden += 1
                continue
            if accepted:
                out.append(row)
                any_distinct = any_distinct or bool(distinct)
            if t_hit:
                shared_all.append(row)
            if accepted:
                pass
            elif t_hit and any(re.search(rf"\b(?:the|a|an|my|our|which|each|both|all|every)\s+{re.escape(w)}\b|"
                                         rf"\b{re.escape(w)}s\b", q, re.I) for w in t_hit):
                shared.append(row)       # the noun, not the verb ("I need to filter my emails")       # "filter": the Furnace filter and the Dishwasher filter both
        if shared and not any_distinct:
            out += shared
        if not out and len(qw) <= 2:
            # "filter?": a bare name asks after every item with it in the title (0.75.2)
            out = [x for x in shared_all]
        holder = HIDDEN.get()
        if holder is not None:
            holder["n"] = holder.get("n", 0) + hidden
        out.sort(key=lambda x: x[:2])
        od = re.search(r"\b(newest|latest|most recent|last|recently|oldest|first)\b[^?.]{0,25}\b(recipes?|medicines?|"
                       r"meds?|upkeep|trackers?)\b|\b(recipes?|medicines?|meds?) (?:i|we) (?:just |most recently |last )?"
                       r"(saved|added|made)\b", q, re.I)
        if od:
            # "the newest recipe I saved": by when it was added, newest first ("oldest", "first": oldest) (0.75.2)
            old_first = bool(od.group(1)) and od.group(1).lower() in ("oldest", "first")
            kind_ = (od.group(2) or od.group(3) or "").lower()[:3]
            typ = {"rec": "recipe", "med": "med", "upk": "upkeep", "tra": "tracker"}.get(kind_)

            def _n(x):
                try:
                    return int(str(x[3]).split(":")[-1])
                except ValueError:
                    return 0
            sel = sorted((x for x in out if x[2] == typ), key=_n, reverse=not old_first)
            out = sel + [x for x in out if x[2] != typ]
        if with_meta:
            return [(t, ref, title, meta) for _, _, t, ref, title, meta in out[:k]]
        return [(t, ref, title) for _, _, t, ref, title, meta in out[:k]]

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
        # every group the question touches gets lines, dealt in turn (a three-part question lost its upkeep part to
        # three medicines), and upkeep comes soonest-due first (0.75.2)
        cand = {}
        for typ, ref, _, meta in self.search(question, k * 3, with_meta=True):
            if not health and (typ in HEALTH or meta.get("scope") == "personal"):
                continue                       # a cloud lookup with private_to_cloud "never": nothing personal
            cand.setdefault(GROUP[typ], []).append((typ, ref))
        if "Upkeep" in cand and self.maintenance is not None:
            try:
                due = {str(x["id"]): (x["days_left"] if x["days_left"] is not None else 9e9)
                       for x in self.maintenance.list(now=now)["items"]}
                cand["Upkeep"].sort(key=lambda tr: due.get(tr[1], 9e9))
            except Exception:  # noqa: BLE001
                pass
        groups, n, personal, more = {}, 0, False, {}
        while n < k * 2 and any(cand.values()):
            for label in GROUP_ORDER:
                if not cand.get(label):
                    continue
                typ, ref = cand[label].pop(0)
                ln = self.line(typ, ref, now)
                g = groups.setdefault(label, [])
                if ln and ln not in g and len(g) < k:
                    g.append(ln)
                    n += 1
                    personal = personal or typ in HEALTH
            if n >= k and len(groups) >= len([x for x in GROUP_ORDER if x in cand]):
                break
        for label, rest in cand.items():
            if rest:
                more[label] = len(rest)
        if not n:
            return "", False
        for label, m in more.items():
            if groups.get(label):
                groups[label].append(f"(+{m} more {label.lower()} not shown)")
        body = "\n".join(f"{label}:\n" + "\n".join(groups[label]) for label in GROUP_ORDER if groups.get(label))
        return (BLOCK_TAG + "live from the Recipes, Body and House pages, the person's own records; not medical "
                "advice):\n" + body), personal
