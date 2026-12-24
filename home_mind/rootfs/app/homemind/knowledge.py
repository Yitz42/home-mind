"""Knowledge: reference data kept on the Home Assistant machine, for facts that aren't about the user.

Food (USDA FoodData Central)
  Foundation Foods and SR Legacy (lab-measured generic foods), Branded Foods (label data with UPC barcodes for
  about 400,000 US products) and FNDDS survey foods (foods and mixed dishes as people eat them, "chili with beans",
  with gram weights for portions like "1 cup") go into knowledge/food.db: per 100 g and per serving - calories,
  protein, carbs, fat, fiber, sugar, sodium. The pantry and meal logging use it so protein and calories are real numbers, not guesses.

Wikipedia (Kiwix ZIM, English, text only)
  Downloaded once (about 50 GB, resumable, only inside the download window - default overnight), searched with the
  full-text index built into the file. For general questions (not about the user's own things) Home Mind adds the
  best two passages to what the model sees, labelled with the snapshot date; the user's own notes always win. When
  the first search finds nothing on topic it tries again with shorter search words. A snapshot older than
  WIKI_REFRESH_DAYS is replaced by the newest one, downloaded the same way (the old file stays in use until then).

Wikipedia by meaning (txtai-wikipedia + e5-base, about 9.5 GB)
  Once the ZIM is in, the first paragraph of every article embedded with e5-base (NeuML's txtai-wikipedia index) and
  the e5-base model itself are downloaded the same way, inside the window. wikisense.py reads them with numpy alone.
  A question then finds its articles by meaning ("can I eat raw cookie dough" finds Cookie dough and Salmonellosis)
  before the word search; the article text still comes from the ZIM.

Science data (science.py: Wikidata, NIST CODATA and WebBook, ProofWiki, Materials Project)
  Exact numbers and statements for math, science and engineering questions ("density of aluminum", "speed of light",
  "state the Pythagorean theorem"), fetched by this machine and compiled into knowledge/science.db. Its lines go
  before the Wikipedia passages, in a REFERENCE DATA block of their own.

Common sense, places and words (worldkb.py: ConceptNet, GeoNames, Open English WordNet, Wiktionary)
  ConceptNet's English facts about everyday things ("a car wash washes cars", "a cup holds liquids"), every country,
  state and town of 5,000 people or more, and English definitions, synonyms and word forms, fetched by this machine
  and compiled into commonsense.db, geo.db and words.db. Their lines go in a REFERENCE DATA block of their own, for
  voice too. Common sense is added only to everyday how/should/which questions, also ones that say "my" ("should I
  walk or drive to get my car washed").

Survival and emergency guides (guides.py: US Army FM 21-76, Ready.gov "Are You Ready?", CDC disaster pages)
  Public-domain guides cut into passages and indexed in guides.db. A question about an emergency, a disaster or
  surviving outdoors gets the best two passages in a REFERENCE block of their own, by voice too.

Travel, nearby places, books and research papers (library.py: Wikivoyage, OpenStreetMap Maryland, Project Gutenberg;
  papers.py: arXiv's titles, authors and abstracts, papers.db)
  Wikivoyage's text-only ZIM, the named places of Geofabrik's Maryland extract (local.db) and Gutenberg's catalog plus
  the text of its most downloaded books (books.db, books/). A travel question gets the destination's See/Do (or the
  section it asks for), "nearest pharmacy" the three closest from home, and "who wrote Middlemarch" the catalog line,
  in a REFERENCE block of their own, by voice too.

Everything lives in /data/knowledge, which is left out of Home Assistant backups (it can be downloaded again).
"""
import asyncio
from collections import OrderedDict
import csv
import html
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import zipfile
from datetime import datetime

log = logging.getLogger("homemind.knowledge")

FDC = "https://fdc.nal.usda.gov/fdc-datasets/"
FDC_FILES = {           # newest at the time of writing; refresh() looks for newer ones on the download page
    "sr_legacy": "FoodData_Central_sr_legacy_food_csv_2018-04.zip",
    "foundation": "FoodData_Central_foundation_food_csv_2026-10-29.zip",
    "branded": "FoodData_Central_branded_food_csv_2026-10-29.zip",
    "survey": "FoodData_Central_survey_food_csv_2024-10-31.zip",     # FNDDS: foods and dishes as eaten, portions
}
FOOD_VERSION = 6        # 6: no code-only portions; 5: FNDDS SR numbers; 2: FNDDS survey foods and portion weights; 3: counted, BOM-safe; 4: ids via nutrient.csv
KIWIX_DIR = "https://download.kiwix.org/zim/wikipedia/"
WIKI_FLAVOUR = "wikipedia_en_all_nopic"
WIKI_REFRESH_DAYS = 180     # a snapshot older than this is replaced by the newest one
WIKI_CHECK_DAYS = 7         # how often the Kiwix server is asked whether a newer snapshot is out
SENSE_INDEX = "https://huggingface.co/NeuML/txtai-wikipedia/resolve/main/"
SENSE_INDEX_FILES = ["config.json", "documents", "embeddings"]
SENSE_MODEL = "https://huggingface.co/intfloat/e5-base/resolve/main/"
SENSE_MODEL_FILES = ["config.json", "vocab.txt", "model.safetensors"]
RERANK_MODEL = "https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/main/"
RERANK_FILES = ["config.json", "vocab.txt", "model.safetensors"]
RERANK_TOP = 12             # passages the reranker reads per question (0.59.0)
SENSE_MIN = 0.83            # e5 scores sit high; nonsense tops out near 0.82 on the full index
SENSE_SURE = 0.86           # at or above this a hit counts even when it shares no word with the question
# mixed search (0.58.0): the searches' lists are merged by rank (reciprocal rank fusion, 1/(FUSE_K + rank)) before any
# article is opened; FUSE_K = 60 is the value from the RRF paper
FUSE_K = 60
FUSE_DEPTH = 10             # results taken from each search
FUSE_READ = 10              # articles opened from the merged list (16 for "highest/largest" questions)
NUTRIENTS = {           # FoodData Central nutrient ids
    "1008": "kcal", "2047": "kcal_atwater", "2048": "kcal_atwater2", "1003": "protein", "1005": "carbs",
    "1004": "fat", "1079": "fiber", "2000": "sugar", "1063": "sugar_alt", "1093": "sodium",
}
NUTRIENT_NBR = {     # the same nutrients by their older SR numbers (nutrient.csv maps ids to these)
    "208": "kcal", "957": "kcal_atwater", "958": "kcal_atwater2", "203": "protein", "205": "carbs", "204": "fat",
    "291": "fiber", "269": "sugar", "539": "sugar_alt", "307": "sodium",
}
COLS = ["kcal", "protein", "carbs", "fat", "fiber", "sugar", "sodium"]
PERSONAL = re.compile(r"\b(my|me|i|i'm|i've|i'd|mine|our|we|us|myself)\b", re.I)
# A question about the user's own things or life gets no encyclopedia ("where did I put my key", "what did I eat");
# a general question that only says "I" ("can I eat raw cookie dough?", "tell me about Mars") still does.
ABOUT_USER = re.compile(
    r"\b(?:my|mine|our|ours|myself|ourselves)\b"
    r"|\b(?:did|have|had|was|were|am) (?:i|we)\b"
    r"|\b(?:i|we) (?:did|was|were|have|had|put|left|ate|said|told|saved|asked|bought|paid|used|took|slept|felt)\b"
    r"|\bi'(?:m|ve|d)\b", re.I)


BARCODE_WORDS = re.compile(r"\b(?:barcode|bar code|upc|vin)\b", re.I)    # 0.80.0: not a code question
CODEISH = re.compile(r"\b(?:code|password|pin|combo|combination|locker|wifi|wi-fi|login|account|address|phone number|"
                     r"birthday|appointment|schedule|exam|meeting|shift)\b", re.I)


def about_user(question):
    return bool(ABOUT_USER.search((question or "").replace("’", "'")))


# Questions only this home can answer (0.82): what the weather, a room, the calendar, the alarm or the tasks were, are or
# will be on a day named from today ("will it rain tomorrow?", "what tasks are due?", "when's the next day off?"). They
# don't say "my", so each one searched Wikipedia by name, by words and by meaning (0.7 to 2.5 s) for nothing.
_WHEN_HERE = re.compile(r"\b(?:today|tonight|tomorrow|yesterday|last night|overnight|right now|this (?:morning|afternoon|"
                        r"evening|week|weekend)|in the morning|next week|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.I)
_SENSED = r"rain|raining|snow|snowing|weather|forecast|humid|humidity|temperature|windy|hot|cold|warm|chilly"
_ONLY_HERE = re.compile(rf"\b(?:{_SENSED}|calendar|schedule|agenda|appointments?|class|classes|meetings?|events?|alarm|"
                        r"tasks?|to-?dos?|due|reminders?|leave|wake up|busy|free|day off|"
                        r"(?:bed|living |bath|dining )?room|kitchen|office|basement|garage)\b", re.I)
_ALWAYS_HERE = re.compile(r"\bnext day off\b|\btasks? (?:is |are )?(?:due|overdue|left)\b|\b(?:food|groceries) (?:is |are )?"
                          r"(?:about to |going to )?expir\w+|^\W*(?:when|what time)(?:'?s| is) (?:my|the|our) (?:next )?alarm\b|"
                          r"\bexpiring (?:soon|today|tomorrow|this week)\b|\bon the calendar\b", re.I)
# ... but not one that asks how things are in general, about another place or time, or about two things at once
_NOT_HERE = re.compile(r"\b(?:why|average|normal(?:ly)?|usual(?:ly)?|typical(?:ly)?|record|ever|history|historical|explain|"
                       r"means?|meaning|causes?|caused|difference|safe|should be|of|recipe|cook|holiday|national|"
                       r"international|world|country|year|century|zone|who|whose|person|near\w*|\d{4})\b|[,;]|\band\b|[.?!]\s+\S", re.I)
# answered by a sensor, the forecast, the alarm or the calendar itself: no paper or note file holds it either
_READ_LIVE = re.compile(rf"\b(?:{_SENSED}|alarm)\b|\bon (?:the|my|our) calendar\b", re.I)
# "is Rover on the charger?", "is the garage door still open?": a state (whether it is one of the house's things is for
# the caller to say: "is Chernobyl still running?" has the same shape)
STATE_Q = re.compile(r"^\W*(?:(?:hey|ok|okay|so|and|please)\W+)*(?:is|are|isn'?t|aren'?t|was|were) (?:\S+ ){1,5}?(?:still )?"
                     r"(?:on|off|open|closed|shut|locked|unlocked|charging|charged|plugged in|running|printing|home|away|"
                     r"(?:on|in|at) (?:the|its|his|her) (?:charger|dock|base))(?: (?:right now|now|still|yet|at the moment))?"
                     r"\W*$", re.I)


def only_here(question):
    """A question about this home's own day, readings or plans that no reference work can answer."""
    q = (question or "").replace("\u2019", "'")
    if _NOT_HERE.search(q.strip().rstrip("?!. ")) or re.search(r"(?<!^)(?<![.!?] )\b(?!I\b|(?:Mon|Tues|Wednes|Thurs|Fri|Satur|"
                                                             r"Sun)day\b)[A-Z]\w+", q):
        return False
    return bool(_ALWAYS_HERE.search(q) or (_WHEN_HERE.search(q) and _ONLY_HERE.search(q)))


def read_live(question):
    """... and that no document of the household's answers either: the weather, a room, the alarm, the calendar."""
    return only_here(question) and bool(_READ_LIVE.search(question))


GUESS_Q = re.compile(r"^\s*(?:who|what|which|where|when|in (?:what|which)|how (?:many|tall|long|big|old|deep|high|far|fast))\b",
                     re.I)
_HOMEISH = re.compile(r"\b(?:turn(?:ed)?|lights|light (?:is |was )?(?:on|off)|lamp|thermostat|temperature in|door|lock|sensor|kitchen|bedroom|"
                      r"living room|garage|basement|today|tonight|tomorrow|yesterday|weather|forecast|remind|timer|"
                      r"alarm|list|calendar|battery|nightlight|tv|vacuum|camera)\b", re.I)
_FACTY = re.compile(r"\b(?:first|invent\w*|discover\w*|found(?:ed|er)|wrote|written|painted|composed|capital|"
                    r"named|called|known as|record|won|holds?|develop(?:ed|er)|propos\w*|creat(?:ed|or)|design(?:ed|er)|"
                    r"reclassified|reign\w*|coined|sculpted|built|led)\b", re.I)
_ENTITY_Q = re.compile(r"^\s*(?:who|which)\b", re.I)     # the answer is a name: worth a title guess (0.58.2)


def core_question(question):
    """The part of a question said with I/my/we that asks something, and whether that part is itself about the user
    (0.60.0). "I've always wondered, how tall is the Eiffel Tower?" -> ("how tall is the Eiffel Tower?", False); "I
    need to know who wrote the Declaration of Independence for my homework." -> ("who wrote the Declaration of
    Independence.", False); "Where did I leave my keys?" -> (the same, True). The framing's words ("always",
    "wondered", "teacher") only pull a search off topic. The asking part starts at the first who/what/which/where/
    when/why/how, else at a sentence starting with is/are/was/does/can; with neither, or too few words left, the
    question minus I/my/we is searched."""
    q = (question or "").strip()
    q2 = re.sub(r",?\s*\bfor (?:my|our) (?:\w+\s+){0,2}?\w+(?=\s*[.?!]|\s*$)", "", q, flags=re.I)   # "for my homework"
    m = re.search(r"\b(?:who|what|which|where|when|why|how|in (?:what|which))\b.*", q2, re.I | re.S) or \
        re.search(r"(?:^|(?<=[.!?]\s))(?:is|are|was|were|does|do|did|can|could)\b.*", q2, re.I | re.S)
    part = m.group(0).strip() if m else q2
    content = [w for w in re.findall(r"[a-z]+", part.lower()) if w not in STOP and len(w) > 2]
    if len(content) < 2 and not about_user(part):
        part = " ".join(w for w in re.findall(r"\S+", q2)
                        if re.sub(r"[^a-z']", "", w.lower()) not in PERSONAL_WORDS)
    return part, about_user(part)


def _keep_case(word, fix):
    if not fix:
        return word
    return fix.capitalize() if word[:1].isupper() else fix


def spell_from_titles(question, titles):
    """Question words a guessed title spells differently: {"napolean": "napoleon"} for "Who was Napolean?" and the
    guess "Napoleon Bonaparte" (0.60.0). A word is mended only when it is in no title, is at least 5 letters, and is
    close to one title word (difflib ratio >= 0.75), so real words that differ ("planet", "plant") stay apart unless
    nearly the same."""
    import difflib
    tw = {w for t in titles for w in re.findall(r"[a-z]+", (t or "").lower()) if len(w) >= 4}
    out = {}
    for q in {w for w in re.findall(r"[a-z]+", (question or "").lower()) if len(w) >= 5 and w not in STOP}:
        if q in tw:
            continue
        best = max(((difflib.SequenceMatcher(None, q, w).ratio(), w) for w in tw), default=(0, None))
        if best[0] >= 0.75 and best[1] != q:
            out[q] = best[1]
    return out


def guess_worthy(question, every=False, personal=False):
    """A general fact question worth asking the model for article titles first (0.57.0): "who/what/which ..." with a
    superlative, a first, a name or the like, not about the user or the house.
    every (knowledge_wiki_guess_all, 0.60.0): any general question gets a guess, not only these shapes ("Picasso
    birthplace", "Apart from Hawaii, which state ..."); each guessed page is still checked against the question.
    personal (knowledge_wiki_personal, 0.60.0): a question said with I/my/we may be guessed for too (the caller has
    found nothing about it in the notes)."""
    q = (question or "").strip()
    if about_user(q):
        if not personal:
            return False
        q, own = core_question(q)        # "I've always wondered, who was ..." is asked from "who" on (0.60.0)
        if own:
            return False
    if CODEISH.search(q) or _HOMEISH.search(q):
        return False
    if every:
        return bool(re.search(r"[A-Za-z]{3,}", q))
    if not GUESS_Q.search(q):
        return False
    return bool(superlative(q) or _FACTY.search(q) or _ENTITY_Q.search(q) or re.search(r"(?<!^)\b[A-Z][a-z]{2,}", q))
PERSONAL_WORDS = {"my", "me", "i", "i'm", "i've", "i'd", "mine", "our", "we", "us", "myself", "you", "your"}
VERB_WORDS = set("eat eats eating drink take taking make makes use using get safe good bad okay ok work works happen "
                 "happens mean means know tell explain need should would will have has had been being".split())
# a question word and the words an article uses for the same thing: "When was UMBC founded?" is answered by
# "Established ... in 1966" (0.53.8)
SYN = {
    "founded": ("founded", "established", "opened", "chartered", "incorporated"),
    "established": ("established", "founded", "opened", "chartered"),
    "started": ("started", "began", "founded", "established"),
    "built": ("built", "constructed", "completed", "erected"),
    "invented": ("invented", "developed", "patented"),
    "discovered": ("discovered", "identified", "isolated"),
    "born": ("born", "birth"),
    "died": ("died", "death"),
    "tallest": ("tallest", "highest"),
    "biggest": ("biggest", "largest"),
    "largest": ("largest", "biggest"),
    "tall": ("tall", "height", "elevation"),
    "high": ("high", "height", "elevation"),
    "far": ("far", "distance"),
    "deep": ("deep", "depth"),
    # a planet's year is its orbital period and its day its rotation; a river "passes through" a city as well as
    # flowing through it (0.63.0: "Which planet has the longest year?" showed Neptune's "yearly retrograde cycle")
    "year": ("year", "orbital period"),
    "years": ("years", "orbital period"),
    "day": ("day", "rotation period"),
    "days": ("days", "rotation period"),
    "rotates": ("rotat", "spin"),
    "rotate": ("rotat", "spin"),
    "spins": ("spin", "rotat"),
    "spin": ("spin", "rotat"),
    "slowest": ("slowest", "slow"),
    "fastest": ("fastest", "fast"),
    "flows": ("flow", "passes through", "runs through", "passing through"),
    "flow": ("flow", "passes through", "runs through", "passing through"),
}
WHEN_Q = re.compile(r"\b(?:when|what year|which year|what date|how long ago)\b", re.I)
YEAR = re.compile(r"\b(?:1\d{3}|20\d{2})\b")

# ---- "when was it founded / opened / built" (0.65.0) -----------------------------------------------------------------
# "When did the Louvre open as a museum?" picked "reopening in 1946" and "In 1711 ... establish the Observatory" over the
# info box's own "Established: 10 August 1793", because a sentence that shares the verb or has any year scored higher.
# The question's verb says which info box fields hold the date; those lines, and the intro's own dated sentence with
# the verb, always go in.
DATE_VERBS = (
    (r"found|establish|start|began|begin|begun|form(?:ed)?\b|creat|set up|incorporat|organi[sz]ed",
     ("Founded", "Established", "Formation", "Formed", "Founding", "Inception", "Created", "Incorporated")),
    (r"open", ("Opened", "Opening", "Established", "Inaugurated")),
    (r"built|build|construct|complet|finish|erect", ("Built", "Construction", "Constructed", "Completed",
                                                     "Completion", "Opened")),
    (r"born|birth", ("Born",)),
    (r"\bdie|\bdied|death", ("Died",)),
    (r"publish|written|wrote|write", ("Published", "Publication date", "Written", "First published")),
    (r"releas|came out|come out", ("Released", "Release date", "Release")),
    (r"launch", ("Launched", "Launch date", "Launch")),
    (r"invent|introduc", ("Introduced", "Invented")),
    (r"discover", ("Discovered", "Discovery date")),
    (r"sign", ("Signed",)),
    (r"abolish|dissolv|disband|close|defunct", ("Dissolved", "Defunct", "Closed", "Abolished")),
)
_DATE_DEFAULT = ("Founded", "Established", "Formation", "Opened", "Inception", "Built", "Completed", "Born", "Date")


def date_fields(question):
    """For a "when" question: (the info box labels that hold its date, the verb's pattern), else None.
    "When was the Royal Society founded?" -> (("Founded", "Established", "Formation", ...), "found|establish|...")."""
    if not WHEN_Q.search(question or ""):
        return None
    low = (question or "").lower()
    labels, verbs = [], []
    for verb, fields in DATE_VERBS:
        if re.search(rf"\b(?:{verb})", low):
            labels += [f for f in fields if f not in labels]
            verbs.append(verb)
    if not labels:
        return tuple(_DATE_DEFAULT), None
    return tuple(labels), "|".join(verbs)


def _date_line(sentence, labels):
    """An info box line ("Established: 10 August 1793 ( 1793-08-10).") whose label is one of labels and holds a year.
    A bulleted field keeps its group in front ("Headquarters, Founded: ..."), so up to two labels may come first."""
    if not YEAR.search(sentence):
        return False
    m = re.match(r"((?:[^:,.]{1,40},\s*){0,2})([A-Z][^:.]{0,30}):", sentence)
    if not m:
        return False
    lab = m.group(2).strip().lower()
    return any(lab == x.lower() or lab.startswith(x.lower() + " ") for x in labels)


def subject_name(question):
    """The name a question is about: its longest run of capitalised words ("Oxford University Press", "University of
    Bologna", "Louvre"), the first word only when it isn't a question word. None when it names nothing (0.65.0)."""
    q = (question or "").strip()
    runs = re.findall(r"(?:[A-Z][\w.'&-]*)(?:\s+(?:of|the|de|du|la|le|and|&|for|von|van|di|da)?\s*[A-Z][\w.'&-]*)*", q)
    out = []
    for r in runs:
        words = r.split()
        while words and (words[0].lower() in STOP or words[0].lower() in ("whose", "whom", "name", "tell")):
            words = words[1:]
        if words:
            out.append(" ".join(words))
    return max(out, key=lambda r: (len(r.split()), len(r))) if out else None


def is_sibling(title, subject):
    """A page named for part of the subject's name but not for it: "Toyota Manufacturing UK" or "University Press plc"
    for Toyota or Oxford University Press. Its "Founded: 1989" is another body's date (0.65.0)."""
    if not subject or not title:
        return False
    t = re.sub(r"\s*\(.*\)$", "", title).strip().lower()
    s = subject.strip().lower()
    if t == s or t == "the " + s or s == "the " + t:
        return False
    sw = {w for w in re.findall(r"[a-z0-9]+", s) if w not in STOP}
    tw = {w for w in re.findall(r"[a-z0-9]+", t) if w not in STOP}
    return bool(sw & tw) and not tw <= sw | {"the"}
# questions whose answer is a number: a sentence with a number is likelier to hold it (0.53.9)
HOW_MUCH_Q = re.compile(r"\b(?:how (?:many|much|far|tall|high|deep|long|big|large|old|heavy|wide|fast)|population|"
                        r"area|height|elevation|depth|length|distance|size|weight|temperature)\b", re.I)
NUMBER = re.compile(r"\d")
# a measurement ("164.8 years", "243 days", "8,849 m"), not a date: for a "longest"/"slowest" question (0.63.1)
MEASURE = re.compile(r"\d[\d,.]*\s*(?:±\s*[\d.]+\s*)?(?:years?|yr|days?|d\b|hours?|h\b|minutes?|seconds?|km|kilomet\w+|"
                     r"miles?|mi\b|met(?:re|er)s?|m\b|ft\b|feet|kg|kilograms?|tonnes?|tons?|°|degrees?|AU\b)", re.I)


def _stem(w):
    """A long word's stem, so "population" also finds "populated" and "president" finds "presidency" (0.53.9)."""
    return w[:len(w) - 3] if len(w) >= 8 else w


def _has(low, t):
    return any(re.search(rf"\b{re.escape(_stem(w))}", low) for w in SYN.get(t, (t,)))


def _phrases(question):
    """Pairs of question words that stand side by side ("highest mountain"): an article that has the pair answers
    better than one that only has both words ("highest peak of the Cantabrian Mountains") (0.53.8)."""
    toks = re.findall(r"[a-z0-9]+", (question or "").lower())
    return [f"{a} {b}" for a, b in zip(toks, toks[1:])
            if a not in STOP and b not in STOP and len(a) > 2 and len(b) > 2]


def _name_in(text, name, caps=()):
    """Does text name the place or thing the question names, on its own: "Lyon" in "flows through Lyon", not in "Lyon
    County, Nevada", which is another place (0.63.0). caps: the question's own capitalised words ("New York")."""
    for m in re.finditer(rf"\b{re.escape(name)}\b", text, re.I):
        nxt = re.match(r"[ \t]+([A-Z][\w-]*)", text[m.end():m.end() + 40])
        if nxt and nxt.group(1).lower() not in caps:
            continue                       # "Lyon County"; "RMS Titanic" still names the ship
        return True
    return False


def _cover(text, terms, exact, phrases=(), when=False, light=(), number=False, names=(), boost=(), weights=None):
    """How much of the question a piece of text holds: each question word (or a word that means the same) counts 1,
    a number 2, a pair of question words side by side 1 more, and a year 1 more when the question asks when. light:
    words the article is about, which half its sentences repeat ("University of Maryland, Baltimore County"); they
    count half, and a pair of them nothing, so the sentence that answers wins (0.53.8)."""
    low = text.lower()
    # names: the question's own names ("Baghdad", "Lyon"), counted only as a name of their own ("Lyon County" is
    # another place). boost: those worth 2 like a number, on a page not named for them: the Tigris page saying
    # "passes through ... Baghdad" (0.63.0). On "Bologna Business School" the name says nothing: every page about the
    # University of Bologna repeats it (0.63.3; it pushed the university's own page out)
    # weights (0.64.0, knowledge_wiki_bm25f): each word counts by how rare it is in Wikipedia instead of 1, and a
    # number or a name gets no extra: being rare already makes it count more
    if weights is not None:
        n = sum(weights.get(t, 1.0) * (0.5 if t in light else 1) for t in terms if _has(low, t))
        n += sum(sum(weights.get(w, 1.0) for w in ph.split()) / 2 for ph in phrases
                 if not all(w in light for w in ph.split()) and re.search(rf"\b{re.escape(ph)}", low))
        if when and n and YEAR.search(text):
            n += 1
        elif number and n and NUMBER.search(text):
            n += 1
        return n
    n = sum((2 if t in exact or t in boost else 1) * (0.5 if t in light else 1) for t in terms
            if (_name_in(text, t, names) if t in names else _has(low, t)))
    n += sum(1 for ph in phrases if not all(w in light for w in ph.split()) and re.search(rf"\b{re.escape(ph)}", low))
    if when and n and YEAR.search(text):
        n += 1
    elif number and n and NUMBER.search(text):
        n += 1
    return n


# ---- BM25F page scoring (0.64.0, knowledge_wiki_bm25f) -------------------------------------------------------------
# The hand-set counts above give every question word the same 1 and patch the misses one by one (a number counts 2, a
# name counts 2 on a page not named for it, the guess adds 1). BM25F is the standard search-engine score instead: a
# word counts by how rare it is in Wikipedia (its IDF, from word counts over the meaning index's article intros), a
# word in the title counts more than one in the text, repeats count less and less, and a long text doesn't win just
# by being long. The few things words can't see (the model named the page, the name search found it, its superlative
# fits) are features with weights fitted on the bench's tune questions, never its test ones.
TOKEN = re.compile(r"[a-z0-9]+")
BM25F = {
    "k1": 1.2,                                            # how fast repeats of a word stop adding
    "w_title": 3.0, "w_lead": 1.0, "w_text": 1.0,         # field weights: title, the article's intro, the passage shown
    "b_title": 0.3, "b_lead": 0.75, "b_text": 0.5,        # how much each field's length is evened out
    # fitted on the wiki bench's tune questions, main and tricky (0.64.1): a page the model named comes first
    # unless another page matches far better, and a pair of question words side by side adds nothing over the words
    "guess": 6.0, "name": 0.5, "good": 3.0, "bad": -3.0, "loose": -1.0,
    "phrase": 0.0, "year": 1.0, "num": 0.5,
    "sibling": -4.0,                                      # a page named for part of the subject, on a date question
}
BM25F_LEN = {"title": 3.0, "lead": 70.0, "text": 110.0}   # typical length of each field, in words


def _count(low, t):
    """How many times a question word (or a word that means the same, or its stem) is in lowercased text."""
    return sum(len(re.findall(rf"\b{re.escape(_stem(w))}", low)) for w in SYN.get(t, (t,)))


def bm25f_features(title, lead, text, terms, idf, phrases=(), when=False, number=False):
    """What BM25F needs to know about one page, kept raw so the weights can be fitted later from the trace: per
    question word its count in the title, the intro and the passage, and its IDF; the fields' lengths; whether a
    pair of question words stands side by side; a year for a when-question and a number for a how-much one."""
    fields = [title.lower(), lead.lower(), text.lower()]
    tf = {t: [_count(f, t) for f in fields] + [round(idf.get(t, 1.0), 3)] for t in sorted(terms)}
    return {"tf": tf, "len": [len(TOKEN.findall(f)) for f in fields],
            "phrase": round(sum(sum(idf.get(w, 1.0) for w in ph.split()) / 2 for ph in phrases
                                if re.search(rf"\b{re.escape(ph)}", fields[2])), 3),
            "year": int(bool(when and YEAR.search(text))), "num": int(bool(number and NUMBER.search(text)))}


def bm25f_score(f, w=None):
    """A page's score from its features (bm25f_features, plus guess, name and fit added when it's ranked)."""
    w = {**BM25F, **(w or {})}
    k1, s = max(w["k1"], 0.01), 0.0
    norms = [1 - w[f"b_{k}"] + w[f"b_{k}"] * n / BM25F_LEN[k] for k, n in zip(("title", "lead", "text"), f["len"])]
    for t, (a, b, c, idf) in f["tf"].items():
        x = w["w_title"] * a / norms[0] + w["w_lead"] * b / norms[1] + w["w_text"] * c / norms[2]
        s += idf * x / (k1 + x)
    fit = f.get("fit")
    s += w["guess"] * f.get("guess", 0) + w["name"] * f.get("name", 0) + w["phrase"] * f.get("phrase", 0) + \
        w["year"] * f.get("year", 0) + w["num"] * f.get("num", 0) + w["sibling"] * f.get("sibling", 0) + \
        (w["good"] if fit == "good" else w["bad"] if fit == "bad" else w["loose"] if fit == "loose" else 0)
    return s


# ---- "who was president when ..." (0.63.0) ----------------------------------------------------------------------------
# "Who was the British monarch when the Titanic sank?" found Edward VII's page, which the model guessed, but never the
# sinking's own page with its date, so nothing showed that Edward VII had died two years before. The event's page is
# looked up too and always shown.
_HOLDER_WHEN = re.compile(r"^\s*(?:who|which\s+\w+)\s+(?:was|were|is|ruled|led|governed)\b.{2,60}?\b(?:when|while|during|"
                          r"at the time (?:of|when)|in the year)\s+(.{3,80}?)\s*[?.!]*\s*$", re.I)


def event_clause(question):
    """The event in a "who held this post when it happened" question: "the Titanic sank", or None."""
    m = _HOLDER_WHEN.match(question or "")
    return m.group(1) if m else None


# ---- the holder on the event's date (0.65.0) ---------------------------------------------------------------------------
# "Who was US president when Apollo 11 landed on the Moon?" showed the mission's pages, which name only Kennedy (for his
# 1961 speech), and the model said Kennedy; the guess for the Berlin Wall was Reagan, whose 1981-1989 term ends the
# year it fell. Two steps instead: the event's date from its page, then whose term in that office covers the date, read
# from each candidate's own intro ("served as the 37th president of the United States from 1969 to 1974"), following
# "Preceded by" / "Succeeded by" when the guessed holder's term is off.
MONTHS = {m: i + 1 for i, m in enumerate("january february march april may june july august september october "
                                         "november december".split())}
_MON = "|".join(MONTHS)
_DMY = re.compile(rf"\b(\d{{1,2}})\s+({_MON})\s+(1\d{{3}}|20\d{{2}})\b", re.I)
_MDY = re.compile(rf"\b({_MON})\s+(\d{{1,2}})(?:\s*[–-]\s*\d{{1,2}})?,?\s+(1\d{{3}}|20\d{{2}})\b", re.I)
OFFICE = re.compile(r"\b(?:president|prime minister|premier|chancellor|king|queen|monarch|emperor|empress|pope|"
                    r"general secretary|leader|governor|mayor|ceo|chief executive|head of state|tsar|czar|shah|sultan|"
                    r"pharaoh|taoiseach|first minister|secretary-general|secretary general)s?\b", re.I)
_PEOPLE = {
    "us": ("united states", "u.s.", "american"), "u.s.": ("united states", "u.s.", "american"),
    "usa": ("united states", "american"), "america": ("united states", "american"),
    "american": ("united states", "american"), "united states": ("united states", "american"),
    "uk": ("united kingdom", "british", "great britain", "england"),
    "british": ("united kingdom", "british", "great britain", "england"),
    "britain": ("united kingdom", "british", "great britain"), "england": ("england", "english", "united kingdom"),
    "english": ("england", "english"), "soviet": ("soviet",), "ussr": ("soviet",), "russian": ("russia", "russian"),
    "french": ("france", "french"), "german": ("germany", "german"), "canadian": ("canada", "canadian"),
    "australian": ("australia", "australian"), "indian": ("india", "indian"), "chinese": ("china", "chinese"),
    "japanese": ("japan", "japanese"), "italian": ("italy", "italian"), "spanish": ("spain", "spanish"),
    "mexican": ("mexico", "mexican"), "israeli": ("israel", "israeli"),
}


OFFICE_SAME = {"monarch": "king|queen|monarch|emperor|empress|sovereign", "king": "king|monarch",
               "queen": "queen|monarch", "emperor": "emperor|monarch", "empress": "empress|monarch",
               "leader": "leader|premier|general secretary|chairman|president|prime minister|chancellor",
               "premier": "premier|prime minister", "ceo": "ceo|chief executive",
               "chief executive": "ceo|chief executive", "tsar": "tsar|czar|emperor", "czar": "tsar|czar|emperor",
               "head of state": "head of state|president|king|queen|monarch"}


def _date_of(text, year=None):
    """(year, month, day) of the first full date in text (in year, when given), else None."""
    for m in sorted(list(_DMY.finditer(text)) + list(_MDY.finditer(text)), key=lambda m: m.start()):
        g = m.groups()
        if m.re is _DMY:
            d, mo, y = int(g[0]), MONTHS[g[1].lower()], int(g[2])
        else:
            mo, d, y = MONTHS[g[0].lower()], int(g[1]), int(g[2])
        if year is None or y == year:
            return (y, mo, d)
    return None


def event_date(text, ev_terms=(), title=""):
    """When the event happened, by its page's passage: the full date or year in the sentence with a year that names
    most of the event's own words ("It sank ... on 15 April 1912", not "built in 1909"); a word of the page's title
    counts half, since every sentence names it. (y, m, d) with m and d None when only a year is given; None with no
    year."""
    sents = [x for x in re.split(r"(?<=[.!?])\s+", text or "") if YEAR.search(x)]
    tw = set(re.findall(r"[a-z0-9]+", (title or "").lower()))

    def score(x):
        low = x.lower()
        return sum((0.5 if t in tw else 1) for t in ev_terms
                   if re.search(rf"\b{re.escape(_stem(t)[:max(4, len(_stem(t)) - 1)])}", low))
    if not sents:
        return None
    x = max(sents, key=lambda x: (score(x), -sents.index(x)))
    y = int(YEAR.search(x).group(0))
    return _date_of(x, y) or (y, None, None)


def office_asked(question):
    """The office in "Who was US president when ...": ("president", ("united states", "u.s.", "american")), or None
    when the question names no office."""
    m = _HOLDER_WHEN.match(question or "")
    if not m:
        return None
    part = (question or "")[:m.start(1)].lower()
    o = OFFICE.search(part)
    if not o:
        return None
    office = re.sub(r"s$", "", o.group(0).lower()) if not o.group(0).lower().endswith("ss") else o.group(0).lower()
    where = ()
    for k, v in _PEOPLE.items():
        if re.search(rf"(?<![\w.]){re.escape(k)}(?![\w])", part):
            where = v
            break
    return office, where


_SPAN = re.compile(r"\b(?:from|between)\b[^.;]{0,40}?\b(1\d{3}|20\d{2})\b[^.;]{0,60}?\b(?:to|until|till|and)\b"
                   r"[^.;]{0,40}?\b(1\d{3}|20\d{2})\b|\bsince\b[^.;]{0,30}?\b(1\d{3}|20\d{2})\b|"
                   r"\(r\.\s*(1\d{3}|20\d{2})\s*[–-]\s*(1\d{3}|20\d{2})\)")


def holder_span(paras, office, where=()):
    """A person's term in the office, from their page's intro: (start, end, sentence), or None when the intro gives
    none for that office ("37th president of the United States from 1969 to 1974")."""
    text = " ".join((paras or [])[:2])
    same = OFFICE_SAME.get(office, re.escape(office))
    for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", text):
        low = x.lower()
        if not re.search(rf"\b(?:{same})", low) or (where and not any(w in low for w in where)):
            continue
        m = _SPAN.search(x)
        if m:
            g = m.groups()
            if g[0]:
                return int(g[0]), int(g[1]), x.strip()
            if g[2]:
                return int(g[2]), 9999, x.strip()
            return int(g[3]), int(g[4]), x.strip()
    return None


_TOOK = re.compile(r"\b(?:inaugurat\w*|sworn in|took office|assumed (?:the )?(?:office|presidency|premiership)|"
                   r"acce(?:ded|ssion)|succeeded|became|crowned|appointed|elected)\b", re.I)


def took_office(paras, year):
    """The full date a holder took office in year, from a sentence of their page that says so ("Bush was inaugurated
    on January 20, 1989"), and that sentence: ((y, m, d), sentence), or None."""
    for p in paras or []:
        for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", p):
            if _TOOK.search(x):
                d = _date_of(x, year)
                if d:
                    return d, x.strip()
    return None


def _succession(paras, which):
    """The first "Preceded by: X" or "Succeeded by: X" of a page's info box: the office its intro names first."""
    for p in (paras or [])[:3]:
        m = re.search(rf"\b{which} by:\s*([^;:]{{2,60}}?)\s*(?:\.\s+(?=[A-Z][\w ,'()-]{{0,40}}:)|;|\.?$)", p)
        if m:
            return m.group(1).strip()
    return None


# ---- "biggest or highest" questions (0.56.2) --------------------------------------------------------------------------
# "What is the highest mountain in Africa?" shares as many words with "Mount Stanley ... the highest mountain in the
# Democratic Republic of the Congo" and "Thabana Ntlenyana is the highest mountain in southern Africa" as with
# Kilimanjaro, so word counts alone chose a narrower page. A superlative question names an area (Africa; the world
# when it names none), and a page answers it only when its own superlative covers that same area.
SUPER = {
    "highest": ("highest", "tallest"), "tallest": ("tallest", "highest"), "largest": ("largest", "biggest"),
    "biggest": ("biggest", "largest"), "longest": ("longest",), "deepest": ("deepest",), "oldest": ("oldest",),
    "smallest": ("smallest",), "heaviest": ("heaviest",), "fastest": ("fastest",), "hardest": ("hardest",),
    "lowest": ("lowest",), "hottest": ("hottest",), "coldest": ("coldest",), "driest": ("driest",),
    "wettest": ("wettest",), "busiest": ("busiest",), "first": ("first",), "most": ("most",),
    "youngest": ("youngest",), "shortest": ("shortest",), "widest": ("widest",), "richest": ("richest",),
}
_SUP_RE = "|".join(sorted(SUPER, key=len, reverse=True))
_ENDS = r"(?=\s*(?:[?.!,;:]|$)|\s+(?:and|by|ever|today|that|to|still|currently|now|alive|who|which|with|for|as|is|was|" \
        r"after|from|it|but|outside|since|until|or|has|had|have|according|while|where|when|than)\b)"
_RANKS = "second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth"
_Q_SUP = re.compile(rf"\b(?:the\s+|world's\s+)(?:({_RANKS}|\d+(?:st|nd|rd|th))[\s-]+)?({_SUP_RE})\s+((?:[a-z-]+\s+){{0,3}}?[a-z-]+?)"
                    rf"(?:\s+(?:in|of|on)\s+(?:the\s+|all\s+)?([a-z][a-z' -]*?))?{_ENDS}")
NOT_ARTICLE = re.compile(r"^(?:Portal|Wikipedia|Template|Category|Help|Draft|File|Module|Talk|User|Book|"
                         r"TimedText|MediaWiki):", re.I)
_PLACES = {"city", "town", "metropolis", "municipality", "settlement", "urban"}
_WORLD = {"world", "earth", "planet", "any country", "all", "any", "all time", "the world", "world's", "any nation",
          "all countries", "country", "nation"}
_ORDINAL = re.compile(r"\b(?:second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th))[\s-]*$")
_CUT = re.compile(r"[.;:!?()\[\]]|,\s|\s(?:while|which|who|that|with|at|by|after|since|until|from|as|than|"
                  r"behind|ahead|followed|making|is|was|has|had)\s")
_PREP = re.compile(r"\b(?:in|of|on|among)\s+(?:the\s+|all\s+|any\s+|both\s+)*([^\W\d_][\w' -]*)")

# "Which planet is the hottest?": the noun comes before the superlative, which no other word follows (0.65.0)
_Q_SUP2 = re.compile(rf"\b(?:which|what)\s+((?:[a-z-]+\s+){{0,2}}?[a-z-]+)\s+(?:is|was|are|were|has|had|have)\s+"
                     rf"(?:the\s+)?({_SUP_RE})(?:\s+(?:in|of|on)\s+(?:the\s+|all\s+)?([a-z][a-z' -]*?))?{_ENDS}")
# planets and moons with no area named: the Solar System's, not exoplanets' (Kepler-8b, "the hottest of the five
# exoplanets", answered "which planet is the hottest?") (0.65.0)
_SOLAR = re.compile(r"\b(?:planet|planets|moon|moons|dwarf planets?)\b")
_EXO = re.compile(r"\b(?:exoplanets?|extrasolar|exomoons?)\b", re.I)


class _Sup(tuple):
    """(word, noun, area), with .rank: the ordinal a "second-highest" question asks for, else None (0.62.0), and
    .default: the area was assumed, not asked (0.65.0)."""
    rank = None
    default = False


def superlative(question):
    """(word, noun, area) for a "biggest or highest" question, or None. area is None for the whole world:
    "What is the highest mountain in Africa?" -> ("highest", "mountain", "africa"); "Who was the first woman to win a
    Nobel Prize?" -> ("first", "woman", None)."""
    q = (question or "").lower().replace("’", "'")
    m = _Q_SUP.search(q)
    if m:
        rank, word, noun, area = m.group(1), m.group(2), m.group(3).split()[-1], m.group(4)
    else:
        m = _Q_SUP2.search(q)
        if not m:
            return None
        rank, word, noun, area = None, m.group(2), m.group(1).split()[-1], m.group(3)
    if noun in STOP or noun in SUPER:
        return None
    area = (area or "").strip() or None
    if area and (area in _WORLD or area.replace("the ", "") in _WORLD):
        area = None
    default = False
    if area is None and _SOLAR.search(q) and "exoplanet" not in q:
        area, default = "solar system", True
    sup = _Sup((word, noun, area))
    # "the second-highest mountain on Earth": a page's "second highest mountain in Guangzhou" is narrower, and its
    # "highest mountain" is another one; before 0.62.0 such questions got no fit check at all (Mount Jizhen beat K2)
    sup.rank = rank or None
    sup.default = default
    return sup


_TAIL_SKIP = set("win won wins winning receive received get got awarded award be become became person people "
                 "foot step".split())


def sup_tail(question):
    """The words that narrow a "first" question after its noun: "the first woman to win a Nobel Prize" -> ["nobel",
    "prize"]. A page's "first woman to be awarded the Nobel Peace Prize" or "... the prize" (which prize?) doesn't
    answer it (0.56.2)."""
    q = (question or "").lower().replace("\u2019", "'")
    m = re.search(rf"\b(?:{_SUP_RE})\s+(?:[a-z-]+\s+){{0,3}}?[a-z-]+\s+to\s+([a-z0-9' -]+)", q)
    if not m:
        return []
    return [w for w in re.findall(r"[a-z0-9]+", m.group(1)) if w not in STOP and w not in _TAIL_SKIP and len(w) > 2]


def _tail_verb(question):
    """The verb right after "to" in a "first ... to" question ("perform" in "the first person to perform a spacewalk"),
    or None. A page may say it with another verb ("to conduct a spacewalk"), so it isn't required (0.62.0)."""
    q = (question or "").lower().replace("\u2019", "'")
    m = re.search(rf"\b(?:{_SUP_RE})\s+(?:[a-z-]+\s+){{0,3}}?[a-z-]+\s+to\s+([a-z]+)\s+[a-z]", q)
    return m.group(1) if m else None


def _tail_fit(clause, tail):
    """None when the clause names all the tail words with nothing between them or after them ("a Nobel Prize"),
    "narrow" when it adds to them ("the Nobel Peace Prize", "the Nobel Prize in Literature"), "missing" without them."""
    toks = re.findall(r"[^\W\d_][\w-]*|\d+", clause)
    if not tail:
        return None
    # each tail word at its first place only: "outer space during the first successful crewed spaceflight" holds
    # "space" once, not again in "spaceflight" (0.62.0, Gagarin read as narrower)
    pos, found = [], set()
    for i, t in enumerate(toks):
        for w in tail:
            if w not in found and t.startswith(w[:max(4, len(w) - 1)]):
                found.add(w)
                pos.append(i)
                break
    if len(found) < len(set(tail)):
        return "missing"
    lo, hi = min(pos), max(pos)
    # a small word between them is no narrowing: "to orbit the Earth" is "orbit Earth" (0.57.2)
    if any(i not in pos and toks[i] not in STOP for i in range(lo, hi + 1)) or \
            (hi + 2 < len(toks) and toks[hi + 1] in ("in", "for")):
        return "narrow"
    return None


def _norm_area(a):
    a = re.sub(r"^(?:the|all|any)\s+", "", (a or "").strip().lower())
    return a


def _noun_near(words, noun):
    st = _stem(noun)[:max(4, len(_stem(noun)) - 1)]
    return any(w.startswith(st) for w in words)


# a record kept over less than the question asks (0.65.0): "the longest coastline on mainland Africa" for the world's,
# "the highest peak in mainland Italy outside of the Alps", "the hottest of the five exoplanets", "the longest known
# year" for the longest day. A word the question itself uses is no narrowing ("mainland Australia" for Australia).
_LIMIT = re.compile(r"\b(?:outside(?: of)?|excluding|except(?: for)?|other than|apart from|not counting|besides)\b")
_PART = re.compile(r"\b(mainland|continental|contiguous|metropolitan|peninsular|insular)\s+([a-z][a-z' -]*)")
_OF_N = re.compile(r"^\s*(?:of|among)\s+(?:the|its|all)\s+(?:\d+|two|three|four|five|six|seven|eight|nine|ten|"
                   r"eleven|twelve|dozen|known|other|discovered|confirmed|observed)\b")
# nouns that name the same thing as the question's: a "peak" answers a "mountain" question
NOUN_SAME = [{"mountain", "peak", "summit", "mount", "point", "elevation"}, {"building", "skyscraper", "tower"},
             {"country", "nation", "state", "sovereign"}, {"city", "town", "metropolis"}, {"river", "waterway"},
             {"animal", "creature", "species"}, {"day", "rotation", "rotational"}, {"year", "orbit", "orbital"},
             {"person", "people", "human", "man", "woman", "individual"}, {"lake", "loch"},
             {"waterfall", "falls", "fall", "cascade"}, {"island", "isle"}, {"desert", "deserts"}]


def _same_noun(w, noun):
    if _noun_near([w], noun) or _noun_near([noun], w):
        return True
    st = w.rstrip("s")
    return any(st in g and noun.rstrip("s") in g or w in g and noun in g for g in NOUN_SAME)


def _scoped(answer, sup, qwords):
    """Does the answer's own superlative claim a record over less than the question asks? (0.65.0)"""
    word, noun, area = sup
    low = (answer or "").lower().replace("\u2019", "'")
    forms = SUPER.get(word, (word,))
    found = same = other = False
    for m in re.finditer(rf"\b(?:{'|'.join(re.escape(f) for f in forms)})\b", low):
        after = low[m.end():m.end() + 90]
        cut = re.search(r"[.;!?]|,\s", after)
        clause = after[:cut.start()] if cut else after
        lim = _LIMIT.search(clause)
        if lim and lim.group(0).split()[0] not in qwords:
            return True                   # "... outside of the Alps"
        part = _PART.search(clause)
        if part and part.group(1) not in qwords and not (area and _norm_area(part.group(2)).startswith(area)):
            return True                   # "on mainland Africa" for the world's longest coastline
        if _OF_N.match(clause) and not _noun_near(re.findall(r"[a-z-]+", clause)[3:5], noun):
            return True                   # "the hottest of the five exoplanets"
        head = [w for w in re.findall(r"[a-z][a-z-]*", clause)[:4] if w not in _FILLER]
        if head and head[0] not in STOP:
            found = True
            if _same_noun(head[0], noun) or (len(head) > 1 and _same_noun(head[1], noun)):
                same = True
            elif head[0] not in qwords:
                other = True
    # the record is of another thing: "the longest known year" for "which planet has the longest day?"
    return found and other and not same


# words between a superlative and its noun that don't narrow it: "the largest living land animal" still answers "the
# largest land animal"; "the largest internal organ", "the first British woman" or "the largest bony fish" don't (0.57.0)
_FILLER = set("known living extant recorded surviving existing natural true confirmed documented verified overall total "
              "single present-day currently still ever wild individual measured officially uninterrupted".split())

# a "first person/people" question's noun says nothing: "the first American to climb Mount Everest" is the narrower
# claim, with "American" standing where "person" would (0.57.2)
_GENERIC = set("person people persons human humans man men individual individuals one ones".split())


def sup_mentions(text, sup, title="", tail=(), qwords=None, why=None, verb=None):
    """How a passage's own superlatives fit the question's: "good" when one names the same thing over the same area
    ("the highest mountain in Africa", "the world's tallest waterfall"), "bad" when they all cover a narrower or other
    area ("in southern Africa", "in the Democratic Republic of the Congo") or a lower rank ("second highest"), "loose" when the only mismatch is an extra word ("the tallest living
    terrestrial animals" for "the tallest animal", 0.62.0), None when it has none about the thing asked. verb: the
    question's own verb after "to", which a page may say with another word (0.62.0)."""
    if not sup:
        return None
    word, noun, area = sup
    raw = (text or "").replace("\u2019", "'")
    low = raw.lower()
    want, tl = _norm_area(area), _norm_area(title)
    good = bad = loose = near = False
    rank = getattr(sup, "rank", None)
    forms = list(SUPER.get(word, (word,)))
    if word in ("largest", "biggest") and noun in _PLACES:
        forms.append("most populous")      # "the most populous city in Canada" is its largest (0.58.2)
    if word.endswith("est") and word not in ("highest", "lowest") and len(word) > 5:
        # "the highest hardness of any natural material" is the hardest one (0.58.2)
        base = word[:-3] + ("" if word[-4] != word[-5] else "")
        forms.append(f"highest {base[:-1] if base.endswith(base[-1] * 2) else base}ness")
    # the area's name near the start (its first sentences): where the page's subject is (0.58.2)
    home = low[:500]
    for m in re.finditer(rf"\b(?:{'|'.join(re.escape(f) for f in forms)})\b", low):
        pre = low[max(0, m.start() - 60):m.start()]
        if m.group(0) == "most" and not re.search(r"(?:\bthe|'s)\s*$", pre):
            continue                       # "Most Muslims are immigrants" counts heads; "the most Muslims" ranks (0.57.3)
        nxt = re.match(r"\s+(\S)", raw[m.end():m.end() + 3])
        if raw[m.start()].isupper() and nxt and nxt.group(1).isupper():
            continue                       # a name, not a claim: "Longest Day is a novel" (0.62.0)
        orank = _ORDINAL.search(pre)
        if rank:
            # a "second-highest" question: only the same rank speaks to it; "the highest" or "the third highest"
            # is about another one, not a narrower claim (0.62.0)
            if not orank or not orank.group(0).strip().rstrip("-").strip().startswith(rank):
                continue
            pre = pre[:orank.start()]
        cut = _CUT.search(low, m.end(), m.end() + 160)
        clause = low[m.end():cut.start() if cut else m.end() + 160]
        pm = _PREP.search(clause)
        head = re.findall(r"[^\W\d_][\w-]*", clause[:pm.start()] if pm else clause)[:6]
        implied = False
        # "of any natural material", "of all living birds": the class compared within, not a narrower area (0.58.2)
        klass = False
        if pm and re.match(r"(?:of|among)\s+(?:any|all)\b", pm.group(0)) and not re.search(r"\s(?:in|of|on)\s",
                                                                                         pm.group(0)[6:]):
            kw = [w for w in re.findall(r"[^\W\d_][\w-]*", pm.group(0))[2:6] if w not in STOP]
            # only a class of the thing asked about ("of any living bird" for "which bird", "of any natural
            # material"), never one narrowed to a place ("of any state or territory in Australia")
            klass = bool(kw) and (_noun_near(kw, noun) or (qwords is not None and any(
                any(w.startswith(q[:max(4, len(q) - 1)]) for q in qwords if len(q) > 3) for w in kw)))
        narrowed = []
        if klass and qwords is not None:
            # "the longest known year of any transiting planet" is the record among one kind of planet, not among all
            # planets (0.63.0: Kepler-421b came out "good" for "which planet has the longest year")
            narrowed = [w for w in re.findall(r"[^\W\d_][\w-]*", pm.group(0))[2:6]
                        if w not in STOP and w not in _FILLER and w not in qwords and not _noun_near([w], noun)
                        and not any(w.startswith(q[:max(4, len(q) - 1)]) for q in qwords if len(q) > 3)]
        if not _noun_near(head, noun) and klass and \
                _noun_near(re.findall(r"[^\W\d_][\w-]*", pm.group(0))[:6], noun):
            head = [noun]                  # "the highest hardness of any natural material": the noun is the class
        if not _noun_near(head, noun):
            if word == "first" and tail and head[:1] == ["to"]:
                implied = True             # the page's subject is the noun: Laika "... the first to orbit the Earth"
            elif word == "first" and noun in _GENERIC and qwords is not None and "to" in head[1:4]:
                implied = True             # "the first American to climb Mount Everest": who stands for "person"
            else:
                continue                   # "the tallest dog" doesn't answer "the tallest animal"
        if narrowed:
            loose = True
            if why is not None:
                why.append(" ".join([m.group(0)] + head[:3] + ["of any"] + narrowed[:2]))
            continue
        if qwords is not None:
            st = _stem(noun)[:max(4, len(_stem(noun)) - 1)]
            at = (head.index("to") - 1 if implied else next(i for i, w in enumerate(head) if w.startswith(st)))
            extra = [w for w in head[:at + 1 if implied else at] if w not in qwords and w not in _FILLER and w not in STOP and w not in SUPER
                     and not any(w.startswith(q[:max(4, len(q) - 1)]) for q in qwords if len(q) > 3)]
            if extra:
                # "the first British woman in space": a name (a people, a place) narrows it. "the largest internal
                # organ" may, or may only say it plainly ("the tallest living terrestrial animals"), so such a page is
                # kept, marked (0.62.0; it was dropped, and the giraffe with it)
                said = set(re.findall(r"[^\W\d_][\w-]*", raw[m.end():m.end() + 160]))
                if any(w[:1].upper() + w[1:] in said for w in extra):
                    bad = True
                else:
                    loose = True
                if why is not None:
                    why.append(" ".join([m.group(0)] + head[:at + 1]))
                continue
        if _ORDINAL.search(pre) or re.search(r"\bone of the\s*$", pre):
            bad = True
            if why is not None:
                why.append((_ORDINAL.search(pre).group(0) if _ORDINAL.search(pre) else "one of the ") +
                           m.group(0) + " " + " ".join(head[:2]))
            continue
        tf = _tail_fit(low[m.end():cut.start() if cut else m.end() + 160], tail) if tail else None
        if tf == "missing" and verb and verb in tail:
            # the page says it with another verb: "the first person to conduct a spacewalk" for "perform" is no
            # narrower claim, so the page's other "first"s don't count against it (0.62.0)
            rest = [w for w in tail if w != verb]
            if rest and _tail_fit(low[m.end():cut.start() if cut else m.end() + 160], rest) is None:
                near = True
            continue
        if tf == "missing":
            continue
        if tf == "narrow":
            bad = True
            continue
        scope = ""
        poss = re.search(r"((?:[A-Z][\w.-]*\s+){0,3}[A-Za-z][\w.-]*)'s\s+(?:[\w-]+\s+){0,2}$",
                         raw[max(0, m.start() - 60):m.start()])
        if klass:
            scope = "world"
        elif poss:
            p = poss.group(1)
            caps = re.findall(r"[A-Z][\w.-]*", p)
            scope = _norm_area(" ".join(caps) if caps and p.split()[-1][0].isupper() else p.split()[-1])
        elif pm:
            # the first area named, up to "and": "in Africa and the highest free-standing ...", "of both the
            # Democratic Republic of the Congo and Uganda", "and the only three-thousander of the Northern Limestone Alps"
            scope = _norm_area(re.split(r"\s(?:and|or|but)\s", pm.group(1))[0])
        first = re.split(r"\s(?:and|or|but)\s", clause)[0]   # "in Africa and the highest ... in the world"
        if scope in _WORLD or re.search(r"\b(?:ever|on earth|in the world|of any (?:country|nation)|of all time)\b",
                                        first):
            scope = "world"
        if not want:
            # a place the question itself names after its verb is no narrowing: "the first person to walk in space"
            if scope in ("", "world") or (qwords is not None and scope and
                                          all(w in qwords for w in re.findall(r"[a-z0-9]+", scope))):
                good = True
            else:
                bad = True
        elif scope == want or (not scope and tl == want) or scope.rstrip("s") == want.rstrip("s"):
            good = True
        elif getattr(sup, "default", False) and scope in ("", "world"):
            # "the hottest planet", said plainly, for "which planet is the hottest?"; but a page about planets of
            # other stars is another area, however plainly it says it (0.65.1)
            if _EXO.search(f"{title} {home}"):
                bad = True
            else:
                good = True
        elif scope == "world" and re.search(rf"\b{re.escape(want)}\b", home):
            good = True                    # the world's longest river, in Africa, is Africa's longest too (0.58.2)
        elif scope:
            bad = True
    if not good and want and tl == want and word in ("highest", "tallest") and \
            re.search(r"\b(?:peak|highest point|highest elevation)\s*:\s*\w", low):
        good = True                        # the area's own page and its infobox's "Peak: Mont Blanc"
    if good:
        return "good"
    if near:
        return None
    return "bad" if bad else ("loose" if loose else None)

STOP = set("the a an of in on at to for is are was were be what who when where which how why does do did can could "
           "and or with from by about as it its that this than then there their into much many".split())


NUTRIENT = r"(?:calories|calorie|kcals?|protein|carbs?|carbohydrates?|fat|fats|fiber|fibre|sugars?|sodium|salt|macros|nutrition(?:al)?(?: facts| info(?:rmation)?| value)?)"
FOOD_Q = re.compile(rf"\b{NUTRIENT}\b", re.I)
_FOOD_LEAD = re.compile(
    r"^(?:(?:a|an|the|one|1|2|3|half(?: a)?|some|my|this|that|each|per)\s+)*"
    r"(?:(?:\d+(?:\.\d+)?\s*)?(?:g|grams?|oz|ounces?|cups?|tbsp|tablespoons?|tsp|teaspoons?|slices?|pieces?|"
    r"servings?|portions?|bowls?|cans?|lbs?|pounds?|ml|large|medium|small)\s+(?:of\s+)?)?", re.I)


def food_asked(question):
    """The first food a nutrition question names, by the sentence's shape (kept for callers without the database;
    Knowledge.food_spans finds foods by the database's own names)."""
    if INTAKE_Q.search(question or ""):
        return None
    return _food_asked_shape(question)


def _food_asked_shape(question):
    """The food a nutrition question asks about, or None: "How much protein is in 100 g of cooked chicken breast?" ->
    "cooked chicken breast"; "Stouffer's lasagna calories" -> "Stouffer's lasagna"."""
    q = re.sub(r"\(.*?\)", " ", question or "")
    q = re.split(r"[?!]|\s[-—–]\s|;", q)[0].strip()
    if not FOOD_Q.search(q) or CODEISH.search(q):
        return None
    m = (re.search(r"^(?:does|do|is|are|has)\s+(.+?)\s+(?:have|has|contain|got|high|low|rich|good|full)\b", q, re.I)
         or re.search(rf"\b{NUTRIENT}(?:\s+(?:is|are|was|were|there|does|do|would be|will be|facts|info|content|"
                      rf"count|value|values|label))*\s+(?:in|of|for)\s+(.+)$", q, re.I)
         or re.search(rf"^(?:what(?:'s| is| are)?|how (?:much|many))?\s*(?:the\s+)?(.+?)\s+{NUTRIENT}\b", q, re.I)
         )
    if not m:
        return None
    name = m.group(1)
    name = re.sub(r"\b(?:have|has|contain|contains|got|there|is|are|it|they)\b\s*$", "", name.strip(), flags=re.I)
    name = re.sub(r"\s+(?:have|has|contain)\b.*$", "", name, flags=re.I)
    name = re.sub(rf"\s+{NUTRIENT}\b.*$", "", name, flags=re.I)
    name = re.sub(r"\b(?:in it|in them|per serving|per 100 ?g|a day|today)\b", " ", name, flags=re.I)
    name = _FOOD_LEAD.sub("", name.strip())
    name = _FOOD_LEAD.sub("", name.strip())
    name = re.sub(r"[\s.,]+$", "", name).strip()
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in STOP]
    if not words or len(words) > 8 or re.fullmatch(r"(?:i|me|my|you|we|food|foods|this|that|it)", name.lower()):
        return None
    return name


def _nut_text(v):
    units = {"kcal": " kcal", "sodium": " mg sodium"}
    out = []
    for c in COLS:
        if v.get(c) is None:
            continue
        x = v[c]
        x = f"{x:.0f}" if c in ("kcal", "sodium") else f"{x:g}"
        out.append(x + units[c] if c in units else f"{x} g {c}")
    return ", ".join(out) or "no values listed"


# ---- finding the food in a nutrition question (0.75.0, cycle 3) ----------------------------------------------------
# The question's own words are matched against the food database's names, longest run first, instead of guessing the
# food from the sentence's shape: "how many grams of protein does a chicken breast have" and "which has more protein,
# chicken or eggs" both work, and a comparison gives both foods.
INTAKE_Q = re.compile(
    r"\b(?:my|our) (?:lunch|breakfast|dinner|supper|meals?|snacks?|food|diet|intake|day|plate)\b"
    r"|\b(?:i|we) (?:ate|eaten|had|made|cooked|baked|logged|eat|drank|drink)\b|\b(?:did|do) (?:i|we) (?:eat|have|drink)\b"
    r"|\bhave (?:i|we) (?:eaten|had)\b|\bwhat (?:i|we)\b|\b(?:today|so far|this week)\b", re.I)
_NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
              "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "half": 0.5, "dozen": 12, "couple": 2}
_MASS_G = {"g": 1, "gram": 1, "grams": 1, "gr": 1, "kg": 1000, "kilo": 1000, "kilos": 1000, "oz": 28.35,
           "ounce": 28.35, "ounces": 28.35, "lb": 453.6, "lbs": 453.6, "pound": 453.6, "pounds": 453.6}
_HOUSE_UNITS = {"cup", "cups", "tbsp", "tablespoon", "tablespoons", "tsp", "teaspoon", "teaspoons", "slice", "slices",
                "piece", "pieces", "serving", "servings", "can", "cans", "bowl", "bowls", "large", "medium", "small",
                "bar", "bars", "breast", "breasts", "fillet", "fillets", "stick", "sticks", "scoop", "scoops"}
_FOOD_SKIP = STOP | set(
    "calories calorie kcal kcals protein proteins carb carbs carbohydrate carbohydrates fat fats fiber fibre sugar sugars "
    "recipe recipes serving servings homemade sodium salt macros macro nutrition nutritional facts info information value values content count label "
    "much many grams gram have has had contain contains got more less most least which whats what's than vs versus "
    "compare compared healthier high higher low lower rich lot lots does do there per serving servings "
    "size typical average roughly about approximately usually normally get give me tell need would will should i we you "
    "your my our".split())
_PLAIN_WORDS = set("fresh plain homemade organic boneless skinless whole lean regular plain natural frozen grilled "
                   "scrambled poached sliced chopped diced ground cooked healthy good bad meal meals dish snack "
                   "snacks portion box pack package packet".split())
_COOKED = re.compile(r"\b(?:cooked|boiled|roasted|baked|grilled|steamed|fried|stewed|braised|canned|broiled|"
                     r"prepared|drained|heated|microwaved)\b", re.I)
_RAW = re.compile(r"\b(?:raw|dry|dried|uncooked|unprepared|mature seeds)\b", re.I)


AMOUNT_ASK = re.compile(
    rf"\b(?:how (?:much|many)|amount|grams? of|macros?|nutrition|nutritional|content|count|value|high in|low in|"
    rf"rich in|full of|more|less|most|least|per|is there|are there|enough)\b|\b{NUTRIENT}\s+(?:in|of|for)\b"
    rf"|\b(?:does|do|did)\b.{{1,60}}\b(?:have|contain|got)\b|^\s*{NUTRIENT}\b|\b{NUTRIENT}\s*[?.!]*\s*$", re.I)


CLAUSE_SPLIT = re.compile(r"[?;]+|(?<!\boz)(?<!\btbsp)(?<!\btsp)(?<!\blb)(?<!\blbs)(?<!\bapprox)(?<!\bmg)(?<!\bml)(?<!\bkg)(?<!\bSt)(?<!\bDr)"
                          r"(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bvs)(?<!\bpkg)(?<!\bcup)(?<!\bqt)(?<!\bpt)(?<!\bg)\.\s+|,?\s+(?:and|but|also|plus|then)\s+(?=(?:what|how|when|where|who|which|why|"
                          r"is|are|do|does|did|can|could|should|would|will|has|have|i|my)\b)|,\s+(?=(?:did|do|does|is|are|was|were|can|should|have|has)\s+(?:i|we|my|the|it|there)\b)|,\s+(?=(?:what|how|when|"
                          r"where|who|which|why)\b)", re.I)


def clauses(question):
    """The parts of a multi-part question: "how many calories in a cup of lentil soup and what did I eat today?" ->
    two. A gate that reads the whole question let one part switch off another part's source (0.75.2)."""
    parts = [c.strip(" ,.") for c in CLAUSE_SPLIT.split(question or "") if c and c.strip(" ,.")]
    return parts or [question or ""]


NOT_FOOD_THING = re.compile(r"\b(?!(?:my|the|a|an|your|our|this|that|per|from|in|on|of)\b)[a-z]+\s+"
                            r"(?:watch|watches|timer|cooker|filters?|maker|machine|app)\b(?<!coffee maker)|"
                            r"\bburn(?:ed|t|ing|s)?\b", re.I)


# "how much protein was in the chicken I had for lunch": a food the person ate, asked about by amount - USDA gives
# the estimate for that food, the meal log says when (0.75.2)
MEAL_FOOD = re.compile(r"\b(?:in|of)\s+(?:the|that|those|my|this)\s+((?:\d+\s+)?[a-z]+(?:\s+[a-z]+)?)\s+(?:i|we)\s+"
                       r"(?:had|ate|eaten|logged)\b", re.I)


def _meal_cut(q):
    m = MEAL_FOOD.search(q or "")
    if not m or re.fullmatch(r"(?:\d+\s+)?(?:meal|meals|lunch|dinner|breakfast|food|snack|snacks|stuff)", m.group(1), re.I):
        return q                     # "the meal I had for lunch": the meal log answers, not USDA "meal"
    return q[:m.end(1)]


def _nutrition_clause(q):
    if NOT_FOOD_THING.search(q):       # "calories did my apple watch say I burned" (0.75.2)
        return False
    q = _meal_cut(q)
    return bool(FOOD_Q.search(q)) and bool(AMOUNT_ASK.search(q)) and not CODEISH.search(q) and \
        not INTAKE_Q.search(q)


def nutrition_q(question):
    """A question (or one part of it) asking how much of a nutrient a food has, not about what the person ate:
    "which fat is best for frying chicken?" names a nutrient but asks no amount (cycle 3)."""
    return bool(nutrition_clauses(question))


def nutrition_clauses(question):
    """The nutrition parts, and the follow-ups after one ("calories in an egg, what about a cup of rice?", "protein
    in eggs? and in spinach?"): a follow-up asks the same amount of another food unless it's about the person's
    own eating or code."""
    out, on = [], False
    m = re.search(r"\bcalories?\b.*\bburn\w*\b.*,\s*(?:in|as) (?:terms of )?(?:a |an )?((?:[a-z]+ ){0,2}[a-z]+)\s*\??$",
                  question or "", re.I)
    if m and m.group(1).lower().split()[-1] not in ("joke", "fun", "total", "comparison", "reality", "theory",
                                                     "general", "practice", "minutes", "hours", "steps", "miles"):
        return [f"calories in {m.group(1)}"]     # "calories I burned on my run, in apples?" (0.75.2)
    cs = clauses(question)
    conv = re.search(r"\bcalories?\b", question or "", re.I) and len(cs) > 1
    for c in cs:
        m = re.fullmatch(r"(?:in|as|in terms of|how many) (?:a |an |the )?((?:[a-z]+ ){0,2}[a-z]+)", c.strip(), re.I) \
            if conv else None
        if m and not CODEISH.search(c):
            # "how many calories did I burn on my run, in apples?": the burn in a food's terms (0.75.2)
            out.append(f"calories in {m.group(1)}")
            continue
        if _nutrition_clause(c):
            out.append(_meal_cut(c))
            on = True
        elif on and not INTAKE_Q.search(c) and not CODEISH.search(c) and (FOOD_Q.search(c) or re.match(
                r"(?:what about|how about|and|or|in|how (?:many|much)|same for|vs|versus)\b", c, re.I)):
            out.append(c)
        else:
            on = False
    return out


def _qty_before(toks, i):
    """(amount, unit) said just before token i: "200 g", "two large", "a cup of", "half a cup"; else (None, None)."""
    j = i - 1
    if j >= 0 and toks[j] == "of":
        j -= 1
    unit = None
    if j >= 0 and (toks[j] in _MASS_G or toks[j] in _HOUSE_UNITS):
        unit, j = toks[j], j - 1
    if j >= 0 and toks[j] == "a" and j >= 1 and toks[j - 1] == "half":
        return 0.5, unit
    if j >= 0:
        t = toks[j]
        m = re.fullmatch(r"(\d+(?:\.\d+)?)(g|kg|oz|lb|lbs)?", t)
        if m:
            return float(m.group(1)), unit or m.group(2)
        if t in _NUM_WORDS:
            return float(_NUM_WORDS[t]), unit
    return (1.0, unit) if unit else (None, None)


def _covers(n, words):
    """The food's name and brand hold at least 60% of the asked words, the last one (the food itself) included."""
    text = f"{n['name']} {n.get('brand') or ''}".lower()
    has = [bool(re.search(rf"\b{re.escape(w.rstrip('s') if len(w) > 3 else w)}", text)) for w in words]
    return bool(has) and has[-1] and sum(has) >= 0.6 * len(has)


def _asked_amount(n, amt, unit):
    """'asked: 2 x 1 large (50 g) = 100 g: ...' for the amount the question named, or ''."""
    if amt is None:
        return ""
    p = n["per_100g"]
    grams, how = None, ""
    if unit in _MASS_G:
        grams, how = amt * _MASS_G[unit], f"{amt:g} {unit}"
    else:
        por = n.get("portions") or []
        if unit:
            u = unit.rstrip("s") if unit not in ("tbsp", "tsp") else unit
            pick = next((x for x in por if re.search(rf"\b{re.escape(u)}", x["text"].lower())), None)
        else:
            pick = next((x for x in por if re.match(r"1\b", x["text"])), por[0] if por else None)
        if pick is None and (n.get("serving") or {}).get("g") and unit in (None, "serving", "servings"):
            pick = {"text": "1 label serving", "g": n["serving"]["g"]}
        if pick is None:
            if not unit:
                return ""             # "a banana" with no portion weight: per 100 g is all there is
            return f"asked: {amt:g} {unit} - no USDA weight for that measure, use per 100 g"
        grams, how = amt * pick["g"], f"{amt:g} x {pick['text']} ({pick['g']:g} g)"
    k = grams / 100
    return f"asked: {how} = {grams:g} g: " + _nut_text({c: round(v * k, 1) for c, v in p.items()})


def food_block(lines):
    if not lines:
        return ""
    return ("NUTRITION (USDA FoodData Central: lab values, as-eaten survey foods and product labels; general facts, "
            "not about the user. Name USDA when you use these numbers, and scale by grams for other amounts):\n"
            + "\n".join(lines))


def _zpath(r):
    """A search result's ZIM path. Suggestions give the path as a string; libzim 4's full-text results are SearchResult
    objects, which get_entry_by_path refuses: before 0.58.0 every full-text hit was skipped that way, so "word search"
    was only the two title suggestions."""
    return r if isinstance(r, str) else getattr(r, "path", None)


def _key(x):
    """An id as text without quotes, spaces or a trailing '.0' ('1008.0' -> '1008')."""
    t = str(x or "").strip().strip('"')
    return t[:-2] if t.endswith(".0") else t


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


class Knowledge:
    def __init__(self, data_dir, opts=None, http=None):
        o = opts or {}
        self.dir = os.path.join(data_dir, "knowledge")
        os.makedirs(self.dir, exist_ok=True)
        self.status_path = os.path.join(self.dir, "status.json")
        self.food_path = os.path.join(self.dir, "food.db")
        self.want_wiki = o.get("knowledge_wikipedia", True) is not False
        self.want_food = o.get("knowledge_food", True) is not False
        self.want_sense = o.get("knowledge_wiki_meaning", True) is not False
        # 0.58.0, off until the wiki bench says otherwise: merge the searches by rank; search with a made-up answer
        self.fusion = o.get("knowledge_wiki_fusion") is True
        self.hyde = o.get("knowledge_wiki_hyde") is True
        self.fusion_weight = 0.0         # how much the merged rank adds to a page's cover (passages(fusion_weight=))
        # 0.59.0: a cross-encoder orders the passages by whether they answer the question (off until the wiki bench
        # says otherwise; its 91 MB model downloads inside the window once Wikipedia is in)
        self.want_rerank = o.get("knowledge_wiki_rerank") is True
        # 0.60.0, each off until the wiki bench says otherwise (see passages(), Mind.context and Mind.answer)
        self.wiki_personal = o.get("knowledge_wiki_personal") is True       # I/my/we general questions use Wikipedia
        self.wiki_spell = o.get("knowledge_wiki_spell") is True             # misspellings mended from guessed titles
        self.wiki_guess_all = o.get("knowledge_wiki_guess_all") is True     # every general question gets a guess
        self.wiki_cite_check = o.get("knowledge_wiki_cite_check") is True   # a second try for unsupported answers
        # 0.64.0: BM25F page scoring with word rarity from Wikipedia (off until the wiki bench says otherwise); its
        # word counts are built once from the meaning index (POST /api/knowledge/wiki_df, or in the window)
        self.wiki_bm25f = o.get("knowledge_wiki_bm25f") is True
        self.bm25_weights = {}           # fitted weights over BM25F's defaults (passages(bm25=True))
        # 0.65.0: each picked passage sentence comes with its neighbours (off until the wiki bench says otherwise)
        self.wiki_neighbors = o.get("knowledge_wiki_neighbors") is True
        self._idf_cache = {}
        self.ranker = None
        self.sense_dir = os.path.join(self.dir, "wikisense")
        self.sense = None
        win = (o.get("knowledge_window") or "00:00-07:00").split("-")
        self.window = tuple(tuple(int(x) for x in w.split(":")) for w in win) if len(win) == 2 else None
        self.http = http                 # an aiohttp.ClientSession factory (set by the app)
        self.archive = None
        self._searcher = None
        self._task = None
        self.status = self._load()
        self._open_wiki()
        self._open_sense()
        self._open_ranker()
        from .science import Science
        self.science = Science(self.dir, o, self.status, self._save, self.in_window, self._download)
        from .worldkb import World
        self.world = World(self.dir, o, self.status, self._save, self.in_window, self._download)
        from .guides import Guides
        self.guides = Guides(self.dir, o, self.status, self._save, self.in_window, self._download)
        from .library import Library
        self.library = Library(self.dir, o, self.status, self._save, self.in_window, self._download)
        self.library.geo_src = lambda: self.world.geo
        from .extras import Extras
        self.extras = Extras(self.dir, o, self.status, self._save, self.in_window, self._download)
        self.my_car = str(o.get("my_car") or "").strip()[:80]
        from .shelf import Shelf
        self.shelf = Shelf(self.dir, o, self.status, self._save, self.in_window, self._download)
        from .passages import Passages
        self.shelf_passages = Passages(self.dir, self.shelf, o, self.in_window)

    # ---- status --------------------------------------------------------------------------------------------------
    def _load(self):
        try:
            with open(self.status_path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {"food": {"state": "not started"}, "wiki": {"state": "not started"}}

    def _save(self):
        tmp = self.status_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.status, f)
        os.replace(tmp, self.status_path)

    def summary(self):
        s = json.loads(json.dumps(self.status))
        w = s.get("wiki", {})
        if w.get("total") and w.get("done") is not None:
            w["percent"] = round(100 * w["done"] / w["total"], 1)
        du = shutil.disk_usage(self.dir)
        s["disk_free_gb"] = round(du.free / 1e9, 1)
        s["food_ready"] = self.food_ready()
        s["wiki_ready"] = self.archive is not None
        s["wiki_meaning_ready"] = self.sense is not None
        s["wiki_rerank_ready"] = self.ranker is not None
        s["wiki_df_ready"] = self.df_ready()
        s["science_ready"] = self.science.ready()
        s["world_ready"] = self.world.parts_ready()
        s["guides_ready"] = self.guides.ready()
        s["library_ready"] = self.library.parts_ready()
        s["library_on"] = dict(self.library.want)
        s["extras_ready"] = self.extras.parts_ready()
        s["extras_on"] = dict(self.extras.want)
        s["shelf_ready"] = self.shelf.ready_books()
        s["shelf_on"] = list(self.shelf.want)
        s["passages"] = {k: {"passages": b["passages"], "done": b["done"],
                             "pct": round(100 * (b["next"] or 0) / b["total"]) if b["total"] else 0}
                         for k, b in self.shelf_passages.books().items()}
        return s

    def in_window(self, now=None):
        if not self.window:
            return True
        n = (now or datetime.now())
        t = (n.hour, n.minute)
        a, b = self.window
        return a <= t < b if a <= b else (t >= a or t < b)

    # ---- downloading -----------------------------------------------------------------------------------------------
    async def _download(self, url, dest, key, respect_window=False, headers=None):
        """Resumable download to dest (via dest.part). Returns True when complete, False if paused. headers: extra
        request headers (a source's polite User-Agent)."""
        import aiohttp
        part = dest + ".part"
        st = self.status.setdefault(key, {})
        have = os.path.getsize(part) if os.path.exists(part) else 0
        headers = {**(headers or {}), **({"Range": f"bytes={have}-"} if have else {})}
        timeout = aiohttp.ClientTimeout(total=None, sock_read=120)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            async with s.get(url, headers=headers, allow_redirects=True) as r:
                if r.status == 416:                    # nothing left to send: complete, if it is the size it should be
                    size = (r.headers.get("Content-Range") or "").rpartition("/")[2].strip()
                    if not size.isdigit() or int(size) == have:
                        os.replace(part, dest)
                        return True
                    os.remove(part)                    # it isn't that file (a newer one, or a damaged part): start over
                    raise RuntimeError(f"{url}: the part here ({have} bytes) isn't part of the {size}-byte file there")
                if r.status not in (200, 206):
                    raise RuntimeError(f"{url}: HTTP {r.status}")
                if r.status == 200 and have:           # server ignored the range: start over
                    have = 0
                total = (r.content_length or 0) + have
                st.update(total=total, done=have, url=str(r.url), state="downloading", _t0done=have)
                free = shutil.disk_usage(self.dir).free
                if total - have > free - 5e9:
                    st["state"] = f"not enough disk: needs {(total - have) / 1e9:.1f} GB, {free / 1e9:.1f} GB free"
                    self._save()
                    return False
                self._save()
                t0, last = time.time(), time.time()
                with open(part, "ab" if have else "wb") as f:
                    async for chunk in r.content.iter_chunked(1 << 20):
                        f.write(chunk)
                        have += len(chunk)
                        if time.time() - last > 15:
                            st.update(done=have, speed_mbps=round((have - st.get("_t0done", 0)) * 8 / 1e6 /
                                                                  max(time.time() - t0, 1), 1))
                            self._save()
                            last = time.time()
                            if respect_window and not self.in_window():
                                st["state"] = "paused until the download window"
                                self._save()
                                return False
                st["done"] = have
        if total and have < total:
            return False
        os.replace(part, dest)
        return True

    # ---- food -----------------------------------------------------------------------------------------------------
    def food_ready(self):
        st = self.status.get("food", {})
        return os.path.exists(self.food_path) and st.get("state") == "ready" and (st.get("version") or 1) >= FOOD_VERSION

    async def build_food(self):
        st = self.status.setdefault("food", {})
        # a food.db from before FNDDS: add the survey foods to it instead of downloading everything again
        add = os.path.exists(self.food_path) and st.get("state") == "ready" and (st.get("version") or 1) < FOOD_VERSION
        files = {k: FDC_FILES[k] for k in ("survey", "foundation")} if add else FDC_FILES
        st["state"] = "downloading"
        self._save()
        paths = {}
        for k, fn in files.items():
            dest = os.path.join(self.dir, fn)
            if not os.path.exists(dest):
                ok = await self._download(FDC + fn, dest, "food_dl")
                if not ok:
                    st["state"] = "download stopped"
                    self._save()
                    return False
            paths[k] = dest
        st["state"] = "building"
        self._save()
        if add:
            await asyncio.to_thread(self._add_to_food_db, paths)
        else:
            await asyncio.to_thread(self._build_food_db, paths)
        st["load"] = getattr(self, "load_report", {})
        counts = await asyncio.to_thread(self.food_counts)
        n = sum(v for k, v in counts.items() if k != "portions")
        st["counts"] = counts
        st["files"] = {k: os.path.getsize(p) for k, p in paths.items() if os.path.exists(p)}
        st.update(state="ready", foods=n, built=time.time(), version=FOOD_VERSION, source="USDA FoodData Central "
                  + ", ".join(f[:-4].split("_csv_")[-1] for f in FDC_FILES.values()))
        self._save()
        for p in paths.values():          # keep the database, drop the zips
            try:
                os.remove(p)
            except OSError:
                pass
        return True

    def _build_food_db(self, paths):
        tmp = self.food_path + ".build"
        if os.path.exists(tmp):
            os.remove(tmp)
        db = sqlite3.connect(tmp)
        db.executescript("""
            CREATE TABLE foods (fdc_id INTEGER PRIMARY KEY, kind TEXT, name TEXT, brand TEXT, upc TEXT,
              serving_g REAL, serving_text TEXT, kcal REAL, protein REAL, carbs REAL, fat REAL, fiber REAL,
              sugar REAL, sodium REAL);
            CREATE VIRTUAL TABLE foods_fts USING fts5(name, brand, content='foods', content_rowid='fdc_id',
              tokenize='porter unicode61');
            CREATE INDEX foods_upc ON foods(upc);""")
        self._portion_table(db)
        total = 0
        for kind, path in paths.items():
            total += self._load_zip(db, kind, path)
        db.execute("INSERT INTO foods_fts(rowid, name, brand) SELECT fdc_id, name, coalesce(brand, '') FROM foods")
        db.commit()
        db.close()
        os.replace(tmp, self.food_path)
        return total

    def food_counts(self):
        """Foods per kind, and how many have portion weights (to check a build)."""
        db = sqlite3.connect(self.food_path)
        try:
            out = {k: n for k, n in db.execute("SELECT kind, count(*) FROM foods GROUP BY kind")}
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='portions'").fetchone():
                out["portions"] = db.execute("SELECT count(*) FROM portions").fetchone()[0]
            return out
        finally:
            db.close()

    @staticmethod
    def _portion_table(db):
        db.execute("CREATE TABLE IF NOT EXISTS portions (fdc_id INTEGER, text TEXT, g REAL)")
        db.execute("CREATE INDEX IF NOT EXISTS portions_id ON portions(fdc_id)")

    def _add_to_food_db(self, paths):
        """Load more of FoodData Central into the existing food.db (copied, then swapped in)."""
        tmp = self.food_path + ".build"
        shutil.copyfile(self.food_path, tmp)
        db = sqlite3.connect(tmp)
        self._portion_table(db)
        total = 0
        for kind, path in paths.items():
            db.execute("DELETE FROM foods WHERE kind=?", (kind,))
            total += self._load_zip(db, kind, path)
        db.execute("INSERT INTO foods_fts(foods_fts) VALUES('rebuild')")
        db.commit()
        db.close()
        os.replace(tmp, self.food_path)
        return total

    @staticmethod
    def _rows(z, suffix):
        names = [n for n in z.namelist() if not n.startswith("__MACOSX")]
        base = lambda n: n.replace("\\", "/").rsplit("/", 1)[-1].lower()  # noqa: E731
        name = next((n for n in names if base(n) == suffix), None)
        if not name:
            return iter(())
        return csv.DictReader(io.TextIOWrapper(z.open(name), encoding="utf-8-sig", newline=""))

    def _load_zip(self, db, kind, path):
        with zipfile.ZipFile(path) as z:
            foods = {}
            for r in self._rows(z, "food.csv"):
                if _key(r.get("fdc_id")) and r.get("description"):
                    foods[_key(r["fdc_id"])] = {"name": r["description"], "kind": kind}
            if kind == "branded":
                for r in self._rows(z, "branded_food.csv"):
                    f = foods.get(_key(r.get("fdc_id")))
                    if f:
                        unit = (r.get("serving_size_unit") or "").lower()
                        size = _num(r.get("serving_size"))
                        f.update(brand=(r.get("brand_name") or r.get("brand_owner") or "").strip() or None,
                                 upc=(r.get("gtin_upc") or "").lstrip("0") or None,
                                 serving_g=size if unit in ("g", "grm", "ml", "mlt") else None,
                                 serving_text=(r.get("household_serving_fulltext") or "").strip() or None)
            portions = []
            if kind != "branded":
                for r in self._rows(z, "food_portion.csv"):
                    if _key(r.get("fdc_id")) not in foods:
                        continue
                    g = _num(r.get("gram_weight"))
                    text = (r.get("portion_description") or "").strip()
                    if not text or text.lower().startswith("quantity not specified"):
                        amt = _num(r.get("amount"))
                        text = " ".join(x for x in ((f"{amt:g}" if amt else ""), (r.get("modifier") or "").strip()) if x)
                    if g and text and not text.lower().startswith("quantity not specified") and not text.isdigit():
                        portions.append((int(_key(r["fdc_id"])), text[:80], g))
            by_id = {}                  # nutrient.csv: id -> column, through the SR number when the id isn't known
            for r in self._rows(z, "nutrient.csv"):
                nid, nbr = _key(r.get("id")), _key(r.get("nutrient_nbr") or r.get("number"))
                col = NUTRIENTS.get(nid) or NUTRIENT_NBR.get(nbr)
                if nid and col:
                    by_id[nid] = col
            seen_ids, cols = {}, None
            for r in self._rows(z, "food_nutrient.csv"):
                if cols is None:
                    cols = list(r.keys())[:6]
                f = foods.get(_key(r.get("fdc_id")))
                nid = _key(r.get("nutrient_id"))
                if len(seen_ids) < 12:
                    seen_ids[nid] = seen_ids.get(nid, 0) + 1
                col = NUTRIENTS.get(nid) or by_id.get(nid) or NUTRIENT_NBR.get(nid)    # FNDDS writes SR numbers
                if f is not None and col:
                    v = _num(r.get("amount") if r.get("amount") not in (None, "") else r.get("value"))
                    if v is not None:
                        f[col] = v
        n = 0
        rows = []
        for fid, f in foods.items():
            kcal = next((f[k] for k in ("kcal", "kcal_atwater", "kcal_atwater2") if f.get(k) is not None), None)   # 0 counts
            if kcal is None and f.get("protein") is None:
                continue
            rows.append((int(fid), kind, f["name"].strip(), f.get("brand"), f.get("upc"), f.get("serving_g"),
                         f.get("serving_text"), kcal, f.get("protein"), f.get("carbs"), f.get("fat"), f.get("fiber"),
                         f.get("sugar") if f.get("sugar") is not None else f.get("sugar_alt"), f.get("sodium")))
            if len(rows) >= 5000:
                db.executemany("INSERT OR REPLACE INTO foods VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                n += len(rows)
                rows = []
        if rows:
            db.executemany("INSERT OR REPLACE INTO foods VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            n += len(rows)
        load = getattr(self, "load_report", None)
        if load is None:
            load = self.load_report = {}
        load[kind] = {"in_file": len(foods), "kept": n, "portions": len(portions),
                      "nutrient_ids": sorted(seen_ids)[:12], "columns": cols, "mapped_by_number": len(by_id),
                      "files": [n for n in z.namelist() if n.lower().endswith(".csv")][:20]}
        if portions:
            ids = sorted({p[0] for p in portions})
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                db.execute(f"DELETE FROM portions WHERE fdc_id IN ({','.join('?' * len(chunk))})", chunk)
            db.executemany("INSERT INTO portions VALUES (?,?,?)", portions)
        db.commit()
        return n

    def _food_db(self):
        """Thread-local read-only connection to food.db, reopened automatically if the file is replaced."""
        import threading
        try:
            st = os.stat(self.food_path)
            sig = (st.st_mtime_ns, st.st_ino)
        except OSError:
            return None
        tls = self.__dict__.setdefault("_food_tls", threading.local())
        if getattr(tls, "db", None) is not None and getattr(tls, "sig", None) == sig:
            return tls.db
        if getattr(tls, "db", None) is not None:
            try:
                tls.db.close()
            except Exception:  # noqa: BLE001
                pass
        db = sqlite3.connect(f"file:{self.food_path}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        tls.db, tls.sig = db, sig
        tls.has_portions = bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='portions'").fetchone())
        return db

    def food(self, name, limit=3):
        """Best matches for a food name: brand words favour branded products, otherwise lab data comes first."""
        db = self._food_db()
        if db is None:
            return []
        words = [w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if w not in STOP and len(w) > 1]
        if not words:
            return []
        q = " ".join(f'"{w}"' for w in words)
        rows = db.execute("""SELECT f.*, bm25(foods_fts, 4.0, 2.0) AS score FROM foods_fts
                             JOIN foods f ON f.fdc_id = foods_fts.rowid WHERE foods_fts MATCH ?
                             ORDER BY score LIMIT 60""", (q,)).fetchall()
        if not rows:              # loosen: any of the words
            q = " OR ".join(f'"{w}"' for w in words)
            rows = db.execute("""SELECT f.*, bm25(foods_fts, 4.0, 2.0) AS score FROM foods_fts
                                 JOIN foods f ON f.fdc_id = foods_fts.rowid WHERE foods_fts MATCH ?
                                 ORDER BY score LIMIT 60""", (q,)).fetchall()
        # the 400,000 branded products crowd the top 60; lab and as-eaten foods always get their own look
        seen_ids = {r["fdc_id"] for r in rows}
        rows += [r for r in db.execute("""SELECT f.*, bm25(foods_fts, 4.0, 2.0) AS score FROM foods_fts
                                          JOIN foods f ON f.fdc_id = foods_fts.rowid WHERE foods_fts MATCH ?
                                          AND f.kind != 'branded' ORDER BY score LIMIT 30""",
                                      (" OR ".join(f'"{w}"' for w in words),)).fetchall()
                 if r["fdc_id"] not in seen_ids]
        out = []
        for r in rows:
            d = dict(r)
            text = f"{d['name']} {d.get('brand') or ''}".lower()
            hit = sum(1 for w in words if re.search(rf"\b{re.escape(w.rstrip('s') if len(w) > 3 else w)}", text))
            extra = len(re.findall(r"[a-z]+", d["name"].lower())) - hit
            brand_hit = bool(d.get("brand")) and any(w in (d["brand"] or "").lower() for w in words)
            generic = d["kind"] in ("foundation", "sr_legacy", "survey")
            head = re.findall(r"[a-z]+", d["name"].lower())[:1]          # USDA names lead with the food: "Oatmeal, ..."
            head_hit = generic and head and any(head[0].startswith(w.rstrip("s")) for w in words if len(w) > 2)
            d["rank"] = (hit * 3 + (4 if brand_hit else 0) + (2 if generic and not brand_hit else 0)
                         + (2.5 if head_hit else 0) + (0.5 if d["kind"] == "survey" else 0)
                         - (0.2 if generic else 0.4) * max(extra, 0)
                         - (0.5 if "raw" not in d["name"].lower() and generic and "raw" in (name or "").lower() else 0))
            out.append(d)
        # "protein in chicken breast" means it as eaten: a raw or dry row goes below a cooked one that matches as well,
        # unless raw or dry is asked (cycle 3: raw chicken 22.5 g came before roasted 31 g, dry beans before boiled)
        if not _RAW.search(name or ""):
            good = [d for d in out if d["kind"] != "branded"]
            top = max((d["rank"] for d in good), default=None)
            if top is not None and any(_COOKED.search(d["name"]) and d["rank"] >= top - 3 for d in good):
                for d in good:
                    if _RAW.search(d["name"]) and not _COOKED.search(d["name"]):
                        d["rank"] -= 3
        out.sort(key=lambda d: -d["rank"])
        seen, uniq = set(), []
        for d in out:                     # the same product is often listed more than once
            key = (d["name"].lower(), round(d.get("protein") or 0, 1), round(d.get("kcal") or 0))
            if key not in seen:
                seen.add(key)
                uniq.append(d)
        best = uniq[:limit]
        if best:
            has = getattr(self._food_tls, "has_portions", False)
            for d in best:
                d["portions"] = [{"text": t, "g": g} for t, g in db.execute(
                    "SELECT text, g FROM portions WHERE fdc_id=? ORDER BY g LIMIT 8", (d["fdc_id"],))] if has else []
        return [self._portion(d) for d in best]

    @staticmethod
    def _portion(d):
        res = {"name": d["name"].title() if d["name"].isupper() else d["name"], "brand": d.get("brand"),
               "source": {"branded": "label", "foundation": "USDA lab", "sr_legacy": "USDA lab",
                          "survey": "USDA as eaten"}.get(d["kind"], d["kind"]),
               "per_100g": {c: round(d[c], 1) for c in COLS if d.get(c) is not None}}
        if d.get("portions"):
            res["portions"] = d["portions"]
        if d.get("serving_g"):
            k = d["serving_g"] / 100
            res["serving"] = {"g": d["serving_g"], "text": d.get("serving_text"),
                              **{c: round(d[c] * k, 1) for c in COLS if d.get(c) is not None}}
        return res

    def _food_name_hits(self, words):
        """How many foods have every one of these words in their name or brand (0 when none)."""
        if not words:
            return 0
        db = self._food_db()
        if db is None:
            return 0
        try:
            q = " AND ".join(f'"{w}"' for w in words)
            return db.execute("SELECT COUNT(*) FROM (SELECT 1 FROM foods_fts WHERE foods_fts MATCH ? LIMIT 50)",
                              (q,)).fetchone()[0]
        except sqlite3.OperationalError:
            return 0

    def food_spans(self, question):
        """[(food words, amount, unit)] for each food a nutrition question names, found as the longest runs of its
        words (up to 5) that the food database's names hold. Words like "calories", "how much", "a cup of" split
        the runs; "or", "and", "vs" separate foods."""
        q = re.sub(r"\(.*?\)", " ", (question or "").lower().replace("’", "'"))
        q = re.sub(r"(?<=[a-z])'s\b", "", q)                    # "stouffer's" is indexed as "stouffer"
        q = re.sub(r"(\d)\s*(g|kg|oz|lbs?)\b", r"\1 \2", q)
        toks = re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", q)
        out, run = [], []

        def flush():
            i, start = 0, len(out)
            while i < len(run):
                found = None
                for n in range(min(5, len(run) - i), 0, -1):
                    words = [t for _, t in run[i:i + n] if len(t) > 1]
                    if words and self._food_name_hits(words):
                        found = (n, words)
                        break
                if found:
                    n, words = found
                    amt, unit = _qty_before(toks, run[i][0])
                    out.append((" ".join(words), amt, unit, None))
                    i += n
                else:
                    i += 1
            # "chipotle chicken burrito": the run names a dish the database doesn't have; its foods are only the
            # nearest, and the answer is told so
            whole = " ".join(t for _, t in run if len(t) > 1)
            extra = set(whole.split()) - set(out[-1][0].split()) if len(out) == start + 1 else set()
            if extra and not all(_COOKED.search(w) or _RAW.search(w) or w in _PLAIN_WORDS for w in extra):
                out[-1] = out[-1][:3] + (whole,)
            run.clear()

        for k, t in enumerate(toks):
            if t in _FOOD_SKIP or t in _NUM_WORDS or t in _MASS_G or t in _HOUSE_UNITS - {"breast", "breasts"} \
                    or re.fullmatch(r"\d+(?:\.\d+)?", t) or t in ("of", "and", "or", "with", "s"):
                flush()
                continue
            run.append((k, t))
        flush()
        seen, uniq = set(), []
        for sp in out:
            if sp[0] not in seen:
                seen.add(sp[0])
                uniq.append(sp)
        return uniq[:3]

    def food_lines(self, question, limit=2, extra=()):
        """Nutrition questions ("protein in 100 g of cooked chicken breast", "calories in two eggs", "which has more
        protein, chicken or eggs?"): for each food named, the best USDA FoodData matches per 100 g, per label serving
        and per common portion, and the amount asked worked out when there is one. Cooked rows come before raw ones
        unless raw or dry is asked. Nothing for questions about what the person ate (0.75.0)."""
        meal = any(isinstance(e, tuple) and e[0] == "meal" for e in extra or ())
        if not self.food_ready() or not (nutrition_q(question) or meal):
            return []
        try:
            spans = []
            for c in nutrition_clauses(question):
                spans += [sp for sp in self.food_spans(c) if sp[0] not in {x[0] for x in spans}]
        except Exception as e:  # noqa: BLE001
            log.warning("food spans: %s", e)
            return []
        # a second hop: what the pantry says "the lasagna in my freezer" is (Stouffer's Meat Lovers Lasagna), given
        # by the brain; it replaces the bare word it names, keeping the amount asked (0.75.2)
        add = []
        for name in extra or ():
            also = isinstance(name, tuple)      # ("+" or "meal", food): added after, never replacing
            name = name[1] if also else name
            low = re.sub(r"[^a-z0-9 ]+", " ", re.sub(r"(?<=[a-z])'s\b", "", name.lower())).strip()
            try:
                found = [n for n in self.food(low, limit=2)
                         if _covers(n, [w for w in low.split() if len(w) > 2][-3:])]
            except Exception:  # noqa: BLE001
                found = []
            if not found:
                continue                   # the pantry's name isn't in USDA: keep the question's own food
            if also:
                if low not in {x[0] for x in spans + add} and not any(low.startswith(x[0]) or x[0].startswith(low)
                                                                     for x in add):
                    add.append((low, None, None, None))
                continue
            hit = [sp for sp in spans if any(w in low for w in sp[0].split() if len(w) > 2)]
            amt, unit = (hit[0][1], hit[0][2]) if hit else (None, None)
            spans = [sp for sp in spans if sp not in hit]
            spans.insert(0, (low, amt, unit, None))
        per_food = limit if len(spans) == 1 and not add else 1
        spans = spans + add[:4]
        if not spans:
            return []
        out = []
        for name, amt, unit, whole in spans:
            try:
                hits = self.food(name, limit=4)
            except Exception as e:  # noqa: BLE001
                log.warning("food lookup: %s", e)
                continue
            words = [w for w in re.findall(r"[a-z0-9]+", name) if len(w) > 1]
            hits = [n for n in hits if _covers(n, words)]       # no other food passed off as this one
            # the food itself before a dish named after it: "lentils" -> Lentils before Lentil soup (0.75.2)
            stems = [w.rstrip("s") for w in words if not w.isdigit()]
            def _shape(n):
                first = n["name"].split(",")[0].lower()
                return 0 if len(first.split()) <= len(stems) and all(
                    re.search(rf"\b{re.escape(w)}(?:s|es)?\b", first) for w in stems) else 1
            hits.sort(key=lambda n: (bool(n.get("brand")) or n.get("source") == "label",
                                     _shape(n)))
            if not hits:
                out.append(f"- {whole or name}: no USDA entry found")
                continue
            if whole:
                out.append(f"- {whole}: no USDA entry for this dish; the lines below are only for {name}, the nearest "
                           f"food in it")
            for n in hits[:per_food]:
                src = n["source"] + (f", {n['brand']}" if n.get("brand") else "")
                parts = [f"per 100 g: {_nut_text(n['per_100g'])}"]
                asked = _asked_amount(n, amt, unit)
                if asked:
                    parts.insert(0, asked)
                sv = n.get("serving") or {}
                if sv.get("g"):
                    parts.append(f"per label serving ({sv.get('text') or ''} {sv['g']:g} g".replace("( ", "(")
                                 + f"): {_nut_text(sv)}")
                for x in (n.get("portions") or [])[:3]:
                    k = (x.get("g") or 0) / 100
                    if k:
                        parts.append(f"{x['text']} ({x['g']:g} g): "
                                     + _nut_text({c: round(v * k, 1) for c, v in n["per_100g"].items()}))
                rw = None if _COOKED.search(n["name"]) else _RAW.search(n["name"])   # "mature seeds, cooked"
                state = f" ({'dry' if rw and rw.group(0).lower() in ('dry', 'dried', 'mature seeds') else 'raw'} weight)" \
                    if rw else " (cooked weight)" if _COOKED.search(n["name"]) else ""
                line = f"- {n['name']}{state} [{src}]: " + "; ".join(parts)
                if line not in out:
                    out.append(line)
        return out

    def by_upc(self, upc):
        if not os.path.exists(self.food_path):
            return None
        db = sqlite3.connect(self.food_path)
        db.row_factory = sqlite3.Row
        try:
            r = db.execute("SELECT * FROM foods WHERE upc=?", ((upc or "").lstrip("0"),)).fetchone()
        finally:
            db.close()
        return self._portion(dict(r)) if r else None

    # ---- Wikipedia --------------------------------------------------------------------------------------------------
    def _zim_files(self):
        return sorted(f for f in os.listdir(self.dir) if f.startswith(WIKI_FLAVOUR) and f.endswith(".zim"))

    def _open_wiki(self):
        files = self._zim_files()
        if not files:
            return
        try:
            from libzim.reader import Archive
            self.archive = Archive(os.path.join(self.dir, files[-1]))
            self.wiki_date = re.search(r"(\d{4}-\d{2})", files[-1]).group(1)
            self.status.setdefault("wiki", {}).update(state="ready", file=files[-1])
        except Exception as e:  # noqa: BLE001
            log.warning("wikipedia not opened: %s", e)
            self.archive = None

    async def latest_wiki_url(self):
        import aiohttp
        async with aiohttp.ClientSession() as s:
            async with s.get(KIWIX_DIR) as r:
                page = await r.text()
        names = sorted(set(re.findall(rf'({WIKI_FLAVOUR}_\d{{4}}-\d{{2}}\.zim)"', page)))
        if not names:
            raise RuntimeError("no Wikipedia file found on the Kiwix server")
        return KIWIX_DIR + names[-1], names[-1]

    async def get_wiki(self, force_window=False):
        st = self.status.setdefault("wiki", {})
        url, name = (st["url_planned"], st["name"]) if st.get("url_planned") else await self.latest_wiki_url()
        st.update(url_planned=url, name=name)
        dest = os.path.join(self.dir, name)
        if os.path.exists(dest):
            self._open_wiki()
            return True
        ok = await self._download(url, dest, "wiki", respect_window=not force_window)
        if ok:
            for old in self._zim_files():
                if old != name:
                    os.remove(os.path.join(self.dir, old))
            self._open_wiki()
            st.update(state="ready", finished=time.time())
            self._save()
        return ok

    def search(self, query, limit=3, fulltext=True):
        """Articles for a query: a title match first, then the full-text index. fulltext=False: titles only, as the
        search ran before 0.58.0 (for the wiki bench's "old" variant)."""
        if not self.archive:
            return []
        from libzim.search import Query, Searcher
        from libzim.suggestion import SuggestionSearcher
        paths = []
        try:
            sug = SuggestionSearcher(self.archive).suggest(query)
            paths += list(sug.get_results(0, 2))
        except Exception:  # noqa: BLE001
            pass
        try:
            if fulltext:
                res = Searcher(self.archive).search(Query().set_query(query))
                paths += [_zpath(r) for r in res.get_results(0, limit + 2)]
        except Exception:  # noqa: BLE001
            pass
        out, seen = [], set()
        for p in paths:
            try:
                e = self.archive.get_entry_by_path(_zpath(p))
                if e.is_redirect:
                    e = e.get_redirect_entry()
                if e.path in seen:
                    continue
                seen.add(e.path)
                out.append(self._read_entry(e))
            except Exception:  # noqa: BLE001
                continue
            if len(out) >= limit:
                break
        return out

    def _read_entry(self, e):
        """Decode a ZIM entry's HTML, cached by (archive, path) to avoid re-decompressing repeated pages."""
        cache = self.__dict__.setdefault("_art_cache", OrderedDict())
        lock = self.__dict__.setdefault("_art_lock", threading.Lock())
        key = (id(self.archive), e.path)
        with lock:
            hit = cache.get(key)
            if hit is not None:
                cache.move_to_end(key)
                return dict(hit)
        art = {"title": e.title, "path": e.path, "text": self._text(bytes(e.get_item().content))}
        with lock:
            cache[key] = art
            cache.move_to_end(key)
            while len(cache) > 64:
                cache.popitem(last=False)
        return dict(art)

    def ranked(self, query, limit=10, fulltext=True):
        """search()'s order (title matches first, then the full-text index) as [{title, path}], without reading any
        article: mixed search ranks titles first and opens only the ones it keeps (0.58.0)."""
        if not self.archive or not query:
            return []
        from libzim.search import Query, Searcher
        from libzim.suggestion import SuggestionSearcher
        paths = []
        try:
            paths += list(SuggestionSearcher(self.archive).suggest(query).get_results(0, 2))
        except Exception:  # noqa: BLE001
            pass
        try:
            if fulltext:
                paths += [_zpath(r) for r in
                          Searcher(self.archive).search(Query().set_query(query)).get_results(0, limit + 2)]
        except Exception:  # noqa: BLE001
            pass
        out, seen = [], set()
        for p in paths:
            try:
                e = self.archive.get_entry_by_path(_zpath(p))
                if e.is_redirect:
                    e = e.get_redirect_entry()
            except Exception:  # noqa: BLE001
                continue
            if e.path in seen:
                continue
            seen.add(e.path)
            out.append({"title": e.title, "path": e.path})
            if len(out) >= limit:
                break
        return out

    def open_path(self, path):
        """The article at this ZIM path, or None."""
        try:
            e = self.archive.get_entry_by_path(path)
            if e.is_redirect:
                e = e.get_redirect_entry()
            return self._read_entry(e)
        except Exception:  # noqa: BLE001
            return None

    def _exact_title(self, t):
        """(article, listed): the article with exactly this title, following a redirect; listed when the title is a
        list of other pages."""
        for cand in dict.fromkeys([t, t[0].upper() + t[1:], t.replace(" ", "_"), (t[0].upper() + t[1:]).replace(" ", "_")]):
            try:
                e = self.archive.get_entry_by_path(cand)
            except Exception:  # noqa: BLE001
                try:
                    e = self.archive.get_entry_by_title(cand)
                except Exception:  # noqa: BLE001
                    continue
            try:
                if e.is_redirect:
                    e = e.get_redirect_entry()
                art = self._read_entry(e)
                text = art["text"]
            except Exception:  # noqa: BLE001
                continue
            if text and not re.search(r"\bmay (?:also )?refer to\b", text[0][:300], re.I):
                return art, False
            return None, True              # a list of other pages
        return None, False

    def by_title(self, title, hint=()):
        """The article with exactly this title, following a redirect, else the best title search hit: a guess of
        "Laika" means the dog's article, not "Laika, LLC" that the title suggestions put first (0.57.2).
        hint: the question's words. A title that is a list of other pages ("Mercury") tries "Mercury (planet)" with
        each of them before the search, which found the same list and dropped the guess (0.63.0)."""
        if not self.archive or not title:
            return []
        t = title.strip()
        art, listed = self._exact_title(t)
        if art:
            return [art]
        if listed and "(" not in t:
            T = t[0].upper() + t[1:]
            for h in list(dict.fromkeys(w.lower() for w in hint if isinstance(w, str) and len(w) > 2))[:6]:
                for w in dict.fromkeys([h, h[:-1] if h.endswith("s") and len(h) > 4 else h]):
                    if w in t.lower():
                        continue
                    art, _ = self._exact_title(f"{T} ({w})")
                    if art:
                        return [art]
        return self.search(t, limit=1)

    def is_place(self, word):
        """A country, region or sizeable city by GeoNames: the typo repair leaves these as they are."""
        geo = getattr(self.world, "geo", None)
        return bool(geo is not None and geo.known(word))

    def named_titles(self, question):
        """Articles the question names outright ("how tall is the Empire State Building?"): runs of Capitalized words
        (two or more, or one past the sentence's first word) that are exact article titles. Then there's nothing to
        guess, and the model call that guesses titles is skipped (0.75.12: up to 8 s typed, 2.5 s by voice)."""
        if not self.archive or not question:
            return []
        q = re.sub(r"^\W*\w+", lambda m: m.group(0).lower(), question.strip())   # the first word is capitalized anyway
        runs = re.findall(r"\b(?:[A-Z][\w'’.-]*|of|the|and|de|la|von)(?:\s+(?:[A-Z][\w'’.-]*|of|the|and|de|la|von))*", q)
        out = []
        for r in runs:
            r = re.sub(r"^(?:(?:of|the|and|de|la|von)\s+)+|(?:\s+(?:of|the|and|de|la|von))+$", "", r).strip(" .")
            if not r or not r[0].isupper() or len(r) < 3:
                continue
            for cand in dict.fromkeys([r.replace(" ", "_"), r]):
                try:
                    self.archive.get_entry_by_path(cand)
                    out.append(r)
                    break
                except Exception:  # noqa: BLE001
                    continue
        return list(dict.fromkeys(out))[:3]

    def has_title(self, word):
        """Is there an article with exactly this title ("Phaistos", "Andorra", "Channel")? Asked by the typo repair
        for every unknown name, so it's a direct lookup (no search) and remembered."""
        if not self.archive or not word:
            return False
        memo = self.__dict__.setdefault("_titles", {})
        w = word.strip()
        if w in memo:
            return memo[w]
        ok = False
        for p in {w, w.capitalize(), "A/" + w, "A/" + w.capitalize()}:
            try:
                self.archive.get_entry_by_path(p)
                ok = True
                break
            except Exception:  # noqa: BLE001
                continue
        if len(memo) > 5000:
            memo.clear()
        memo[w] = ok
        return ok

    def article(self, title):
        """The ZIM article with this title (txtai's ids are article titles), or None."""
        if not self.archive or not title:
            return None
        cands = [title.replace(" ", "_"), title, "A/" + title.replace(" ", "_")]
        for p in cands:
            try:
                e = self.archive.get_entry_by_path(p)
                if e.is_redirect:
                    e = e.get_redirect_entry()
                return self._read_entry(e)
            except Exception:  # noqa: BLE001
                continue
        for a in self.search(title, limit=2):
            if a["title"].lower() == title.lower():
                return a
        return None

    # ---- by meaning ------------------------------------------------------------------------------------------------
    def _sense_paths(self):
        return os.path.join(self.sense_dir, "index"), os.path.join(self.sense_dir, "e5-base")

    def sense_files_ready(self):
        idx, mdl = self._sense_paths()
        return all(os.path.exists(os.path.join(idx, f)) for f in SENSE_INDEX_FILES) and \
            all(os.path.exists(os.path.join(mdl, f)) for f in SENSE_MODEL_FILES)

    def _open_sense(self):
        if not self.sense_files_ready():
            return
        try:
            from .wikisense import WikiSense
            self.sense = WikiSense(*self._sense_paths())
            self.status.setdefault("wiki_sense", {}).update(state="ready")
        except Exception as e:  # noqa: BLE001
            log.warning("wikipedia by meaning not opened: %s", e)
            self.sense = None
            self.status.setdefault("wiki_sense", {}).update(state="error", error=str(e)[:200])

    async def get_sense(self, force_window=False):
        """Download the meaning index and its model, file by file (each resumable)."""
        idx, mdl = self._sense_paths()
        os.makedirs(idx, exist_ok=True)
        os.makedirs(mdl, exist_ok=True)
        for base, folder, files in ((SENSE_MODEL, mdl, SENSE_MODEL_FILES), (SENSE_INDEX, idx, SENSE_INDEX_FILES)):
            for name in files:
                dest = os.path.join(folder, name)
                if os.path.exists(dest):
                    continue
                st = self.status.setdefault("wiki_sense", {})
                st["file"] = name
                if not await self._download(base + name, dest, "wiki_sense", respect_window=not force_window):
                    return False
        self._open_sense()
        if self.sense:
            self.status["wiki_sense"].update(state="ready", finished=time.time())
            self._save()
        return self.sense is not None

    # ---- reranker (0.59.0) ------------------------------------------------------------------------------------------
    def _ranker_dir(self):
        return os.path.join(self.dir, "rerank")

    def ranker_files_ready(self):
        return all(os.path.exists(os.path.join(self._ranker_dir(), f)) for f in RERANK_FILES)

    def _open_ranker(self):
        if not self.ranker_files_ready():
            return
        try:
            from .rerank import CrossEncoder
            self.ranker = CrossEncoder(self._ranker_dir())
            self.status.setdefault("wiki_rerank", {}).update(state="ready")
        except Exception as e:  # noqa: BLE001
            log.warning("wikipedia reranker: %s", e)
            self.ranker = None
            self.status.setdefault("wiki_rerank", {}).update(state="error", error=str(e)[:200])

    def warm(self):
        """Read the models' weights in now: half a gigabyte from the disk, which the first question used to wait for."""
        try:
            from .wikisense import read_ahead
            if self.ranker is not None:
                read_ahead(self.ranker.path)
                self.ranker.scores("warm", ["up"])
            if self.sense is not None:
                read_ahead(self.sense.encoder.path)
                self.sense.encoder.embed(self.sense.prefix + "warm")
        except Exception as e:  # noqa: BLE001 - the first question reads them then
            log.info("models not read in ahead: %s", e)

    async def get_ranker(self, force_window=False):
        """Download the cross-encoder (config, vocabulary, weights; each resumable)."""
        d = self._ranker_dir()
        os.makedirs(d, exist_ok=True)
        for name in RERANK_FILES:
            dest = os.path.join(d, name)
            if os.path.exists(dest):
                continue
            self.status.setdefault("wiki_rerank", {})["file"] = name
            if not await self._download(RERANK_MODEL + name, dest, "wiki_rerank", respect_window=not force_window):
                return False
        self._open_ranker()
        if self.ranker:
            self.status["wiki_rerank"].update(state="ready", finished=time.time())
            self._save()
        return self.ranker is not None

    # ---- word rarity for BM25F (0.64.0) -----------------------------------------------------------------------------
    def _df_path(self):
        return os.path.join(self.sense_dir, "df.sqlite")

    def df_ready(self):
        return os.path.exists(self._df_path())

    def _count_df(self, step=4, block=2000, cap=1_500_000):
        """In how many article intros each word appears, from every step-th block of the meaning index's rows (a
        quarter of English Wikipedia's articles is plenty for word rarity). Words seen once are dropped whenever the
        count grows past cap, and from the file: a word that rare gets the highest IDF anyway."""
        from collections import Counter
        db = sqlite3.connect(f"file:{os.path.join(self._sense_paths()[0], 'documents')}?mode=ro", uri=True)
        st = self.status.setdefault("wiki_df", {})
        try:
            lo, hi = db.execute("SELECT min(indexid), max(indexid) FROM sections").fetchone()
            counts, docs, start = Counter(), 0, lo or 0
            while hi is not None and start <= hi:
                for (text,) in db.execute("SELECT text FROM sections WHERE indexid >= ? AND indexid < ?",
                                          (start, start + block)):
                    if text:
                        counts.update(set(TOKEN.findall(text.lower())))
                        docs += 1
                start += block * step
                if len(counts) > cap:
                    counts = Counter({k: v for k, v in counts.items() if v > 1})
                st.update(state="counting", docs=docs, percent=round(100 * (start - lo) / max(1, hi - lo + 1), 1))
                time.sleep(0.002)          # let the answers in between
        finally:
            db.close()
        tmp = self._df_path() + ".tmp"
        if os.path.exists(tmp):
            os.remove(tmp)
        out = sqlite3.connect(tmp)
        out.execute("CREATE TABLE df (term TEXT PRIMARY KEY, n INTEGER) WITHOUT ROWID")
        out.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v INTEGER)")
        out.executemany("INSERT INTO df VALUES (?, ?)", ((k, v) for k, v in counts.items() if v > 1))
        out.execute("INSERT INTO meta VALUES ('docs', ?)", (docs,))
        out.commit()
        out.close()
        os.replace(tmp, self._df_path())
        self._idf_cache = {}
        return docs, sum(1 for v in counts.values() if v > 1)

    async def build_df(self):
        if not self.sense_files_ready():
            self.status.setdefault("wiki_df", {}).update(state="needs the meaning index")
            self._save()
            return False
        docs, terms = await asyncio.to_thread(self._count_df)
        self.status.setdefault("wiki_df", {}).update(state="ready", docs=docs, terms=terms, finished=time.time())
        self._save()
        return True

    def idf(self, words):
        """Each word's IDF, log((N - df + 0.5) / (df + 0.5) + 1), from the counts build_df made; a word not counted
        is as rare as can be (df 1). Without the counts every word is 1, so BM25F still runs, without rarity."""
        words = set(words)
        if not self.df_ready():
            return {w: 1.0 for w in words}
        need = [w for w in words if w not in self._idf_cache]
        if need:
            import math
            try:
                db = sqlite3.connect(f"file:{self._df_path()}?mode=ro", uri=True)
                try:
                    docs = (db.execute("SELECT v FROM meta WHERE k = 'docs'").fetchone() or (1,))[0]
                    got = dict(db.execute(f"SELECT term, n FROM df WHERE term IN ({','.join('?' * len(need))})",
                                          need).fetchall())
                finally:
                    db.close()
            except sqlite3.Error as e:
                log.warning("wikipedia word counts: %s", e)
                return {w: 1.0 for w in words}
            for w in need:
                n = got.get(w, 1)
                self._idf_cache[w] = math.log((docs - n + 0.5) / (n + 0.5) + 1)
        return {w: self._idf_cache[w] for w in words}

    def rerank(self, question, pool, trace=None):
        """The pool's best RERANK_TOP passages in the cross-encoder's order, then the rest as they were. Its score
        replaces word counts and superlative rules for the order; a NARROWER mark stays on a passage as a hint."""
        top, rest = pool[:RERANK_TOP], pool[RERANK_TOP:]
        try:
            sc = self.ranker.scores(question, [f"{p['title']}. {p['text']}" for _, _, p in top])
        except Exception as e:  # noqa: BLE001 - the word order still answers
            log.warning("wikipedia rerank: %s", e)
            return pool
        if trace is not None:
            for (_, _, p), v in zip(top, sc):
                for t in trace:
                    if t["title"] == p["title"] and "dropped" not in t:
                        t["rerank"] = round(v, 3)
        order = sorted(range(len(top)), key=lambda i: -sc[i])
        return [top[i] for i in order] + rest

    def by_meaning(self, question, k=5, floor=SENSE_MIN, **kw):
        """Articles whose first paragraph is closest in meaning to the question: [{title, text, score}]."""
        if not self.sense:
            return []
        try:
            return [h for h in self.sense.search(question, k=k, **kw) if h["score"] >= floor]
        except Exception as e:  # noqa: BLE001
            log.warning("wikipedia by meaning failed: %s", e)
            return []

    _RE_SCRIPT_STYLE = re.compile(
        r"<(?:[sS][cC][rR][iI][pP][tT]|[sS][tT][yY][lL][eE])[^>]*>.*?</(?:[sS][cC][rR][iI][pP][tT]|[sS][tT][yY][lL][eE])>",
        re.S,
    )
    _RE_SUP = re.compile(r"<[sS][uU][pP][^>]*>.*?</[sS][uU][pP]>", re.S)
    _RE_INFOBOX = re.compile(
        r'<[tT][aA][bB][lL][eE][^>]*[cC][lL][aA][sS][sS]="[^"]*\b[iI][nN][fF][oO][bB][oO][xX]\b[^"]*"[^>]*>(.*?)</[tT][aA][bB][lL][eE]>',
        re.S,
    )
    _RE_TABLE = re.compile(r"<[tT][aA][bB][lL][eE][^>]*>.*?</[tT][aA][bB][lL][eE]>", re.S)
    _RE_PARA = re.compile(r"<[pP][^>]*>(.*?)</[pP]>", re.S)
    _RE_TAG = re.compile(r"<[^>]+>")
    _RE_BR_LI = re.compile(r"<[bB][rR]\s*/?>|</[lL][iI]>")
    _RE_REF_SPACE = re.compile(r"\s*\[\d+\]|\s+(?=[,;.)])")
    _RE_TR = re.compile(r"<[tT][rR][^>]*>(.*?)</[tT][rR]>", re.S)
    _RE_TH = re.compile(r"<[tT][hH][^>]*>(.*?)</[tT][hH]>", re.S)
    _RE_TD = re.compile(r"<[tT][dD][^>]*>(.*?)</[tT][dD]>", re.S)
    _RE_IPA_PAREN = re.compile(
        r"\s*\([^()]{0,45}(?:/(?=[^/\d]*[a-zˈˌɑæɛɪɔʊʌəʃʒθðŋ])[^/\d]{2,60}/|ⓘ|\blisten\b)[^()]{0,45}\)",
        re.I,
    )
    _RE_EMPTY_PAREN = re.compile(r"\s*\([;,\s]*\)")

    @staticmethod
    def _text(raw):
        h = raw.decode("utf-8", "replace")
        if "<script" in h or "<style" in h or "<SCRIPT" in h or "<STYLE" in h:
            h = Knowledge._RE_SCRIPT_STYLE.sub(" ", h)
        box = Knowledge._infobox(h) if ("infobox" in h or "Infobox" in h or "INFOBOX" in h) else ""
        if "<table" in h or "<TABLE" in h:
            h = Knowledge._RE_TABLE.sub(" ", h)
        txt = []
        for m in Knowledge._RE_PARA.finditer(h):
            p = m.group(1)
            if "<" in p:
                if "<sup" in p or "<SUP" in p:
                    p = Knowledge._RE_SUP.sub(" ", p)
                if "<" in p:
                    p = Knowledge._RE_TAG.sub("", p)
            if "&" in p:
                p = html.unescape(p)
            if "(" in p and ("/" in p or "ⓘ" in p or "listen" in p or "Listen" in p):
                p = Knowledge._RE_IPA_PAREN.sub("", p)
                p = Knowledge._RE_EMPTY_PAREN.sub("", p)
            t = " ".join(p.split())
            if len(t) > 40:
                txt.append(t)
                if len(txt) >= 85:        # _focus reads at most depth=80 paragraphs
                    break
        # the infobox goes after the intro, so the article still starts with its own first sentence
        return txt[:1] + [box] + txt[1:] if box and txt else txt

    @staticmethod
    def _infobox(h):
        """The article's infobox as one paragraph of "Label: value." sentences. It holds the numbers an intro often
        leaves out (Iceland's population, a mountain's elevation, when a university was established) and used to be
        thrown away with the other tables (0.53.9)."""
        m = Knowledge._RE_INFOBOX.search(h)
        if not m:
            return ""

        def clean(x):
            if "<sup" in x or "<SUP" in x:
                x = Knowledge._RE_SUP.sub(" ", x)
            x = Knowledge._RE_BR_LI.sub("; ", x)
            if "<" in x:
                x = Knowledge._RE_TAG.sub(" ", x)
            if "&" in x:
                x = html.unescape(x)
            x = " ".join(x.split()).strip(" ;\u2022\xa0")
            return Knowledge._RE_REF_SPACE.sub("", x)
        out, group = [], ""
        for rm in Knowledge._RE_TR.finditer(m.group(1)):
            row = rm.group(1)
            th = Knowledge._RE_TH.search(row)
            td = Knowledge._RE_TD.search(row)
            label = clean(th.group(1)) if th else ""
            if th and not td:
                group = label                                   # "Population", then "• 2025 estimate" under it
                continue
            if not td or not label:
                continue
            value = clean(td.group(1))
            if not value:
                continue
            bullet = th and html.unescape(Knowledge._RE_TAG.sub("", th.group(1))).strip(" \xa0").startswith("\u2022")
            if bullet and group:
                label = f"{group}, {label}"
            elif not bullet:
                group = label
            out.append(f"{label[:60]}: {value[:150].rstrip('.')}.")
            if len(out) >= 30:
                break
        return " ".join(out)

    def passages(self, question, n=2, chars=700, personal_ok=False, guesses=(), hyde=None, fusion=None,
                 fusion_weight=None, fulltext=True, trace=None, rerank=None, spell=None, bm25=None, named=False):
        """The best paragraphs for a general question: each article's intro, plus its paragraph that shares the most
        words with the question. If the first search finds nothing on topic, shorter search words are tried (the
        longest run of plain words, then the rarest single words). personal_ok: for a search a model words itself.
        guesses: article titles the model thinks answer it ("Valentina Tereshkova"), opened by name and kept only
        when they hold the question's words, so a guess is checked, never taken on trust (0.57.0).
        hyde: a made-up one-sentence answer from the model; meaning search is run again with it, and what that finds
        must share the question's words like a word-search hit (0.58.0).
        fusion: merge the searches by rank before reading (None: the knowledge_wiki_fusion option) (0.58.0).
        rerank: order the passages with the cross-encoder (None: the knowledge_wiki_rerank option, when its model is in)
        (0.59.0).
        spell: a question word close to a word in a guessed title ("Napolean", guessed "Napoleon Bonaparte") counts as
        that word, so a misspelling can't make the right page fail the word check (None: knowledge_wiki_spell) (0.60.0).
        bm25: order the pages by BM25F with words weighted by how rare they are (None: knowledge_wiki_bm25f); each
        trace entry then holds the raw features ("f") so the weights can be fitted from a bench run (0.64.0).
        trace: a list that gets one entry per page looked at: where it came from, whether the word check let it in,
        its cover, its superlative fit and whether it was shown (0.58.1, for the wiki bench and /api/knowledge/search)."""
        if not self.archive or (not personal_ok and about_user(question)):
            return []
        if personal_ok == "framed" and about_user(question):
            # knowledge_wiki_personal (0.60.0): search what's asked, not "I've always wondered"; a question whose asking
            # part is about the user's own things ("where did I leave my keys?") gets no Wikipedia
            question, own = core_question(question)
            if own:
                return []
        terms = {w for w in re.findall(r"[a-z0-9]+", (question or "").lower()) if w not in STOP and len(w) > 2}
        if not terms:
            return []
        out, seen = [], set()
        # numbers and ordinals ("13th", "1979") pin the article down: worth more than a common word (0.53.7)
        exact = {t for t in terms if re.search(r"\d", t)}
        phrases, when = _phrases(question), bool(WHEN_Q.search(question or ""))
        dates = date_fields(question)
        subject = subject_name(question) if dates else None
        number = bool(HOW_MUCH_Q.search(question or ""))
        sup = superlative(question)
        tail = sup_tail(question) if sup else []
        verb = _tail_verb(question) if tail else None
        qwords = set(re.findall(r"[a-z0-9]+", (question or "").lower()))
        # the names the question gives ("Baghdad", "Lyon"), not its first word (0.63.0)
        names = {w.lower() for w in re.findall(r"[A-Za-z][\w'-]*", question or "")[1:] if w[0].isupper()} & terms
        event = event_clause(question)
        ev_terms = {w for w in re.findall(r"[a-z0-9]+", (event or "").lower()) if w not in STOP and len(w) > 2}
        # two letters is a whole title: "K2", "Io", "Ur" (0.62.0; they were thrown away)
        guesses = [g.strip() for g in (guesses or []) if isinstance(g, str) and 1 < len(g.strip()) < 80][:3]
        if guesses:
            n = max(n, 3)
        spell = self.wiki_spell if spell is None else spell
        mended = spell_from_titles(question, guesses) if spell and guesses else {}
        if mended:
            terms = {mended.get(t, t) for t in terms}
            qwords |= set(mended.values())
            question = re.sub(r"[A-Za-z]+", lambda m: _keep_case(m.group(0), mended.get(m.group(0).lower())),
                              question)
            if trace is not None:
                trace.append({"title": "(spelling)", "src": "spell", "dropped": ", ".join(
                    f"{a} -> {b}" for a, b in mended.items())})

        bm25 = self.wiki_bm25f if bm25 is None else bm25
        idf, wts = None, None
        if bm25:
            idf = self.idf(terms | ev_terms | {w for ph in phrases for w in ph.split()})
            mean = sum(idf[t] for t in terms) / len(terms)
            wts = {t: v / mean for t, v in idf.items()}       # rarity on the scale of the old counts (about 1 each)
        fusion = self.fusion if fusion is None else fusion
        ft = {} if fulltext else {"fulltext": False}       # passed only for the bench's "old" variant
        fusion_weight = self.fusion_weight if fusion_weight is None else fusion_weight
        hyde = hyde if isinstance(hyde, str) and 8 < len(hyde.strip()) < 600 else None

        def drop(art, src, why):
            if trace is not None:
                trace.append({"title": art["title"], "src": src, "dropped": why})

        thin = set()            # pages dropped on their intro alone: a guess of the same page looks at all of it
        bonused = set()         # pages found before the guess named them, given the guess's bonus once

        hint = sorted(terms - names, key=lambda w: -len(w))        # "Mercury" -> "Mercury (planet)" (0.63.0)

        def take(arts, pool, deep=False, bonus=0, src=""):
            for art in arts:
                key = art.get("path") or art["title"]
                if key in thin and "guess" in src:
                    seen.discard(key)
                    thin.discard(key)
                    if trace is not None:
                        trace[:] = [t for t in trace if t["title"] != art["title"]]
                if key in seen:
                    # a page the name search found first and the model then guessed keeps the guess's bonus: "What
                    # year was the University of Bologna founded?" read the university's page by name, lost the bonus,
                    # and fell to fourth behind pages that only mention Bologna (0.63.4)
                    if bonus and "guess" in src and key not in bonused:
                        bonused.add(key)
                        for i, (c, k, q) in enumerate(pool):
                            if q["title"] == art["title"]:
                                pool[i] = (c + bonus, k, dict(q, guessed=True))
                                if trace is not None:
                                    for t in trace:
                                        if t["title"] == art["title"] and "cover" in t:
                                            t["cover"] += bonus
                                break
                    if trace is not None:
                        for t in trace:
                            if t["title"] == art["title"] and src and src not in t["src"]:
                                t["src"] += "+" + src
                    continue
                seen.add(key)
                paras = art["text"]
                if not paras or "(disambiguation)" in art["title"].lower() or \
                        re.search(r"\bmay (?:also )?refer to\b", paras[0][:300], re.I):
                    drop(art, src, "a list of other pages")
                    continue                               # a list of other articles, not an answer
                if NOT_ARTICLE.match(art["title"]):
                    drop(art, src, "not an article")       # "Portal:Africa/Featured article/9" (0.58.2)
                    continue
                title_terms = set(re.findall(r"[a-z0-9]+", art["title"].lower()))
                guessed = "guess" in src
                # a page the model named is checked against all of it: "Time management" names Eisenhower's
                # matrix in a later section, not in its intro (0.58.2)
                body = " ".join(paras if guessed else paras[:3]).lower()
                score = art.get("score")
                if score is not None:                      # found by meaning: one shared word, or a very close match
                    if score < SENSE_SURE and not (terms & title_terms) and not any(t in body for t in terms):
                        drop(art, src, "no question word")
                        if not guessed:
                            thin.add(key)
                        continue
                elif not (terms & title_terms) and sum(1 for t in terms if t in body) < max(1, len(terms) // 2):
                    drop(art, src, "too few question words")
                    if not guessed:
                        thin.add(key)
                    continue                               # off-topic hit
                # the event's own page, for "who was president when the Titanic sank": named by the guess or found by
                # the event's words, it's shown with its date whatever its cover (0.63.0)
                is_event = bool(ev_terms) and (src == "event" or (guessed and bool(title_terms & ev_terms)))
                text = self._focus(paras, terms | ev_terms if is_event else terms, exact, chars, phrases=phrases,
                                   when=when or is_event, depth=80 if deep or guessed or is_event else 12,
                                   number=number, sup=sup, names=names, boost=names - title_terms, weights=wts,
                                   dates=None if is_event else dates, neighbors=self.wiki_neighbors)
                cover = _cover(text, terms, exact, phrases, when, number=number, names=names,
                               boost=names - title_terms, weights=wts)
                why = []
                fit = sup_mentions(text, sup, art["title"], tail, qwords=qwords, why=why, verb=verb)
                # a page whose own superlative covers the area asked about answers it; one that only says "highest in
                # southern Africa" or "second highest" doesn't, however many words it shares (0.56.2). An extra word
                # alone ("the tallest living terrestrial animals") costs less: it may only be said plainly (0.62.0)
                cover += 4 if fit == "good" else (-3 if fit == "bad" else (-1 if fit == "loose" else 0))
                p = {"title": art["title"], "text": text, "fit": fit, "guessed": guessed, "event": is_event,
                     "sibling": bool(dates and is_sibling(art["title"], subject))}
                if fit in ("bad", "loose") and why:
                    p["narrower"] = why[0]
                if bm25:
                    p["_f"] = dict(bm25f_features(art["title"], paras[0], text, terms, idf, phrases, when, number),
                                   fit=fit, name=int(src == "name"))
                pool.append((cover + bonus, len(pool), p))
                if trace is not None:
                    trace.append({"title": art["title"], "src": src, "cover": cover + bonus, "fit": fit,
                                  **({"why": why[0]} if why else {}), "text": text[:300]})

        words = [w for w in re.findall(r"[A-Za-z0-9'-]+", question) if w.lower() not in STOP and len(w) > 2]
        caps = " ".join(w for w in words if w[0].isupper())          # names are the best title search
        pool = []
        # the article a name in the question points at is read to the end: "highest mountain in Spain" is answered
        # far down in Spain's geography, not in its intro (0.53.8)
        if fusion:
            self._fused(question, caps, words, guesses, hyde, sup, take, pool, fusion_weight, fulltext, hint)
        else:
            fast_done = False
            if named and guesses and not hyde and not sup and not ev_terms:
                for g in guesses:
                    take(self.by_title(g, hint), pool, deep=True, bonus=1, src="guess")
                for _, _, p in pool:
                    t_terms = set(re.findall(r"[a-z0-9]+", p["title"].lower()))
                    extra = terms - t_terms
                    low = p["text"].lower()
                    if (all(any(w in low for w in SYN.get(t, (t,))) for t in extra)
                            and (not when or YEAR.search(p["text"]))
                            and (not number or re.search(r"\d", p["text"]))
                            and (not exact or all(e in low for e in exact))):
                        fast_done = True
                        break
            if not fast_done:
                take(self.search(caps, limit=2, **ft) if caps else [], pool, deep=True, src="name")
                for g in guesses:
                    # the model's own answer, checked against its page: the search finds pages about the topic ("Reis
                    # telephone"), the guess finds the page about the answer ("Alexander Graham Bell") (0.57.0)
                    take(self.by_title(g, hint), pool, bonus=1, src="guess")
                # a superlative question reads more pages: the one that answers it is often fourth or fifth by meaning,
                # behind pages about the highest mountain of one country (0.56.2)
                take(self.meaning_articles(question, k=n + (9 if sup else 3)), pool, src="meaning")
                if hyde:
                    take(self.meaning_articles(question, k=n + 3, hyde=hyde), pool, src="hyde")
                take(self.search(" ".join(words), limit=n + 1, **ft), pool, src="word")
        if ev_terms and not any(x[2]["event"] for x in pool):
            ev_words = [w for w in re.findall(r"[A-Za-z0-9'-]+", event) if w.lower() not in STOP and len(w) > 1]
            ev_caps = " ".join(w for w in ev_words if w[0].isupper() or w[0].isdigit())
            for q in dict.fromkeys(x for x in (ev_caps, " ".join(ev_words)) if x):
                take(self.search(q, limit=2, **ft), pool, deep=True, src="event")
                if any(x[2]["event"] for x in pool):
                    break
        held = office_asked(question) if ev_terms else None
        if held and any(x[2]["event"] for x in pool):
            self._holders(question, held, ev_terms, pool, trace, idf if bm25 else None, terms, phrases, when, number)
        if sup:
            word, noun, area = sup
            plural = noun if noun.endswith("s") else noun + "s"
            take(self.search(f"List of {word} {plural}" + (f" in {area}" if area else ""), limit=1, **ft),
                 pool, src="list")
        if not pool:
            for q in self.retry_queries(question)[:4]:
                take(self.search(q, limit=2, **ft), pool, src="retry")
                if pool:
                    break
        # the passages that hold the most of the question's words come first: "Who was the 13th president of the
        # United States?" found "United States" by name, but "Millard Fillmore ... the 13th president of the United
        # States" by meaning, and only that one answers it (0.53.7). Ties keep the order they were found in.
        # a page named for part of the subject ("Toyota Manufacturing UK") counts against it only when the subject's
        # own page was found: its info box has the date asked for (0.65.0)
        own = bool(subject) and any(not p["sibling"] and re.sub(r"\s*\(.*\)$", "", p["title"]).strip().lower() in
                                    (subject.lower(), "the " + subject.lower()) for _, _, p in pool)
        if not own:
            for _, _, p in pool:
                p["sibling"] = False
        if bm25:
            # BM25F over title, intro and passage, plus the fitted features, in place of the hand counts (0.64.0)
            for i, (c, k, p) in enumerate(pool):
                p["_f"]["guess"] = int(p["guessed"])
                p["_f"]["sibling"] = int(p["sibling"])
                pool[i] = (bm25f_score(p["_f"], self.bm25_weights), k, p)
        else:
            pool = [(c - (4 if p["sibling"] else 0), k, p) for c, k, p in pool]
        pool.sort(key=lambda x: (-x[0], x[1]))
        rerank = self.want_rerank if rerank is None else rerank
        if rerank and self.ranker is not None and (len(pool) > 1 or (pool and trace is not None)):
            # the cross-encoder reads each passage with the question; narrower pages keep their mark but aren't
            # dropped by rule (0.59.0)
            pool = self.rerank(question, pool, trace)
        elif any(p["fit"] == "good" for _, _, p in pool):
            # with a page that answers it in hand, a page about a narrower area only misleads the model (0.56.2)
            # a page the model named with only an extra word on its claim stays: the Komodo dragon is "the largest
            # terrestrial lizard" (0.62.0)
            pool = [x for x in pool if x[2]["fit"] != "bad" and not (x[2]["fit"] == "loose" and not x[2]["guessed"])]
        shown = pool[:n]
        hold = [x for x in pool if x[2].get("holder")][:2]
        if hold:
            # who held the office on the event's date goes first; a guessed holder whose term is off doesn't show
            # (0.65.0)
            rest = [x for x in pool if not x[2].get("holder") and not x[2].get("off_term")]
            shown = hold + rest[:max(1, n - len(hold))]
        evs = [x for x in pool if x[2]["event"]]
        if evs and not any(x[2]["event"] for x in shown):
            shown = shown + evs[:1]                        # the event's date always goes in (0.63.0)
        out = [{k: v for k, v in p.items() if k not in ("fit", "guessed", "event", "_f", "sibling", "holder",
                                                                "off_term")}
               for _, _, p in shown]
        if trace is not None:
            kept = [p["title"] for _, _, p in pool]
            if bm25:
                byt = {p["title"]: (c, p["_f"]) for c, _, p in pool}
                for t in trace:
                    if t["title"] in byt and "dropped" not in t and "f" not in t:
                        t["bm25"], t["f"] = round(byt[t["title"]][0], 3), byt[t["title"]][1]
            for t in trace:
                if "dropped" in t:
                    continue
                if t["title"] not in kept:
                    t["dropped"] = "narrower, and a page that fits was found"
                else:
                    t["rank"] = kept.index(t["title"]) + 1
                    t["shown"] = t["rank"] <= n or any(t["title"] == p["title"] for _, _, p in shown)
        return out

    def _holders(self, question, held, ev_terms, pool, trace, idf, terms, phrases, when, number):
        """The second step of "who was president when ...": the event's date from its page, then the people whose
        term in that office covers it, by their own intros. They go in the pool marked "holder"; a guessed person
        whose term is off is marked "off_term" (0.65.0)."""
        office, where = held
        ev = next(p for _, _, p in pool if p["event"])
        date = event_date(ev["text"], ev_terms, ev["title"])
        if not date:
            return
        y = date[0]
        arts, spans = {}, {}

        def look(art):
            if not art or art["title"] in arts or len(arts) >= 14:
                return None
            arts[art["title"]] = art
            sp = holder_span(art.get("text") or [], office, where)
            if sp:
                spans[art["title"]] = sp
            return sp
        guessed = [p["title"] for _, _, p in pool if p["guessed"] and not p["event"]]
        for t in guessed:
            look(self.article(t))
        m = _HOLDER_WHEN.match(question)
        asked = re.sub(r"\s+", " ", question[:m.start(1)]).strip()
        asked = re.sub(r"\s+(?:when|while|during|at the time (?:of|when)|in the year)$", "", asked, flags=re.I)
        for h in self.by_meaning(f"{asked} in {y}?", k=6) if self.sense else []:
            look(self.article(h["title"]))
        # a guessed holder whose term is off: their successors or predecessors, in their own info boxes
        for t in guessed:
            sp = spans.get(t)
            if not sp or sp[0] <= y <= sp[1]:
                continue
            which = "Succeeded" if sp[1] < y else "Preceded"
            art = arts[t]
            for _ in range(8):
                name = _succession(art.get("text") or [], which)
                nxt = self.article(name) if name else None
                if not nxt or nxt["title"] in arts:
                    break
                sp2 = look(nxt)
                art = nxt
                if not sp2 or sp2[0] <= y <= sp2[1] or (which == "Succeeded" and sp2[0] > y) or \
                        (which == "Preceded" and sp2[1] < y):
                    break
        cover = [t for t, sp in spans.items() if sp[0] <= y <= sp[1]]
        took = {}
        if len(cover) > 1 and date[1]:
            # the year a term ends and the next begins: who had taken office by the event's day
            for t in cover:
                if spans[t][0] == y:
                    tk = took_office(arts[t].get("text") or [], y)
                    if tk:
                        took[t] = tk
            if took:
                after = [t for t in took if took[t][0] <= date]
                before = [t for t in took if took[t][0] > date]
                if after:
                    cover = after
                else:
                    cover = [t for t in cover if t not in before]
        cover = cover[:2]
        for _, _, p in pool:
            sp = spans.get(p["title"])
            if p["guessed"] and sp and p["title"] not in cover:
                p["off_term"] = True
        for t in cover:
            art, sp = arts[t], spans[t]
            first = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", (art.get("text") or [""])[0])[0].strip()
            bits = [first] + [x for x in (sp[2], took.get(t, (None, None))[1]) if x and x != first]
            text = " ... ".join(bits)
            p = {"title": t, "text": text, "fit": None, "guessed": False, "event": False, "sibling": False,
                 "holder": True}
            if idf is not None:
                p["_f"] = dict(bm25f_features(t, (art.get("text") or [""])[0], text, terms, idf, phrases, when,
                                              number), fit=None, name=0)
            pool[:] = [x for x in pool if x[2]["title"] != t]
            pool.append((0.0, len(pool), p))
            if trace is not None:
                trace.append({"title": t, "src": "holder", "cover": 0.0, "fit": None, "text": text[:300],
                              "why": f"term {sp[0]}-{sp[1] if sp[1] < 9999 else 'now'} covers {y}"})
        if trace is not None:
            for t, sp in spans.items():
                if t not in cover:
                    trace.append({"title": t, "src": "holder", "dropped":
                                  f"term {sp[0]}-{sp[1] if sp[1] < 9999 else 'now'} doesn't cover {date}"})

    @staticmethod
    def _focus(paras, terms, exact, chars, phrases=(), when=False, depth=12, number=False, sup=None, names=(),
               boost=(), weights=None, dates=None, neighbors=False):
        """The article's first sentence, then its sentences that hold the most question words, in article order, up
        to chars. A long intro used to fill the whole passage: "highest mountain in Spain" got Spain's borders and
        never the sentence naming Teide (0.53.7)."""
        sents = []
        for i, p in enumerate(paras[:depth]):
            for j, x in enumerate(re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", p)):
                if x.strip():
                    sents.append((i, j, x.strip()))
        if not sents:
            return ""
        first = sents[0]
        light = {t for t in terms if _has(first[2].lower(), t)}

        def score(x):
            c = _cover(x, terms, exact, phrases, when, light, number, names, boost, weights)
            # a "longest year" or "slowest rotation" is answered by a sentence that measures it ("orbits the Sun once
            # every 164.8 years"), not one that only shares a word ("its yearly retrograde cycle") (0.63.0)
            # the measurement has to be of the thing asked: "Synodic rotation period: 176 d" for "the shortest day",
            # not "a diameter of 1,550 km" (0.63.2)
            return c + (3 if sup and sup_mentions(x, sup) == "good" else 0) + \
                (1 if sup and c and MEASURE.search(x) and _has(x.lower(), sup[1]) else 0)
        if len(paras[0]) <= chars // 2:
            # a short intro goes in whole, as before
            head = [x for x in sents if x[0] == 0]
        else:
            head = [first]
        if dates:
            # a "when was it founded" question: the info box's own date line for that verb ("Established: 10 August
            # 1793") and the intro's sentence with the verb and a year ("Founded on 28 November 1660, it ...") always
            # go in, ahead of later lines that only share the verb or have some year (0.65.0)
            labels, verb = dates
            for x in sents:
                if x in head:
                    continue
                if _date_line(x[2], labels) or (verb and x[0] == 0 and YEAR.search(x[2]) and
                                                re.search(rf"\b(?:{verb})", x[2].lower())):
                    head.append(x)
        used = sum(len(x[2]) + 1 for x in head)
        rest = sorted((x for x in sents if x not in head and score(x[2]) > 0), key=lambda x: -score(x[2]))
        # then the paragraph with the most question words, from its start, as before: "When was it built?" is
        # answered by "It was constructed from 1887", which shares no word with the question
        bi = max(range(1, min(len(paras), 12)), key=lambda i: sum(1 for t in terms if _has(paras[i].lower(), t)),
                 default=None)
        rest += [x for x in sents if bi is not None and x[0] == bi and x not in rest]
        pick = []
        for x in rest:
            if used + len(x[2]) + 5 > chars or x in pick:
                continue
            pick.append(x)
            used += len(x[2]) + 1
        if neighbors:
            # knowledge_wiki_neighbors (0.65.0): a picked sentence comes with the one before it and the one after it
            # in its paragraph, as room allows: "It was founded in 1088" says what "it" is only in the sentence before
            at = {(x[0], x[1]): x for x in sents}
            for step in (-1, 1):
                for x in list(pick):
                    y = at.get((x[0], x[1] + step))
                    if y is None or y in head or y in pick or used + len(y[2]) + 5 > chars:
                        continue
                    pick.append(y)
                    used += len(y[2]) + 1
        keep = sorted(head + pick, key=lambda x: (x[0], x[1]))
        out, last = [], None
        for x in keep:
            if last is not None and (x[0] != last[0] or x[1] != last[1] + 1):
                out.append("...")
            out.append(x[2])
            last = x
        return " ".join(out)[:chars]

    def meaning_articles(self, question, k=5, hyde=None):
        """By-meaning hits as articles: the full text from the ZIM when it has the title, else the indexed paragraph.
        With hyde (0.58.0) the search also uses the made-up answer; its hits carry no score, so they must share the
        question's words like a word-search hit: a wrong guess can't bring in a page on its say-so."""
        hits = self.by_meaning(question, k=k, floor=0.0, hyde=hyde) if hyde else self.by_meaning(question, k=k)
        return [self._meaning_art(h, score=not hyde) for h in hits]

    def _meaning_art(self, h, score=True, art=None):
        art = art or self.article(h["title"]) or {"title": h["title"], "path": "",
                                                   "text": [h["text"]] if h.get("text") else []}
        if score:
            art = dict(art, score=h["score"])
        if art["title"] != h["title"] and art["text"] and h.get("text") and art["text"][0][:60] != h["text"][:60]:
            art = dict(art, text=[h["text"]] + art["text"])
        return art

    def _fused(self, question, caps, words, guesses, hyde, sup, take, pool, weight=0.0, fulltext=True, hint=()):
        """Mixed search (0.58.0): every search gives a ranked list of titles (names in the question, the model's
        guesses, meaning, meaning with the made-up answer, words); the lists are merged by reciprocal rank and the
        best FUSE_READ articles are read in that order. The word-overlap, superlative and narrower checks in take()
        still decide what is shown; the merged rank picks which pages get read and breaks their ties (and adds up to
        weight to a page's cover, for the bench)."""
        cands, lists = {}, []

        def add(name, items, deep=False, bonus=0):
            keys = []
            for it in items:
                key = it["title"].replace("_", " ").strip().lower()
                c = cands.setdefault(key, {"title": it["title"], "first": len(cands), "deep": False, "bonus": 0,
                                           "art": None, "path": None, "hit": None, "score": None})
                c["deep"] |= deep
                c["bonus"] = max(c["bonus"], bonus)
                for f in ("art", "path", "hit"):
                    if it.get(f) and not c[f]:
                        c[f] = it[f]
                if it.get("score") is not None:
                    c["score"] = max(c["score"] or 0.0, it["score"])
                keys.append(key)
            lists.append((name, list(dict.fromkeys(keys))))

        if caps:
            add("name", self.ranked(caps, 3, fulltext), deep=True)
        g_items = []
        for g in guesses:
            g_items += [{"title": a["title"], "art": a, "path": a.get("path")} for a in self.by_title(g, hint)]
        add("guess", g_items, bonus=1)
        add("meaning", [{"title": h["title"], "hit": h, "score": h["score"]}
                        for h in self.by_meaning(question, k=FUSE_DEPTH + (6 if sup else 0))])
        if hyde:
            add("hyde", [{"title": h["title"], "hit": h} for h in
                         self.by_meaning(question, k=FUSE_DEPTH, floor=0.0, hyde=hyde)])
        add("word", self.ranked(" ".join(words), FUSE_DEPTH, fulltext))
        fused = {}
        for _name, keys in lists:
            for r, key in enumerate(keys):
                fused[key] = fused.get(key, 0.0) + 1.0 / (FUSE_K + r + 1)
        order = sorted(fused, key=lambda key: (-fused[key], cands[key]["first"]))
        top = fused[order[0]] if order else 1.0
        read = FUSE_READ + (6 if sup else 0)
        for pos, key in enumerate(order):
            c = cands[key]
            if pos >= read and not c["art"]:
                continue                                    # guesses were opened anyway: always looked at
            art = c["art"] or (self.open_path(c["path"]) if c["path"] else None)
            if c["hit"] is not None:
                art = self._meaning_art(c["hit"], score=False, art=art)
            elif art is None:
                art = self.article(c["title"])
            if not art:
                continue
            if c["score"] is not None:                      # found by meaning: the lenient gate, as before
                art = dict(art, score=c["score"])
            take([art], pool, deep=c["deep"], bonus=c["bonus"] + weight * fused[key] / top,
                 src="+".join(n for n, ks in lists if key in ks))
        self.last_fusion = [(cands[k]["title"], round(fused[k], 4), [n for n, ks in lists if k in ks])
                            for k in order[:read]]

    @staticmethod
    def retry_queries(question):
        """Shorter searches for a second try: runs of two or more plain words in the question's order ("raw cookie
        dough"), longest first, then single words, longest first. Words like "can", "eat" or "safe" stay in a run
        but don't make one alone."""
        toks = re.findall(r"[A-Za-z0-9'-]+", question or "")
        runs, cur = [], []
        for t in toks + [""]:
            low = t.lower()
            if t and low not in STOP and low not in PERSONAL_WORDS and low not in VERB_WORDS and len(t) > 1:
                cur.append(t)
            else:
                if len(cur) >= 2:
                    runs.append(" ".join(cur))
                cur = []
        runs.sort(key=lambda r: -len(r.split()))
        singles = sorted({t for t in toks if t.lower() not in STOP and t.lower() not in PERSONAL_WORDS
                          and t.lower() not in VERB_WORDS and len(t) > 3}, key=lambda w: (-len(w), w))
        out = []
        for q in runs + singles:
            if q.lower() not in (x.lower() for x in out):
                out.append(q)
        return out

    def science_lines(self, question, personal_ok=False):
        if not self.science.ready():
            return []
        if personal_ok or not about_user(question):
            return self.science.lines(question)
        # "boiling point of water, and how long do I boil the spaghetti in my recipe?": the general part still asks
        # for the data; only the part about the person doesn't (0.75.2)
        out = []
        for c in clauses(question):
            if len(clauses(question)) > 1 and not about_user(c):
                out += [x for x in self.science.lines(c) if x not in out]
        return out

    def world_lines(self, question, personal_ok=False):
        """Common sense, places and words (worldkb.py). Geography and word lines come only for questions that ask for
        them; common sense only for everyday how/should/which questions, which may say "my". Never for codes,
        passwords, appointments and the like."""
        if not self.world.ready():
            return []
        if personal_ok or not CODEISH.search(question or ""):
            return self.world.lines(question)
        out = []
        for c in clauses(question):          # the clause about an appointment is held back, not the whole question
            if not CODEISH.search(c):
                out += [x for x in self.world.lines(c) if x not in out]
        if not out and re.search(r"\(in [A-Z][^)]*\)\s*$", question or ""):
            # a place the notes gave ("the person my birthday dinner on the calendar is for" -> "(in Denver)"): the
            # place's own facts, without the words about the calendar (round 7)
            out = self.world.lines(CODEISH.sub(" ", question))
        return out

    def guide_passages(self, question, personal_ok=False):
        """Survival and emergency guide passages (guides.py), for questions about emergencies, disasters and
        surviving outdoors, which may say "my" ("my power is out"). Never for codes, passwords and the like."""
        if not self.guides.ready() or (not personal_ok and CODEISH.search(question or "")):
            return []
        return self.guides.lines(question)

    def library_lines(self, question, personal_ok=False):
        """Travel (Wikivoyage), nearby places (OpenStreetMap Maryland, from home) and books (Project Gutenberg), from
        library.py. "Nearest pharmacy to me" says "me" but asks about the world. Never for codes, passwords and the
        like."""
        if not self.library.ready():
            return []
        out = []
        cs = clauses(question)
        # "Biscuit needs a vet, which one is closest?": the kind of place is in the part before (0.75.2)
        cs = [(cs[i - 1] + " " + c) if i and len(c.split()) <= 6 and self.library_local_q(c) and
              re.search(r"\b(?:one|ones|it|them|which)\b", c, re.I) else c for i, c in enumerate(cs)]
        for c in cs:                       # "nearest pharmacy to my dentist appointment?" isn't asking for a code
            secret = re.search(r"\b(?:code|password|pin|combo|combination|locker|wifi|wi-fi|login|account)\b", c, re.I)
            if (personal_ok or not CODEISH.search(c) or (self.library_local_q(c) and not secret)) and c:
                out += [x for x in self.library.lines(c) if x not in out]
        return out[:4]

    def extras_lines(self, question, personal_ok=False):
        """Recalls, products by barcode, exercises and MedlinePlus topics (extras.py, 0.80.0), only when the question
        plainly asks for one. "My car" means the my_car option. Never for codes, passwords and the like (a barcode,
        UPC or VIN question isn't one)."""
        if not self.extras.ready() or (not personal_ok and CODEISH.search(question or "") and
                                       not BARCODE_WORDS.search(question or "")):
            return []
        try:
            return self.extras.lines(question, self.my_car)
        except Exception as e:  # noqa: BLE001
            log.warning("extras lines failed: %s", e)
            return []

    @staticmethod
    def library_local_q(c):
        from .library import local_wanted
        return local_wanted(c)

    def data_ready(self):
        return self.science.ready() or self.world.ready() or self.guides.ready() or self.library.ready() or \
            self.extras.ready() or self.shelf_passages.ready()

    def data_lines(self, question, personal_ok=False):
        """Exact values and statements from the science data (science.py) and the common sense, places and words data
        (worldkb.py), as '- label [source]: ...' lines."""
        return self.science_lines(question, personal_ok) + self.world_lines(question, personal_ok) + \
            [f"- {p['title']}, {p['section']}: {p['text']}" for p in self.guide_passages(question, personal_ok)] + \
            self.library_lines(question, personal_ok) + self.extras_lines(question, personal_ok) + \
            self.passage_lines(question, personal_ok)

    def passage_lines(self, question, personal_ok=False):
        """Up to two shelf passages (passages.py, 0.91.0) when most of the question's words are in them."""
        if not self.shelf_passages.ready() or (not personal_ok and CODEISH.search(question or "")):
            return []
        try:
            return self.shelf_passages.lines(question)
        except Exception as e:  # noqa: BLE001
            log.warning("passage lines failed: %s", e)
            return []

    def lookup(self, query, n=3):
        """For a model's own search (the look-up tool, Claude over MCP): exact data lines when the science data has
        them, the best Wikipedia passages and the snapshot date."""
        data = self.data_lines(query, personal_ok=True)
        if not self.archive:
            if data:
                return {"data": data, "passages": []}
            return {"error": "offline Wikipedia isn't downloaded yet"}
        ps = self.passages(query, n=n, chars=1200, personal_ok=True)
        return {"snapshot": getattr(self, "wiki_date", ""), "passages": ps or [], **({"data": data} if data else {}),
                **({} if ps or data else {"note": "nothing on topic; try other words, like an article title"})}

    def reference_lines(self, question, guesses=(), hyde=None, personal_ok=False, food_extra=(), named=False):
        from .science import block
        from .worldkb import block as world_block
        from .guides import block as guides_block
        from .library import block as library_block
        from .extras import block as extras_block
        from .passages import block as passages_block
        fl = self.food_lines(question, extra=food_extra)
        parts = [food_block(fl), block(self.science_lines(question)), world_block(self.world_lines(question)),
                 guides_block(self.guide_passages(question)), library_block(self.library_lines(question)),
                 extras_block(self.extras_lines(question)), passages_block(self.passage_lines(question))]
        ps = self.passages(question, guesses=guesses, hyde=hyde, personal_ok=personal_ok, named=named)
        if ps:
            parts.append(self.wiki_block(ps))
        return "\n\n".join(p for p in parts if p)

    def wiki_block(self, ps):
        """The REFERENCE block for these Wikipedia passages, as the answering model sees it."""
        return (f"REFERENCE (offline Wikipedia, {getattr(self, 'wiki_date', '')} snapshot; general facts, "
                f"not about the user):\n" + "\n".join(
                    f"- {p['title']}: {p['text']}" + (f" [NARROWER: this page says \"{p['narrower']}\", "
                                                      f"a smaller question than the one asked]"
                                                      if p.get("narrower") else "") for p in ps))

    @staticmethod
    def sources(ctx, answer, question=""):
        """The Wikipedia articles an answer drew on, for its source line: only when the context had a REFERENCE block
        and the answer says it came from Wikipedia. Articles whose title words the answer uses come first; up to two."""
        if not ctx or "REFERENCE (offline Wikipedia" not in ctx or not re.search(r"wikipedia", answer or "", re.I):
            return []
        if re.search(r"\bcouldn'?t (?:confirm|find)\b|\bnot (?:in|confirmed by) wikipedia\b", answer or "", re.I):
            return []                             # "I couldn't confirm this in Wikipedia" credits no page (0.57.1)
        block = ctx[ctx.index("REFERENCE (offline Wikipedia"):].split("\n\n", 1)[0]
        titles = [m.group(1).strip() for m in re.finditer(r"(?m)^- ([^:\n]{1,200}): ", block)]
        if not titles:
            return []
        if not Knowledge.supported(block, answer, question):
            return []
        # credit the pages whose own lines hold the answer's names and numbers, not just the first page shown:
        # "Valentina Tereshkova" credits her article, not Helen Sharman's that came up first (0.57.0)
        a = re.sub(r"\b(?:according to|from|per|as per) (?:the |a |an )?(?:offline )?(?:wikipedia|encyclopedia)\b",
                   " ", answer or "", flags=re.I)
        asked = (question or "").lower()
        marks = {w.lower() for w in re.findall(r"\b[A-Z][a-z]{2,}\b", a)} | \
            {n.replace(",", "") for n in re.findall(r"\b\d[\d,]{2,}\b", a)}
        marks = {m for m in marks if m not in asked and m not in ("wikipedia", "the", "this", "according", "it")}
        lines = {m.group(1).strip(): m.group(2).lower().replace(",", "")
                 for m in re.finditer(r"(?m)^- ([^:\n]{1,200}): (.*)$", block)}
        if marks:
            score = {t: sum(1 for w in marks if w in (t.lower() + " " + lines.get(t, ""))) for t in titles}
            used = sorted((t for t in titles if score[t]), key=lambda t: -score[t])
            return [{"title": f"Wikipedia: {t}", "kind": "wikipedia"} for t in used[:2]]
        low = (answer or "").lower()
        used = [t for t in titles if any(w in low for w in re.findall(r"[a-z0-9]{3,}", t.lower()))]
        return [{"title": f"Wikipedia: {t}", "kind": "wikipedia"} for t in (used or titles[:1])[:2]]

    @staticmethod
    def holder_conflict(block, answer, question):
        """For "who was president when the Titanic sank": a note when the passages' own dates rule the answer out,
        say "Edward VII ... (1841 – 6 May 1910)" against "sank ... 15 April 1912", or "served from 1913 to 1921" for
        Woodrow Wilson. None when the dates agree or can't be read (0.63.1)."""
        ev = event_clause(question)
        if not ev or not block or not answer:
            return None
        ev_terms = {w for w in re.findall(r"[a-z0-9]+", ev.lower()) if w not in STOP and len(w) > 2}
        lines = [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"(?m)^- ([^:\n]{1,200}): (.*)$", block)]
        when = None
        for title, text in lines:
            tw = set(re.findall(r"[a-z0-9]+", title.lower()))
            if tw & ev_terms:
                y = YEAR.search(text)
                if y:
                    when = int(y.group(0))
                    break
        if not when:
            return None
        low = answer.lower()
        for title, text in lines:
            name = re.sub(r"\s*\(.*\)$", "", title).strip()
            if len(name) < 4 or name.lower() not in low or set(re.findall(r"[a-z0-9]+", name.lower())) & ev_terms:
                continue
            head = text[:400]
            life = re.search(r"\([^()]*?\b(1\d{3}|20\d{2})\s*[–-]\s*[^()]*?\b(1\d{3}|20\d{2})\)", head)
            if life and int(life.group(2)) < when:
                return (f"{name}'s page gives {life.group(1)}–{life.group(2)}, before {when}, when {ev} by its "
                        f"page.")
            span = re.search(r"\bfrom\b[^.;]{0,40}?\b(1\d{3}|20\d{2})\b[^.;]{0,40}?\b(?:to|until)\b[^.;]{0,40}?"
                             r"\b(1\d{3}|20\d{2})\b", head)
            if span and (int(span.group(1)) > when or int(span.group(2)) < when):
                return (f"{name}'s page says {span.group(1)} to {span.group(2)}, but {ev} in {when} by its page.")
        return None

    @staticmethod
    def narrower_answer(answer, question):
        """Does the answer itself make a smaller claim than the question asks: a rank ("third-largest") or a word the
        question doesn't have ("largest internal organ") on the superlative it asks about? (0.57.1)"""
        sup = superlative(question)
        if not sup or not answer:
            return False
        a = re.sub(r",?\s*\b(?:according to|from|per|as per) (?:the |a |an )?(?:offline )?(?:wikipedia|encyclopedia)"
                   r"(?:'s [^,.]*? article)?\b", "", answer, flags=re.I)
        rank = (r"\b(?:second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|thirteenth|"
                r"fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth|twentieth|\d+(?:st|nd|rd|th))")
        if re.search(rf"{rank}[- ](?:{_SUP_RE})\b", a, re.I) and not re.search(rank, question or "", re.I):
            return True                           # "the third-largest number of Muslims" answers no "most" question
        qwords = set(re.findall(r"[a-z0-9]+", (question or "").lower()))
        if _scoped(a, sup, qwords):
            return True
        why = []                                  # only a rank or an extra word counts here, not an area read loosely
        return sup_mentions(a, sup, "", sup_tail(question), qwords=qwords, why=why) in ("bad", "loose") and bool(why)

    @staticmethod
    def superlative_answer(block, question):
        """The passage sentence that answers a "biggest or highest" question, said as an answer: "According to
        Wikipedia's Mount Kilimanjaro article, it is the highest mountain in Africa ...". For when the model named
        something the passages never mention, as with "Tannenberg Falls" (0.56.2). None when no sentence fits."""
        sup = superlative(question)
        if not sup or not block:
            return None
        tail = sup_tail(question)
        verb = _tail_verb(question) if tail else None
        # a narrower line ("the largest hot desert") isn't said in the answer's place either (0.57.2)
        qwords = set(re.findall(r"[a-z0-9]+", (question or "").lower()))
        for m in re.finditer(r"(?m)^- ([^:\n]{1,200}): (.*)$", block):
            title, text = m.group(1).strip(), m.group(2)
            for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", text):
                x = x.strip().strip(".").strip()
                if x and x != "..." and ":" not in x and \
                        sup_mentions(x, sup, title, tail, qwords=qwords, verb=verb) == "good":
                    x = re.sub(r"^\.\.\.\s*", "", x)
                    if re.match(r"(?:It|He|She|They|This|Its|His|Her|Their)\b", x):
                        return f"According to Wikipedia's {title} article, {x[0].lower()}{x[1:]}."
                    return f"According to Wikipedia, {x}."
        return None

    @staticmethod
    def names_held(block, answer, question=""):
        """Stricter than supported(), for a "biggest or highest" answer whose subject is the whole answer: every name
        it uses, the first word of a sentence too, must be in the passages ("Tannenberg Falls, Germany" shares only
        "Falls" with them) (0.56.2). One miss is let go in an answer with four names or more."""
        a = re.sub(r"\b(?:according to|from|per|as per) (?:the |a |an )?(?:offline )?(?:wikipedia|encyclopedia)\b",
                   " ", answer or "", flags=re.I)
        skip = {"according", "the", "this", "that", "it", "its", "in", "at", "an", "yes", "no", "wikipedia", "to",
                "as", "while", "however", "although", "with", "and", "but", "there", "they", "she", "he", "his",
                "her", "their", "currently", "today", "based", "from", "on", "of", "for", "by", "general", "knowledge"}
        asked = (question or "").lower()
        names = {w for w in re.findall(r"\b[A-Z][\w'-]{2,}\b", a) if w.lower() not in skip and w.lower() not in asked}
        if not names:
            return True
        low = (block or "").lower()
        miss = sum(1 for w in names if w.lower().rstrip("'s") not in low)
        return miss == 0 or (len(names) >= 4 and miss <= 1)

    @staticmethod
    def unsupported(block, answer, question=""):
        """The names and numbers an answer gives that the passages never mention (the question's own don't count)
        (0.60.0, for the cite check's second try)."""
        a = re.sub(r"\b(?:according to|from|per|as per|as stated (?:in|on)) (?:the |a |an )?(?:offline )?(?:wikipedia|"
                   r"encyclopedia)\b", " ", answer or "", flags=re.I)
        nums = {n.replace(",", "") for n in re.findall(r"\b\d[\d,]{2,}\b", a)}
        names = {w for w in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]{2,}\b", a)} - {"Wikipedia", "The", "This"}
        asked = (question or "").lower()
        low = (block or "").lower().replace(",", "")
        return sorted(n for n in nums if n not in asked.replace(",", "") and n not in low) + \
            sorted(w for w in names if w.lower() not in asked and w.lower() not in low)

    @staticmethod
    def supported(block, answer, question=""):
        """Do the passages hold what the answer says? Its names and numbers must appear in them; an answer with none
        counts as held. "The 13th president was Abraham Lincoln, according to Wikipedia" came with passages about U.S.
        states that never name Lincoln, and was shown with a Wikipedia source line (0.53.7)."""
        a = re.sub(r"\b(?:according to|from|per|as per|as stated (?:in|on)) (?:the |a |an )?(?:offline )?(?:wikipedia|"
                   r"encyclopedia)\b", " ", answer or "", flags=re.I)
        nums = {n.replace(",", "") for n in re.findall(r"\b\d[\d,]{2,}\b", a)}
        names = {w for w in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]{2,}\b", a)} - {"Wikipedia", "The", "This"}
        asked = (question or "").lower()          # what the question already says proves nothing
        nums = {n for n in nums if n not in asked.replace(",", "")}
        names = {w for w in names if w.lower() not in asked}
        if not nums and not names:
            return True
        low = (block or "").lower().replace(",", "")
        hit = sum(1 for n in nums if n in low) + sum(1 for w in names if w.lower() in low)
        return hit >= max(1, (len(nums) + len(names)) // 2)

    # ---- the clock --------------------------------------------------------------------------------------------------
    async def tick(self):
        """Called from the upkeep loop: build the food database once, fetch Wikipedia inside the window."""
        if self._task and not self._task.done():
            return
        if self.want_food and not self.food_ready() and self.status.get("food", {}).get("state") not in ("failed",):
            self._task = asyncio.create_task(self._run(self.build_food(), "food"))
            return
        if self.want_wiki and not self.archive and self.in_window():
            self._task = asyncio.create_task(self._run(self.get_wiki(), "wiki"))
            return
        if self.want_wiki and self.archive and self.in_window() and (self.refresh_pending() or self.refresh_due()):
            self._task = asyncio.create_task(self._run(self.refresh_wiki(), "wiki"))
            return
        if self.want_wiki and self.want_sense and self.archive and not self.sense and self.in_window() and \
                self.status.get("wiki_sense", {}).get("state") != "error":
            self._task = asyncio.create_task(self._run(self.get_sense(), "wiki_sense"))
            return
        if self.want_rerank and self.archive and not self.ranker and self.in_window() and \
                self.status.get("wiki_rerank", {}).get("state") != "error":
            self._task = asyncio.create_task(self._run(self.get_ranker(), "wiki_rerank"))
            return
        if self.wiki_bm25f and self.sense and not self.df_ready() and self.in_window() and \
                not str(self.status.get("wiki_df", {}).get("state", "")).startswith("error"):
            self._task = asyncio.create_task(self._run(self.build_df(), "wiki_df"))
            return
        sc = self.status.get("science", {})
        if self.science.due() and self.in_window() and time.time() - (sc.get("tried") or 0) > 6 * 3600:
            self._task = asyncio.create_task(self._run(self.science.build(), "science"))
            return
        wo = self.status.get("world", {})
        if self.world.due() and self.in_window() and time.time() - (wo.get("tried") or 0) > 6 * 3600:
            self._task = asyncio.create_task(self._run(self.world.build(), "world"))
            return
        gu = self.status.get("guides", {})
        if self.guides.due() and self.in_window() and time.time() - (gu.get("tried") or 0) > 6 * 3600:
            self._task = asyncio.create_task(self._run(self.guides.build(), "guides"))
            return
        li = self.status.get("library", {})
        if self.library.due() and self.in_window() and time.time() - (li.get("tried") or 0) > 6 * 3600:
            self._task = asyncio.create_task(self._run(self.library.build(), "library"))
            return
        ex = self.status.get("extras", {})
        if self.extras.due() and self.in_window() and time.time() - (ex.get("tried") or 0) > 6 * 3600:
            self._task = asyncio.create_task(self._run(self.extras.build(), "extras"))
            return
        if self.shelf.due() and self.in_window():
            self._task = asyncio.create_task(self._run(self.shelf.build(), "shelf"))
            return
        pa = self.status.get("passages", {})
        if self.shelf_passages.due() and self.in_window() and time.time() - (pa.get("tried") or 0) > 1800:
            self._task = asyncio.create_task(self._run(self._passages_build(), "passages"))

    # ---- keeping Wikipedia fresh ----------------------------------------------------------------------------------
    def wiki_age_days(self, now=None):
        m = re.match(r"(\d{4})-(\d{2})", getattr(self, "wiki_date", "") or "")
        if not m:
            return None
        return ((now or datetime.now()) - datetime(int(m.group(1)), int(m.group(2)), 1)).days

    def refresh_due(self, now=None):
        """The snapshot is old and the server hasn't been asked about a newer one this week."""
        age = self.wiki_age_days(now)
        last = self.status.get("wiki", {}).get("checked", 0)
        t = (now or datetime.now()).timestamp()
        return age is not None and age >= WIKI_REFRESH_DAYS and t - last > WIKI_CHECK_DAYS * 86400

    def refresh_pending(self):
        """A newer snapshot was picked and its download isn't finished (it goes on in the next window)."""
        name = self.status.get("wiki", {}).get("name")
        files = self._zim_files()
        return bool(name and files and name not in files and name > files[-1])

    async def refresh_wiki(self):
        st = self.status.setdefault("wiki", {})
        if not self.refresh_pending():
            st["checked"] = time.time()
            self._save()
            url, name = await self.latest_wiki_url()
            cur = (self._zim_files() or [""])[-1]
            if name <= cur:
                st.update(newest_seen=name)
                self._save()
                return False
            st.update(url_planned=url, name=name)
            self._save()
        return await self.get_wiki()

    def start_now(self, what):
        if self._task and not self._task.done():
            return "busy"
        coro = self.build_food() if what == "food" else self.get_sense(force_window=True) if what == "wiki_sense" \
            else self.get_ranker(force_window=True) if what == "wiki_rerank" \
            else self.build_df() if what == "wiki_df" \
            else self.science.build(force_window=True) if what == "science" \
            else self.science.compile() if what == "science_compile" \
            else self.world.build(force_window=True) if what == "world" \
            else self.world.compile() if what == "world_compile" \
            else self.guides.build(force_window=True) if what == "guides" \
            else self.guides.compile() if what == "guides_compile" \
            else self.library.build(force_window=True) if what == "library" \
            else self.extras.build(force_window=True) if what == "extras" \
            else self.shelf.build(force_window=True) if what == "shelf" \
            else self._passages_build(force_window=True) if what == "passages" else self.get_wiki(force_window=True)
        self._task = asyncio.create_task(self._run(coro, what))
        return "started"

    async def _passages_build(self, force_window=False):
        """Cut the shelf's books into passages (passages.py), in a worker thread, inside the window unless asked now."""
        st = self.status.setdefault("passages", {})
        st.update(state="indexing", tried=time.time(), error="")
        self._save()
        if force_window:
            self.shelf_passages.in_window = lambda: True
        try:
            done = await asyncio.to_thread(self.shelf_passages.build)
        finally:
            self.shelf_passages.in_window = self.in_window
        st.update(state="ready" if done else "paused until the download window")
        self._save()
        return done

    async def _run(self, coro, key):
        try:
            await coro
        except Exception as e:  # noqa: BLE001
            log.exception("knowledge %s", key)
            st = self.status.setdefault(key, {})
            st.update(state="error (will retry)", error=str(e)[:200])
            self._save()
