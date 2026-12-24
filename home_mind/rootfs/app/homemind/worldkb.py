"""World knowledge: common sense, geography and words, kept on the Home Assistant machine.

    "the car wash is 10 m away, should I walk or drive?"  -> car wash [ConceptNet]: can wash a car ...
                                                            (so the car itself has to be taken to the car wash)
    "which country borders Spain and Germany?"             -> bordering both Spain and Germany [GeoNames]: France ...
    "capital of Maryland"                                  -> Maryland [GeoNames]: state of United States; capital Annapolis
    "what does ubiquitous mean?" / "plural of goose"       -> ubiquitous [WordNet]: adjective: being present everywhere ...
                                                            goose [Wiktionary]: plural geese

Sources (each downloaded once by this machine, inside the download window, then compiled into a database of its own):
  ConceptNet 5.7   common-sense relations between everyday things ("a cup can hold liquids", "a banana has a peel"),
                   English to English only, from the published assertions file (CC BY-SA 4.0). -> commonsense.db
  GeoNames         every country (capital, area, population, currency, languages, neighbours), first-level regions
                   like US states, and every town of 5,000 people or more, from the published dump files
                   (CC BY 4.0, credit GeoNames). -> geo.db
  Open English     definitions, synonyms and antonyms (CC BY 4.0). -> words.db
  WordNet 2025
  Wiktionary       word forms (plurals, past tenses, comparatives), pronunciations and more definitions, from the
                   English extract published by kaikki.org (Wiktextract; CC BY-SA and GFDL, like Wiktionary). -> words.db

Their lines go into the same REFERENCE DATA block as the science data (knowledge.data_lines), so typed and spoken
questions get them, and the model's own look-up tool too. Nothing leaves the house at question time and nothing is
matched by a model: questions are matched by names and words.
"""
import asyncio
import csv
import gzip
import io
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import time
import zipfile
from xml.etree import ElementTree as ET

log = logging.getLogger("homemind.worldkb")

WORLD_VERSION = 1            # bump when a compile changes: databases are rebuilt from the raw files
REFRESH_DAYS = 365           # these sources change slowly
CONCEPTNET_URL = "https://s3.amazonaws.com/conceptnet/downloads/2019/edges/conceptnet-assertions-5.7.0.csv.gz"
GEONAMES = "https://download.geonames.org/export/dump/"
GEO_FILES = ["countryInfo.txt", "admin1CodesASCII.txt", "cities5000.zip"]
WORDNET_URLS = [      # Open English WordNet's own release on GitHub, then its website
    "https://github.com/globalwordnet/english-wordnet/releases/download/2025-edition/english-wordnet-2025.xml.gz",
    "https://en-word.net/static/english-wordnet-2025.xml.gz",
]
WIKTIONARY_URLS = [   # the English-only extract first (much smaller to read); the raw all-language file if it's gone
    "https://kaikki.org/dictionary/English/kaikki.org-dictionary-English.jsonl",
    "https://kaikki.org/dictionary/raw-wiktextract-data.jsonl.gz",
]
PARTS = ("conceptnet", "geonames", "words")

STOP = set("the a an of in on at to for is are was were be been being what who whom whose when where which how why "
           "does do did done can could should would will shall may might must and or but if then than so as it its "
           "it's that this these those there their they them he she his her him we us our you your i me my mine "
           "with from by about into onto over under up down out off not no yes all any some each every much many "
           "more most less least very just also only too again ever never here now get got go goes going went "
           "have has had make made take took tell know think want need like use used one two three four five six "
           "seven eight nine ten first second away right left way thing things something anything kind sort lot "
           "really maybe please ok okay hey hi".split())
# lone words that match a ConceptNet concept but say nothing on their own
WEAK_SINGLE = set("time day year week meter meters metre metres mile miles minute minutes hour hours foot feet "
                  "people person someone man woman place point part side end top bottom front back best good bad "
                  "big small new old long short far near able sure true false fact question answer word words "
                  "number numbers name names".split())
# everyday verbs and adjectives: ConceptNet knows them, but their facts are mostly noise next to the question's things
ACTION_WORDS = set("better worse best keep turn eat ate eaten walk walked drive drove driven drink drank wash washed "
                   "put give gave find found see saw look looks show call try ask feel leave help start run stop "
                   "open close shut play move live bring happen write sit stand lose pay meet set learn change watch "
                   "follow buy sell send cut hold carry hit fall rise grow say said tell told mean work works fix "
                   "safe hot cold warm wet dry full empty easy hard fast slow cheap expensive possible okay fine "
                   "missing sealed broken today tomorrow yesterday tonight morning evening night weather "
                   "light lights kitchen room bedroom living switch".split())

REL_TEXT = {
    "UsedFor": "is used for {}", "CapableOf": "can {}", "AtLocation": "is found at {}", "HasA": "has {}",
    "PartOf": "is part of {}", "IsA": "is a kind of {}", "HasProperty": "is {}", "Causes": "causes {}",
    "HasPrerequisite": "needs {} first", "MadeOf": "is made of {}", "ReceivesAction": "can be {}",
    "Desires": "wants {}", "NotDesires": "doesn't want {}", "CausesDesire": "makes you want to {}",
    "HasSubevent": "involves {}", "HasFirstSubevent": "starts with {}", "HasLastSubevent": "ends with {}",
    "MotivatedByGoal": "is done because of {}", "CreatedBy": "is made by {}", "LocatedNear": "is near {}",
    "Antonym": "is the opposite of {}", "NotCapableOf": "can't {}", "NotHasProperty": "is not {}",
    "NotUsedFor": "is not used for {}", "DefinedAs": "is {}", "MannerOf": "is a way to {}",
    "Entails": "also means {}", "SymbolOf": "stands for {}",
}
# how much a relation tells about a thing, for picking a few facts
REL_RANK = {"UsedFor": 3.0, "CapableOf": 3.0, "HasA": 2.6, "MadeOf": 2.6, "PartOf": 2.4, "HasProperty": 2.2,
            "NotCapableOf": 2.2, "NotHasProperty": 2.0, "HasPrerequisite": 2.0, "AtLocation": 1.8, "IsA": 1.8,
            "Causes": 1.6, "ReceivesAction": 1.6, "DefinedAs": 2.0, "Antonym": 1.4, "HasSubevent": 1.2,
            "HasFirstSubevent": 1.2, "HasLastSubevent": 1.0, "MotivatedByGoal": 1.0, "CausesDesire": 1.0,
            "Desires": 1.0, "NotDesires": 1.0, "CreatedBy": 1.2, "LocatedNear": 1.0, "MannerOf": 1.0,
            "Entails": 0.8, "SymbolOf": 0.8, "NotUsedFor": 1.6}
# the reverse of a relation, read from the other end ("a peel is part of a banana" -> banana: has a peel)
REVERSE = {"PartOf": "has {}", "HasA": "is part of {}", "MadeOf": "is what {} is made of",
           "AtLocation": "is where you find {}"}
CN_DATASETS_SKIP = ("/d/opencyc", "/d/dbpedia")   # long machine labels and a second copy of geography
TRAVEL_Q = re.compile(r"\b(?:walk|drive|bike|cycle|ride|go|get|take|run|carry|bring)\b[^?]*\bor\b|"
                      r"\b(?:should|do|can|would) (?:i|we|you) (?:walk|drive|bike|go|take)\b", re.I)
EVERYDAY_Q = re.compile(r"\b(?:should (?:i|we)|how (?:do|can|would|should) (?:i|we|you)|can (?:i|we|you)|"
                        r"what (?:is|are) (?:a |an |the )?[a-z ]{2,30} (?:used for|made of|made from|for)\b|"
                        r"where (?:do|does|would|should|can|might) (?:i|we|you|people|someone|one) (?:find|keep|put|"
                        r"store|get|buy|go)|"
                        r"what (?:happens|would happen)|which (?:one|is|do|should|weighs|part)|why (?:do|does|is|are|"
                        r"would|can't)|is it (?:ok|okay|safe|possible|better)|would (?:i|you|it)|"
                        r"can (?:he|she|it|they|my \w+|the \w+) (?:have|eat|drink|use|take)|"
                        r"(?:is|are) (?:\w+ ){0,2}(?:safe|toxic|poisonous|bad) (?:for|to)|ok for (?:a |my )?\w+ to|"
                        r"(?:dog|cat|puppy|kitten|baby|toddler|(?-i:(?!I\b)[A-Z][a-z]+)) (?:ate|got into|swallowed|licked|"
                        r"chewed))\b",
                        re.I)
WORD_CUE = re.compile(r"\b(?:define|definition|defintion|meaning|mean|means|synonyms?|antonyms?|opposite|plural|"
                      r"singular|past tense|past participle|present participle|participle|gerund|comparative|"
                      r"superlative|pronounce|pronunciation|part of speech|another word|other word|a word|rhymes?|"
                      r"conjugat\w*|spelled|spell)\b", re.I)
GEO_CUE = re.compile(r"\b(?:capital|capitals|border|borders|bordering|neighbou?r(?:s|ing)?|population|populous|people "
                     r"live|area|currency|money|language|languages|spoken|continent|country|countries|city|cities|"
                     r"town|state|province|located|where is|where's|time ?zone|elevation|altitude|how high up|above sea level|boil|boiling|bake|baking|high altitude|"
                     r"what time is it (?:for|in|there)|local time|time (?:is it )?there|too late to call|too early to call|"
                     r"(?:is|are) (?:she|he|they) (?:up|awake|asleep)|"
                     r"how far|distance|between|"
                     r"calling code|dialing code|phone code|domain)\b", re.I)


# ---- errands: does something have to come along? (0.75.0, cycle 5) --------------------------------------------------
# "should I walk or drive to X?" turns on what X works on: a car wash washes the car, so the car must go; a vet examines
# the dog, so the dog comes; a dry cleaner cleans clothes, so you carry them. Found from ConceptNet's CapableOf/UsedFor
# edges of the place and its IsA edges (car IsA vehicle, dog IsA animal), not from a list of places.
MODES = {"walk": r"\bwalk\w*|\bon foot\b", "drive": r"\bdriv\w*|\btake (?:the|my|our) car\b|\bby car\b",
         "ride": r"\bbike\b|\bcycl\w*|\bride\b"}
MODE_Q = re.compile(r"(?:%s)[^?]*\bor\b[^?]*(?:%s|%s)|(?:%s|%s)[^?]*\bor\b[^?]*(?:%s)" % (
    MODES["walk"], MODES["drive"], MODES["ride"], MODES["drive"], MODES["ride"], MODES["walk"]), re.I)
VEHICLE_ROOTS = {"vehicle", "motor vehicle", "automobile", "car"}
ANIMAL_ROOTS = {"animal", "pet", "mammal", "domestic animal"}
ANIMALS = set("dog cat puppy kitten pet horse rabbit hamster bird parrot ferret".split())   # when IsA is missing
# the place gives you the thing, or you do the activity there yourself: nothing to bring
PROVIDE_VERBS = set("sell buy borrow lend rent get provide serve store find eat drink order shop keep hold".split())
ACTIVITY_VERBS = set("walk play run read swim sit relax watch exercise meet learn study work pray picnic".split())
BRING_RX = re.compile(r"\b(?:return|bring|take back|drop off|deliver|carry|mail|ship)\w* (?:my|the|our|his|her|a|an|"
                      r"some) ([a-z]+(?: [a-z]+)?)", re.I)
WITH_RX = re.compile(r"\bwith (?:my|the|our) ([a-z]+)", re.I)
# "to buy a snack" is a different errand; "to get my car washed" is the place's own service
PURPOSE_RX = re.compile(r"\bto (?:buy|get|grab|borrow|pick up|rent) (?!(?:my|our|his|her|your|it|them)\b)"
                        r"(?:a |an |some |the )?([a-z]+)", re.I)
NEAR_RX = re.compile(r"next door|across the (?:street|road)|around the corner|down the (?:street|road|block)|"
                     r"nearby|close by|just (?:up|down) the", re.I)
_NUMS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "a few": 3, "a couple": 2, "a couple of": 2, "a": 1}
DIST_RX = re.compile(r"\b(\d+(?:\.\d+)?|(?:one|two|three|four|five|six|seven|eight|nine|ten|a few|a couple(?: of)?|a)(?=[ -])) ?-?"
                     r"(m|meters?|metres?|km|kilomet\w+|ft|feet|yards?|miles?|blocks?|min(?:ute)?s?)\b(?: (walk|drive))?",
                     re.I)
SICK_RX = re.compile(r"\b(?:sick|ill|injured|hurt|limping|old|elderly|can'?t walk|bleeding)\b", re.I)


def _verb(v):
    """The base of an edge's verb: "getting" -> "get", "buying" -> "buy", "filled" -> "fill"."""
    for suf in ("ing", "ed", "s"):
        if v.endswith(suf) and len(v) > len(suf) + 2:
            b = v[:-len(suf)]
            if len(b) > 2 and b[-1] == b[-2] and b[-1] not in "lsz":
                b = b[:-1]                      # "getting" -> "get", "shopping" -> "shop"
            return b
    return v


def near(q):
    """(True when close enough to walk, False when not, None when not said; the phrase)."""
    m = NEAR_RX.search(q)
    if m:
        return True, m.group(0)
    m = DIST_RX.search(q)
    if not m:
        return None, ""
    a = m.group(1).lower()
    n = _NUMS.get(a) or float(a) if a not in _NUMS else _NUMS[a]
    u = m.group(2).lower()
    lim = 1000 if u.startswith("m") and not u.startswith("mi") else 1 if u.startswith("k") else \
        3000 if u.startswith(("ft", "fe")) else 1000 if u.startswith("y") else 0.6 if u.startswith("mile") else \
        6 if u.startswith("b") else 15 if u.startswith("mi") else 0
    if (m.group(3) or "").lower() == "drive":
        lim = 0
    return n <= lim, m.group(0)


def norm(s):
    s = (s or "").lower().replace("’", "'").replace("_", " ")
    s = re.sub(r"[^a-z0-9' -]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def strip_art(s):
    return re.sub(r"^(?:a|an|the|some|your|my|one's|someone's) ", "", s)


def singular(w):
    if len(w) <= 3 or w.endswith("ss") or w.endswith("us") or w.endswith("is"):
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if re.search(r"(?:ches|shes|xes|zes|sses|oes)$", w):
        return w[:-2]
    if w.endswith("s"):
        return w[:-1]
    return w


def cn_term(node):
    """'/c/en/car_wash/n/wn/artifact' -> 'car wash'."""
    parts = node.split("/")
    return parts[3].replace("_", " ") if len(parts) > 3 else ""


def fnum(n):
    try:
        return f"{int(round(float(n))):,}"
    except (TypeError, ValueError):
        return str(n)


def km_mi(km):
    return f"{fnum(km)} km ({fnum(km * 0.621371)} mi)"


def haversine(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


# ---- compiling ------------------------------------------------------------------------------------------------------
def _meta(db, **kw):
    db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    for k, v in kw.items():
        db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, json.dumps(v)))


def compile_conceptnet(src, path):
    """The assertions file (gzip CSV, all languages) -> commonsense.db: English to English edges of the relations in
    REL_TEXT, weights of the same edge from several datasets added up."""
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE edges (start TEXT, rel TEXT, end TEXT, weight REAL)")
    agg = {}
    n_in = 0
    opener = gzip.open if src.endswith(".gz") else open
    with opener(src, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            if "\t/c/en/" not in line:
                continue
            p = line.rstrip("\n").split("\t")
            if len(p) < 5 or not p[2].startswith("/c/en/") or not p[3].startswith("/c/en/"):
                continue
            rel = p[1][3:]
            if rel not in REL_TEXT:
                continue
            n_in += 1
            try:
                meta = json.loads(p[4])
            except ValueError:
                continue
            ds = meta.get("dataset", "")
            if ds.startswith(CN_DATASETS_SKIP):
                continue
            if ds.startswith("/d/verbosity") and rel != "Antonym":
                continue
            a, b = cn_term(p[2]), cn_term(p[3])
            if not a or not b or a == b or len(b.split()) > 7 or len(a.split()) > 5:
                continue
            w = float(meta.get("weight") or 1.0)
            k = (a, rel, b)
            agg[k] = agg.get(k, 0.0) + w
    db.executemany("INSERT INTO edges VALUES (?, ?, ?, ?)", ((a, r, b, round(w, 3)) for (a, r, b), w in agg.items()))
    db.execute("CREATE INDEX e_start ON edges(start)")
    db.execute("CREATE INDEX e_end ON edges(end)")
    db.execute("CREATE TABLE concepts AS SELECT start AS term, COUNT(*) AS n FROM edges GROUP BY start")
    db.execute("CREATE UNIQUE INDEX c_term ON concepts(term)")
    _meta(db, version=WORLD_VERSION, edges=len(agg), read=n_in, built=time.time())
    db.commit()
    db.execute("VACUUM")
    db.close()
    return {"edges": len(agg), "read": n_in}


COUNTRY_ALIASES = {
    "US": ["usa", "us", "u s", "america", "united states of america", "the united states", "the us", "the usa"],
    "GB": ["uk", "u k", "britain", "great britain", "england", "the uk"], "NL": ["holland", "the netherlands"],
    "CZ": ["czech republic"], "CI": ["ivory coast"], "KR": ["south korea", "korea"], "KP": ["north korea"],
    "RU": ["russia"], "CD": ["drc", "congo kinshasa", "democratic republic of the congo"],
    "CG": ["congo brazzaville", "republic of the congo"], "MM": ["burma"], "SZ": ["swaziland"], "TL": ["east timor"],
    "VA": ["vatican", "vatican city", "the vatican"], "AE": ["uae", "the uae", "emirates"],
    "MK": ["macedonia"], "TR": ["turkey"], "CV": ["cape verde"], "PS": ["palestine"], "FM": ["micronesia"],
    "BO": ["bolivia"], "VE": ["venezuela"], "IR": ["iran"], "SY": ["syria"], "LA": ["laos"], "VN": ["vietnam"],
    "TW": ["taiwan"], "TZ": ["tanzania"], "MD": ["moldova"], "BN": ["brunei"], "DO": ["dominican republic"],
}
CONTINENTS = {"AF": "Africa", "AS": "Asia", "EU": "Europe", "NA": "North America", "OC": "Oceania",
              "SA": "South America", "AN": "Antarctica"}
LANG_NAMES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian", "pt": "Portuguese",
              "nl": "Dutch", "ru": "Russian", "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "ar": "Arabic",
              "hi": "Hindi", "bn": "Bengali", "ur": "Urdu", "fa": "Persian", "tr": "Turkish", "pl": "Polish",
              "uk": "Ukrainian", "sv": "Swedish", "no": "Norwegian", "nb": "Norwegian", "da": "Danish",
              "fi": "Finnish", "el": "Greek", "he": "Hebrew", "cs": "Czech", "sk": "Slovak", "hu": "Hungarian",
              "ro": "Romanian", "bg": "Bulgarian", "sr": "Serbian", "hr": "Croatian", "sl": "Slovenian",
              "ca": "Catalan", "eu": "Basque", "gl": "Galician", "ga": "Irish", "cy": "Welsh", "is": "Icelandic",
              "lt": "Lithuanian", "lv": "Latvian", "et": "Estonian", "sw": "Swahili", "am": "Amharic",
              "th": "Thai", "vi": "Vietnamese", "id": "Indonesian", "ms": "Malay", "tl": "Tagalog", "fil": "Filipino",
              "ta": "Tamil", "te": "Telugu", "mr": "Marathi", "pa": "Punjabi", "gu": "Gujarati", "ne": "Nepali",
              "si": "Sinhala", "km": "Khmer", "lo": "Lao", "my": "Burmese", "mn": "Mongolian", "ka": "Georgian",
              "hy": "Armenian", "az": "Azerbaijani", "kk": "Kazakh", "uz": "Uzbek", "ps": "Pashto", "ku": "Kurdish",
              "so": "Somali", "ha": "Hausa", "yo": "Yoruba", "ig": "Igbo", "zu": "Zulu", "xh": "Xhosa", "af": "Afrikaans",
              "mt": "Maltese", "lb": "Luxembourgish", "sq": "Albanian", "mk": "Macedonian", "bs": "Bosnian",
              "be": "Belarusian", "rm": "Romansh", "mg": "Malagasy", "ln": "Lingala", "rw": "Kinyarwanda",
              "ti": "Tigrinya", "dz": "Dzongkha", "dv": "Dhivehi", "mi": "Maori", "sm": "Samoan", "to": "Tongan",
              "fj": "Fijian", "ht": "Haitian Creole", "qu": "Quechua", "gn": "Guarani", "ay": "Aymara"}


def parse_country_info(text):
    """countryInfo.txt -> [dict]. Tab separated; lines starting with # are comments."""
    out = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        p = line.split("\t")
        if len(p) < 18:
            continue
        out.append({"iso": p[0], "iso3": p[1], "name": p[4], "capital": p[5], "area": p[6], "population": p[7],
                    "continent": p[8], "tld": p[9], "currency_code": p[10], "currency": p[11], "phone": p[12],
                    "languages": p[15], "geonameid": p[16], "neighbours": p[17]})
    return out


def parse_admin1(text):
    """admin1CodesASCII.txt -> {'US.MD': 'Maryland'}."""
    out = {}
    for line in text.splitlines():
        p = line.split("\t")
        if len(p) >= 2 and "." in p[0]:
            out[p[0]] = p[1]
    return out


def iter_cities(fobj):
    """cities*.txt rows (the geoname table format) as dicts."""
    for line in io.TextIOWrapper(fobj, encoding="utf-8", errors="replace"):
        p = line.rstrip("\n").split("\t")
        if len(p) < 19:
            continue
        yield {"id": p[0], "name": p[1], "ascii": p[2], "alt": p[3], "lat": p[4], "lon": p[5], "fcode": p[7],
               "cc": p[8], "admin1": p[10], "population": p[14], "elevation": p[15] or p[16], "tz": p[17]}


def languages_text(codes):
    names = []
    for c in (codes or "").split(","):
        base = c.split("-")[0].strip().lower()
        n = LANG_NAMES.get(base)
        if n and n not in names:
            names.append(n)
    return ", ".join(names[:5])


def compile_geonames(raw, path):
    if os.path.exists(path):
        os.remove(path)
    with open(os.path.join(raw, "countryInfo.txt"), encoding="utf-8", errors="replace") as f:
        countries = parse_country_info(f.read())
    with open(os.path.join(raw, "admin1CodesASCII.txt"), encoding="utf-8", errors="replace") as f:
        admin1 = parse_admin1(f.read())
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE countries (iso TEXT PRIMARY KEY, name TEXT, capital TEXT, area REAL, population INTEGER, "
               "continent TEXT, currency TEXT, currency_code TEXT, phone TEXT, tld TEXT, languages TEXT, "
               "neighbours TEXT)")
    db.execute("CREATE TABLE regions (code TEXT PRIMARY KEY, cc TEXT, name TEXT)")
    db.execute("CREATE TABLE places (id INTEGER PRIMARY KEY, name TEXT, cc TEXT, admin1 TEXT, lat REAL, lon REAL, "
               "population INTEGER, elevation INTEGER, tz TEXT, fcode TEXT)")
    db.execute("CREATE TABLE names (norm TEXT, kind TEXT, ref TEXT, pop INTEGER)")
    names = []
    for c in countries:
        db.execute("INSERT INTO countries VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (c["iso"], c["name"], c["capital"], float(c["area"] or 0), int(float(c["population"] or 0)),
                    c["continent"], c["currency"], c["currency_code"], c["phone"], c["tld"],
                    languages_text(c["languages"]), c["neighbours"]))
        pop = int(float(c["population"] or 0))
        for n in {norm(c["name"]), norm(re.sub(r"^the ", "", c["name"], flags=re.I))} | \
                {norm(a) for a in COUNTRY_ALIASES.get(c["iso"], [])}:
            if n:
                names.append((n, "country", c["iso"], pop + 10 ** 10))
    for code, name in admin1.items():
        cc = code.split(".")[0]
        db.execute("INSERT OR REPLACE INTO regions VALUES (?,?,?)", (code, cc, name))
        names.append((norm(name), "region", code, 10 ** 9 if cc == "US" else 10 ** 8))
    n_places = 0
    zpath = os.path.join(raw, "cities5000.zip")
    with zipfile.ZipFile(zpath) as z:
        member = next(m for m in z.namelist() if m.endswith(".txt"))
        with z.open(member) as f:
            for r in iter_cities(f):
                try:
                    pop = int(r["population"] or 0)
                    elev = int(float(r["elevation"])) if r["elevation"] not in ("", None) else None
                except ValueError:
                    pop, elev = 0, None
                db.execute("INSERT OR REPLACE INTO places VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (int(r["id"]), r["name"], r["cc"], r["admin1"], float(r["lat"]), float(r["lon"]), pop, elev,
                            r["tz"], r["fcode"]))
                n_places += 1
                for n in {norm(r["name"]), norm(r["ascii"])}:
                    if n:
                        names.append((n, "place", r["id"], pop))
    db.executemany("INSERT INTO names VALUES (?,?,?,?)", names)
    db.execute("CREATE INDEX n_norm ON names(norm)")
    db.execute("CREATE INDEX p_admin ON places(cc, admin1, fcode)")
    _meta(db, version=WORLD_VERSION, countries=len(countries), regions=len(admin1), places=n_places, built=time.time())
    db.commit()
    db.close()
    return {"countries": len(countries), "regions": len(admin1), "places": n_places}


WN_POS = {"n": "noun", "v": "verb", "a": "adjective", "s": "adjective", "r": "adverb"}


def compile_words(raw, path):
    """Open English WordNet (WN-LMF XML) and the Wiktionary English extract (JSON lines) -> words.db."""
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE wn (word TEXT, pos TEXT, rank INTEGER, gloss TEXT, synonyms TEXT, antonyms TEXT, "
               "example TEXT)")
    db.execute("CREATE TABLE wk (word TEXT, pos TEXT, glosses TEXT, forms TEXT, ipa TEXT, syn TEXT, ant TEXT)")
    db.execute("CREATE TABLE formof (form TEXT, lemma TEXT, tags TEXT)")
    report = {}
    wnp = os.path.join(raw, "wordnet.xml.gz")
    if os.path.exists(wnp):
        report["wordnet"] = _compile_wordnet(wnp, db)
    for name in ("wiktionary.jsonl", "wiktionary-raw.jsonl.gz"):
        p = os.path.join(raw, name)
        if os.path.exists(p):
            report["wiktionary"] = _compile_wiktionary(p, db)
            break
    db.execute("CREATE INDEX wn_word ON wn(word)")
    db.execute("CREATE INDEX wk_word ON wk(word)")
    db.execute("CREATE INDEX fo_form ON formof(form)")
    _meta(db, version=WORLD_VERSION, built=time.time(), **report)
    db.commit()
    db.close()
    return report


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _compile_wordnet(src, db):
    """WN-LMF: LexicalEntry (Lemma writtenForm, Sense synset=...) and Synset (Definition, Example, relations)."""
    entries = []                 # (lemma, pos, [(sense_id, synset_id, [antonym sense ids])])
    synsets = {}                 # id -> (pos, definition, example)
    sense_lemma = {}
    with gzip.open(src, "rb") as f:
        for _, el in ET.iterparse(f, events=("end",)):
            t = _local(el.tag)
            if t == "LexicalEntry":
                lemma_el = next((c for c in el if _local(c.tag) == "Lemma"), None)
                if lemma_el is None:
                    el.clear()
                    continue
                lemma = lemma_el.get("writtenForm") or ""
                pos = lemma_el.get("partOfSpeech") or ""
                senses = []
                for c in el:
                    if _local(c.tag) != "Sense":
                        continue
                    ants = [r.get("target") for r in c if _local(r.tag) == "SenseRelation"
                            and r.get("relType") == "antonym"]
                    senses.append((c.get("id"), c.get("synset"), ants))
                    sense_lemma[c.get("id")] = lemma
                entries.append((lemma, pos, senses))
                el.clear()
            elif t == "Synset":
                d = next((c.text for c in el if _local(c.tag) == "Definition"), "") or ""
                ex = next((c.text for c in el if _local(c.tag) == "Example"), "") or ""
                synsets[el.get("id")] = (el.get("partOfSpeech") or "", d.strip(), ex.strip().strip('"'))
                el.clear()
    members = {}
    for lemma, pos, senses in entries:
        for _, sid, _ in senses:
            members.setdefault(sid, []).append(lemma)
    rows = 0
    for lemma, pos, senses in entries:
        for rank, (sense_id, sid, ants) in enumerate(senses):
            s = synsets.get(sid)
            if not s:
                continue
            syn = [m for m in members.get(sid, []) if m.lower() != lemma.lower()][:6]
            ant = [sense_lemma[a] for a in ants if a in sense_lemma][:4]
            db.execute("INSERT INTO wn VALUES (?,?,?,?,?,?,?)", (norm(lemma), WN_POS.get(pos, pos), rank, s[1],
                                                                 json.dumps(syn), json.dumps(ant), s[2][:200]))
            rows += 1
    return {"lemmas": len(entries), "senses": rows, "synsets": len(synsets)}


FORM_SKIP_TAGS = {"table-tags", "inflection-template", "class", "romanization", "canonical", "multiword-construction"}


def _compile_wiktionary(src, db):
    opener = gzip.open if src.endswith(".gz") else open
    n, kept, forms_n = 0, 0, 0
    batch, fbatch = [], []
    with opener(src, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"lang_code": "en"' not in line and '"lang_code":"en"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("lang_code") != "en" or not e.get("word") or not e.get("pos"):
                continue
            n += 1
            word = norm(e["word"])
            if not word or len(word) > 60:
                continue
            glosses, formof = [], []
            for s in e.get("senses") or []:
                for fo in s.get("form_of") or s.get("alt_of") or []:
                    if fo.get("word"):
                        formof.append((norm(fo["word"]), ",".join(t for t in s.get("tags") or [] if len(t) < 30)))
                g = (s.get("glosses") or [""])[-1]
                if g and not s.get("form_of") and len(glosses) < 4:
                    glosses.append(g[:220])
            for lemma, tags in formof[:3]:
                if lemma and lemma != word:
                    fbatch.append((word, lemma, tags))
            forms = []
            for fm in e.get("forms") or []:
                tags = [t for t in fm.get("tags") or []]
                form = fm.get("form") or ""
                if not form or form.startswith("-") or set(tags) & FORM_SKIP_TAGS or norm(form) == word:
                    continue
                forms.append([form, " ".join(tags)])
                if len(forms) >= 8:
                    break
            for fm in forms:
                fbatch.append((norm(fm[0]), word, fm[1]))
            forms_n += len(forms)
            if not glosses and not forms:
                continue
            ipa = next((s.get("ipa") for s in e.get("sounds") or [] if s.get("ipa")), "")
            syn = [x.get("word") for x in (e.get("synonyms") or []) if x.get("word")][:6]
            ant = [x.get("word") for x in (e.get("antonyms") or []) if x.get("word")][:4]
            batch.append((word, e["pos"], json.dumps(glosses), json.dumps(forms), ipa, json.dumps(syn),
                          json.dumps(ant)))
            kept += 1
            if len(batch) >= 5000:
                db.executemany("INSERT INTO wk VALUES (?,?,?,?,?,?,?)", batch)
                db.executemany("INSERT INTO formof VALUES (?,?,?)", fbatch)
                batch, fbatch = [], []
    db.executemany("INSERT INTO wk VALUES (?,?,?,?,?,?,?)", batch)
    db.executemany("INSERT INTO formof VALUES (?,?,?)", fbatch)
    return {"entries": n, "kept": kept, "forms": forms_n}


# ---- reading --------------------------------------------------------------------------------------------------------
def _open(path):
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    meta = {k: json.loads(v) for k, v in db.execute("SELECT k, v FROM meta").fetchall()}
    return db, meta


VEHICLES = set("car truck van suv jeep motorcycle motorbike scooter bike bicycle boat trailer rv bus".split())
MODIFIERS = set("metal plastic glass wooden wood paper steel iron ceramic stone rubber cotton leather silver gold "
                "copper aluminum aluminium tin red blue green yellow black white brown orange purple pink gray grey "
                "big small large tiny huge little old new".split())
CONTAINER = r"(?:cup|mug|glass|bottle|jar|bucket|bowl|can|pot|pail|vase|tumbler|flask|thermos|container|pitcher)"
HINTS = [
    # a container with no bottom and a closed top is still a container: upside down, the closed top is the floor
    (re.compile(r"\b" + CONTAINER + r"\b", re.I),
     re.compile(r"\b(?:(?:bottom|base)\b[^.?!]{0,30}\b(?:missing|gone|open|cut off|removed|broken off|has a hole|"
                r"is a hole)|no (?:bottom|base)|(?:missing|without a|without the|open) (?:bottom|base))", re.I),
     re.compile(r"\b(?:top|lid|opening|mouth)\b[^.?!]{0,30}\b(?:sealed|closed|welded|shut|covered|blocked|solid)|"
                r"\b(?:sealed|closed|welded|solid) (?:top|lid)\b|no (?:opening|top hole)", re.I),
     "- container with an open bottom and a closed top [common sense]: turn it upside down; the sealed top "
     "becomes the bottom and the open end becomes the top, so it holds a drink again"),
]


def hint_lines(question):
    """Short reasoning nudges for everyday puzzles that facts alone don't settle."""
    q = question or ""
    return [line for rxs in HINTS for line in [rxs[-1]] if all(rx.search(q) for rx in rxs[:-1])]


class CommonSense:
    def __init__(self, path, words=None):
        self.db, self.meta = _open(path)
        self.words = words

    def has(self, term):
        r = self.db.execute("SELECT n FROM concepts WHERE term = ?", (term,)).fetchone()
        return r[0] if r else 0

    def concepts(self, question, limit=4):
        """The question's things, longest names first: [(term, start token, end token)]."""
        toks = norm(question).split()
        used = [False] * len(toks)
        found = []
        for size in (4, 3, 2, 1):
            for i in range(len(toks) - size + 1):
                if any(used[i:i + size]):
                    continue
                span = toks[i:i + size]
                if span[0] in STOP or span[-1] in STOP:
                    continue
                if size == 1 and (span[0] in WEAK_SINGLE or span[0].isdigit() or len(span[0]) < 3):
                    continue
                cands = [" ".join(span)]
                sg = " ".join(span[:-1] + [singular(span[-1])])
                if sg != cands[0]:
                    cands.append(sg)
                if self.words is not None and size == 1:
                    cands += [x for x in self.words.lemmas(span[0]) if x not in cands]
                for c in cands:
                    n = self.has(c)
                    if n >= (1 if size > 1 else 3):
                        found.append((c, i, i + size, n))
                        for j in range(i, i + size):
                            used[j] = True
                        break
        found.sort(key=lambda x: (-(x[2] - x[1]), x[1]))
        weak = lambda c, i, j: (j - i) == 1 and (c in ACTION_WORDS or toks[i] in ACTION_WORDS)
        if any(not weak(c, i, j) for c, i, j, n in found):
            found = [f for f in found if not weak(f[0], f[1], f[2])]
        else:
            return []                    # only everyday verbs: nothing worth looking up
        starts = {i for c, i, j, n in found}
        # "a metal cup": the material in front of a thing only describes it ("metal is a kind of music")
        found = [f for f in found if not (f[2] - f[1] == 1 and f[0] in MODIFIERS and f[2] in starts)]
        out, seen = [], set()
        for c, i, j, n in found:
            if c not in seen:
                seen.add(c)
                out.append((c, i, j))
        return out[:limit]

    def facts(self, term, qwords, n=6):
        rows = self.db.execute("SELECT rel, end, weight FROM edges WHERE start = ? ORDER BY weight DESC LIMIT 400",
                               (term,)).fetchall()
        rev = self.db.execute("SELECT rel, start, weight FROM edges WHERE end = ? AND rel IN ('PartOf', 'HasA', "
                              "'MadeOf', 'AtLocation') ORDER BY weight DESC LIMIT 100", (term,)).fetchall()
        scored = []
        tw = set(term.split())
        for rel, end, w in rows:
            ew = set(end.split())
            bonus = 3.0 if ew & qwords else 0.0
            if len(ew) > 4 or (rel == "IsA" and len(ew) > 3):
                continue                 # long free-text edges are mostly one person's odd sentence
            if rel in ("PartOf", "IsA") and tw <= ew:
                continue                 # "banana is part of dwarf banana": taxonomy, not a fact
            scored.append((REL_RANK.get(rel, 1.0) * min(w, 6.0) + bonus, REL_TEXT[rel].format(end), rel, end))
        for rel, start, w in rev:
            if rel not in REVERSE or tw <= set(start.split()) or len(start.split()) > 3:
                continue
            bonus = 3.0 if set(start.split()) & qwords else 0.0
            if not bonus and rel == "AtLocation":
                continue                 # "a kitchen is where you find ..." a hundred things: only what's asked
            scored.append((REL_RANK.get(rel, 1.0) * 0.8 * min(w, 6.0) + bonus, REVERSE[rel].format(start), rel, start))
        scored.sort(key=lambda x: -x[0])
        out, seen_end, per_rel = [], set(), {}
        for s, text, rel, end in scored:
            key = singular(end)
            if key in seen_end or per_rel.get(rel, 0) >= 2:
                continue
            seen_end.add(key)
            per_rel[rel] = per_rel.get(rel, 0) + 1
            out.append((text, rel, end))
            if len(out) >= n:
                break
        return out

    # ---- errands ------------------------------------------------------------------------------------------------
    def _services(self, place):
        """[(verb, thing, weight)] of what a place does to things: car wash -> ("wash", "car", 2.0)."""
        rows = self.db.execute("SELECT end, weight FROM edges WHERE start=? AND rel IN ('CapableOf','UsedFor') "
                               "ORDER BY weight DESC LIMIT 40", (place,)).fetchall()
        out = []
        for e, w in rows:
            ws = e.split()
            if not 2 <= len(ws) <= 6:
                continue
            # "filling up car with gas": the vehicle in the phrase is what the place works on, not its last word
            objs = [singular(x) for x in ws[1:] if x not in STOP and x not in ("up", "with", "for", "into", "out")]
            veh = [x for x in objs if x in VEHICLES]
            if veh or objs:
                out.append((ws[0], veh[0] if veh else objs[-1], w))
        return out

    def _isa(self, term, hops=2):
        seen, front = set(), {term}
        for _ in range(hops):
            front = {e for t in front for (e,) in self.db.execute(
                "SELECT end FROM edges WHERE start=? AND rel='IsA' ORDER BY weight DESC LIMIT 15", (t,))} - seen
            seen |= front
        return seen

    def _kind(self, t):
        up = self._isa(t) | {t}
        if t in VEHICLES or up & VEHICLE_ROOTS:
            return "vehicle"
        if t in ANIMALS or up & ANIMAL_ROOTS:
            return "animal"
        return "object"

    def _forms(self, w):
        f = {w, singular(w)} | set(self.words.lemmas(w) if self.words is not None else [])
        return f | {x for y in list(f) for x in self._isa(y, 1)}

    def _destination(self, toks, cons):
        """(place, thing): a named place ("to the vet", "the gas station is two blocks away"), or one found from what
        the question does ("get my car washed ... the place": wash car -> car wash; the car is the thing)."""
        for term, i, j in cons:
            if not self._services(term):
                continue
            after = " ".join(toks[j:j + 8])
            if toks[max(0, i - 2):i] in (["to", "the"], ["to", "a"], ["at", "the"]) or \
                    (toks[j:j + 1] == ["is"] and (NEAR_RX.search(after) or DIST_RX.search(after))) or \
                    toks[max(0, i - 1):i] == ["the"]:
                return term, None
        for v in toks:
            for lv in {v} | set(self.words.lemmas(v) if self.words is not None else []):
                for term, _, _ in cons:
                    for o in (term, term + "s"):
                        r = self.db.execute("SELECT start FROM edges WHERE end=? AND rel IN ('CapableOf','UsedFor') "
                                            "ORDER BY weight DESC LIMIT 1", (f"{lv} {o}",)).fetchone()
                        if r:
                            return r[0], term
        return None, None

    def _needed(self, place, q, qforms, purpose):
        m = BRING_RX.search(q) or WITH_RX.search(q)
        if m:
            return singular(m.group(1).split()[-1])
        if purpose:
            return None                  # "to buy a snack": the errand isn't the place's own service
        allsvc = self._services(place)
        # what the place sells or gives you ("sell gas", "get gas") is never something you bring there
        provided = {o for v, o, w in allsvc if _verb(v) in PROVIDE_VERBS}
        svc = [(v, o, w) for v, o, w in allsvc if _verb(v) not in PROVIDE_VERBS | ACTIVITY_VERBS and o not in provided]
        svc.sort(key=lambda x: (self._kind(x[1]) != "vehicle", -x[2]))
        named = [o for v, o, w in svc if o in qforms or o in place.split()]
        if named:
            return named[0]
        objs = [o for _, o, _ in svc]
        for v, o, w in svc:              # not named: only a strong edge (a dry cleaner cleans clothes)
            if objs.count(o) >= 2 or w >= 2:
                return o
        return None

    def errand(self, question, cons):
        """The '- walk or drive [common sense]: ...' verdict for an errand, or []."""
        if not MODE_Q.search(question or ""):
            return []
        q = norm(question)
        toks = q.split()
        place, thing = self._destination(toks, cons)
        if not place:
            return []
        p = PURPOSE_RX.search(q)
        purpose = bool(p) and p.group(1) not in {o for _, o, _ in self._services(place)}
        qforms = set()
        for w in toks:
            if w not in STOP:
                qforms |= self._forms(w)
        thing = thing or self._needed(place, q, qforms, purpose)
        if not thing:
            return []                    # the park, the library with nothing to return: no verdict
        kind, (close, how) = self._kind(thing), near(q)
        d = f"it's {how}" if how else "it's close"
        if kind == "vehicle":
            go = "ride" if thing in ("bike", "bicycle", "motorcycle", "motorbike", "scooter") else "drive"
            return [f"- walk or drive [common sense]: the {thing} itself has to be at the {place}, so {go} it there, "
                    f"however close it is; walking there leaves the {thing} behind"]
        if kind == "animal":
            if SICK_RX.search(q) or close is False:
                how_go = "drive it there (in a carrier if it's small)"
            else:
                how_go = f"{d}, so walk it there if it can walk that far, or drive if it's sick, hurt or small"
            return [f"- walk or drive [common sense]: the {thing} has to go to the {place} too, so bring it; {how_go}"]
        them = "them" if thing.endswith("s") else "it"
        verb = "have" if thing.endswith("s") else "has"
        go = (f"{d}, so walk and carry {them} unless there's a lot or it's heavy" if close is not False
              else f"drive and take {them} along")
        return [f"- walk or drive [common sense]: the {thing} {verb} to be taken to the {place}, so bring {them}; {go}"]

    def lines(self, question):
        q = norm(question)
        cons = self.concepts(question)
        if not cons:
            return []
        toks = q.split()
        qwords = {w for w in toks if w not in STOP} | {singular(w) for w in toks if w not in STOP}
        out = []
        try:
            verdict = self.errand(question, cons)
        except Exception as e:  # noqa: BLE001
            log.warning("errand: %s", e)
            verdict = []
        for k, (term, i, j) in enumerate(cons):
            own = set(term.split())
            facts = self.facts(term, qwords - own, n=6 if k == 0 else 4)
            if not facts:
                continue
            parts = [t for t, _, _ in facts]
            out.append(f"- {term} [ConceptNet]: " + "; ".join(parts))
        return verdict + hint_lines(question) + out[:3]


class Geo:
    def __init__(self, path):
        self.db, self.meta = _open(path)

    def _names(self, question):
        """[(kind, ref, matched text, start)] for the country, region and place names in the question."""
        toks = norm(question).split()
        orig = re.findall(r"[A-Za-z0-9'’.-]+", question or "")
        caps = {norm(w) for w in orig if w[:1].isupper()}
        used = [False] * len(toks)
        found = []
        for size in (4, 3, 2, 1):
            for i in range(len(toks) - size + 1):
                if any(used[i:i + size]):
                    continue
                n = " ".join(toks[i:i + size])
                if size == 1 and (n in STOP or len(n) < 3):
                    continue
                rows = self.db.execute("SELECT kind, ref, pop FROM names WHERE norm = ? ORDER BY pop DESC LIMIT 5",
                                       (n,)).fetchall()
                if not rows:
                    continue
                kind, ref, pop = rows[0]
                city = next((r for r in rows if r[0] == "place" and r[2] >= 100_000), None)
                if kind == "region" and city and re.search(r"\btime ?zone|\blocal time|\bwhat time is it|\belevation|"
                                                           r"\baltitude|\bhow (?:far|high)|\bdistance|\bweather",
                                                           question or "", re.I):
                    kind, ref, pop = city     # "the time zone in Madrid": the city, not the region of Madrid (round 7)
                    rows = [city] + [r for r in rows if r is not city]
                if kind == "place" and size == 1 and n not in caps and pop < 1_000_000:
                    continue             # "reading", "mobile", "nice": a town only when written with a capital
                if kind == "region" and size == 1 and n not in caps:
                    continue
                found.append((kind, ref, n, i, [r for r in rows]))
                for j in range(i, i + size):
                    used[j] = True
        found.sort(key=lambda x: x[3])
        return found

    def known(self, word, min_pop=50_000):
        """Is this one word a country, a region or a sizeable city ("Rome", "Peru", "Ohio")?"""
        n = norm(word or "")
        if not n or " " in n:
            return False
        row = self.db.execute("SELECT 1 FROM names WHERE norm = ? AND (kind != 'place' OR pop >= ?) LIMIT 1",
                              (n, min_pop)).fetchone()
        return row is not None

    def country(self, iso):
        return self.db.execute("SELECT iso, name, capital, area, population, continent, currency, currency_code, "
                               "phone, tld, languages, neighbours FROM countries WHERE iso = ?", (iso,)).fetchone()

    def cname(self, iso):
        r = self.db.execute("SELECT name FROM countries WHERE iso = ?", (iso,)).fetchone()
        return r[0] if r else iso

    def country_line(self, iso):
        c = self.country(iso)
        if not c:
            return ""
        _, name, cap, area, pop, cont, cur, cur_code, phone, tld, langs, nb = c
        bits = []
        if cap:
            bits.append(f"capital {cap}")
        if pop:
            bits.append(f"population {fnum(pop)}")
        if area:
            bits.append(f"area {fnum(area)} km² ({fnum(area * 0.386102)} sq mi)")
        if cont:
            bits.append(f"in {CONTINENTS.get(cont, cont)}")
        if cur:
            bits.append(f"currency {cur} ({cur_code})")
        if langs:
            bits.append(f"languages {langs}")
        neigh = [self.cname(x) for x in (nb or "").split(",") if x]
        bits.append(("borders " + ", ".join(sorted(neigh))) if neigh else "borders no other country by land")
        if phone:
            bits.append(f"calling code +{phone.lstrip('+')}")
        return f"- {name} [GeoNames]: " + "; ".join(bits)

    def place(self, pid):
        return self.db.execute("SELECT id, name, cc, admin1, lat, lon, population, elevation, tz, fcode FROM places "
                               "WHERE id = ?", (int(pid),)).fetchone()

    def region_name(self, cc, admin1):
        r = self.db.execute("SELECT name FROM regions WHERE code = ?", (f"{cc}.{admin1}",)).fetchone()
        return r[0] if r else ""

    def place_line(self, p):
        pid, name, cc, admin1, lat, lon, pop, elev, tz, fcode = p
        where = ", ".join(x for x in (self.region_name(cc, admin1), self.cname(cc)) if x)
        bits = [f"{'capital' if fcode == 'PPLC' else 'city'} in {where}"]
        if fcode == "PPLA":
            bits.append(f"capital of {self.region_name(cc, admin1) or 'its region'}")
        if pop:
            bits.append(f"population {fnum(pop)}")
        if elev is not None:
            bits.append(f"elevation {fnum(elev)} m")
        if tz:
            bits.append(f"time zone {tz}")
        bits.append(f"at {lat:.2f}, {lon:.2f}")
        return f"- {name} [GeoNames]: " + "; ".join(bits)

    def region_line(self, code):
        r = self.db.execute("SELECT cc, name FROM regions WHERE code = ?", (code,)).fetchone()
        if not r:
            return ""
        cc, name = r
        a1 = code.split(".", 1)[1]
        kind = "state" if cc in ("US", "AU", "BR", "MX", "IN", "DE", "MY", "NG") else "province" \
            if cc in ("CA", "CN", "AR", "ZA") else "region"
        cap = self.db.execute("SELECT name FROM places WHERE cc = ? AND admin1 = ? AND fcode = 'PPLA' ORDER BY "
                              "population DESC LIMIT 1", (cc, a1)).fetchone()
        big = self.db.execute("SELECT name, population FROM places WHERE cc = ? AND admin1 = ? ORDER BY population "
                              "DESC LIMIT 3", (cc, a1)).fetchall()
        bits = [f"{kind} of {self.cname(cc)}"]
        if cap:
            bits.append(f"capital {cap[0]}")
        if big:
            bits.append("largest cities " + ", ".join(f"{n} ({fnum(p)})" for n, p in big))
        return f"- {name} [GeoNames]: " + "; ".join(bits)

    def lines(self, question):
        if not GEO_CUE.search(question or ""):
            return []
        found = self._names(question)
        if not found:
            return []
        out = []
        isos = [ref for kind, ref, *_ in found if kind == "country"]
        for iso in isos[:4]:
            line = self.country_line(iso)
            if line and line not in out:
                out.append(line)
        if len(isos) >= 2 and re.search(r"\b(?:border|borders|bordering|neighbou?r)", question or "", re.I):
            sets = []
            for iso in isos:
                c = self.country(iso)
                sets.append({x for x in (c[11] or "").split(",") if x} if c else set())
            both = set.intersection(*sets) - set(isos) if sets else set()
            names = " and ".join(self.cname(i) for i in isos)
            if both:
                parts = []
                for b in sorted(both, key=self.cname):
                    c = self.country(b)
                    parts.append(f"{self.cname(b)}" + (f" (capital {c[2]})" if c and c[2] else ""))
                out.insert(0, f"- bordering both {names} [GeoNames]: " + ", ".join(parts))
            else:
                out.insert(0, f"- bordering both {names} [GeoNames]: no country borders all of them")
                if len(isos) == 2 and isos[1] in sets[0]:
                    out.insert(1, f"- {self.cname(isos[0])} and {self.cname(isos[1])} [GeoNames]: border each other")
        places = []
        for kind, ref, n, i, rows in found:
            if kind == "region":
                line = self.region_line(ref)
                if line and line not in out:
                    out.append(line)
            elif kind == "place":
                p = self.place(ref)
                if p:
                    places.append(p)
                    out.append(self.place_line(p))
        if len(places) >= 2 and re.search(r"\b(?:far|distance|between|miles|kilometers|km)\b", question or "", re.I):
            a, b = places[0], places[1]
            out.insert(0, f"- distance from {a[1]} to {b[1]} [GeoNames]: {km_mi(haversine((a[4], a[5]), (b[4], b[5])))}"
                          " in a straight line (by road is longer)")
        return out[:6]


WORD_PATTERNS = [
    (re.compile(r"\b(?:plural|singular|past tense|past participle|present participle|participle|gerund|"
                r"comparative|superlative|third person)(?: form)? (?:of|for) (?:the word )?['\"“]?([a-z][a-z' -]{0,40}?)"
                r"['\"”]?(?:[?.!,]|$| in | and )", re.I), "forms"),
    (re.compile(r"\b(?:synonyms?|another word|other words?|similar word) (?:of|for) (?:the word )?['\"“]?"
                r"([a-z][a-z' -]{0,40}?)['\"”]?(?:[?.!,]|$)", re.I), "syn"),
    (re.compile(r"\b(?:antonyms?|opposite) (?:of|for) (?:the word )?['\"“]?([a-z][a-z' -]{0,40}?)['\"”]?(?:[?.!,]|$)",
                re.I), "ant"),
    (re.compile(r"\b(?:pronounce|pronunciation of|say) (?:the word )?['\"“]?([a-z][a-z' -]{0,40}?)['\"”]?(?:[?.!,]|$)",
                re.I), "ipa"),
    (re.compile(r"\bwhat (?:does|do|did) (?:the word |the term |the phrase )?['\"“]?([a-z][a-z' -]{0,40}?)['\"”]? "
                r"(?:mean|means|stand for)\b", re.I), "def"),
    (re.compile(r"\b(?:define|definition of|defintion of|meaning of|what is the meaning of|what's the meaning of) "
                r"(?:the word |the term )?['\"“]?([a-z][a-z' -]{0,40}?)['\"”]?(?:[?.!,]|$)", re.I), "def"),
    (re.compile(r"\bwhat part of speech is ['\"“]?([a-z][a-z' -]{0,40}?)['\"”]?(?:[?.!,]|$)", re.I), "def"),
    (re.compile(r"\bis ['\"“]?([a-z][a-z'-]{0,30})['\"”]? a (?:real )?word\b", re.I), "def"),
]


class Words:
    def __init__(self, path):
        self.db, self.meta = _open(path)

    def lemmas(self, word):
        """'washed' -> ['wash'], 'geese' -> ['goose'] (from Wiktionary's form-of entries)."""
        rows = self.db.execute("SELECT lemma FROM formof WHERE form = ? LIMIT 6", (norm(word),)).fetchall()
        out = []
        for (lem,) in rows:
            if lem and lem not in out:
                out.append(lem)
        return out[:3]

    def target(self, question):
        for rx, kind in WORD_PATTERNS:
            m = rx.search(question or "")
            if m:
                w = strip_art(norm(m.group(1)))
                if w and w not in STOP:
                    return w, kind
        return None, None

    def wordnet(self, word, n=3):
        return self.db.execute("SELECT pos, gloss, synonyms, antonyms, example FROM wn WHERE word = ? ORDER BY rank "
                               "LIMIT 12", (word,)).fetchall()[:n * 2]

    def wiktionary(self, word):
        return self.db.execute("SELECT pos, glosses, forms, ipa, syn, ant FROM wk WHERE word = ? LIMIT 6",
                               (word,)).fetchall()

    def wn_line(self, word, kind, n=3):
        rows = self.wordnet(word, n)
        if not rows:
            return ""
        parts, seen_pos, syn_all, ant_all = [], {}, [], []
        for pos, gloss, syn, ant, ex in rows:
            if seen_pos.get(pos, 0) >= 2 or len(parts) >= n:
                continue
            seen_pos[pos] = seen_pos.get(pos, 0) + 1
            parts.append(f"{pos}: {gloss}")
            syn_all += [s for s in json.loads(syn or "[]") if s not in syn_all]
            ant_all += [a for a in json.loads(ant or "[]") if a not in ant_all]
        if kind in ("syn", "def") and syn_all:
            parts.append("synonyms " + ", ".join(syn_all[:8]))
        if kind in ("ant", "def") and ant_all:
            parts.append("antonyms " + ", ".join(ant_all[:5]))
        return f"- {word} [WordNet]: " + "; ".join(parts)

    def wk_line(self, word, kind):
        rows = self.wiktionary(word)
        if not rows:
            return ""
        parts = []
        for pos, glosses, forms, ipa, syn, ant in rows[:3]:
            fs = json.loads(forms or "[]")
            if kind == "def":                   # what it means comes first; its forms never stand in for that
                gl = json.loads(glosses or "[]")
                if gl:
                    parts.append(f"{pos}: {gl[0]}")
            if kind == "forms" or kind == "def":
                fx = [f"{t or 'form'} {f}" for f, t in fs[:5]]
                if fx:
                    parts.append(f"{pos} forms: " + ", ".join(fx))
            if kind == "ipa" and ipa:
                parts.append(f"pronounced {ipa}")
                break
            if kind == "syn":
                s = json.loads(syn or "[]")
                if s:
                    parts.append("synonyms " + ", ".join(s))
            if kind == "ant":
                a = json.loads(ant or "[]")
                if a:
                    parts.append("antonyms " + ", ".join(a))
        if kind == "forms":
            lem = self.lemmas(word)
            if lem:
                tags = self.db.execute("SELECT tags FROM formof WHERE form = ? AND lemma = ? LIMIT 1",
                                       (word, lem[0])).fetchone()
                parts.append(f"is the {(tags[0] or 'form').replace(',', ' ')} of {lem[0]}")
        if not parts and kind == "def":
            gl = json.loads(rows[0][1] or "[]")
            if gl:
                parts.append(f"{rows[0][0]}: {gl[0]}")
        return (f"- {word} [Wiktionary]: " + "; ".join(parts[:4])) if parts else ""

    def lines(self, question):
        if not WORD_CUE.search(question or ""):
            return []
        word, kind = self.target(question)
        if not word:
            return []
        out = []
        base = word
        if not self.wordnet(word, 1):
            lem = self.lemmas(word)
            if lem and kind != "forms":
                base = lem[0]
        if kind != "forms" and kind != "ipa":
            ln = self.wn_line(base, kind)
            if ln:
                out.append(ln)
        ln = self.wk_line(word, kind)
        if ln:
            out.append(ln)
        if not out and kind in ("def",):
            ln = self.wk_line(base, kind)
            if ln:
                out.append(ln)
        return out

    def gloss(self, term):
        r = self.db.execute("SELECT pos, gloss FROM wn WHERE word = ? ORDER BY rank LIMIT 1", (term,)).fetchone()
        return f"- {term} [WordNet]: {r[0]}: {r[1]}" if r else ""


class World:
    """Fetches the raw files (each part resumable), compiles a database per part and answers from them."""

    def __init__(self, kdir, opts=None, status=None, save=None, in_window=None, download=None):
        o = opts or {}
        self.dir = kdir
        self.raw = os.path.join(kdir, "world_raw")
        self.paths = {"conceptnet": os.path.join(kdir, "commonsense.db"), "geonames": os.path.join(kdir, "geo.db"),
                      "words": os.path.join(kdir, "words.db")}
        self.want = o.get("knowledge_world", True) is not False
        self.status = status if status is not None else {}
        self._save = save or (lambda: None)
        self.in_window = in_window or (lambda: True)
        self.download = download
        self.cs = self.geo = self.words = None
        self.open()

    @property
    def st(self):
        return self.status.setdefault("world", {"state": "not started"})

    def open(self):
        for attr in ("cs", "geo", "words"):
            obj = getattr(self, attr)
            if obj is not None:
                try:
                    obj.db.close()
                except Exception:  # noqa: BLE001
                    pass
                setattr(self, attr, None)
        try:
            if os.path.exists(self.paths["words"]):
                self.words = Words(self.paths["words"])
        except Exception as e:  # noqa: BLE001
            log.warning("words db not opened: %s", e)
        try:
            if os.path.exists(self.paths["conceptnet"]):
                self.cs = CommonSense(self.paths["conceptnet"], self.words)
        except Exception as e:  # noqa: BLE001
            log.warning("commonsense db not opened: %s", e)
        try:
            if os.path.exists(self.paths["geonames"]):
                self.geo = Geo(self.paths["geonames"])
        except Exception as e:  # noqa: BLE001
            log.warning("geo db not opened: %s", e)

    def ready(self):
        return any(x is not None for x in (self.cs, self.geo, self.words))

    def parts_ready(self):
        return {"conceptnet": self.cs is not None, "geonames": self.geo is not None, "words": self.words is not None}

    def _stale(self):
        for attr in ("cs", "geo", "words"):
            obj = getattr(self, attr)
            if obj is None or (obj.meta.get("version") or 0) < WORLD_VERSION:
                return True
        return False

    def due(self, now=None):
        if not self.want:
            return False
        if self._stale() or self.st.get("pending"):
            return True
        return (now or time.time()) - (self.st.get("fetched") or 0) > REFRESH_DAYS * 86400

    def lines(self, question, everyday_ok=True):
        """Reference lines for a question: geography, then words, then common sense (only for everyday questions:
        "should I walk or drive", "how do I drink from it", "what is a cup used for")."""
        out = []
        everyday_ok = everyday_ok and everyday(question)
        for obj, ok in ((self.geo, True), (self.words, True), (self.cs, everyday_ok)):
            if obj is None or not ok:
                continue
            try:
                got = obj.lines(question)
            except Exception as e:  # noqa: BLE001
                log.warning("world lookup failed: %s", e)
                got = []
            if obj is self.cs and out and not any("[common sense]" in x for x in got):
                break                    # a geography or word question needs no common sense on top (a verdict is
                #                          kept: "the library is around the corner" isn't about a town called that)
            out += got
        return out

    def _part(self, name, **kw):
        p = self.st.setdefault("parts", {}).setdefault(name, {})
        p.update(kw)
        self._save()

    async def _fetch(self, url, dest, respect_window):
        if os.path.exists(dest):
            return True
        return await self.download(url, dest, "world_dl", respect_window=respect_window)

    async def _fetch_any(self, choices, respect_window):
        """[(url, dest)]: the first that downloads; True if one is here, False if the window closed."""
        if any(os.path.exists(d) for _, d in choices):
            return True
        err = None
        for url, dest in choices:
            try:
                return await self._fetch(url, dest, respect_window)
            except Exception as e:  # noqa: BLE001 - a mirror or an old file name gone: try the next
                err = e
                part = dest + ".part"
                if os.path.exists(part) and os.path.getsize(part) == 0:
                    os.remove(part)
        raise err or RuntimeError("no download source")

    async def build(self, force_window=False):
        """Download what's missing (resumable, inside the window unless forced), then compile each part."""
        os.makedirs(self.raw, exist_ok=True)
        st = self.st
        refresh = st.get("fetched") and (time.time() - st["fetched"]) > REFRESH_DAYS * 86400
        st.update(state="downloading", pending=True, error="", tried=time.time())
        self._save()
        rw = not force_window
        finished = True
        for name in PARTS:
            try:
                if refresh:
                    for fn in os.listdir(self.raw):
                        if fn.startswith(name) and os.path.isfile(os.path.join(self.raw, fn)):
                            os.remove(os.path.join(self.raw, fn))
                ok = await getattr(self, "_build_" + name)(rw)
                finished = finished and ok
            except Exception as e:  # noqa: BLE001
                log.exception("world %s", name)
                self._part(name, state="error", error=str(e)[:200])
                finished = False
        self.open()
        st.update(state="ready" if self.ready() else "failed", pending=not finished, finished=time.time(),
                  version=WORLD_VERSION)
        if finished:
            st["fetched"] = time.time()
        self._save()
        return self.ready()

    def _stage(self, part, pairs):
        """A scratch folder holding the raw files under the names the compiler reads (hard links, copies if not)."""
        tmpdir = os.path.join(self.dir, f"world_{part}_tmp")
        shutil.rmtree(tmpdir, ignore_errors=True)
        os.makedirs(tmpdir)
        for src, dst in pairs:
            s, d = os.path.join(self.raw, src), os.path.join(tmpdir, dst)
            if os.path.exists(s):
                try:
                    os.link(s, d)
                except OSError:
                    shutil.copyfile(s, d)
        return tmpdir

    async def _build_conceptnet(self, rw):
        dest = os.path.join(self.raw, "conceptnet-assertions.csv.gz")
        self._part("conceptnet", state="downloading")
        if not await self._fetch(CONCEPTNET_URL, dest, rw):
            self._part("conceptnet", state="download paused")
            return False
        self._part("conceptnet", state="building")
        tmp = self.paths["conceptnet"] + ".tmp"
        rep = await asyncio.to_thread(compile_conceptnet, dest, tmp)
        if self.cs:
            self.cs.db.close()
            self.cs = None
        os.replace(tmp, self.paths["conceptnet"])
        self._part("conceptnet", state="done", **rep)
        return True

    async def _build_geonames(self, rw):
        self._part("geonames", state="downloading")
        for fn in GEO_FILES:
            dest = os.path.join(self.raw, "geonames-" + fn)
            if not await self._fetch(GEONAMES + fn, dest, rw):
                self._part("geonames", state="download paused")
                return False
        self._part("geonames", state="building")
        # compile_geonames reads them by their own names
        tmpdir = self._stage("geonames", [("geonames-" + fn, fn) for fn in GEO_FILES])
        tmp = self.paths["geonames"] + ".tmp"
        try:
            rep = await asyncio.to_thread(compile_geonames, tmpdir, tmp)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        if self.geo:
            self.geo.db.close()
            self.geo = None
        os.replace(tmp, self.paths["geonames"])
        self._part("geonames", state="done", **rep)
        return True

    async def _build_words(self, rw):
        self._part("words", state="downloading")
        wn = os.path.join(self.raw, "words-wordnet.xml.gz")
        wk = [(u, os.path.join(self.raw, fn)) for u, fn in
              zip(WIKTIONARY_URLS, ("words-wiktionary.jsonl", "words-wiktionary-raw.jsonl.gz"))]
        if not (await self._fetch_any([(u, wn) for u in WORDNET_URLS], rw) and await self._fetch_any(wk, rw)):
            self._part("words", state="download paused")
            return False
        self._part("words", state="building")
        tmpdir = self._stage("words", [("words-wordnet.xml.gz", "wordnet.xml.gz"),
                                       ("words-wiktionary.jsonl", "wiktionary.jsonl"),
                                       ("words-wiktionary-raw.jsonl.gz", "wiktionary-raw.jsonl.gz")])
        tmp = self.paths["words"] + ".tmp"
        try:
            rep = await asyncio.to_thread(compile_words, tmpdir, tmp)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        if self.words:
            self.words.db.close()
            self.words = None
        os.replace(tmp, self.paths["words"])
        self._part("words", state="done", **rep)
        return True

    async def compile(self):
        """Rebuild every database from the raw files already here (no downloading)."""
        for name in PARTS:
            try:
                await getattr(self, "_build_" + name)(True)
            except Exception as e:  # noqa: BLE001
                log.exception("world compile %s", name)
                self._part(name, state="error", error=str(e)[:200])
        self.open()
        self.st.update(state="ready" if self.ready() else "failed", version=WORLD_VERSION, finished=time.time())
        self._save()
        return self.ready()


DATA_NOTE = "ConceptNet common sense, GeoNames, WordNet, Wiktionary"
BLOCK_TAG = "REFERENCE DATA (common sense, places and words"


def everyday(question):
    """An everyday how/should/which question that common sense can help with, or a choice of how to get somewhere
    ("walk there or take the car?", "is it quicker to walk or drive?")."""
    return bool(EVERYDAY_Q.search(question or "") or MODE_Q.search(question or ""))


def block(lines):
    if not lines:
        return ""
    return (f"{BLOCK_TAG}: ConceptNet, GeoNames, WordNet, Wiktionary; general facts, not about the user):\n"
            + "\n".join(lines))
