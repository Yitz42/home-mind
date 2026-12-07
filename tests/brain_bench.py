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


def cal_event(summary, start, end=None, location="", cal="Personal", all_day=False):
    """An event as calendars.sync files it (one note on calendar/<calendar>, source calendar)."""
    from homemind.calendars import Calendars as _Cal
    ev = {"summary": summary, "start": {"date": start.date().isoformat()} if all_day else
          {"dateTime": start.isoformat()}, "location": location}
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
              location="home")
    cal_event("Statics class", _d0 + timedelta(days=1, hours=10), _d0 + timedelta(days=1, hours=11, minutes=15),
              location="UMBC Engineering 027", cal="UMBC")
    cal_event("Trip to Ocean City", _d0 + timedelta(days=4), _d0 + timedelta(days=6), all_day=True)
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
                     "birthday?", C, ["Ocean City", "Dec 11", "June 2"]),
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
# Runner
# ======================================================================================================================
async def surface(where, q):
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
                     "held_out": c["cat"].endswith("_h") and c["cat"] not in R2_CATS | R3_CATS,
                     "round2": c["cat"] in R2_CATS, "round3": c["cat"] in R3_CATS, "pass": ok,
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
    return 3 if cat in R3_CATS else 2 if cat in R2_CATS else 1 if cat.endswith("_h") else 0


for part, label, key in ((0, "ORIGINAL", "original"), (1, "HELD-OUT", "held_out"), (2, "ROUND 2", "round2"),
                         (3, "ROUND 3", "round3")):
    tp = tn = 0
    for cat in [c for c in cats if part_of(c) == part]:
        rs = [r for r in rows if r["category"] == cat]
        p = sum(r["pass"] for r in rs)
        tp, tn = tp + p, tn + len(rs)
        summary[cat] = {"pass": p, "total": len(rs), "held_out": part == 1, "round2": part == 2, "round3": part == 3}
        line(cat, p, len(rs))
    totals[key] = {"pass": tp, "total": tn}
    line(label, tp, tn)
    print()
# COMBINED stays original + held-out (comparable with earlier runs); rounds 2 and 3 are reported on their own lines
cp, cn = (sum(totals[k]["pass"] for k in ("original", "held_out")),
          sum(totals[k]["total"] for k in ("original", "held_out")))
totals["combined"] = {"pass": cp, "total": cn}
line("COMBINED", cp, cn)
tp = cp
fails = [r for r in rows if not r["pass"]]
for part, label in ((0, "FAILING (original):"), (1, "FAILING (held-out):"), (2, "FAILING (round 2):"),
                    (3, "FAILING (round 3):")):
    fs = [r for r in fails if part_of(r["category"]) == part]
    if fs:
        print("\n" + label)
        for r in fs:
            print(f"- [{r['category']}] {r['question']}\n      {r['reason']}")
out = OUT
with open(out, "w") as f:
    json.dump({"summary": summary, "total": totals["combined"], "original": totals["original"],
               "held_out": totals["held_out"], "round2": totals["round2"], "round3": totals["round3"], "cases": rows}, f, indent=1, default=str)
print(f"\nresults: {out}")
sys.exit(0)
