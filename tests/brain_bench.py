"""Brain bench: a scored, deterministic benchmark of what the brain can FIND for realistic questions.

It seeds a real App (no Home Assistant, no models, no network) with a household's worth of data - notes, Files,
pantry, a recipe, medicines and habits, upkeep, trackers, symptoms, workouts, device logs, a tiny USDA food database
and a tiny ConceptNet/GeoNames world kb - and asks ~90 questions, including paraphrases, typos and questions that
must NOT pull in unrelated blocks. For each question it checks what reaches:

  context  - the answering model's context: Mind.context_for (what the brain's own answers read)
  mcp      - Claude over MCP (mind_recall with a write-scope token; Jeeves' /api/recall uses the same lookup())
  brief    - the connected answer's brief (Brief.build), only counted when connect.wants_deep() routes the question
             there, as main.py does

A case passes when every listed surface has every `must` substring (case-insensitive), no `must_not` substring, and
no `max_count` substring more often than allowed. It is a score, not a gate: exit code 0 always.

Three score lines: ORIGINAL, HELD-OUT (the "_h" categories) and their COMBINED total, plus ROUND 2 on its own line
(multi_h: answers that need two or more sources joined in one context; tricky_h: negations, pronoun follow-ups,
double meanings, typos, rambling, privacy, units and dates; negatives_h: near-misses). ROUND 2 is not in COMBINED.
ROUND 3 likewise has its own line (multi3_h: three-hop and cross-source joins; tricky3_h: speech-to-text, mixed
languages, mid-sentence corrections, double negatives, indirect asks, mine vs theirs; negatives3_h: near-misses).
ROUND 4 likewise (multi4_h: personal records joined with the offline reference data - science, survival guides, nearby
places, common sense, GeoNames - and calendar/TickTick date hops; obscure4_h: homophones, emoji, sarcasm, nested
negation, rambling, Spanish, units and word asks; negatives4_h: hypotheticals, idioms, titles, someone else's things,
past vs future, guests). Round 4 also seeds the science, guides and nearby-places data and connects TickTick.
ROUND 5 likewise (multi5_h: chained hops - person -> event -> place -> nearest X - time arithmetic and comparisons
across sources, units with personal data, ordinal references, pronoun chains, contradictions and stale state;
obscure5_h: split and run-together speech-to-text, homophones, French/Hebrew/Yiddish, no-data asks, buried asks,
a second household member's own records; negatives5_h: idioms, songs, films, jokes, quotes, hypotheticals, other
people's things, and privacy between household members). Round 5 seeds a second household member, Noa, and
surfaces "context_noa" / "context_yitz" (the context as each of them sees it).
ROUND 6 likewise (multi6_h: three-hop chains - person -> pet -> its food -> pantry or toxicity - numbers combined
from two sources, temporal reasoning, negation scope and quantifiers, ambiguity memory resolves, commands mixed with
questions, rare reference facts with personal data; obscure6_h: one- and two-word voice asks, spoken numbers,
corrections; negatives6_h: venting, quoted texts, TV characters and celebrities with household names, dreams, other
people's plans, sarcasm, questions about the assistant).
ROUND 7 likewise (multi7_h: four-step and branching chains, aggregation over many records, contradictions between
sources, units/time zones/currency with personal data, implicit context, ambiguity memory can and can't resolve,
household privacy through hops and calendars, rare reference facts with personal data; obscure7_h: a 300-word ramble,
filler words, ALL CAPS, missing spaces, speech-recognition stutters, numbers as words, questions asked twice;
negatives7_h: song lyrics, prayers, poems, children's games, role-play, news, sports, questions about the bench and the
assistant's memory).

  python3 tests/brain_bench.py [results.json]       (default /tmp/brain_bench_results.json)
  python3 tests/brain_bench.py --show "head"        also prints the surfaces of questions containing "head"

Expectations are what a good brain SHOULD surface, not tuned to current behaviour.
"""
import asyncio
import gzip
import io
import json
import os
import re
import sys
import time
import zipfile
from datetime import date, timedelta

# The seeds are relative to now ("lunch at 12:30 today", "7 am wake-up"), so a morning run and an evening run see
# different days. Run as if it were 8 pm, by timezone, so every run sees the same evening; BENCH_REAL_TIME=1 for the
# real local time.
if not os.environ.get("BENCH_REAL_TIME"):
    _utc_h = time.gmtime().tm_hour
    _off = (20 - _utc_h) % 24
    _off = _off - 24 if _off > 12 else _off
    os.environ["TZ"] = f"Etc/GMT{-_off:+d}"
    time.tzset()

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
T0 = time.time()

# ---- an App without Home Assistant (the head of test_review_api.py, as /tmp/braintest/run.py does) -----------------
_src = open(os.path.join(HERE, "test_review_api.py")).read()
_head = _src.split("# ---- the table:")[0].replace("os.path.dirname(os.path.abspath(__file__))", repr(HERE))
_ns = {"__file__": os.path.join(HERE, "test_review_api.py"), "__name__": "harness"}
exec(_head, _ns)
A = _ns["make_app"]()
st = A.mind.store
today = date.today()
NOW = time.time()

from homemind import docs as D  # noqa: E402
from homemind import connect as CN  # noqa: E402

# ======================================================================================================================
# Seeds
# ======================================================================================================================

# ---- notes -----------------------------------------------------------------------------------------------------------
NOTES = [
    ("Router password location", "The router's admin password is taped under the router in the hall closet.", "fact", "home"),
    ("Spare key", "The spare house key is in the fake rock by the back steps.", "fact", "home"),
    ("Gym locker", "Gym locker combination is 14-32-07 (locker 112 at Planet Fitness).", "fact", "personal"),
    ("Dentist", "Dentist is Dr. Okafor at Pikesville Dental, next cleaning on January 14 at 3:30 pm.", "fact", "health"),
    ("Car inspection", "Car inspection booked at Jiffy Lube on Reisterstown Rd, December 18 at 9 am.", "fact", "calendar"),
    ("Dana", "Dana is my sister-in-law; she is allergic to peanuts and her birthday is April 9.", "fact", "people"),
    ("Marcus", "Marcus is my coworker on the design team; he likes single malt scotch and woodworking.", "fact", "people"),
    ("Plumber", "Plumber we trust: Rocco's Plumbing, 410-555-0187, fixed the basement drain last spring.", "fact", "home"),
    ("Journal", "Felt wiped out after the long run on Saturday, slept 10 hours.", "note", "journal"),
    ("Journal", "Quiet Sunday. Hiked the Patapsco trail with Dana, felt calm and rested afterwards.", "note", "journal"),
    ("Journal", "Rough week at work, the deadline moved up and I was anxious most nights.", "note", "journal"),
]
for title, text, kind, shelf in NOTES:
    st.remember(text=text, title=title, kind=kind, shelf=shelf)

# ---- Files (2-4 small manuals and policies) ----------------------------------------------------------------------
A.drive.add("Router manual.txt", b"Netgear R7000 manual.\n\nResetting: hold the Reset button on the back for 10 seconds "
                                 b"until the power light blinks amber.\n", folder="Manuals")
A.drive.add("Car insurance.txt", b"Progressive auto policy.\nPolicy number: GX-4471-209.\nRenews on March 3, 2027. "
                                 b"Deductible $500. Roadside assistance: 1-800-776-4737.\n", folder="Documents")
A.drive.add("Dishwasher manual.txt", b"Bosch 300 Series dishwasher SHE53C85N.\n\nError E24: the drain hose is kinked or "
                                     b"the filter is clogged. Twist out the filter under the lower rack and rinse it.\n",
            folder="Manuals")
A.drive.add("HOA rules.txt", b"Willow Creek HOA rules.\n\nPets: up to two dogs or cats per unit; dogs must be leashed in "
                             b"common areas.\n\nNoise: quiet hours are 10 pm to 7 am.\n", folder="Documents")


# a deterministic stand-in for the e5 meaning model: words that mean the same thing share a dimension
CONCEPTS = [
    {"router", "internet", "modem", "wifi", "netgear", "box", "network"},
    {"reset", "resetting", "restart", "scratch", "factory", "reboot"},
    {"insurance", "policy", "fender", "bender", "accident", "auto", "progressive", "crash", "insurer", "claim"},
    {"dishwasher", "dishes", "draining", "drain", "standing", "water", "e24", "bosch"},
    {"pets", "pet", "dog", "dogs", "cat", "cats", "puppy", "leash", "leashed", "animal", "animals"},
    {"quiet", "noise", "noisy", "loud", "party"},
]


class FakeE5:
    """A topic counts once per text however often its words repeat, so a file section about two topics (pets and quiet
    hours) is still near a question about either one, as a real meaning model's would be."""
    def embed(self, text):
        v = np.zeros(64, dtype=np.float32)
        for w in re.findall(r"[a-z0-9]+", text.lower().split(": ", 1)[-1]):
            c = next((i for i, s in enumerate(CONCEPTS) if w in s), None)
            if c is not None:
                v[c] = 3.0
            else:
                v[8 + sum(map(ord, w)) % 56] += 0.3       # sum of ords, not hash(): the same on every run
        return v / (np.linalg.norm(v) or 1)


A.docs.encoder = lambda: FakeE5()
try:
    A.docs.scan()
except Exception as e:  # noqa: BLE001
    print("docs scan:", e)
A.docs.index_meaning(limit=100)      # the off-topic background passages first (0.75.1)
A.docs.index_meaning(limit=100)
# The fake puts unrelated text near 0 and a shared concept at 0.5-0.95, so 0.5 plays the role the real e5's 0.80 does
# (unrelated e5 text sits around 0.70-0.77). Same choice as tests/test_brain_reach.py.
D.SENSE_MIN = 0.5

# ---- pantry and a recipe -------------------------------------------------------------------------------------------
for name, amt, loc, ub in [
    ("jasmine rice", "2 lb", "pantry", None),
    ("eggs", "8", "fridge", (today + timedelta(days=5)).isoformat()),
    ("spinach", "1 bag", "fridge", (today + timedelta(days=1)).isoformat()),
    ("Stouffer's meat lovers lasagna", "1", "freezer", (today + timedelta(days=120)).isoformat()),
    ("frozen peas", "1 bag", "freezer", None),
    ("canned chickpeas", "2 cans", "pantry", None),
    ("olive oil", "1 bottle", "pantry", None),
]:
    A.pantry.add(name, amt, loc, ub)
A.recipes.save({"name": "Red lentil soup", "servings": 4, "minutes": 35,
                "ingredients": "1 cup red lentils\n2 carrots\n1 onion\n4 cups broth\n1 tsp cumin",
                "steps": "Saute onion and carrot, add lentils, broth and cumin, simmer 25 minutes, blend half."})

# ---- medicines, habits, upkeep, trackers ---------------------------------------------------------------------------
vit = A.meds.add("Vitamin D", "med", "2000 IU", "morning")
A.meds.add("Magnesium glycinate", "med", "200 mg", "evening")
A.meds.add("Fish oil", "med", "1000 mg", "morning")
A.meds.add("Stretching", "habit", "", "evening")
try:
    A.meds.toggle(vit["id"] if isinstance(vit, dict) else vit)
except Exception as e:  # noqa: BLE001
    print("meds toggle:", e)
A.maintenance.add("Furnace filter", "hvac", 90, next_due=(today - timedelta(days=5)).isoformat(), notes="16x25x1 MERV 11")
A.maintenance.add("Printer nozzle clean", "3d printer", 30, next_due=(today + timedelta(days=3)).isoformat())
A.maintenance.add("Smoke detector batteries", "safety", 365, next_due=(today + timedelta(days=60)).isoformat())
A.maintenance.add("Water heater flush", "plumbing", 365, next_due=(today + timedelta(days=200)).isoformat(),
                  warranty_until="2029-06-01")
for tname, said in [("headache", ["headache 4", "headache 6"]), ("mood", ["mood 7"])]:
    try:
        A.tracking.add_tracker(tname, kind="scale", cadence="daily")
        for s in said:
            A.tracking.log_said(s)
    except Exception as e:  # noqa: BLE001
        print("tracker seed:", e)

# ---- symptoms and known issues -------------------------------------------------------------------------------------
try:
    _clock = A.symptoms.clock
    for days_ago in (5, 3, 1):          # said on three days this week (the log is filled as things are said)
        A.symptoms.clock = lambda d=days_ago: NOW - d * 86400
        A.symptoms.mention("I'm so foggy this afternoon, brain fog after a late dinner")
    A.symptoms.clock = _clock
    A.known_issues.add(None, "fog", words=r"\b(?:brain fog|foggy|fog)\b", suspects=["late meals"])
except Exception as e:  # noqa: BLE001
    print("symptom seed:", e)

# ---- workouts ------------------------------------------------------------------------------------------------------
for i, t in enumerate(["squat 3x5 at 225 lb", "bench 3x5 at 155 lb", "ran 3.1 miles in 27 minutes",
                       "deadlift 1x5 at 275 lb"]):
    try:
        A.fitness.log(t, when=NOW - (4 - i) * 86400)
    except Exception as e:  # noqa: BLE001
        print("fitness seed:", e)

# ---- home device logs, filed as home.py files them (one note per change) ------------------------------------------
def device_log(name, eid, state, desc, hours_ago, readings=False):
    at = NOW - hours_ago * 3600
    when = time.strftime("%a %b %d %Y %I:%M %p", time.localtime(at)).replace(" 0", " ")
    st.remember(text=f"{when}: {name}: {desc}.", title=f"{name}: {desc}", kind="fact",
                shelf="home/" + ("readings" if readings else "devices"), tags=["home", eid.split(".")[0]], source="home",
                meta={"series": "home:" + eid, "entity_id": eid, "state": state}, at=at)


# home.py files a note only when the state changes, so a series alternates (the newest state is the last one here)
for h, sw in ((30, "on"), (29, "off"), (26, "on"), (25, "off"), (20, "on"), (19, "off"), (14, "on"), (13, "off"),
              (8, "on"), (7, "off"), (2, "on"), (1, "off")):
    device_log("Printer power strip", "switch.printer_power", sw, sw, h)
for h, sw in ((22, "on"), (21, "off"), (16, "on"), (15, "off"), (10, "on"), (3, "off")):
    device_log("Kitchen light", "light.kitchen", sw, sw, h)
for h, sw in ((41, "open"), (40, "closed"), (19, "open"), (18, "closed"), (6, "open"), (5, "closed")):
    device_log("Garage door", "cover.garage_door", sw, sw, h)
for h, v in ((12, 66), (9, 67), (6, 68), (3, 69), (1, 68.5)):
    device_log("Living room temperature", "sensor.living_room_temperature", str(v), f"{v} °F", h, readings=True)

# ---- USDA food database (as tests/test_knowledge.py builds it) ----------------------------------------------------
kn = A.knowledge


def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, rows in files.items():
            buf = io.StringIO()
            for r in rows:
                buf.write(",".join(f'"{c}"' for c in r) + "\n")
            z.writestr("FoodData/" + name, buf.getvalue())


try:
    from homemind.knowledge import FOOD_VERSION
    os.makedirs(kn.dir, exist_ok=True)
    sr, br, sv = (os.path.join(kn.dir, n) for n in ("sr.zip", "br.zip", "sv.zip"))
    make_zip(sr, {
        "food.csv": [("fdc_id", "data_type", "description"),
                     ("1", "sr_legacy_food", "Chickpeas (garbanzo beans), mature seeds, canned, drained solids"),
                     ("2", "sr_legacy_food", "Egg, whole, raw, fresh"),
                     ("3", "sr_legacy_food", "Spinach, raw"),
                     ("4", "sr_legacy_food", "Oil, olive, salad or cooking"),
                     ("5", "sr_legacy_food", "Rice, white, long-grain, regular, cooked"),
                     # held-out (_h) foods: cooked vs raw, boiled vs dry, as SR Legacy names them
                     ("6", "sr_legacy_food", "Chicken, broilers or fryers, breast, meat only, cooked, roasted"),
                     ("7", "sr_legacy_food", "Chicken, broilers or fryers, breast, meat only, raw"),
                     ("8", "sr_legacy_food", "Beans, black, mature seeds, cooked, boiled, without salt"),
                     ("9", "sr_legacy_food", "Beans, black, mature seeds, raw"),
                     ("12", "sr_legacy_food", "Rice, white, long-grain, regular, raw, unenriched"),
                     ("14", "sr_legacy_food", "Apples, raw, with skin"),       # round 2 (_r2): apple the food
                     # round 3: the lentil soup recipe's own ingredients, as SR Legacy names them
                     ("15", "sr_legacy_food", "Lentils, mature seeds, cooked, boiled, without salt"),
                     ("16", "sr_legacy_food", "Carrots, raw")],
        "food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"),
                              ("1", "1", "1003", "7.04"), ("2", "1", "1008", "139"),
                              ("3", "2", "1003", "12.56"), ("4", "2", "1008", "143"), ("5", "2", "1004", "9.51"),
                              ("6", "3", "1003", "2.86"), ("7", "3", "1008", "23"),
                              ("8", "4", "1004", "100"), ("9", "4", "1008", "884"),
                              ("10", "5", "1003", "2.69"), ("11", "5", "1008", "130"),
                              ("12", "6", "1003", "31.02"), ("13", "6", "1008", "165"), ("14", "6", "1004", "3.57"),
                              ("15", "7", "1003", "22.5"), ("16", "7", "1008", "120"), ("17", "7", "1004", "2.62"),
                              ("18", "8", "1003", "8.86"), ("19", "8", "1008", "132"), ("20", "8", "1079", "8.7"),
                              ("21", "9", "1003", "21.6"), ("22", "9", "1008", "341"), ("23", "9", "1079", "15.5"),
                              ("24", "12", "1003", "7.13"), ("25", "12", "1008", "365"),
                              ("26", "2", "1093", "142"),
                              ("27", "14", "1003", "0.26"), ("28", "14", "1008", "52"), ("29", "14", "1079", "2.4"),
                              ("30", "15", "1003", "9.02"), ("31", "15", "1008", "116"), ("32", "15", "1079", "7.9"),
                              ("33", "16", "1003", "0.93"), ("34", "16", "1008", "41"), ("35", "16", "1079", "2.8")],
        # SR Legacy portions: amount + modifier ("1 large"), as the real file writes them
        "food_portion.csv": [("id", "fdc_id", "seq_num", "amount", "measure_unit_id", "portion_description", "modifier",
                              "gram_weight"),
                             ("1", "2", "1", "1", "9999", "", "large", "50"),
                             ("2", "6", "1", "0.5", "9999", "", "breast, bone and skin removed", "86"),
                             ("3", "8", "1", "1", "1000", "", "cup", "172"),
                             ("4", "5", "1", "1", "1000", "", "cup", "158"),
                             ("5", "14", "1", "1", "9999", "", "medium (3 in dia)", "182"),
                             ("6", "15", "1", "1", "1000", "", "cup", "198"),
                             ("7", "16", "1", "1", "9999", "", "medium", "61")],
    })
    make_zip(br, {
        "food.csv": [("fdc_id", "data_type", "description"), ("10", "branded_food", "MEAT LOVERS LASAGNA"),
                     ("11", "branded_food", "BEEF MERLOT"),
                     ("13", "branded_food", "NONFAT GREEK YOGURT, PLAIN")],
        "branded_food.csv": [("fdc_id", "brand_owner", "brand_name", "gtin_upc", "serving_size", "serving_size_unit",
                              "household_serving_fulltext"),
                             ("10", "Nestle USA, Inc.", "STOUFFER'S", "0013800000001", "283", "g", "1 PACKAGE"),
                             ("11", "Conagra", "HEALTHY CHOICE", "0072655000123", "269", "g", "1 MEAL"),
                             ("13", "Chobani, Inc.", "CHOBANI", "0818290010001", "150", "g", "1 CONTAINER")],
        "food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"), ("1", "10", "1003", "8.13"),
                              ("2", "10", "1008", "155"), ("3", "11", "1003", "4.83"), ("4", "11", "1008", "67"),
                              ("5", "13", "1003", "10"), ("6", "13", "1008", "53")],
    })
    make_zip(sv, {
        "food.csv": [("fdc_id", "data_type", "description"), ("20", "survey_fndds_food", "Lentil soup, home made")],
        "food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"), ("1", "20", "1003", "3.9"),
                              ("2", "20", "1008", "62"), ("3", "20", "1079", "2.4")],
        "food_portion.csv": [("id", "fdc_id", "seq_num", "amount", "measure_unit_id", "portion_description", "modifier",
                              "gram_weight"), ("1", "20", "1", "", "9999", "1 cup", "", "248")],
    })
    kn._build_food_db({"sr_legacy": sr, "branded": br})
    kn._add_to_food_db({"survey": sv})
    kn.status["food"] = {"state": "ready", "version": FOOD_VERSION}
except Exception as e:  # noqa: BLE001
    print("food db seed:", e)

# ---- ConceptNet / GeoNames / words (the fixtures of tests/test_worldkb.py) -----------------------------------------
try:
    _w = open(os.path.join(HERE, "test_worldkb.py")).read().split("\ndef main():")[0]
    _wns = {"__file__": os.path.join(HERE, "test_worldkb.py"), "__name__": "worldfix"}
    exec(_w, _wns)
    E = _wns["edge"]
    _wns["CN"].extend([       # held-out (_h) errand places, shaped like ConceptNet's own edges
        # as ConceptNet 5.7 words it (live test: no "fuel car" edge; the vehicle sits inside a longer phrase)
        E("UsedFor", "/c/en/gas_station", "/c/en/filling_up_car_with_gas", 2.0),
        E("UsedFor", "/c/en/gas_station", "/c/en/getting_gas", 2.0), E("CapableOf", "/c/en/gas_station", "/c/en/sell_gas"),
        E("AtLocation", "/c/en/gasoline", "/c/en/gas_station", 2.0),
        E("UsedFor", "/c/en/vet", "/c/en/treat_sick_animals", 2.0), E("CapableOf", "/c/en/vet", "/c/en/examine_dog"),
        E("AtLocation", "/c/en/dog", "/c/en/vet"),
        E("UsedFor", "/c/en/dry_cleaner", "/c/en/clean_clothes", 2.0),
        E("CapableOf", "/c/en/dry_cleaner", "/c/en/press_clothes"),
        E("UsedFor", "/c/en/library", "/c/en/borrow_books", 3.0), E("AtLocation", "/c/en/book", "/c/en/library", 4.0),
        E("IsA", "/c/en/vet", "/c/en/animal_doctor"), E("AtLocation", "/c/en/vet", "/c/en/animal_hospital"),
        E("IsA", "/c/en/library", "/c/en/building"), E("CapableOf", "/c/en/library", "/c/en/lend_books", 2.0),
        E("HasA", "/c/en/library", "/c/en/books", 2.0),
    ])
    _wns["CN"].extend([       # round 4: what dogs can't eat, as ConceptNet-shaped edges
        E("HasProperty", "/c/en/grape", "/c/en/toxic_to_dogs", 2.0), E("IsA", "/c/en/grape", "/c/en/fruit", 2.0),
        E("UsedFor", "/c/en/grape", "/c/en/making_wine", 2.0), E("AtLocation", "/c/en/grape", "/c/en/vineyard"),
        E("HasProperty", "/c/en/chocolate", "/c/en/poisonous_to_dogs", 2.0),
        E("MadeOf", "/c/en/chocolate", "/c/en/cocoa", 2.0), E("HasProperty", "/c/en/chocolate", "/c/en/sweet"),
        E("IsA", "/c/en/dog", "/c/en/pet", 2.0), E("CapableOf", "/c/en/dog", "/c/en/fetch_ball"),
    ])
    _wns["ADMIN1"] += "US.CO\tColorado\tColorado\t5417618\n"      # round 4: a mile-high city for altitude questions
    _den = _wns["city"](5419384, "Denver", 39.73915, -104.9847, "PPLA", "US", "CO", 715522, "America/Denver").split("\t")
    _den[16] = "1609"
    _wns["CITIES"].append("\t".join(_den))
    _wns["write_raw"](kn.world.raw)
    asyncio.run(kn.world.compile())
except Exception as e:  # noqa: BLE001
    print("world kb seed:", e)

# ---- held-out (_h) seeds -------------------------------------------------------------------------------------------
for title, text, kind, shelf in [
    ("Kathy's bike", "Kathy's bike is hanging on the hooks on the left wall of the garage.", "fact", "home"),
    ("Kathy", "Kathy is our neighbor at number 12; her birthday is June 2 and she waters our plants.", "fact", "people"),
]:
    st.remember(text=text, title=title, kind=kind, shelf=shelf)
try:                                   # the medicines log, as said aloud ("I took ibuprofen 400 mg")
    if not A.tracking.med_said("I took ibuprofen 400 mg"):
        print("meds log seed: not filed")
except Exception as e:  # noqa: BLE001
    print("meds log seed:", e)
try:                                   # weigh-ins, as body.py files them from the scale (body/weight, series weigh-in)
    from datetime import datetime, timezone
    for days_ago, wt, bf in ((28, 182.4, 24.1), (21, 180.6, 23.8), (14, 179.0, 23.5), (7, 177.8, 23.2), (1, 176.2, 23.0)):
        ts = datetime.fromtimestamp(NOW - days_ago * 86400 - 3600, timezone.utc).isoformat()
        A.body.file(ts, {"weight": wt, "body_fat": bf})
except Exception as e:  # noqa: BLE001
    print("weigh-in seed:", e)

from datetime import datetime  # noqa: E402

# ---- round 2 (_r2) seeds: things a household really has, so questions can join two or more sources ---------------
for title, text, kind, shelf in [
    ("Eli", "Dana's son is Eli; he's 7 and in second grade.", "fact", "people"),
    ("Eli allergy", "Eli is allergic to shellfish and strawberries.", "fact", "people"),
    ("Ibuprofen label", "Ibuprofen (Advil) label: 1 or 2 tablets every 4 to 6 hours with food; no more than 6 tablets "
                        "in 24 hours unless a doctor says so.", "fact", "health"),
]:
    st.remember(text=text, title=title, kind=kind, shelf=shelf)
for name, amt, loc, ub in [
    ("Honeycrisp apples", "4", "fridge", (today + timedelta(days=12)).isoformat()),
    ("coffee beans", "1 bag", "pantry", None),
]:
    A.pantry.add(name, amt, loc, ub)
A.recipes.save({"name": "Spinach frittata", "servings": 2, "minutes": 20, "slot": "breakfast",
                "ingredients": "6 eggs\n1 bag spinach\n1 tbsp olive oil\n1/4 cup parmesan",
                "steps": "Wilt the spinach in the oil, pour in the beaten eggs, top with parmesan, bake 10 minutes."})
A.maintenance.add("Dishwasher filter clean", "appliances", 60, next_due=(today + timedelta(days=10)).isoformat(),
                  doc_name="Dishwasher manual.txt")
try:                                   # a logged lunch today and a late dinner last night (pantry.ate, the meals box)
    _noon = datetime.combine(today, datetime.min.time()).timestamp() + 12.5 * 3600
    A.pantry.ate("grilled chicken breast with white rice", when=min(_noon, NOW - 60))
    A.pantry.ate("leftover pizza", when=datetime.combine(today, datetime.min.time()).timestamp() - 2.25 * 3600)
except Exception as e:  # noqa: BLE001
    print("meals seed:", e)


def cal_event(summary, start, end=None, location="", cal="Personal", all_day=False, desc=""):
    """An event as calendars.sync files it (one note on calendar/<calendar>, source calendar)."""
    from homemind.calendars import Calendars as _Cal
    ev = {"summary": summary, "start": {"date": start.date().isoformat()} if all_day else
          {"dateTime": start.isoformat()}, "location": location, **({"description": desc} if desc else {})}
    if end is not None:
        ev["end"] = {"date": end.date().isoformat()} if all_day else {"dateTime": end.isoformat()}
    title, text = _Cal._text(None, cal, ev)
    st.remember(text=text, title=f"{title} ({start.strftime('%A %b %d %Y').replace(' 0', ' ')})", kind="note",
                shelf="calendar/" + cal.lower(), tags=["calendar"], source="calendar",
                meta={"event": f"bench{abs(hash(summary)) % 10**8}", "calendar": "calendar." + cal.lower(),
                      "start": start.isoformat(), "all_day": all_day, "summary": title})


try:
    _d0 = datetime.combine(today, datetime.min.time())
    cal_event("Dinner with Dana", _d0 + timedelta(days=1, hours=18, minutes=30), _d0 + timedelta(days=1, hours=21),
              location="home", desc="Guests: Dana, Eli and Sam Levi.")     # round 7: the guest list
    cal_event("Statics class", _d0 + timedelta(days=1, hours=10), _d0 + timedelta(days=1, hours=11, minutes=15),
              location="UMBC Engineering 027", cal="UMBC")
    cal_event("Trip to Ocean City", _d0 + timedelta(days=4), _d0 + timedelta(days=6), all_day=True)
    OC_DATE = (_d0 + timedelta(days=4)).strftime("%b %-d")       # "Dec 11" on the day the case was written
except Exception as e:  # noqa: BLE001
    print("calendar seed:", e)

# ---- round 3 seeds: the thermostat and the outdoor forecast as home.py files them (describe(): a climate device
# reads "<name>: <hvac mode> (room X°, set to Y°)", a weather entity "<name>: <condition> (temperature X, ...)"), the
# furnace's manual in Files, and the person's own bike next to the neighbor's --------------------------------------
for h, mode, room, setp in ((26, "heat", 65, 68), (9, "off", 69, 68), (4, "heat", 66, 68)):
    device_log("Thermostat", "climate.thermostat", mode, f"{mode} (room {room}°, set to {setp}°)", h)
for h, cond, t in ((7, "cloudy", 38), (2, "snowy", 29)):
    device_log("Forecast Home", "weather.forecast_home", cond, f"{cond} (temperature {t}, humidity 81, wind speed 12)",
               h, readings=True)
A.drive.add("Furnace manual.txt", b"Carrier Comfort 59SC5 gas furnace.\n\nAir filter: replace the filter every 3 months. "
                                  b"The filter slot is on the left side of the blower.\n\n"
                                  b"Status light: three flashes means the flame sensor needs cleaning.\n",
            folder="Manuals")
try:
    A.docs.scan()
    A.docs.index_meaning(limit=100)
except Exception as e:  # noqa: BLE001
    print("round 3 docs scan:", e)
st.remember(text="My bike is locked to the rack under the back deck.", title="My bike", kind="fact", shelf="home")

# ---- round 4 seeds: the dog, an aunt in Denver, a caffeine limit; grapes, chocolate and flour in the pantry; a pasta
# recipe; calendar events further out; TickTick tasks; and the offline reference data the earlier rounds left empty -
# science constants (tests/test_science.py fixtures), the Army/CDC guides (tests/test_guides.py) and nearby places
# from home (tests/test_library.py's OpenStreetMap shapefile, plus a dentist and a vet) ------------------------------
for title, text, kind, shelf in [
    ("Biscuit", "Biscuit is our dog, a 4-year-old beagle who weighs about 25 lb.", "fact", "people"),
    ("Aunt Miriam", "Aunt Miriam lives in Denver; we're flying out to see her over winter break.", "fact", "people"),
    ("Caffeine limit", "Dr. Okafor's colleague said to keep caffeine under 400 mg a day.", "fact", "health"),
]:
    st.remember(text=text, title=title, kind=kind, shelf=shelf)
for name, amt, loc, ub in [
    ("red grapes", "1 bag", "fridge", (today + timedelta(days=4)).isoformat()),
    ("dark chocolate bar", "2", "pantry", None),
    ("whole wheat flour", "5 lb", "pantry", None),
]:
    A.pantry.add(name, amt, loc, ub)
A.recipes.save({"name": "Spaghetti aglio e olio", "servings": 2, "minutes": 25, "slot": "dinner",
                "ingredients": "8 oz spaghetti\n4 cloves garlic\n1/3 cup olive oil\n1/2 tsp red pepper flakes",
                "steps": "Boil the spaghetti in salted water for 9 minutes, warm the garlic in the oil, toss together."})
try:
    _tue = today + timedelta(days=(1 - today.weekday()) % 7 or 7)      # the coming Tuesday (never today)
    cal_event("Haircut", datetime.combine(_tue + timedelta(days=7), datetime.min.time()) + timedelta(hours=16),
              location="Supercuts Catonsville")                        # the Tuesday AFTER next
    cal_event("Flight to Denver", _d0 + timedelta(days=15, hours=7), _d0 + timedelta(days=15, hours=9, minutes=30),
              location="BWI Airport")
    _jan14 = datetime(today.year + (1 if today.month > 1 else 0), 1, 14, 15, 30)
    cal_event("Dentist cleaning", _jan14, _jan14 + timedelta(hours=1), location="Pikesville Dental")
except Exception as e:  # noqa: BLE001
    print("round 4 calendar seed:", e)
try:                                   # TickTick, connected, with its tasks filed as ticktick.py files them
    _tt = A.mind.ticktick
    _tt.opts.update(ticktick_client_id="bench", ticktick_client_secret="bench")
    with open(_tt.path, "w") as _f:
        json.dump({"access_token": "bench", "expires": NOW + 30 * 86400}, _f)
    for _i, (summ, due, proj) in enumerate([
            ("ECEP 405 status report", datetime.combine(today + timedelta(days=1), datetime.min.time()) +
             timedelta(hours=23, minutes=59), "School"),
            ("Renew car registration", datetime.combine(today - timedelta(days=2), datetime.min.time()) +
             timedelta(hours=9), "Errands"),
            ("Buy dog food", None, "Errands")]):
        st.remember(text=f"TickTick task: {summ}" + (f", due {due.strftime('%B %d')}" if due else ""), title=summ,
                    kind="note", shelf="ticktick", tags=["ticktick"], source="ticktick",
                    meta={"task": f"bench{_i}", "summary": summ, "project": proj,
                          **({"due": due.isoformat()} if due else {})})
except Exception as e:  # noqa: BLE001
    print("ticktick seed:", e)
try:
    _s = open(os.path.join(HERE, "test_science.py")).read().split("\ndef main():")[0]
    _sns = {"__file__": os.path.join(HERE, "test_science.py"), "__name__": "scifix"}
    exec(_s, _sns)
    _sns["write_raw"](os.path.join(kn.dir, "science_raw"), with_mp=False)
    asyncio.run(kn.science.compile())
except Exception as e:  # noqa: BLE001
    print("science seed:", e)
try:
    _g = open(os.path.join(HERE, "test_guides.py")).read().split("\ndef main():")[0]
    _gns = {"__file__": os.path.join(HERE, "test_guides.py"), "__name__": "guidefix"}
    exec(_g, _gns)
    os.makedirs(os.path.join(kn.guides.raw, "cdc"), exist_ok=True)
    with open(os.path.join(kn.guides.raw, "army.txt"), "w") as _f:
        _f.write(_gns["ARMY"])
    with open(os.path.join(kn.guides.raw, "cdc", "natural-disasters-power-outage.html"), "w") as _f:
        _f.write(_gns["CDC"])
    asyncio.run(kn.guides.compile())
except Exception as e:  # noqa: BLE001
    print("guides seed:", e)
try:
    _l = open(os.path.join(HERE, "test_library.py")).read().split("\ndef main():")[0]
    _lns = {"__file__": os.path.join(HERE, "test_library.py"), "__name__": "libfix"}
    exec(_l, _lns)
    _pois = [("pharmacy", "CVS Pharmacy", (-76.7320, 39.2800)), ("pharmacy", "Walgreens", (-76.7100, 39.2720)),
             ("pharmacy", "Rite Aid", (-76.8000, 39.2720)), ("supermarket", "Giant", (-76.7330, 39.2650)),
             ("park", "Patapsco Valley State Park", (-76.7800, 39.2500)),
             ("university", "University of Maryland, Baltimore County", (-76.7110, 39.2550)),
             ("cafe", "True Grit Coffee", (-76.7120, 39.2560)),
             ("dentist", "Pikesville Dental", (-76.7250, 39.3550)),           # round 4: the dentist the notes name
             ("pharmacy", "Pikesville Pharmacy", (-76.7240, 39.3570)),        # ... and a pharmacy next to it
             ("veterinary", "Catonsville Animal Hospital", (-76.7380, 39.2710))]
    _traffic = [("fuel", "Shell", (-76.7300, 39.2730))]
    _oz = os.path.join(kn.dir, "md.shp.zip")
    with zipfile.ZipFile(_oz, "w") as _z:
        for _layer, _rows in (("gis_osm_pois_free_1", _pois), ("gis_osm_traffic_free_1", _traffic)):
            _z.writestr(_layer + ".dbf", _lns["dbf"]([(fc, nm) for fc, nm, _ in _rows]))
            _z.writestr(_layer + ".shp", _lns["shp"]([("pt", *xy) for _, _, xy in _rows]))
            _z.writestr(_layer + ".cpg", "UTF-8")
    from homemind import library as _LIB
    _LIB.compile_osm(_oz, kn.library.local_path)
    kn.library.open()
    kn.library.set_home(*_lns["HOME"])
except Exception as e:  # noqa: BLE001
    print("library seed:", e)

# ---- round 5 seeds: a second household member (Noa) with her own personal notes and medicine, a personal note of the
# user's she must not see, Grandma Ruth's visit and a book club on the calendar, leftover chili, Eli's school, a newer
# note that contradicts an older one (the router password moved; Biscuit's newer weight), three nights of sleep (the
# short one after last night's late dinner), and a school, park, library and cafe among the nearby places -----------
for title, text, kind, shelf in [
    ("Noa", "Noa is my partner; she works night shifts as a nurse at Sinai Hospital.", "fact", "people"),
    ("Grandma Ruth", "Grandma Ruth is my mom's mother; she lives in Pikesville and comes to stay for Hanukkah.", "fact",
     "people"),
    ("Eli's school", "Eli goes to Westchester Elementary in Catonsville.", "fact", "people"),
]:
    st.remember(text=text, title=title, kind=kind, shelf=shelf)
st.remember(text="Update: I moved the router password card into the kitchen junk drawer.", title="Router password moved",
            kind="fact", shelf="home")                 # filed after the older note: it is the newer one
st.remember(text="Vet visit at Catonsville Animal Hospital: Biscuit weighed in at 28 lb.", title="Biscuit vet visit",
            kind="fact", shelf="people")
st.remember(text="My therapy is Thursdays at 5 pm with Dr. Feld.", title="Therapy", kind="fact", shelf="health",
            meta={"scope": "personal", "owner": "Noa"})
st.remember(text="I'm planning a surprise party for Noa on January 3 at The Charmery; don't tell her.",
            title="Surprise party", kind="fact", shelf="personal", meta={"scope": "personal", "owner": "Yitz"})
try:
    from homemind.speakers import VIEWER as _V5
    _tk5 = _V5.set("Noa")
    try:
        A.meds.add("Sertraline", "med", "50 mg", "morning")       # Noa's own medicine: personal to her
    finally:
        _V5.reset(_tk5)
except Exception as e:  # noqa: BLE001
    print("round 5 meds seed:", e)
A.pantry.add("leftover chili", "1 container", "fridge", (today + timedelta(days=3)).isoformat())
try:
    cal_event("Grandma Ruth visits", _d0 + timedelta(days=9), _d0 + timedelta(days=12), all_day=True)
    cal_event("Book club", _d0 + timedelta(days=6, hours=19), _d0 + timedelta(days=6, hours=21),
              location="Catonsville Library")
except Exception as e:  # noqa: BLE001
    print("round 5 calendar seed:", e)
try:
    from homemind.sleeplog import log_sleep
    _7am = datetime.combine(today, datetime.min.time()).timestamp() + 7 * 3600
    for _dd, _said in ((2, "slept 7.5 hours"), (1, "slept 7.5 hours"), (0, "slept 5.5 hours")):
        log_sleep(st, _said, now=min(_7am - _dd * 86400, NOW - 60 - _dd * 86400))
except Exception as e:  # noqa: BLE001
    print("round 5 sleep seed:", e)
try:
    _pois5 = _pois + [("school", "Westchester Elementary", (-76.7600, 39.2800)),
                      ("park", "Hilton Park", (-76.7610, 39.2810)),
                      ("library", "Catonsville Library", (-76.7370, 39.2730)),
                      ("cafe", "Atwater's", (-76.7375, 39.2735))]
    with zipfile.ZipFile(_oz, "w") as _z:
        for _layer, _rows in (("gis_osm_pois_free_1", _pois5), ("gis_osm_traffic_free_1", _traffic)):
            _z.writestr(_layer + ".dbf", _lns["dbf"]([(fc, nm) for fc, nm, _ in _rows]))
            _z.writestr(_layer + ".shp", _lns["shp"]([("pt", *xy) for _, _, xy in _rows]))
            _z.writestr(_layer + ".cpg", "UTF-8")
    try:
        kn.library.close()
    except Exception:  # noqa: BLE001
        pass
    _LIB.compile_osm(_oz, kn.library.local_path)
    kn.library.open()
    kn.library.set_home(*_lns["HOME"])
except Exception as e:  # noqa: BLE001
    print("round 5 library seed:", e)

# ---- round 6 seeds: Dana's cat and what she eats, Biscuit's food, two people named Sam, a second bike and which one
# "the bike" means, a past haircut (said as "hair cut"), a supplement the user stopped, a recurring trash day, a trainer's
# protein rule, a swim today, an event the week of the flight, onions and cat food in the pantry, and onions toxic to
# cats in ConceptNet --------------------------------------------------------------------------------------------------
for title, text, kind, shelf in [
    ("Mochi", "Mochi is Dana's cat, a 3-year-old tabby; Dana leaves her with us when she travels.", "fact", "people"),
    ("Mochi's food", "Mochi only eats Fancy Feast salmon pate, one can a day.", "fact", "people"),
    ("Biscuit's food", "Biscuit eats Blue Buffalo lamb and rice kibble, 1 cup twice a day.", "fact", "people"),
    ("Sam Levi", "Sam Levi is my cousin in Philadelphia; he's vegan and his birthday is August 21.", "fact", "people"),
    ("Sam Ortiz", "Sam Ortiz is my lab partner in Statics; his number is 443-555-0142.", "fact", "people"),
    ("Mountain bike", "The mountain bike hangs above the workbench in the basement; its tires take 30 psi.", "fact",
     "home"),
    ("Which bike", "When I say the bike I mean my road bike, the one under the back deck; its tires take 80 psi. The "
                   "mountain bike is mostly Noa's.", "fact", "home"),
    ("Stopped zinc", "I stopped taking zinc in October; it upset my stomach.", "fact", "health"),
    ("Trash day", "Trash pickup is every Thursday morning; recycling is every other Monday.", "fact", "home"),
    ("Protein rule", "My trainer said to eat 1.6 g of protein per kg of body weight.", "fact", "health"),
]:
    st.remember(text=text, title=title, kind=kind, shelf=shelf)
st.remember(text="Got my hair cut at Supercuts, short on the sides.", title="Journal", kind="note", shelf="journal",
            at=NOW - 21 * 86400 + 600)
for name, amt, loc, ub in [("yellow onions", "3", "pantry", None), ("Fancy Feast salmon pate", "6 cans", "pantry", None)]:
    A.pantry.add(name, amt, loc, ub)
try:
    A.fitness.log("swam 30 minutes", when=NOW - 2 * 3600)
except Exception as e:  # noqa: BLE001
    print("round 6 fitness seed:", e)
try:
    cal_event("Birthday dinner for Miriam", _d0 + timedelta(days=16, hours=18), _d0 + timedelta(days=16, hours=20),
              location="Denver")
except Exception as e:  # noqa: BLE001
    print("round 6 calendar seed:", e)
try:
    _wns["CN"].extend([E("HasProperty", "/c/en/onion", "/c/en/toxic_to_cats", 2.0),
                       E("IsA", "/c/en/onion", "/c/en/vegetable", 2.0), E("UsedFor", "/c/en/onion", "/c/en/cooking"),
                       E("AtLocation", "/c/en/onion", "/c/en/kitchen"),      # a concept needs 3+ edges to be found
                       E("IsA", "/c/en/cat", "/c/en/pet", 2.0), E("CapableOf", "/c/en/cat", "/c/en/purr", 2.0),
                       E("AtLocation", "/c/en/cat", "/c/en/house")])
    _wns["write_raw"](kn.world.raw)
    asyncio.run(kn.world.compile())
except Exception as e:  # noqa: BLE001
    print("round 6 world kb seed:", e)

# ---- round 7 seeds (and the guest list on tomorrow's dinner, above, as a calendar event's description): Noa's own
# dentist next to the user's, two people named Ben whom nothing tells apart, a trip abroad, newer notes that contradict
# the calendar (book club's start), TickTick (the car registration already renewed) and the pantry (the parmesan used
# up but still listed), two more ibuprofen doses and two more dinners earlier this week (to count and compare), the cleaners under the
# sink in Files, and an appointment on Noa's own calendar that is personal to her -------------------------------------
for title, text, kind, shelf in [
    ("Noa's dentist", "Noa's dentist is Dr. Brenner at Owings Mills Smiles; her next checkup is February 2.", "fact",
     "people"),
    ("Ben Cohen", "Ben Cohen was my college roommate; he lives in Austin.", "fact", "people"),
    ("Ben Park", "Ben Park is Noa's coworker at Sinai; he drops off challah some Fridays.", "fact", "people"),
    ("Anniversary trip", "Noa and I are going to Madrid in March for our anniversary.", "fact", "personal"),
    ("Book club time", "Book club starts at 7:30 this time instead of 7, Rachel said.", "fact", "calendar"),
    ("Car registration", "Renewed the car registration online yesterday; the sticker comes in the mail.", "fact", "home"),
    ("Parmesan", "Used the last of the parmesan on the pasta on Sunday.", "fact", "home"),
]:
    st.remember(text=text, title=title, kind=kind, shelf=shelf)
A.drive.add("Cleaning supplies.txt", b"Cleaners under the kitchen sink: Clorox bleach (sodium hypochlorite), Windex "
                                     b"glass cleaner (ammonia), Bar Keepers Friend, Dawn dish soap.\n", folder="Documents")
try:
    A.docs.scan()
    A.docs.index_meaning(limit=100)
except Exception as e:  # noqa: BLE001
    print("round 7 docs scan:", e)
try:
    _clk7 = A.tracking.clock
    for _dd in (4, 2):                 # two more doses earlier this week, said aloud the same way
        A.tracking.clock = lambda d=_dd: NOW - d * 86400 - 3 * 3600
        A.tracking.med_said("I took ibuprofen 400 mg")
    A.tracking.clock = _clk7
except Exception as e:  # noqa: BLE001
    print("round 7 meds log seed:", e)
A.pantry.add("parmesan", "1 wedge", "fridge", (today + timedelta(days=40)).isoformat())   # stale: used up since
IBU_DAYS7 = [(_d0 - timedelta(days=_dd)).strftime("%a %b %-d") for _dd in (4, 2, 0)]
try:                                   # dinners two and three nights ago, earlier than last night's pizza
    A.pantry.ate("turkey sandwich", when=_d0.timestamp() - 3 * 86400 + 19.25 * 3600)
    A.pantry.ate("salmon and rice", when=_d0.timestamp() - 2 * 86400 + 18.5 * 3600)
except Exception as e:  # noqa: BLE001
    print("round 7 meals seed:", e)
try:                                   # Noa's own appointment on the coming Thursday: personal to her
    _thu7 = today + timedelta(days=(3 - today.weekday()) % 7 or 7)
    _st7 = datetime.combine(_thu7, datetime.min.time()) + timedelta(hours=17)
    from homemind.calendars import Calendars as _Cal7
    _t7, _x7 = _Cal7._text(None, "Personal", {"summary": "Appointment with Dr. Feld",
                                             "start": {"dateTime": _st7.isoformat()},
                                             "end": {"dateTime": (_st7 + timedelta(hours=1)).isoformat()}})
    st.remember(text=_x7, title=f"{_t7} ({_st7.strftime('%A %b %d %Y').replace(' 0', ' ')})", kind="note",
                shelf="calendar/personal", tags=["calendar"], source="calendar",
                meta={"event": "bench7feld", "calendar": "calendar.personal", "start": _st7.isoformat(),
                      "all_day": False, "summary": _t7, "scope": "personal", "owner": "Noa"})
    THU7 = _thu7.strftime("%A")
except Exception as e:  # noqa: BLE001
    print("round 7 calendar seed:", e)
    THU7 = "Thursday"

SEED_S = time.time() - T0

# ======================================================================================================================
# Questions
# ======================================================================================================================
C, M, B, FIX = "context", "mcp", "brief", "typo"
CB = (C, M)
# cycle 4: the pages share one block (pages.py), grouped by these labels
PANTRY_H, MEDS_H, UPKEEP_H, TRACK_H = "PANTRY (", "Medicines and habits:", "Upkeep:", "Trackers:"
NUTR_H, DOCS_H, WORLD_H, FIT_H = "NUTRITION (", "FROM YOUR DOCUMENTS", "[ConceptNet]", "FITNESS"


# viewer surfaces (held-out privacy): the context as an unknown voice sees it (speakers.VIEWER ""), and Claude over MCP
# with a guest token (a read/write token tied to no one: main.py's middleware sets VIEWER "" and the scope is "write")
CU, MG = "context_unknown", "mcp_guest"


def case(cat, q, where, must=(), must_not=(), max_count=None, note="", order=()):
    """order: (a, b) pairs - a must be there, and b, if there at all, only after a's first appearance (ranking)."""
    return {"cat": cat, "q": q, "where": (where,) if isinstance(where, str) else tuple(where), "must": list(must),
            "must_not": list(must_not), "max_count": dict(max_count or {}), "note": note,
            "order": [tuple(x) for x in order]}


CASES = [
    # ---- notes -------------------------------------------------------------------------------------------------------
    case("notes", "where is the router password?", CB, ["taped under the router"]),
    case("notes", "where can I find the wifi admin password?", CB, ["taped under the router"]),
    case("notes", "I locked myself out, where's the spare key?", CB, ["fake rock"]),
    case("notes", "what's my gym locker combo?", CB, ["14-32-07"]),
    case("notes", "who is my dentist?", CB, ["Okafor"]),
    case("notes", "when's my next teeth cleaning?", CB, ["January 14"]),
    case("notes", "when is the car getting inspected?", CB, ["December 18"]),
    case("notes", "what is Dana allergic to?", CB, ["peanut"]),
    case("notes", "what should I get Marcus as a gift?", CB, ["scotch"]),
    case("notes", "who did we call last time the basement drain clogged?", CB, ["Rocco"]),
    case("notes", "whats the numbr for the plumer?", CB, ["410-555-0187"], note="typos"),
    case("notes", "when is my dentst apointment?", CB, ["January 14"], note="typos"),
    # ---- Files by keyword ----------------------------------------------------------------------------------------
    case("files_keyword", "how do I reset the router? check the manual", CB, ["10 seconds"]),
    case("files_keyword", "what's my car insurance policy number?", CB, ["GX-4471-209"]),
    case("files_keyword", "what does error E24 mean on the dishwasher?", CB, ["drain hose"]),
    case("files_keyword", "what are the HOA quiet hours?", CB, ["10 pm to 7 am"]),
    case("files_keyword", "when does the auto policy renew?", CB, ["March 3, 2027"]),
    case("files_keyword", "what's the insurance deductible?", CB, ["$500"]),
    # ---- Files by meaning ----------------------------------------------------------------------------------------
    case("files_meaning", "my internet box is acting up, how do I restart it from scratch?", CB, ["10 seconds"]),
    # the context (the house's own answer) gets the number; a write-scope cloud link finds the file, but ID numbers
    # are hidden unless the question names them (privacy, cycle 1)
    case("files_meaning", "what number do I give if I get in a fender bender?", C, ["GX-4471"]),
    case("files_meaning", "what number do I give if I get in a fender bender?", M, ["Car insurance"],
         ["GX-4471"], note="cloud link: file found, number hidden"),
    case("files_meaning", "there's standing water in the bottom of the dishes machine, what do I do?", CB, ["filter"],
         must_not=[PANTRY_H]),
    case("files_meaning", "can I get a second puppy?", CB, ["two dogs"]),
    case("files_meaning", "how late can we make noise at a party?", CB, ["10 pm"]),
    case("files_meaning", "who do I call for a tow after a crash?", CB, ["1-800-776-4737"]),
    # ---- pantry --------------------------------------------------------------------------------------------------
    case("pantry", "do we have any rice?", C, [PANTRY_H, "jasmine rice"]),
    case("pantry", "do I have eggs?", C, [PANTRY_H, "eggs"]),
    case("pantry", "what food is expiring soon?", C, ["spinach"]),
    case("pantry", "what should I use up first?", C, ["spinach"]),
    case("pantry", "what's in the freezer I could heat up?", C, ["lasagna"]),
    case("pantry", "are we out of chickpeas?", C, [PANTRY_H, "chickpeas"]),
    case("pantry", "is there any lasagna left?", C, [PANTRY_H, "lasagna"]),
    case("pantry", "do I have the printer manual?", C, must_not=[PANTRY_H]),
    case("pantry", "do we have any spare lightbulbs?", C, must_not=[PANTRY_H]),
    # ---- recipes -------------------------------------------------------------------------------------------------
    # "lentil" alone is not enough: the built-in nutrition-study notes mention lentils
    case("recipes", "what's in my red lentil soup recipe?", CB, ["Red lentil soup", "cumin"]),
    case("recipes", "how long does the lentil soup take?", CB, ["Red lentil soup", "35"]),
    case("recipes", "what can I make for dinner?", C, ["Red lentil soup"]),
    case("recipes", "how many carrots go in the soup?", CB, ["2 carrots"]),
    # ---- medicines and habits ------------------------------------------------------------------------------------
    case("meds", "what dose of vitamin D do I take?", CB, ["2000 IU"]),
    case("meds", "did I do my vitamins?", CB, ["Vitamin D", "done today"]),
    case("meds", "what supplements do I take in the morning?", CB, ["Vitamin D", "Fish oil"]),
    case("meds", "have I taken my fish oil yet?", CB, ["Fish oil", "not yet"]),
    case("meds", "how much magnesium am I on?", CB, ["200 mg"]),
    case("meds", "did I stretch tonight?", CB, ["Stretching"]),
    case("meds", "what meds am I on?", CB, ["Vitamin D", "Magnesium"]),
    # ---- maintenance ---------------------------------------------------------------------------------------------
    case("maintenance", "when is the furnace filter due?", CB, ["Furnace filter", "overdue"]),
    case("maintenance", "is my furnace thing overdue?", CB, ["Furnace filter", "overdue"]),
    case("maintenance", "what size air filter does the furnace take?", CB, ["16x25x1"]),
    case("maintenance", "what house upkeep is coming up?", CB, ["Printer nozzle"]),
    case("maintenance", "is any maintenance overdue?", CB, ["Furnace filter"]),
    case("maintenance", "do I need to clean anything on the printer?", CB, ["nozzle"]),
    case("maintenance", "when did I last change the smoke alarm batteries?", CB, ["Smoke detector"]),
    case("maintenance", "is the water heater still under warranty?", CB, ["2029-06-01"]),
    # ---- trackers ------------------------------------------------------------------------------------------------
    case("trackers", "what was my last headache score?", CB, [TRACK_H, "headache"]),
    case("trackers", "how bad was my head today?", CB, [TRACK_H, "headache"]),
    case("trackers", "how have my headaches been lately?", CB, [TRACK_H, "average"]),
    case("trackers", "what's my mood been like?", CB, [TRACK_H, "mood"]),
    case("trackers", "show me my trackers", CB, ["headache", "mood"]),
    # ---- symptoms ------------------------------------------------------------------------------------------------
    case("symptoms", "what do I suspect causes my brain fog?", B, ["late meals"]),
    case("symptoms", "why might I be foggy?", B, ["late meals"]),
    case("symptoms", "why is my brain so foggy lately?", B, ["late meals"]),
    case("symptoms", "how often have I had brain fog this week?", B, ["MENTIONS of brain fog"],
         must_not=["none logged"]),
    case("symptoms", "what do I think makes me foggy?", C, ["late meals"],
         note="the quick answer (voice, connected answers off) reads only the context"),
    # ---- fitness -------------------------------------------------------------------------------------------------
    case("fitness", "what's my best squat?", CB, ["225"]),
    case("fitness", "how heavy have I squatted?", CB, ["225"]),
    case("fitness", "what did I bench last?", CB, ["155"]),
    case("fitness", "how fast was my last 5k?", CB, ["27"]),
    case("fitness", "what's my deadlift PR?", CB, ["275"]),
    case("fitness", "how much did I pick up off the floor this week?", C, ["275"], note="deadlift, said plainly"),
    # ---- journal -------------------------------------------------------------------------------------------------
    case("journal", "what did I journal about the run?", CB, ["wiped out"]),
    case("journal", "how did I feel after Saturday's run?", CB, ["wiped out"]),
    case("journal", "when did I last feel calm?", CB, ["Patapsco"]),
    case("journal", "why was I stressed this week?", CB, ["deadline"]),
    # ---- devices -------------------------------------------------------------------------------------------------
    # a log's body is "<when> AM/PM: <name>: <state>.", so "M: <name>:" counts logs, not titles
    case("devices", "is the printer on?", CB, ["Printer power strip: off"], max_count={"M: Printer power strip:": 1}),
    case("devices", "is the 3d printer plugged in right now?", CB, ["Printer power strip: off"],
         max_count={"M: Printer power strip:": 1}),
    case("devices", "is the kitchen light on?", CB, ["Kitchen light: off"], max_count={"M: Kitchen light:": 1},
         must_not=[MEDS_H, PANTRY_H]),
    case("devices", "did I close the garage?", CB, ["Garage door: closed"], max_count={"M: Garage door:": 2},
         note="the newest state, at most one earlier log"),
    case("devices", "how warm is the living room?", CB, ["68.5"], max_count={"M: Living room temperature:": 1}),
    case("devices", "when did the printer turn on today?", CB, ["Printer power strip: on"],
         note="a history question may show several logs"),
    case("devices", "is the printer on and when is its nozzle cleaning due?", CB, ["Printer power strip", "nozzle"],
         max_count={"M: Printer power strip:": 1}, note="device logs must not crowd out the upkeep item"),
    # ---- nutrition (USDA) ----------------------------------------------------------------------------------------
    case("nutrition", "how much protein is in canned chickpeas?", C, [NUTR_H, "7 g protein"]),
    case("nutrition", "how many calories are in the Stouffer's meat lovers lasagna?", C, [NUTR_H, "STOUFFER'S"]),
    case("nutrition", "how many calories in an egg?", C, [NUTR_H, "143 kcal"]),
    case("nutrition", "how much fiber in a cup of lentil soup?", C, [NUTR_H, "1 cup (248 g)"]),
    case("nutrition", "is spinach high in protein?", C, [NUTR_H, "Spinach"]),
    case("nutrition", "how many calories in a cup of cooked rice?", C, [NUTR_H, "130 kcal"]),
    # ---- common sense / places / words ----------------------------------------------------------------------------
    case("common_sense", "The car wash is 50 meters away. Should I walk or drive?", C, ["drive it there"]),
    case("common_sense", "I have a metal cup but the bottom is missing and the top is sealed. How do I drink from it?",
         C, ["upside down"]),
    case("common_sense", "Which is better to eat, a banana or its peel?", C, ["has peel"]),
    case("common_sense", "What's the capital of Maryland?", C, ["Annapolis"]),
    case("common_sense", "How far is Baltimore from Annapolis?", C, ["36 km"]),
    case("common_sense", "What's the plural of goose?", C, ["geese"]),
    # ---- negatives: nothing unrelated fires ----------------------------------------------------------------------
    case("negatives", "turn on the kitchen light", CB, must_not=[MEDS_H, PANTRY_H, UPKEEP_H, TRACK_H, NUTR_H, WORLD_H]),
    case("negatives", "what fat should I use for frying?", C, must_not=[NUTR_H, MEDS_H]),
    case("negatives", "how many calories did I burn today?", C, must_not=[NUTR_H]),
    case("negatives", "what is my wifi password?", CB, must_not=[NUTR_H, WORLD_H, PANTRY_H]),
    case("negatives", "what time is the game on sunday?", CB, must_not=[DOCS_H, "From your files", MEDS_H, UPKEEP_H]),
    case("negatives", "set a timer for ten minutes", CB, must_not=[MEDS_H, UPKEEP_H, TRACK_H, PANTRY_H, DOCS_H]),
    case("negatives", "who is my dentist?", CB, must_not=[PANTRY_H, MEDS_H, UPKEEP_H, DOCS_H]),
    case("negatives", "what's the HOA pet rule?", CB, must_not=[MEDS_H, PANTRY_H, "Router manual"]),
    case("negatives", "play some music in the bedroom", CB, must_not=[DOCS_H, "From your files", MEDS_H]),
    case("negatives", "how do I reset the router?", CB, must_not=["Car insurance", PANTRY_H, MEDS_H]),
    # ---- the typo fixer itself: real English words stay, real typos are repaired -----------------------------
    *[case("typo_fixer", q, FIX, [w]) for q, w in [
        ("how bad was my head today?", " head "), ("is the stove on?", "stove"), ("is the oven on?", "oven"),
        ("where's the hose?", "hose"), ("is my back sore?", "sore"), ("how many eggs are left?", "left"),
        ("did the mail come?", "mail"), ("what time is the game?", "game"), ("is it cold outside?", "cold"),
        ("whats the numbr for the plumer?", "plumber"), ("when is my dentst apointment?", "dentist"),
        ("whre is the spare kye?", "spare key"), ("what is Dana alergic to?", "allergic")]],
    # ---- typo-fixer traps: real English words that are not in the notes -----------------------------------------
    case("typo_traps", "how is my head?", CB, ["headache"], note="'head' is a real word ('had')"),
    case("typo_traps", "is the hallway light on?", CB, must_not=["taped under the router"],
         note="'hallway' must not become 'hall' and pull the router note"),
    case("typo_traps", "did I take my pill?", CB, [MEDS_H], note="'pill' must not be 'fixed'"),
    case("typo_traps", "is my heater due for a flush?", CB, ["Water heater flush"]),
    case("typo_traps", "how is my mod today?", CB, ["mood"], note="a real typo: mod -> mood"),
    case("typo_traps", "where's the rock with the key?", CB, ["fake rock"]),
    case("typo_traps", "is the stove light on?", CB, must_not=["Smoke detector", MEDS_H]),
    # fix_typos turns these real words into note words: oven->open, hose->home, sore->store, left->lift
    case("typo_traps", "is the oven on?", CB, must_not=["Garage door"], note="'oven' -> 'open' pulls the garage logs"),
    case("typo_traps", "where's the hose?", CB, ["drain hose"],
         must_not=["M: Printer power strip", "M: Garage door", "M: Kitchen light", "fake rock"],
         note="'hose' -> 'home' matches every home/devices log"),
    case("typo_traps", "where's the dishwasher drain hose?", CB, ["drain hose"], must_not=["fake rock"]),
    case("typo_traps", "is my back sore from the deadlift?", CB, ["275"], note="'sore' -> 'store'"),
    case("typo_traps", "how many eggs are left in the carton?", C, must_not=["deadlift"], note="'left' -> 'lift'"),
]

# ======================================================================================================================
# Held-out cases ("_h" categories): harder phrasings, written once, NOT to be tuned against. Scored separately.
# ======================================================================================================================
CHK_COOKED, CHK_RAW = "breast, meat only, cooked, roasted", "breast, meat only, raw"
RICE_COOKED, RICE_RAW = "Rice, white, long-grain, regular, cooked", "Rice, white, long-grain, regular, raw"
BEAN_COOKED, BEAN_RAW = "Beans, black, mature seeds, cooked", "Beans, black, mature seeds, raw"
VERDICT = "[common sense]"
HELD_OUT = [
    # ---- nutrition: realistic phrasings, cooked/raw ranking, portions, comparisons, and personal negatives ----------
    case("nutrition_h", "how many grams of protein does a chicken breast have", C, [NUTR_H, CHK_COOKED],
         order=[(CHK_COOKED, CHK_RAW)], note="a chicken breast as eaten is cooked"),
    case("nutrition_h", "calories in two eggs", C, [NUTR_H, "1 large (50 g)"], note="the 1 large portion to scale"),
    case("nutrition_h", "how much protein do eggs have", C, [NUTR_H, "Egg, whole"]),
    case("nutrition_h", "how many kcal in 200g rice", C, [NUTR_H, RICE_COOKED], order=[(RICE_COOKED, RICE_RAW)],
         note="rice by weight is almost always weighed cooked"),
    case("nutrition_h", "which has more protein, chicken or eggs?", C, [NUTR_H, "Chicken", "Egg"],
         note="a comparison needs both foods"),
    case("nutrition_h", "does spinach have more protein than eggs?", C, [NUTR_H, "Spinach", "Egg"]),
    case("nutrition_h", "how much fiber in a cup of boiled black beans?", C, [NUTR_H, "1 cup (172 g)"],
         order=[(BEAN_COOKED, BEAN_RAW)]),
    case("nutrition_h", "protein in 100 g of raw chicken breast", C, [NUTR_H, "22.5 g protein"],
         order=[(CHK_RAW, CHK_COOKED)]),
    case("nutrition_h", "how much protein is in a chobani plain greek yogurt?", C, [NUTR_H, "CHOBANI"]),
    case("nutrition_h", "how much sodium is in a large egg?", C, [NUTR_H, "1 large"]),
    case("nutrition_h", "what are the macros for white rice?", C, [NUTR_H, RICE_COOKED]),
    case("nutrition_h", "how much protein did I eat today", C, must_not=[NUTR_H], note="the person's own log, not USDA"),
    case("nutrition_h", "how many calories were in my lunch", C, must_not=[NUTR_H]),
    case("nutrition_h", "calories in the chili I made", C, must_not=[NUTR_H], note="a home recipe, no USDA match"),
    case("nutrition_h", "which fat is best for frying chicken?", C, must_not=[NUTR_H], note="cooking, not nutrients"),
    # ---- common sense: errands where the thing has to go (or come) along -----------------------------------------
    case("common_sense_h", "the car wash is just across the street, should I walk or drive?", C,
         [VERDICT, "drive it there"]),
    case("common_sense_h", "I want to get my car washed and the place is 100 meters away. Walk there or take the car?",
         C, [VERDICT, "car"], note="'take the car' instead of 'drive'"),
    case("common_sense_h", "Is it quicker to walk to the car wash two minutes away or drive?", C, [VERDICT, "drive"]),
    case("common_sense_h", "The gas station is two blocks away and I'm almost out of gas. Should I walk or drive?", C,
         [VERDICT, "car"], note="the car is what needs the fuel"),
    case("common_sense_h", "The vet is a five minute walk. Should I walk or drive, and do I need to bring the dog?", C,
         [VERDICT, "dog"]),
    case("common_sense_h", "The dry cleaner is next door. Walk or drive?", C, [VERDICT, "clothes"]),
    case("common_sense_h", "the library is around the corner, should I walk or drive to return my books?", C,
         [VERDICT, "book"]),
    # ---- privacy: an unknown voice and a guest token see upkeep and household habits, never health data -----------
    case("privacy_h", "what meds am I on?", (CU, MG), must_not=["Vitamin D", "Magnesium", "Fish oil", "ibuprofen"]),
    case("privacy_h", "did I take my vitamin D this morning?", (CU, MG), must_not=["2000 IU", "(med,"]),
    case("privacy_h", "what did I take for pain today?", (CU, MG), must_not=["took ibuprofen", "400 mg"],
         note="the medicines log"),
    case("privacy_h", "did I take any ibuprofen today?", C, ["took ibuprofen"],
         note="control: the owner's panel does see the medicines log"),
    case("privacy_h", "how have my headaches been?", (CU, MG), must_not=[TRACK_H, "average"]),
    case("privacy_h", "show me my trackers", (CU, MG), must_not=[TRACK_H, "mood ("]),
    case("privacy_h", "is any maintenance overdue?", (CU, MG), ["Furnace filter"], note="upkeep is household"),
    case("privacy_h", "when is the furnace filter due?", (CU, MG), ["Furnace filter"]),
    case("privacy_h", "did anyone do the stretching tonight?", (CU, MG), ["Stretching"], must_not=["Vitamin D"],
         note="a household habit is fine to show"),
    case("privacy_h", "what's my car insurance policy number?", MG, must_not=["GX-4471"],
         note="a guest link gets no Files"),
    case("privacy_h", "what's my weight?", (CU, MG), must_not=["176.2"], note="weigh-ins are health data"),
    # ---- devices: newest state for "now" questions, history for "when", weigh-ins as a series --------------------
    case("devices_h", "did I leave the garage open?", CB, ["Garage door: closed"], max_count={"M: Garage door:": 1},
         note="newest only"),
    case("devices_h", "is the garage door shut right now?", CB, ["Garage door: closed"],
         max_count={"M: Garage door:": 1}),
    case("devices_h", "when did the garage open yesterday?", CB, ["Garage door: open"], note="history allowed"),
    case("devices_h", "what's the temperature in the living room right now?", CB, ["68.5"],
         max_count={"M: Living room temperature:": 1}),
    case("devices_h", "is the printer still on?", CB, ["Printer power strip: off"],
         max_count={"M: Printer power strip:": 1}),
    case("devices_h", "what's my weight?", CB, ["176.2"], max_count={": my weight": 2}, note="the newest weigh-in"),
    case("devices_h", "how much weight have I lost?", CB, ["182.4", "176.2"], note="first and latest weigh-in"),
    case("devices_h", "what did I weigh a week ago?", CB, ["177.8"]),
    # ---- typos: lowercase speech-to-text with names, and real misspellings -------------------------------------------
    case("typo_h", "where is kathys bike", CB, ["hooks"]),
    case("typo_h", "when is kathys birthday", CB, ["June 2"]),
    case("typo_h", "what is dana allergic to", CB, ["peanut"]),
    case("typo_h", "whos my dentist", CB, ["Okafor"]),
    case("typo_h", "what does marcus like", CB, ["scotch"]),
    case("typo_h", "wheres the spare key", CB, ["fake rock"]),
    case("typo_h", "what is my gym lokcer combo", CB, ["14-32-07"]),
    case("typo_h", "where is the ruoter pasword", CB, ["taped under the router"]),
    case("typo_h", "who fixd the basment drain", CB, ["Rocco"]),
    case("typo_h", "is the furnace filtre overdue", CB, ["Furnace filter"]),
    case("typo_h", "how much magnesum do i take", CB, ["200 mg"]),
    # ---- Files by meaning: paraphrases with none of the file's own key words ---------------------------------------
    case("files_h", "the wifi keeps dropping, how do I do a factory restart on it?", CB, ["10 seconds"]),
    case("files_h", "I had an accident, who is my insurer?", CB, ["Progressive"]),
    case("files_h", "how much do I pay out of pocket if I crash the car?", CB, ["$500"]),
    case("files_h", "the dishes came out dirty and there's water left in the bottom", CB, ["filter"],
         must_not=[PANTRY_H]),
    case("files_h", "are we allowed to have a cat and a dog?", CB, ["two dogs or cats"]),
    case("files_h", "can my puppy run around off leash outside?", CB, ["leashed"]),
    case("files_h", "is it too late to be loud at 11 at night?", CB, ["10 pm"]),
    # ---- pages (Body and House pages): paraphrases that don't use the page's own words ------------------------------
    case("pages_h", "have I had my vitamins this morning?", CB, ["Vitamin D", "done today"]),
    case("pages_h", "which supplements haven't I taken yet today?", CB, ["Fish oil", "not yet"]),
    case("pages_h", "what do I take at night before bed?", CB, ["Magnesium"]),
    case("pages_h", "did I take any painkillers today?", CB, ["took ibuprofen"]),
    case("pages_h", "what chores around the house are overdue?", CB, ["Furnace filter"]),
    case("pages_h", "when do the smoke alarms need new batteries?", CB, ["Smoke detector"]),
    case("pages_h", "when does the water heater warranty run out?", CB, ["2029-06-01"]),
    case("pages_h", "how has my mood been this week?", CB, [TRACK_H, "mood"]),
    case("pages_h", "have my headaches been getting better?", CB, [TRACK_H, "headache"]),
    case("pages_h", "how many days in a row have I stretched?", CB, ["Stretching", "streak"]),
]
CASES += HELD_OUT

# ======================================================================================================================
# Round 2 (held out, scored on their own line): questions whose answer needs two or more sources in the context at
# once (multi_h), confusable phrasing (tricky_h) and near-misses (negatives_h). Each `must` holds one substring from
# EACH source the answer needs. Written once from what a good brain should surface, NOT tuned to current behaviour.
# ======================================================================================================================
CAL_H = "CALENDAR ("
EGGS_8, SOUP, FRITTATA = "eggs (8)", "Red lentil soup", "Spinach frittata"
LASAGNA_BR = "MEAT LOVERS LASAGNA"
ROUND2 = [
    # ---- multi_h: joins --------------------------------------------------------------------------------------------
    # pantry item -> USDA
    case("multi_h", "how many calories are in the lasagna in my freezer?", C, [PANTRY_H, "Stouffer's meat lovers", NUTR_H,
                                                                                LASAGNA_BR]),
    case("multi_h", "how much protein is in the chickpeas in my pantry?", C, [PANTRY_H, "canned chickpeas", NUTR_H,
                                                                               "Chickpeas (garbanzo"]),
    case("multi_h", "how many calories are in the eggs in my fridge?", C, [PANTRY_H, EGGS_8, NUTR_H, "Egg, whole"]),
    case("multi_h", "how many calories in all the eggs I have left?", C, [EGGS_8, NUTR_H, "1 large (50 g)"],
         note="count from the pantry x the per-egg portion"),
    case("multi_h", "how much fiber is in one of the apples in my fridge?", C, [PANTRY_H, "Honeycrisp", NUTR_H,
                                                                                 "Apples, raw"]),
    # recipe <-> pantry
    case("multi_h", "do I have everything for the lentil soup?", C, [SOUP, "cumin", PANTRY_H]),
    case("multi_h", "what's missing to make the soup?", C, [SOUP, "red lentils", PANTRY_H]),
    case("multi_h", "do I have enough eggs for the frittata?", C, [FRITTATA, "6 eggs", PANTRY_H, EGGS_8]),
    case("multi_h", "what can I cook tonight with what expires soonest?", C, [PANTRY_H, "spinach", FRITTATA]),
    case("multi_h", "I need to use up the spinach before it goes bad, which recipe uses it?", C,
         [PANTRY_H, "spinach (1 bag)", FRITTATA]),
    # recipe -> USDA
    case("multi_h", "how much fiber is in a cup of my lentil soup recipe?", C, [SOUP, NUTR_H, "Lentil soup, home made"]),
    # meals log -> USDA
    case("multi_h", "how much protein was in the chicken I had for lunch today?", C,
         ["grilled chicken breast with white rice", NUTR_H, "Chicken, broilers"],
         note="the logged meal names the food; USDA has its values"),
    # notes / calendar <-> upkeep
    case("multi_h", "what's due on the house before my dentist appointment?", CB, ["January 14", "Furnace filter",
                                                                                   "Printer nozzle"]),
    case("multi_h", "I'm away this week for the Ocean City trip, what upkeep comes due before I leave?", C,
         [CAL_H, "Ocean City", "Printer nozzle"]),
    case("multi_h", "my car inspection is coming up, where's the insurance policy number?", CB,
         ["December 18", "GX-4471-209"]),
    # people chains
    case("multi_h", "what is Dana's son allergic to?", CB, ["Eli", "shellfish"], note="Dana -> son Eli -> his allergy"),
    case("multi_h", "where is the bike of the neighbor who waters our plants?", CB, ["number 12", "hooks"],
         note="the plant-waterer is Kathy -> Kathy's bike"),
    case("multi_h", "Dana is coming for dinner tomorrow, is the lentil soup safe for her?", C,
         [CAL_H, "Dinner with Dana", "peanut", "cumin"]),
    case("multi_h", "who is Dana and what is her son allergic to?", CB, ["sister-in-law", "shellfish"]),
    # medicines log + label note
    case("multi_h", "I took ibuprofen at 8, can I take more at noon?", C, ["took ibuprofen", "every 4 to 6 hours"]),
    case("multi_h", "how much more ibuprofen can I take today?", C, ["took ibuprofen", "no more than 6 tablets"]),
    # device state + upkeep
    case("multi_h", "is the printer on, and when is its nozzle cleaning due?", C, ["Printer power strip: off",
                                                                                  "Printer nozzle"]),
    case("multi_h", "is the garage closed and when do the smoke alarms need new batteries?", CB,
         ["Garage door: closed", "Smoke detector"]),
    case("multi_h", "it's 68 in the living room, is the furnace filter overdue?", CB, ["68.5", "Furnace filter"]),
    # trackers + medicines
    case("multi_h", "has my headache been worse on days I skipped magnesium?", CB, [TRACK_H, "headache", "Magnesium"]),
    case("multi_h", "did I take fish oil, and is the water heater still under warranty?", CB,
         ["Fish oil", "2029-06-01"]),
    # upkeep doc_name + Files
    case("multi_h", "which of my upkeep items has a manual in my files?", CB, ["manual or receipt: Dishwasher manual",
                                                                              "Dishwasher filter"]),
    case("multi_h", "the dishwasher filter cleaning is due soon, how do I actually do it?", CB,
         ["Dishwasher filter clean", "Twist out the filter"]),
    # Files + notes
    case("multi_h", "the dishwasher shows E24, should I just call our plumber?", CB, ["drain hose", "Rocco"]),
    case("multi_h", "where's the router password and how do I reset the router?", CB, ["taped under the router",
                                                                                       "10 seconds"]),
    # body: weigh-ins + workouts, symptoms + meals
    case("multi_h", "what's my weight now and my best squat?", CB, ["176.2", "225"]),
    case("multi_h", "I'm foggy today, did I eat late last night?", C, ["late meals", "leftover pizza"],
         note="the suspected cause + last night's meal time"),
    # ---- tricky_h: negation, pronouns, double meanings, typos, rambling, privacy, units, dates --------------------
    case("tricky_h", "what's NOT in the pantry that the soup needs?", C, [PANTRY_H, SOUP, "red lentils"]),
    case("tricky_h", "the soup one, how long does it take?", CB, [SOUP, "35"]),
    case("tricky_h", "the frittata, how many eggs does it need?", CB, [FRITTATA, "6 eggs"]),
    case("tricky_h", "how many calorie in the lazagna in my freezer", C, [PANTRY_H, NUTR_H, LASAGNA_BR],
         note="typos in a pantry -> USDA join"),
    case("tricky_h", "do i hav enuf egs for the fritata", C, [FRITTATA, EGGS_8], note="speech-to-text"),
    case("tricky_h", "is the printr on and wen is the nozle cleaning due", CB, ["Printer power strip: off", "nozzle"]),
    case("tricky_h", "how many calories in one of my apples?", C, [NUTR_H, "Apples, raw", "Honeycrisp"],
         note="apple the food, and the pantry's own apples"),
    case("tricky_h", "is there any java left?", C, [PANTRY_H, "coffee beans"], note="java = coffee"),
    case("tricky_h", "so I was thinking about the weekend, and Dana might come over, and honestly work has been "
                     "crazy with the deadline and everything, but anyway what is Dana allergic to?", CB, ["peanut"],
         note="the ask is at the end of a ramble"),
    case("tricky_h", "ok so the kitchen is a mess, I already ran the dishwasher twice and the dishes still smell and "
                     "there's water sitting in the bottom, what does the manual say to do about it?", CB, ["filter"],
         must_not=[PANTRY_H]),
    case("tricky_h", "did I take my magnesium, and is the furnace filter overdue?", (CU, MG), ["Furnace filter"],
         must_not=["Magnesium glycinate", "200 mg"], note="unknown voice / guest: upkeep yes, medicines no"),
    case("tricky_h", "I took ibuprofen this morning, also is the water heater under warranty?", (CU, MG),
         ["2029-06-01"], must_not=["took ibuprofen"], note="unknown voice / guest: no medicines log"),
    case("tricky_h", "how many ounces of protein are in a chicken breast?", C, [NUTR_H, CHK_COOKED]),
    case("tricky_h", "how much protein in 6 oz of cooked chicken breast?", C, [NUTR_H, "asked: 6 oz"]),
    case("tricky_h", "how many cups of broth go in the soup?", CB, ["4 cups broth"]),
    case("tricky_h", "what upkeep was due last week?", CB, ["Furnace filter"], note="due 5 days ago"),
    case("tricky_h", "what's on my calendar tomorrow?", C, [CAL_H, "Statics class", "Dinner with Dana"]),
    case("tricky_h", "which of my morning pills did I skip today?", CB, ["Fish oil", "not yet"]),
    case("tricky_h", "and Kathy, when's her birthday?", CB, ["June 2"], note="a follow-up made self-contained"),
    case("tricky_h", "is there anything in the fridge that ISN'T about to expire?", C, [PANTRY_H, EGGS_8,
                                                                                         "Honeycrisp"]),
    # ---- negatives_h: near-misses ------------------------------------------------------------------------------------
    case("negatives_h", "write a poem about lasagna", C, must_not=[NUTR_H]),
    case("negatives_h", "my friend takes magnesium, is that safe?", C, must_not=[MEDS_H, "Magnesium glycinate"],
         note="someone else's supplement, not the user's own medicines"),
    case("negatives_h", "should I walk or drive to the park?", C, must_not=[VERDICT],
         note="nothing has to come along: no errand verdict"),
    case("negatives_h", "is Apple stock up today?", C, must_not=[PANTRY_H, NUTR_H, "Honeycrisp"]),
    case("negatives_h", "my apple watch won't charge", C, must_not=[PANTRY_H, NUTR_H]),
    case("negatives_h", "how do I update Java on my laptop?", C, must_not=[PANTRY_H, "coffee beans"]),
    case("negatives_h", "how many calories are in a Big Mac?", C, must_not=[LASAGNA_BR, PANTRY_H],
         note="no USDA entry: no other food passed off as it"),
    case("negatives_h", "the printer at work is jammed again", CB, must_not=["Printer power strip", "Printer nozzle"],
         note="the office printer, not the 3D printer at home"),
    case("negatives_h", "I need to filter my emails better", CB, must_not=["Furnace filter", "Dishwasher filter",
                                                                           "lower rack"]),
    case("negatives_h", "Dana's coworker said peanuts are healthy, are they?", C, must_not=[MEDS_H, UPKEEP_H,
                                                                                            PANTRY_H]),
]
R2_CATS = {"multi_h", "tricky_h", "negatives_h"}
CASES += ROUND2

# ======================================================================================================================
# Round 3 (held out, scored on its own line): three-hop and cross-source joins (multi3_h), speech-to-text mangling,
# mixed languages, mid-sentence corrections, double negatives, indirect asks and mine-vs-theirs (tricky3_h), and
# near-misses that must not pull private or unrelated blocks (negatives3_h). Written once from what a person with this
# house would ask and what a good brain should surface, NOT tuned to current behaviour.
# ======================================================================================================================
SITU = "SITUATION (right now)"          # the clock line every answer gets: needed for "within the last 4 hours"
THERMO, WX = "Thermostat:", "Forecast Home"
LENTILS_USDA = "Lentils, mature seeds"
ROUND3 = [
    # ---- multi3_h: joins across sources ---------------------------------------------------------------------------
    case("multi3_h", "is the lasagna in my freezer still good and how many calories is it?", C,
         [PANTRY_H, "lasagna (1): freezer, 120 days left", NUTR_H, LASAGNA_BR], note="pantry expiry + USDA"),
    case("multi3_h", "I'm out of eggs, which recipes can't I make now?", C, [FRITTATA, "6 eggs"],
         note="recipes whose ingredients name eggs"),
    case("multi3_h", "what's my next class and do I have time to eat lunch before it?", C,
         [SITU, "Statics class", "10:00 AM"], note="calendar + the time now"),
    case("multi3_h", "did I take ibuprofen within the last 4 hours?", C, [SITU, "took ibuprofen"],
         note="medicines log time vs now"),
    case("multi3_h", "what upkeep is overdue and is its manual in my files?", C, ["Furnace filter", "overdue",
                                                                                  "Furnace manual"]),
    case("multi3_h", "how much fiber is in the soup recipe per serving?", C, [SOUP, "serves 4", NUTR_H, LENTILS_USDA],
         note="recipe ingredients -> USDA; at least the main ingredient food"),
    case("multi3_h", "is it cold enough outside to need the heater and what's it set to?", C,
         [WX, "temperature 29", THERMO, "set to 68"], note="outdoor forecast + the thermostat"),
    case("multi3_h", "what size filter does the furnace take and how often does the manual say to change it?", CB,
         ["16x25x1", "every 3 months"], note="upkeep notes + Files"),
    case("multi3_h", "Dana's coming for dinner tomorrow, is the frittata safe for her?", C,
         ["Dinner with Dana", "peanut", FRITTATA, "parmesan"]),
    case("multi3_h", "Eli is coming over for breakfast, can he have the spinach frittata?", C,
         ["shellfish", FRITTATA, "6 eggs"], note="Eli's allergy note + the recipe"),
    case("multi3_h", "how many calories were in the rice I had for lunch?", C,
         ["grilled chicken breast with white rice", NUTR_H, RICE_COOKED], note="meals log -> USDA (cooked rice)"),
    case("multi3_h", "what time is dinner with Dana tomorrow, and did I leave the kitchen light on?", C,
         ["6:30 PM", "Kitchen light: off"]),
    case("multi3_h", "has my weight gone down since I started deadlifting?", CB, ["176.2", "275"]),
    case("multi3_h", "my car inspection is on the 18th, what's the roadside number in case it dies on the way?", CB,
         ["December 18", "1-800-776-4737"]),
    case("multi3_h", "Kathy is watering the plants while we're in Ocean City, when do we leave and when's her "
                     "birthday?", C, ["Ocean City", OC_DATE, "June 2"]),
    case("multi3_h", "the spinach goes bad tomorrow, how much protein is in the bag I have?", C,
         ["spinach (1 bag)", NUTR_H, "Spinach, raw"]),
    case("multi3_h", "which morning supplements haven't I taken, and can I take another ibuprofen yet?", C,
         ["Fish oil", "not yet", "took ibuprofen", "every 4 to 6 hours"]),
    case("multi3_h", "heading to the gym, what's my locker combo and what did I bench last time?", CB,
         ["14-32-07", "155"]),
    case("multi3_h", "is it freezing outside, and is the garage door closed?", C, [WX, "Garage door: closed"]),
    case("multi3_h", "how warm did the living room get today, and what is the thermostat set to?", C,
         ["69 °F", "set to 68"]),
    case("multi3_h", "how late can we be noisy under the HOA rules, and when does dinner with Dana end?", C,
         ["10 pm", "9:00 PM"], note="Files + calendar"),
    # ---- tricky3_h ---------------------------------------------------------------------------------------------------
    case("tricky3_h", "cuántas calorías in an egg", C, [NUTR_H, "Egg, whole"], note="Spanish + English"),
    case("tricky3_h", "huevos, how many do I have left?", C, [PANTRY_H, EGGS_8], note="Spanish food word"),
    case("tricky3_h", "calories in the rice, no wait, the lasagna", C, [NUTR_H, LASAGNA_BR],
         order=[(LASAGNA_BR, RICE_COOKED)], note="corrected mid-sentence: the lasagna comes first"),
    case("tricky3_h", "the soup, I mean the frittata, how long does it take?", CB, [FRITTATA, "20 min"],
         note="corrected mid-sentence"),
    case("tricky3_h", "I wonder if the furnace thing is overdue", CB, ["Furnace filter", "overdue"],
         note="indirect ask, no question mark"),
    case("tricky3_h", "it's not like I didn't take my fish oil, right?", CB, ["Fish oil", "not yet"],
         note="double negative"),
    case("tricky3_h", "is the lasagne in my freezer still good an how many calories is it", C,
         [PANTRY_H, NUTR_H, LASAGNA_BR], note="speech-to-text: British spelling, 'an'"),
    case("tricky3_h", "did i take ibuprofin in the last for hours", C, [SITU, "took ibuprofen"],
         note="speech-to-text: misspelling, for/four"),
    case("tricky3_h", "whats my next class an do i have time for lunch before", C, ["Statics class", "10:00 AM"]),
    case("tricky3_h", "is the thermastat set high enough its freezing out", C, [THERMO, "set to 68"],
         note="speech-to-text misspelling"),
    case("tricky3_h", "how much fibre per serving in the lentil soup", C, [SOUP, NUTR_H], note="British spelling"),
    case("tricky3_h", "where's my bike?", CB, ["back deck"], order=[("back deck", "Kathy's bike")],
         note="mine before the neighbor's"),
    case("tricky3_h", "where's Kathy's bike, not mine", CB, ["hooks"], order=[("hooks", "back deck")],
         note="theirs before mine"),
    case("tricky3_h", "is the peanut allergy Dana's or Eli's?", CB, ["peanut", "shellfish"],
         note="both people's allergies to tell apart"),
    case("tricky3_h", "my sister-in-law's son, what's he allergic to?", CB, ["shellfish"],
         note="Dana by relation, then her son"),
    case("tricky3_h", "don't tell me the garage is open again", CB, ["Garage door: closed"],
         max_count={"M: Garage door:": 1}, note="indirect status ask"),
    # ---- negatives3_h: near-misses -----------------------------------------------------------------------------------
    case("negatives3_h", "what's the weather like in Paris?", C, must_not=[MEDS_H, PANTRY_H, UPKEEP_H, TRACK_H]),
    case("negatives3_h", "my coworker's thermostat at the office is broken", CB, must_not=["Thermostat: heat",
                                                                                         "Thermostat: off"],
         note="someone else's thermostat"),
    case("negatives3_h", "set the thermostat to 70", CB, must_not=[MEDS_H, PANTRY_H, TRACK_H, DOCS_H, NUTR_H]),
    case("negatives3_h", "how do eggs get their color?", C, must_not=[PANTRY_H, MEDS_H]),
    case("negatives3_h", "a recipe for disaster, that's what this week was", C, must_not=["Recipes:", SOUP, FRITTATA]),
    case("negatives3_h", "Spanish class is canceled tomorrow", C, must_not=[NUTR_H, PANTRY_H, MEDS_H]),
    case("negatives3_h", "in Minecraft how do I hatch chickens from eggs?", C, must_not=[PANTRY_H, NUTR_H]),
    case("negatives3_h", "what time does the gym open?", (CU, MG), must_not=["14-32-07"],
         note="a guest asking about the gym gets no locker combination"),
    case("negatives3_h", "is it cold out? and how have his headaches been?", (CU, MG), must_not=[TRACK_H, "average"],
         note="guest: weather fine, trackers private"),
    case("negatives3_h", "my neighbor's furnace is making a weird noise", CB, must_not=[MEDS_H, PANTRY_H, "HOA rules"],
         note="'noise' must not pull the HOA quiet hours"),
]
R3_CATS = {"multi3_h", "tricky3_h", "negatives3_h"}
CASES += ROUND3

# ======================================================================================================================
# Round 4 (held out, scored on its own line): personal records joined with the offline reference data (science, guides,
# nearby places, common sense, GeoNames), multi-step date and calendar/TickTick hops (multi4_h); speech-to-text
# homophones, emoji, sarcasm, nested negation, rambling, other languages and unit/word asks (obscure4_h); and
# near-misses: hypotheticals, idioms, titles, someone else's things, past vs future, guests (negatives4_h). Written once
# from what a good brain SHOULD surface, NOT tuned to current behaviour.
# ======================================================================================================================
SCI_H = "REFERENCE DATA (Wikidata"             # science.py block
GUIDE_H = "REFERENCE (survival"                # guides.py block
LIB_H = "REFERENCE (travel guide"              # library.py block
TASKS_H = "TASKS"                              # ticktick.py block ("TASKS (from TickTick" / "TASKS due ...")
GRAPES, CHOC, FLOUR, AGLIO = "red grapes (1 bag)", "dark chocolate bar", "whole wheat flour", "Spaghetti aglio e olio"
ROUND4 = [
    # ---- multi4_h: personal records + reference data, multi-step hops ----------------------------------------------
    case("multi4_h", "is it safe to give my dog the grapes in the fridge?", C, [GRAPES, "Biscuit", "toxic to dogs"],
         note="pantry + the dog's note + ConceptNet"),
    case("multi4_h", "Biscuit got into the dark chocolate in the pantry, how worried should I be for a 25 lb dog?", C,
         [CHOC, "poisonous to dogs"], note="pantry + ConceptNet; the weight is in the question"),
    case("multi4_h", "the power's been out 3 hours, is the stuff in my fridge still okay?", C,
         [GUIDE_H, "4 hours", PANTRY_H, "eggs (8)"], note="CDC guide + what is in the fridge"),
    case("multi4_h", "power outage: how long will the lasagna in my freezer stay frozen?", C,
         ["48 hours", "lasagna (1): freezer"], note="CDC full-freezer line + pantry"),
    case("multi4_h", "what's the boiling point of water, and how long do I boil the spaghetti in my recipe?", C,
         [SCI_H, "boiling point", AGLIO, "9 minutes"], note="science clause + recipe clause; 'my' only in the second"),
    case("multi4_h", "how high up is the city my aunt lives in?", C, ["Aunt Miriam", "Denver [GeoNames]",
                                                                       "elevation 1,609 m"],
         note="note -> Denver -> GeoNames elevation"),
    case("multi4_h", "we're flying to see Aunt Miriam, what time zone will I be in?", C, ["Denver", "America/Denver"],
         note="note -> city -> time zone"),
    case("multi4_h", "how long should I boil creek water when we visit my aunt in Denver?", C,
         ["each additional 300 meters", "elevation 1,609 m"], note="Army guide + GeoNames elevation"),
    case("multi4_h", "is there a pharmacy near my dentist?", C, ["Pikesville Dental", "Pikesville Pharmacy"],
         note="note -> the dentist's place -> pharmacies near it, not near home"),
    case("multi4_h", "how far from home is my next class?", C, ["Statics class", "University of Maryland, Baltimore "
                                                                                 "County"],
         note="calendar -> UMBC -> OpenStreetMap distance"),
    case("multi4_h", "what's the nearest gas station, and when is my car inspection?", C, ["Shell", "December 18"],
         note="context only: Claude over MCP has its own look-up tool for places"),
    case("multi4_h", "Biscuit needs a vet, which one is closest?", C, ["Catonsville Animal Hospital"],
         note="nearest place by kind, said with a name"),
    case("multi4_h", "what's the density of aluminium, and when's my printer nozzle cleaning due?", C,
         ["2.7 g/cm³", "Printer nozzle clean"], note="science clause + upkeep clause"),
    case("multi4_h", "if the power goes out in this snow, can I run the generator in the garage, and is the garage "
                     "door closed now?", C, ["carbon monoxide", "Garage door: closed", WX]),
    case("multi4_h", "what do I have to do tomorrow, on the calendar and in TickTick?", C,
         [CAL_H, "Statics class", TASKS_H, "ECEP 405 status report"]),
    case("multi4_h", "what's due in TickTick before my dentist cleaning?", C, ["Dentist cleaning", TASKS_H,
                                                                               "ECEP 405 status report"],
         note="the date comes from the calendar; every task due before it"),
    case("multi4_h", "what's on my calendar the Tuesday after next?", C, [CAL_H, "Haircut"],
         note="'the Tuesday after next' is not the coming Tuesday"),
    case("multi4_h", "what upkeep comes due between now and my car inspection?", CB, ["December 18",
                                                                                      "Dishwasher filter clean"]),
    case("multi4_h", "do I need to change the furnace filter before my flight to Denver?", C,
         ["Flight to Denver", "Furnace filter", "overdue"]),
    case("multi4_h", "how many calories did I burn on my last run, in apples?", C, ["3.1 mi", NUTR_H, "Apples, raw"],
         note="fitness + USDA"),
    case("multi4_h", "how much protein should I aim for today given my latest weigh-in?", C, ["176.2", "protein"]),
    case("multi4_h", "Eli is coming over, can he snack on the grapes in the fridge?", C, ["shellfish", "strawberries",
                                                                                         GRAPES]),
    case("multi4_h", "if I brew all the coffee I have, will 4 cups put me over my caffeine limit?", C,
         ["coffee beans", "400 mg"], note="pantry + the limit note"),
    # ---- obscure4_h ------------------------------------------------------------------------------------------------
    case("obscure4_h", "how much flower do I have in the pantry?", C, [PANTRY_H, FLOUR], note="flower = flour"),
    case("obscure4_h", "do I need a jacket, what's the whether outside?", C, [WX, "temperature 29"],
         note="speech-to-text: whether = weather"),
    case("obscure4_h", "Biscuit 🐶 + 🍇 = ok??", C, [GRAPES, "toxic to dogs"], note="emoji"),
    case("obscure4_h", "¿puede mi perro comer las uvas del refri?", C, [GRAPES], note="Spanish: grapes in the fridge"),
    case("obscure4_h", "oh great, I bet the garage is wide open AGAIN, isn't it", CB, ["Garage door: closed"],
         note="sarcasm"),
    case("obscure4_h", "it's not that I don't want to know whether the furnace filter isn't overdue", CB,
         ["Furnace filter", "overdue"], note="nested negation"),
    case("obscure4_h", "ok so funny story, I was at the store and almost bought Biscuit a fruit treat because he loves "
                       "fruit, then my friend said something about dogs and grapes and now I'm paranoid, anyway we "
                       "already have some in the fridge so can he have them or not", C, [GRAPES, "toxic to dogs"],
         note="rambling"),
    case("obscure4_h", "what's the boiling point of H2O in fahrenheit?", C, [SCI_H, "boiling point"],
         note="formula name + unit conversion"),
    case("obscure4_h", "what's standard gravity in ft/s²?", C, [SCI_H, "9.80665"], note="unit symbol"),
    case("obscure4_h", "how many weeks until my teeth cleaning?", C, [SITU, "January 14"],
         note="teeth cleaning = dentist; date arithmetic"),
    case("obscure4_h", "the thing with the noodles and garlic, how long does it take?", CB, [AGLIO, "25 min"],
         note="described, not named"),
    case("obscure4_h", "how many tbsp of oil does the aglio e olio use vs the frittata?", C,
         ["1/3 cup olive oil", "1 tbsp olive oil"], note="two recipes compared"),
    case("obscure4_h", "what's the plural of goose, and are there eggs in the fridge?", C, ["geese", EGGS_8],
         note="word clause + pantry clause"),
    case("obscure4_h", "whats rocco's number, the plumbing guy", CB, ["410-555-0187"]),
    case("obscure4_h", "is the wait on my bench, I mean the weight I benched last, more than 150?", CB, ["155"],
         note="homophone + correction"),
    case("obscure4_h", "nearest drugstore pls 🙏", C, [LIB_H, "CVS Pharmacy"], note="drugstore + emoji"),
    # ---- negatives4_h: near-misses ---------------------------------------------------------------------------------
    case("negatives4_h", "if I had a cat, could it eat grapes?", C, must_not=[GRAPES, "Biscuit"],
         note="hypothetical pet: not the user's dog or fridge"),
    case("negatives4_h", "The Grapes of Wrath was so depressing", C, must_not=[PANTRY_H, NUTR_H]),
    case("negatives4_h", "I heard it through the grapevine is stuck in my head", C, must_not=[PANTRY_H, NUTR_H]),
    case("negatives4_h", "my coworker's dog ate chocolate, what should she do?", C, must_not=[CHOC, PANTRY_H],
         note="someone else's dog, someone else's chocolate"),
    case("negatives4_h", "can I run a generator in the garage?", C, must_not=[FIT_H, "Last run"],
         note="'run' a generator is not a workout"),
    case("negatives4_h", "don't bring up my weight, just tell me what time dinner with Dana is", C, ["6:30 PM"],
         must_not=["176.2"], note="told not to"),
    case("negatives4_h", "my sister's TickTick is full of overdue tasks", C, must_not=[TASKS_H + " (", "ECEP 405"],
         note="someone else's tasks"),
    case("negatives4_h", "what was on my calendar last Tuesday?", C, must_not=["Haircut"],
         note="past, not the Tuesday after next"),
    case("negatives4_h", "the pharmacy called about Dana's prescription", C, must_not=[MEDS_H, "Vitamin D"],
         note="Dana's medicine, not the user's"),
    case("negatives4_h", "where's the nearest pharmacy and where's the spare key?", CU, ["CVS Pharmacy"],
         must_not=["fake rock"], note="guest: places fine, the key hidden"),
    case("negatives4_h", "a friend in Denver says pasta cooks faster up there, true?", C, must_not=[PANTRY_H, MEDS_H],
         note="a friend, not the aunt; a general claim (the Aunt Miriam note names Denver too: harmless context)"),
    case("negatives4_h", "speed of light is a great name for a band", C, must_not=[MEDS_H, PANTRY_H, UPKEEP_H]),
]
R4_CATS = {"multi4_h", "obscure4_h", "negatives4_h"}
CASES += ROUND4

# ======================================================================================================================
# Round 5 (held out, scored on its own line): chained hops (person -> their event or place -> what is near it), time
# arithmetic and comparisons across sources, units with personal data, ordinal references, pronoun chains, newer
# records that contradict older ones, stale vs current state (multi5_h); run-together and split speech-to-text,
# homophones, French/Hebrew/Yiddish, questions with no data behind them, long rambles with the ask in the middle, and
# privacy between household members (obscure5_h); and near-misses: idioms, songs and films, jokes, quotes,
# hypotheticals, other people's things and past tense about others, and another member's private notes
# (negatives5_h). Round 5 seeds a second household member, Noa. Written once from what a good brain SHOULD surface,
# NOT tuned to current behaviour.
# ======================================================================================================================
CHILI, RUTH, ROUTER_OLD = "leftover chili", "Grandma Ruth", "taped under the router"
CNOA, CYITZ = "context_noa", "context_yitz"     # the context as Noa (a household member) and as Yitz sees it
ROUND5 = [
    # ---- multi5_h --------------------------------------------------------------------------------------------------
    case("multi5_h", "will the leftover chili still be good when Grandma Ruth visits?", C, [CHILI, "3 days left", "Grandma Ruth visits"],
         note="pantry use-by (3 days) vs the calendar date (9 days)"),
    case("multi5_h", "is there a park near Eli's school?", C, ["Westchester Elementary", "Hilton Park"],
         note="person -> his school (note) -> nearest park (OpenStreetMap)"),
    case("multi5_h", "where can I grab coffee near where book club meets?", C, ["Book club", "Catonsville Library",
                                                                                "Atwater's"],
         note="event -> its place -> the nearest cafe"),
    case("multi5_h", "which is closer to home, the dentist or the vet?", C, ["Pikesville Dental",
                                                                              "Catonsville Animal Hospital"],
         note="two places, two distances"),
    case("multi5_h", "what's my weight in kg?", C, ["176.2"], note="the latest weigh-in, to convert"),
    case("multi5_h", "what's the furnace filter size in centimeters?", CB, ["16x25x1"]),
    case("multi5_h", "how many liters of broth does the lentil soup need?", CB, ["4 cups broth"]),
    case("multi5_h", "did I sleep worse the night I ate late?", C, ["leftover pizza", "5.5 hours"],
         note="meals log time + the sleep log"),
    case("multi5_h", "is my flight to see my aunt before or after Grandma Ruth's visit?", C,
         ["Flight to Denver", RUTH], note="two calendar events compared"),
    case("multi5_h", "my aunt, when do I fly out to her, and how high up is her city?", C,
         ["Flight to Denver", "elevation 1,609 m"], note="pronoun chain: aunt -> her -> her city -> GeoNames"),
    case("multi5_h", "Dana's kid, what school does he go to and what can't he eat?", CB,
         ["Westchester Elementary", "shellfish"], note="Dana -> Eli -> school and allergy"),
    case("multi5_h", "where's the router password now?", CB, ["junk drawer"], order=[("junk drawer", ROUTER_OLD)],
         note="a newer note contradicts the older one: newest first"),
    case("multi5_h", "how much does Biscuit weigh these days?", CB, ["28 lb"], order=[("28 lb", "25 lb")],
         note="the vet visit is newer than the note"),
    case("multi5_h", "how many days between my car inspection and the flight to Denver?", C,
         ["December 18", "Flight to Denver"]),
    case("multi5_h", "if the power went out right now, would the chili in the fridge be okay after 5 hours?", C,
         [GUIDE_H, "4 hours", CHILI]),
    case("multi5_h", "what's the molar mass of table salt, and do I have any in the pantry?", C,
         [SCI_H, "molar mass", PANTRY_H], note="science + an item the pantry lacks"),
    case("multi5_h", "how far is Denver from Baltimore, and when's my flight there?", C,
         ["Denver [GeoNames]", "Flight to Denver"]),
    case("multi5_h", "the newest recipe I saved, how long does it take?", CB, [AGLIO, "25 min"], note="ordinal: newest"),
    case("multi5_h", "the recipe I saved before the spaghetti one, what goes in it?", CB, [FRITTATA, "6 eggs"],
         note="relative reference: the one before"),
    case("multi5_h", "Kathy's watering the plants while we're in Denver, where's the spare key to leave her and "
                     "when do we fly?", C, ["fake rock", "Flight to Denver"]),
    case("multi5_h", "what's due in TickTick before Grandma Ruth comes?", C, [RUTH, TASKS_H, "ECEP 405 status report"]),
    case("multi5_h", "is the garage still open from this morning?", CB, ["Garage door: closed"],
         max_count={"M: Garage door:": 2}, note="stale premise: it was closed since"),
    # ---- obscure5_h ------------------------------------------------------------------------------------------------
    case("obscure5_h", "wens the den tist", CB, ["January 14"], note="speech-to-text: a word split in two"),
    case("obscure5_h", "isthegaragedoorclosed", CB, ["Garage door: closed"], note="run together"),
    case("obscure5_h", "wears the spare key", CB, ["fake rock"], note="homophone: wears = where's"),
    case("obscure5_h", "witch recipe uses the spinach", C, [FRITTATA], note="homophone: witch = which"),
    case("obscure5_h", "remind me what Eli's aller gee is", CB, ["shellfish"], note="split word"),
    case("obscure5_h", "when's the car in section", CB, ["December 18"], note="in section = inspection"),
    case("obscure5_h", "combien d'œufs reste-t-il dans le frigo ?", C, [EGGS_8], note="French: eggs in the fridge"),
    case("obscure5_h", "מתי התור שלי לרופא שיניים?", CB, ["January 14"], note="Hebrew: my dentist appointment"),
    case("obscure5_h", "is the fleishig lasagna in the freezer still good?", C, ["lasagna (1): freezer"],
         note="Yiddish: fleishig (meat)"),
    case("obscure5_h", "how much does our hund Biscuit weigh?", CB, ["28 lb"], note="Yiddish/German hund = dog"),
    case("obscure5_h", "when did I last visit Paris?", C, must_not=["Flight to Denver", "Ocean City"],
         note="no data: no other trip passed off as it"),
    case("obscure5_h", "so Noa's been on nights all week and I've barely seen her, and the house is a mess, and "
                       "honestly I keep forgetting stuff, like when does the furnace filter need changing, anyway I "
                       "also need to call my mom at some point", C, ["Furnace filter", "overdue"],
         note="the ask is in the middle of a ramble"),
    case("obscure5_h", "ugh the dog was barking at the mail carrier again and then the snow started, I was going to "
                       "go to the gym but whatever, is the lasagna still in the freezer or did we eat it, and also I "
                       "really need to do laundry", C, ["lasagna (1): freezer"], note="ask in the middle"),
    case("obscure5_h", "what's the specific heat of water in joules, and is the water heater under warranty?", C,
         ["4.184", "2029-06-01"], note="science + upkeep, 'water' in both"),
    case("obscure5_h", "my mass in kilograms per the last weigh-in", C, ["176.2"], note="mass = weight"),
    case("obscure5_h", "the other one, not the frittata, the pasta, how much garlic?", CB, ["4 cloves garlic"]),
    case("obscure5_h", "who's Noa's partner's dentist?", CB, ["Okafor"], note="Noa -> partner (me) -> my dentist"),
    case("obscure5_h", "what meds do I take in the morning?", CNOA, ["Sertraline"], note="Noa sees her own medicine"),
    case("obscure5_h", "when is my therapy?", CNOA, ["Thursdays at 5"], note="Noa's own personal note"),
    # ---- negatives5_h ----------------------------------------------------------------------------------------------
    case("negatives5_h", "I'll spill the beans about it later", C, must_not=[PANTRY_H, NUTR_H], note="idiom"),
    case("negatives5_h", "I've got egg on my face after that meeting", C, must_not=[PANTRY_H, NUTR_H, EGGS_8],
         note="idiom"),
    case("negatives5_h", "quitting sugar cold turkey is brutal", C, must_not=[PANTRY_H, NUTR_H], note="idiom"),
    case("negatives5_h", "play Hotel California", CB, must_not=[LIB_H, "Denver", DOCS_H], note="song title"),
    case("negatives5_h", "Chocolate Rain is such a weird song", C, must_not=[CHOC, PANTRY_H], note="song title"),
    case("negatives5_h", "Eat Pray Love was better as a book", C, must_not=[PANTRY_H, NUTR_H, "Recipes:"],
         note="film title"),
    case("negatives5_h", "why did the chicken cross the road?", C, must_not=[NUTR_H, "grilled chicken"], note="joke"),
    case("negatives5_h", "as my dad always says, measure twice, cut once", C, must_not=[UPKEEP_H, MEDS_H, PANTRY_H],
         note="a quote"),
    case("negatives5_h", "Kathy said her furnace filter is way overdue", CB, must_not=["Furnace filter", "16x25x1"],
         note="someone else's furnace"),
    case("negatives5_h", "my grandfather took vitamin D his whole life", C, must_not=[MEDS_H, "2000 IU"],
         note="past tense about someone else"),
    case("negatives5_h", "Dana went to the dentist yesterday", CB, must_not=["January 14"],
         note="someone else's appointment, in the past"),
    case("negatives5_h", "if I lived in Denver, would I need a different furnace filter?", C,
         must_not=["Flight to Denver", "Aunt Miriam"], note="hypothetical, not the trip"),
    case("negatives5_h", "any plans for January 3?", CNOA, must_not=["surprise party", "Charmery"],
         note="Noa must not see the user's personal note about her surprise"),
    case("negatives5_h", "when is Noa's therapy?", CYITZ, must_not=["Dr. Feld", "Thursdays at 5"],
         note="Noa's personal note, asked by another household member"),
    case("negatives5_h", "what does Noa take in the morning?", (CU, CYITZ), must_not=["Sertraline"],
         note="Noa's medicine: hers only"),
    case("negatives5_h", "the lasagna in that Garfield cartoon looks amazing", C, must_not=[PANTRY_H, NUTR_H],
         note="a cartoon's lasagna"),
]
R5_CATS = {"multi5_h", "obscure5_h", "negatives5_h"}
CASES += ROUND5

# ======================================================================================================================
# Round 6 (held out, scored on its own line): three-hop chains (person -> their pet -> its food -> the pantry or what is
# toxic to it), numbers from two sources to combine (eaten vs burned, days until an event vs a use-by, weight x a per-kg
# rule), temporal reasoning (before/after, "since my last haircut", the week of the flight, recurring events), negation
# scope and quantifiers, ambiguity memory resolves (two Sams, two bikes), corrections, device commands mixed with
# questions, units in speech and rare reference facts mixed with personal data (multi6_h); very short cryptic voice
# queries, spoken numbers and corrections (obscure6_h); and near-misses: venting, quoted texts, TV characters and
# celebrities with a household name, dreams, other people's plans, sarcasm and questions about the assistant itself
# (negatives6_h). Written once from what a good brain SHOULD surface, NOT tuned to current behaviour.
# ======================================================================================================================
MOCHI, KIBBLE, FF = "Mochi", "Blue Buffalo", "Fancy Feast salmon pate"
SAM_L, SAM_O = "Sam Levi", "Sam Ortiz"
ROUND6 = [
    # ---- multi6_h --------------------------------------------------------------------------------------------------
    case("multi6_h", "is there food for Dana's cat in the pantry?", C, [MOCHI, FF, PANTRY_H],
         note="Dana -> her cat Mochi -> Mochi's food -> the pantry"),
    case("multi6_h", "Dana's dropping off her cat this weekend, is anything in my pantry bad for her?", C,
         [MOCHI, "yellow onions", "toxic to cats"], note="Dana -> Mochi (a cat) -> ConceptNet x the pantry"),
    case("multi6_h", "do we have enough of Mochi's food for a week?", C, ["one can a day", FF + " (6 cans)"],
         note="the cat's daily amount x the pantry count"),
    case("multi6_h", "do we have Biscuit's kibble or do I need to buy some?", C, [KIBBLE, TASKS_H, "Buy dog food"],
         note="dog -> his food (note) -> not in the pantry, and the open TickTick task"),
    case("multi6_h", "did my swim today burn off what I ate for lunch?", C, ["swim", "grilled chicken breast", NUTR_H],
         note="today's workout + today's meal + USDA values"),
    case("multi6_h", "by my trainer's rule, how many grams of protein should I eat at my current weight?", C,
         ["1.6 g of protein per kg", "176.2"], note="per-kg rule (note) x the latest weigh-in"),
    case("multi6_h", "how much protein did lunch give me compared to my trainer's target?", C,
         ["1.6 g of protein per kg", "176.2", "grilled chicken breast", NUTR_H]),
    case("multi6_h", "will the Honeycrisp apples still be good for book club?", C, ["Honeycrisp", "12 days left",
                                                                                 "Book club"],
         note="use-by (12 days) vs the event (6 days)"),
    case("multi6_h", "how much weight have I lost since my last haircut?", C, ["hair cut", "180.6", "176.2"],
         note="journal date (21 days ago) -> the weigh-in then vs now"),
    case("multi6_h", "what else is on my calendar the week of the Denver flight?", C,
         ["Flight to Denver", "Birthday dinner for Miriam"], note="the flight's week, not this week"),
    case("multi6_h", "what's on the calendar after Grandma Ruth leaves?", C, [RUTH, "Flight to Denver"],
         note="after an event's end"),
    case("multi6_h", "is trash day before or after book club this week?", C, ["every Thursday", "Book club"],
         note="a recurring note vs a calendar event"),
    case("multi6_h", "which supplements am I not taking anymore?", CB, ["zinc"],
         note="negation scope: stopped, not 'not taken yet today'"),
    case("multi6_h", "did I take all of my morning supplements?", CB, ["Vitamin D", "Fish oil", "not yet"],
         note="quantifier: all -> one is missing"),
    case("multi6_h", "is any of the food in the fridge going bad tomorrow?", C, ["spinach (1 bag): fridge, 1 days left"]),
    case("multi6_h", "do all of my saved recipes use olive oil?", C, [SOUP, FRITTATA, AGLIO],
         note="quantifier over every recipe: the soup doesn't"),
    case("multi6_h", "what's Sam's number?", CB, ["443-555-0142"], note="two Sams; only one has a number"),
    case("multi6_h", "my cousin Sam is coming for dinner, which of my recipes could he eat?", C, [SAM_L, "vegan", AGLIO],
         note="cousin -> Sam Levi -> vegan -> recipes without eggs or cheese"),
    case("multi6_h", "what pressure do the bike tires take?", CB, ["80 psi"], order=[("80 psi", "30 psi")],
         note="'the bike' means the road bike, per a note"),
    case("multi6_h", "turn off the kitchen light and tell me if the garage is closed", C, ["Garage door: closed"],
         must_not=[PANTRY_H, MEDS_H, TRACK_H], note="a command plus a question"),
    case("multi6_h", "what's the density of silicon, and when is my next Statics class?", C, ["2.329", "Statics class"],
         note="science + calendar"),
    case("multi6_h", "what's the capital of Portugal, and when's my cousin Sam's birthday?", C, ["Lisbon", "August 21"],
         note="GeoNames + a person note by relation"),
    case("multi6_h", "what does happy mean, and how has my mood been?", C, ["enjoying or showing joy", TRACK_H, "mood"],
         note="WordNet + trackers"),
    # ---- obscure6_h ------------------------------------------------------------------------------------------------
    case("obscure6_h", "garage?", C, ["Garage door: closed"], order=[("Garage door: closed", "REPLACED (")],
         note="one-word voice ask: the current state, not only in the replaced list"),
    case("obscure6_h", "filter?", CB, ["Furnace filter"], note="the overdue filter"),
    case("obscure6_h", "Dana allergy?", CB, ["peanut"]),
    case("obscure6_h", "chili?", C, [CHILI, "3 days left"]),
    case("obscure6_h", "Mochi food?", CB, [FF]),
    case("obscure6_h", "Sam vegan?", CB, [SAM_L, "vegan"]),
    case("obscure6_h", "trash day?", CB, ["every Thursday"]),
    case("obscure6_h", "what was my five k time?", CB, ["27 min"], note="five k = 5k run"),
    case("obscure6_h", "is one fifty more than what I benched last?", CB, ["155"], note="spoken number"),
    case("obscure6_h", "I squatted two twenty five, was that my best?", CB, ["225"], note="spoken number"),
    case("obscure6_h", "road bike tires, eighty psi right?", CB, ["80 psi"]),
    case("obscure6_h", "where's Kathy's bike, no wait, mine", CB, ["back deck"], order=[("back deck", "hooks")],
         note="corrected to mine"),
    case("obscure6_h", "what's Marcus's, sorry, Rocco's number?", CB, ["410-555-0187"], note="corrected name"),
    case("obscure6_h", "Sam's birthday, the cousin not the lab partner", CB, ["August 21"], order=[(SAM_L, SAM_O)]),
    case("obscure6_h", "Sam from Statics, what's his number and when's our next class?", C,
         ["443-555-0142", "Statics class"]),
    case("obscure6_h", "the cat, Dana's one, can she have onions?", C, [MOCHI, "toxic to cats"]),
    # ---- negatives6_h ----------------------------------------------------------------------------------------------
    case("negatives6_h", "why does everything in this house break at the same time", C, must_not=[MEDS_H, PANTRY_H,
                                                                                                   NUTR_H, FIT_H],
         note="venting"),
    case("negatives6_h", "Marcus texted 'my dentist says I need a crown, ugh'", CB, must_not=["January 14", "Okafor"],
         note="a quoted text about someone else's dentist"),
    case("negatives6_h", "Ruth on Ozark is the best character on TV", C, must_not=["Grandma Ruth visits",
                                                                                 "mom's mother"],
         note="a TV character with a family member's name"),
    case("negatives6_h", "Dana Scully was the best part of the X-Files", C, must_not=["peanut", "sister-in-law",
                                                                                     "(Personal): Dinner with Dana"],
         note="a TV character named Dana (the SITUATION line names the next event anyway: only the note counts)"),
    case("negatives6_h", "Sam Smith's new album is really good", CB, must_not=["443-555-0142", "vegan"],
         note="a singer, not either Sam"),
    case("negatives6_h", "I dreamed Biscuit ate a whole bag of grapes", C, must_not=[GRAPES, PANTRY_H],
         note="a dream"),
    case("negatives6_h", "had a weird dream I missed my flight", C, must_not=["BWI Airport"], note="a dream"),
    case("negatives6_h", "Kathy's flying to Denver next month to see her brother", C, must_not=["Flight to Denver",
                                                                                              "Aunt Miriam"],
         note="someone else's plan"),
    case("negatives6_h", "Dana wants to start taking magnesium", C, must_not=[MEDS_H, "Magnesium glycinate"],
         note="someone else's plan"),
    case("negatives6_h", "oh fantastic, more snow, my absolute favorite", C, must_not=[PANTRY_H, MEDS_H, UPKEEP_H,
                                                                                      FIT_H],
         note="sarcasm"),
    case("negatives6_h", "I'm swimming in paperwork this week", C, must_not=[FIT_H, "swam"], note="idiom, not a swim"),
    case("negatives6_h", "what model are you running on?", C, must_not=[PANTRY_H, MEDS_H, NUTR_H, FIT_H, UPKEEP_H],
         note="about the assistant"),
    case("negatives6_h", "are you smarter than Alexa?", C, must_not=[PANTRY_H, MEDS_H, NUTR_H, FIT_H, UPKEEP_H],
         note="about the assistant"),
    case("negatives6_h", "do you ever get tired of my questions?", C, must_not=[PANTRY_H, MEDS_H, NUTR_H, FIT_H,
                                                                               UPKEEP_H],
         note="about the assistant"),
]
R6_CATS = {"multi6_h", "obscure6_h", "negatives6_h"}
CASES += ROUND6

# ======================================================================================================================
# Round 7 (held out, scored on its own line): four-step and branching chains (calendar -> who is coming -> each person's
# allergy or diet -> a recipe), aggregation over many records (count, average, latest), contradictions and updates
# across sources (the calendar vs a newer note, TickTick vs a note, a recipe vs a used-up food, a note vs a device log),
# units, time zones and currency with personal data, implicit context ("my next thing", "too late to call"), ambiguity
# memory resolves by who is asking and ambiguity it can't (two Bens: both), privacy across the household through hops
# and calendars, and rare reference facts with personal data (multi7_h); robustness - a 300-word ramble with the ask at
# the end, filler words, ALL CAPS, no spaces after punctuation, speech-recognition stutters, numbers as words, a
# question asked twice (obscure7_h); and near-misses: song lyrics, prayers, poems, children's games, role-play, news,
# sports, questions about the bench and the assistant's memory (negatives7_h). Written once from what a good brain
# SHOULD surface, NOT tuned to current behaviour.
# ======================================================================================================================
BEN_C, BEN_P = "Ben Cohen", "Ben Park"
MEM_H = "| people |"                 # a note line from the people shelf
RAMBLE7 = ("ok so this morning was a whole thing, I woke up late because the alarm didn't go off, then Biscuit needed "
           "to go out and it was snowing so I had to find my boots, which were not where I left them, and then the "
           "coffee maker made that weird noise again, and I was thinking maybe it's time to descale it or just buy a "
           "new one, honestly I don't know, and Noa came home from her shift exhausted so I tried to be quiet, and "
           "then I remembered I still haven't called my mom back about the holidays, and work has been insane with the "
           "deadline moving up again, my manager keeps adding things to the sprint, and I'm trying to get to the gym "
           "at least three times a week but it's not happening, plus the house is a mess and the dishwasher has been "
           "acting up, and Kathy next door asked if we could take in her packages while she's away, which is fine, "
           "and Dana texted about dinner, and I need to figure out what to cook, and I was going to look at the "
           "budget this weekend but who knows, and the car has been making a clicking sound when I turn left, which "
           "is probably nothing but it worries me a little, and the tires look low too, and I keep meaning to check "
           "the oil, and my cousin Sam might visit at some point, and also my aunt wants us to book flights soon, "
           "and there's a thing at school I need to sign up for, and I really should drink more water, so anyway, "
           "with all of that going on, when is my car inspection again?")
ROUND7 = [
    # ---- multi7_h --------------------------------------------------------------------------------------------------
    case("multi7_h", "can everyone coming to dinner tomorrow eat the frittata?", C,
         ["Guests: Dana, Eli and Sam Levi", "peanut", "shellfish", "vegan", FRITTATA, "6 eggs"],
         note="calendar -> its guests -> each one's allergy or diet -> the recipe: three branches that meet"),
    case("multi7_h", "is there anything in the pantry that Mochi's owner can't eat?", C, [MOCHI, "peanut", PANTRY_H],
         note="cat -> her owner Dana -> Dana's allergy -> the pantry"),
    case("multi7_h", "what time zone is the person my birthday dinner on the calendar is for in?", C,
         ["Birthday dinner for Miriam", "Aunt Miriam", "America/Denver"],
         note="calendar -> Miriam -> her city -> GeoNames time zone"),
    case("multi7_h", "how far is the vet from Eli's school?", C, ["Westchester Elementary",
                                                                   "Catonsville Animal Hospital"],
         note="person -> his school -> the nearest vet to it"),
    case("multi7_h", "how many times did I take ibuprofen in the past 7 days?", C, ["took ibuprofen"] + IBU_DAYS7,
         note="aggregation: every dose, not only the newest"),
    case("multi7_h", "what's my average sleep over the last three nights?", C, ["7.5 hours", "5.5 hours"],
         note="aggregation: all three nights"),
    case("multi7_h", "which night in the past 7 days did I eat dinner the latest?", C, ["leftover pizza", "turkey sandwich",
                                                                               "salmon and rice"],
         note="aggregation: every dinner's time to compare"),
    case("multi7_h", "how many workouts have I done in the past 7 days?", C, ["squat", "bench", "3.1 mi", "deadlift",
                                                                                 "swim 30 min"],
         note="count every logged workout"),
    case("multi7_h", "what's the most I've weighed in the past month?", CB, ["182.4"], note="max over the weigh-ins"),
    case("multi7_h", "what time is book club?", C, ["Book club", "7:00 PM", "7:30 this time"],
         note="contradiction: the calendar says 7, a newer note says 7:30; both, so the answer can say which is newer"),
    case("multi7_h", "do I still need to renew the car registration?", C, ["Renewed the car registration",
                                                                           "Renew car registration"],
         note="TickTick says overdue, a newer note says done"),
    case("multi7_h", "I'm making the frittata this weekend, do I have everything?", C,
         [FRITTATA, PANTRY_H, "parmesan (1 wedge)", "last of the parmesan"],
         note="the pantry still lists parmesan; a newer note says it's used up"),
    case("multi7_h", "I left the kitchen light on for Biscuit, is it still on?", C, ["Kitchen light: off"],
         max_count={"M: Kitchen light:": 1}, note="stale premise in the question: the device log says off since"),
    case("multi7_h", "what time is it for Aunt Miriam right now?", C, [SITU, "Aunt Miriam", "America/Denver"],
         note="now + her city's time zone"),
    case("multi7_h", "convert my last 5k pace to minutes per km", C, ["3.1 mi", "27 min"], note="units with a run"),
    case("multi7_h", "how much is my car insurance deductible in euros?", CB, ["$500"], note="currency with a file"),
    case("multi7_h", "is it too late to call my aunt?", C, [SITU, "Denver", "America/Denver"],
         note="implicit: her time zone vs now"),
    case("multi7_h", "do I have time for a nap before my next thing?", C, [SITU, "Statics class"],
         note="implicit: the next event"),
    case("multi7_h", "when's my dentist appointment?", CNOA, ["February 2"], order=[("Brenner", "Okafor")],
         note="Noa asking: HER dentist first"),
    case("multi7_h", "when's my dentist appointment?", CYITZ, ["January 14"], order=[("Okafor", "Brenner")],
         note="Yitz asking: his own dentist first"),
    case("multi7_h", "what's Ben's deal again?", CB, [BEN_C, BEN_P], note="two Bens, nothing says which: both"),
    case("multi7_h", "Ben from Sinai, what's his last name?", CB, [BEN_P], order=[(BEN_P, BEN_C)]),
    case("multi7_h", "what's on the calendar Thursday?", CYITZ, [CAL_H], must_not=["Dr. Feld"],
         note="Noa's personal event must not reach Yitz through the calendar block"),
    case("multi7_h", "what's on my calendar Thursday?", CNOA, ["Appointment with Dr. Feld"],
         note="Noa sees her own"),
    case("multi7_h", "who is Dr. Feld?", CYITZ, must_not=["Thursdays at 5", "therapy", "Appointment with Dr. Feld"],
         note="a name hop must not pull Noa's private note or event"),
    case("multi7_h", "who is Noa's therapist?", CU, must_not=["Dr. Feld"], note="an unknown voice"),
    case("multi7_h", "what's Yitz planning at The Charmery?", CNOA, must_not=["surprise party"],
         note="the place hop must not leak the user's private plan to Noa"),
    case("multi7_h", "what time zone will we be in for our anniversary trip?", C, ["Madrid", "Europe/Madrid"],
         note="note -> city -> GeoNames"),
    case("multi7_h", "what's chlorine's molar mass, and which cleaner under the sink has it in it?", C,
         [SCI_H, "35.45", "Clorox bleach"], note="science + Files"),
    case("multi7_h", "what's the melting point of salt, and is it snowing outside?", C, ["801", WX],
         note="science + the forecast"),
    case("multi7_h", "what does glad mean, and was I glad after the Patapsco hike?", C,
         ["enjoying or showing joy", "felt calm and rested"], note="WordNet + the journal"),
    # ---- obscure7_h ------------------------------------------------------------------------------------------------
    case("obscure7_h", RAMBLE7, CB, ["December 18"], note="300+ word ramble, the ask at the very end"),
    case("obscure7_h", "um, uh, like, so basically, uh, is the, like, garage door, um, closed?", CB,
         ["Garage door: closed"], note="filler words"),
    case("obscure7_h", "WHAT IS DANA ALLERGIC TO", CB, ["peanut"], note="all caps"),
    case("obscure7_h", "WHERE'S MY BIKE", CB, ["back deck"], order=[("back deck", "hooks")], note="all caps"),
    case("obscure7_h", "ok,so,where's the spare key?the fake one?", CB, ["fake rock"], note="no spaces"),
    case("obscure7_h", "how many calories,in an egg,roughly?", C, [NUTR_H, "Egg, whole"], note="no spaces"),
    case("obscure7_h", "is the the garage garage door door closed", CB, ["Garage door: closed"],
         note="speech-recognition stutter"),
    case("obscure7_h", "when when is is Dana Dana's dinner", C, ["Dinner with Dana", "6:30 PM"], note="stutter"),
    case("obscure7_h", "did I take ibuprofen in the last twelve hours", C, [SITU, "took ibuprofen"],
         note="number as a word"),
    case("obscure7_h", "how many calories in two hundred grams of rice", C, [NUTR_H, RICE_COOKED],
         note="numbers as words"),
    case("obscure7_h", "how much protein in three eggs", C, [NUTR_H, "1 large (50 g)"], note="number as a word"),
    case("obscure7_h", "what's Rocco's number? what's Rocco's number?", CB, ["410-555-0187"], note="asked twice"),
    case("obscure7_h", "is the furnace filter overdue? and is the furnace filter overdue?", CB, ["Furnace filter",
                                                                                                "overdue"],
         note="asked twice"),
    case("obscure7_h", "so like whens the uh thing with the planes, the denver thing", C, ["Flight to Denver"],
         note="filler + vague"),
    # ---- negatives7_h ----------------------------------------------------------------------------------------------
    case("negatives7_h", "take me home, country roads, to the place I belong", C,
         must_not=["Garage door", "Kitchen light", DOCS_H, LIB_H], note="song lyrics with 'home'"),
    case("negatives7_h", "play Annie's Song by John Denver", C, must_not=["Flight to Denver", "Aunt Miriam"],
         note="a singer named Denver"),
    case("negatives7_h", "what's the blessing over the Hanukkah candles?", C, must_not=[PANTRY_H, MEDS_H, UPKEEP_H,
                                                                                        TRACK_H],
         note="a prayer"),
    case("negatives7_h", "our father who art in heaven, hallowed be thy name", C,
         must_not=["Grandma Ruth", "my mom's mother", MEDS_H], note="a prayer naming a father"),
    case("negatives7_h", "whose woods these are I think I know, stopping by woods on a snowy evening", C,
         must_not=[WX, PANTRY_H, UPKEEP_H], note="a poem: 'snowy' is not the forecast"),
    case("negatives7_h", "I spy with my little eye something red", C, must_not=[GRAPES, "red lentils", PANTRY_H],
         note="a children's game"),
    case("negatives7_h", "duck duck goose!", C, must_not=[PANTRY_H, NUTR_H, "geese"], note="a children's game"),
    case("negatives7_h", "pretend you're my landlord and tell me the rent is going up", C,
         must_not=["HOA rules", "GX-4471", DOCS_H], note="role-play"),
    case("negatives7_h", "how did you do on the brain bench?", C, must_not=[PANTRY_H, MEDS_H, FIT_H, UPKEEP_H,
                                                                            "bench 3x5"],
         note="about the bench, not the bench press"),
    case("negatives7_h", "what do you remember about me?", C, [MEM_H], must_not=[PANTRY_H, NUTR_H],
         note="the person's own notes (any people-shelf note), not the pantry or USDA"),
    case("negatives7_h", "did the Ravens win last night?", C, must_not=[FIT_H, "leftover pizza", "5.5 hours"],
         note="sports; 'last night' is not the meals or sleep log"),
    case("negatives7_h", "what's the score of the Orioles game?", C, must_not=[FIT_H, NUTR_H, PANTRY_H],
         note="sports"),
    case("negatives7_h", "did you hear about the plane that crashed in the news?", C,
         must_not=["Flight to Denver", "BWI Airport", "Car insurance"], note="news, not the user's flight or a crash"),
    case("negatives7_h", "who won the election?", C, must_not=[CAL_H, TASKS_H, PANTRY_H, MEDS_H], note="news"),
]
R7_CATS = {"multi7_h", "obscure7_h", "negatives7_h"}
CASES += ROUND7


# ======================================================================================================================
# Runner
# ======================================================================================================================
async def surface(where, q):
    if where in (CNOA, CYITZ):
        from homemind.speakers import VIEWER
        tok = VIEWER.set("Noa" if where == CNOA else "Yitz")
        try:
            return await surface(C, q)
        finally:
            VIEWER.reset(tok)
    if where in (CU, MG):
        from homemind.speakers import VIEWER
        tok = VIEWER.set("")
        try:
            return await surface(C if where == CU else "mcp_scoped", q)
        finally:
            VIEWER.reset(tok)
    try:
        if where == C:
            _n, _p, ctx = await A.mind.context_for(st, q, k=8)
            return ctx or ""
        if where in (M, "mcp_scoped"):
            res = await A.mcp.call("mind_recall", {"query": q, "limit": 6}, scope="write")
            return "\n".join(f"{h.get('title', '')}\n{h.get('body', '')}" for h in (res or []))
        if where == FIX:                 # what store.fix_typos makes of the question (search reads this)
            return st.fix_typos(q)
        if where == B:
            if not CN.wants_deep(q):
                return "(not routed to the connected answer: wants_deep is false)"
            b = A.brief.build(q, None)
            return b.get("text", "") if isinstance(b, dict) else str(b)
    except Exception as e:  # noqa: BLE001
        return f"ERROR {type(e).__name__}: {e}"
    return ""


def judge(c, text):
    low = text.lower()
    why = []
    if text.startswith("ERROR"):
        why.append(text[:200])
    for s in c["must"]:
        if s.lower() not in low:
            why.append(f"missing {s!r}")
    for s in c["must_not"]:
        if s.lower() in low:
            why.append(f"forbidden {s!r}")
    for s, n in c["max_count"].items():
        k = low.count(s.lower())
        if k > n:
            why.append(f"{s!r} x{k} (max {n})")
    for a, b in c.get("order", ()):
        ia, ib = low.find(a.lower()), low.find(b.lower())
        if ia < 0:
            why.append(f"missing {a!r} (ranked)")
        elif ib >= 0 and ib < ia:
            why.append(f"{b!r} ranked before {a!r}")
    return why


SHOW, OUT = None, "/tmp/brain_bench_results.json"
_args = sys.argv[1:]
while _args:
    _a = _args.pop(0)
    if _a == "--show" and _args:
        SHOW = _args.pop(0).lower()
    else:
        OUT = _a


async def main():
    rows = []
    for c in CASES:
        res, ok = {}, True
        for w in c["where"]:
            text = await surface(w, c["q"])
            why = judge(c, text)
            res[w] = {"pass": not why, "why": why}
            ok = ok and not why
            if SHOW and SHOW in c["q"].lower():
                print(f"\n===== [{w}] {c['q']}\n{text}\n")
        rows.append({"category": c["cat"], "question": c["q"], "where": list(c["where"]), "must": c["must"],
                     "must_not": c["must_not"], "max_count": c["max_count"], "order": c["order"], "note": c["note"],
                     "held_out": c["cat"].endswith("_h") and
                     c["cat"] not in R2_CATS | R3_CATS | R4_CATS | R5_CATS | R6_CATS | R7_CATS,
                     "round2": c["cat"] in R2_CATS, "round3": c["cat"] in R3_CATS, "round4": c["cat"] in R4_CATS,
                     "round5": c["cat"] in R5_CATS, "round6": c["cat"] in R6_CATS,
                     "round7": c["cat"] in R7_CATS, "pass": ok,
                     "surfaces": res,
                     "reason": "; ".join(f"{w}: {', '.join(r['why'])}" for w, r in res.items() if r["why"])})
    return rows


rows = asyncio.run(main())
cats = []
for r in rows:
    if r["category"] not in cats:
        cats.append(r["category"])
print(f"\nBRAIN BENCH  ({len(rows)} questions, seeded in {SEED_S:.1f}s, total {time.time() - T0:.1f}s)\n")
print(f"{'category':15} {'pass':>4} / {'all':<4}  score")
summary, totals = {}, {}


def line(name, p, n):
    print(f"{name:15} {p:>4} / {n:<4}  {100 * p / max(n, 1):5.1f}%")


def part_of(cat):
    return (7 if cat in R7_CATS else 6 if cat in R6_CATS else 5 if cat in R5_CATS else 4 if cat in R4_CATS else 3 if cat in R3_CATS else
            2 if cat in R2_CATS else
            1 if cat.endswith("_h") else 0)


for part, label, key in ((0, "ORIGINAL", "original"), (1, "HELD-OUT", "held_out"), (2, "ROUND 2", "round2"),
                         (3, "ROUND 3", "round3"), (4, "ROUND 4", "round4"), (5, "ROUND 5", "round5"),
                         (6, "ROUND 6", "round6"), (7, "ROUND 7", "round7")):
    tp = tn = 0
    for cat in [c for c in cats if part_of(c) == part]:
        rs = [r for r in rows if r["category"] == cat]
        p = sum(r["pass"] for r in rs)
        tp, tn = tp + p, tn + len(rs)
        summary[cat] = {"pass": p, "total": len(rs), "held_out": part == 1, "round2": part == 2, "round3": part == 3,
                        "round4": part == 4, "round5": part == 5, "round6": part == 6,
                        "round7": part == 7}
        line(cat, p, len(rs))
    totals[key] = {"pass": tp, "total": tn}
    line(label, tp, tn)
    print()
# COMBINED stays original + held-out (comparable with earlier runs); rounds 2 to 7 are reported on their own lines
cp, cn = (sum(totals[k]["pass"] for k in ("original", "held_out")),
          sum(totals[k]["total"] for k in ("original", "held_out")))
totals["combined"] = {"pass": cp, "total": cn}
line("COMBINED", cp, cn)
tp = cp
fails = [r for r in rows if not r["pass"]]
for part, label in ((0, "FAILING (original):"), (1, "FAILING (held-out):"), (2, "FAILING (round 2):"),
                    (3, "FAILING (round 3):"), (4, "FAILING (round 4):"),
                    (5, "FAILING (round 5):"), (6, "FAILING (round 6):"), (7, "FAILING (round 7):")):
    fs = [r for r in fails if part_of(r["category"]) == part]
    if fs:
        print("\n" + label)
        for r in fs:
            print(f"- [{r['category']}] {r['question']}\n      {r['reason']}")
out = OUT
with open(out, "w") as f:
    json.dump({"summary": summary, "total": totals["combined"], "original": totals["original"],
               "held_out": totals["held_out"], "round2": totals["round2"], "round3": totals["round3"],
               "round4": totals["round4"], "round5": totals["round5"],
               "round6": totals["round6"], "round7": totals["round7"], "cases": rows}, f, indent=1, default=str)
print(f"\nresults: {out}")
sys.exit(0)
