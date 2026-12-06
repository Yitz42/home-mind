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
                     ("5", "sr_legacy_food", "Rice, white, long-grain, regular, cooked")],
        "food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"),
                              ("1", "1", "1003", "7.04"), ("2", "1", "1008", "139"),
                              ("3", "2", "1003", "12.56"), ("4", "2", "1008", "143"), ("5", "2", "1004", "9.51"),
                              ("6", "3", "1003", "2.86"), ("7", "3", "1008", "23"),
                              ("8", "4", "1004", "100"), ("9", "4", "1008", "884"),
                              ("10", "5", "1003", "2.69"), ("11", "5", "1008", "130")],
    })
    make_zip(br, {
        "food.csv": [("fdc_id", "data_type", "description"), ("10", "branded_food", "MEAT LOVERS LASAGNA"),
                     ("11", "branded_food", "BEEF MERLOT")],
        "branded_food.csv": [("fdc_id", "brand_owner", "brand_name", "gtin_upc", "serving_size", "serving_size_unit",
                              "household_serving_fulltext"),
                             ("10", "Nestle USA, Inc.", "STOUFFER'S", "0013800000001", "283", "g", "1 PACKAGE"),
                             ("11", "Conagra", "HEALTHY CHOICE", "0072655000123", "269", "g", "1 MEAL")],
        "food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"), ("1", "10", "1003", "8.13"),
                              ("2", "10", "1008", "155"), ("3", "11", "1003", "4.83"), ("4", "11", "1008", "67")],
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
    _wns["write_raw"](kn.world.raw)
    asyncio.run(kn.world.compile())
except Exception as e:  # noqa: BLE001
    print("world kb seed:", e)

SEED_S = time.time() - T0

# ======================================================================================================================
# Questions
# ======================================================================================================================
C, M, B, FIX = "context", "mcp", "brief", "typo"
CB = (C, M)
PANTRY_H, MEDS_H, UPKEEP_H, TRACK_H = "PANTRY (", "MEDICINES AND HABITS", "HOME UPKEEP", "TRACKERS ("
NUTR_H, DOCS_H, WORLD_H, FIT_H = "NUTRITION (", "FROM YOUR DOCUMENTS", "[ConceptNet]", "FITNESS"


def case(cat, q, where, must=(), must_not=(), max_count=None, note=""):
    return {"cat": cat, "q": q, "where": (where,) if isinstance(where, str) else tuple(where), "must": list(must),
            "must_not": list(must_not), "max_count": dict(max_count or {}), "note": note}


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
# Runner
# ======================================================================================================================
async def surface(where, q):
    try:
        if where == C:
            _n, _p, ctx = await A.mind.context_for(st, q, k=8)
            return ctx or ""
        if where == M:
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
                     "must_not": c["must_not"], "max_count": c["max_count"], "note": c["note"], "pass": ok,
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
tp = 0
summary = {}
for cat in cats:
    rs = [r for r in rows if r["category"] == cat]
    p = sum(r["pass"] for r in rs)
    tp += p
    summary[cat] = {"pass": p, "total": len(rs)}
    print(f"{cat:15} {p:>4} / {len(rs):<4}  {100 * p / len(rs):5.1f}%")
print(f"{'TOTAL':15} {tp:>4} / {len(rows):<4}  {100 * tp / len(rows):5.1f}%")
fails = [r for r in rows if not r["pass"]]
if fails:
    print("\nFAILING:")
    for r in fails:
        print(f"- [{r['category']}] {r['question']}\n      {r['reason']}")
out = OUT
with open(out, "w") as f:
    json.dump({"summary": summary, "total": {"pass": tp, "total": len(rows)}, "cases": rows}, f, indent=1, default=str)
print(f"\nresults: {out}")
sys.exit(0)
