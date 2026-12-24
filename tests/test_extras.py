"""extras.py (0.79.0): Open Food Facts, wger exercises, NHTSA recalls and MedlinePlus, parsed from small copies of
their real formats, built end to end against a local server standing in for the four sites, and searched and opened
through the Databases page (dbsearch.py)."""
import asyncio
import gzip
import io
import json
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import extras as X  # noqa: E402
from homemind import dbsearch as D  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got!r}"))
    if not ok:
        FAILS.append(name)


# ---- fixtures in each source's own format ---------------------------------------------------------------------------
OFF_HEAD = ["code", "url", "product_name", "brands", "quantity", "countries_tags", "serving_size", "ingredients_text",
            "allergens_tags", "traces_tags", "nutriscore_grade", "energy-kcal_100g", "energy_100g", "fat_100g",
            "carbohydrates_100g", "sugars_100g", "fiber_100g", "proteins_100g", "sodium_100g"]
OFF_ROWS = [
    ["0038000138416", "", "Frosted Flakes", "Kellogg's", "13.5 oz", "en:united-states", "1 cup (39 g)",
     "Milled corn, sugar, malt flavor", "", "en:wheat", "d", "375", "", "0", "89", "33", "2", "4.5", "0.45"],
    ["3017620422003", "", "Nutella", "Ferrero", "400 g", "en:france,en:germany", "15 g", "Sugar, palm oil, hazelnuts",
     "en:milk,en:nuts,en:soybeans", "", "e", "539", "", "30.9", "57.5", "56.3", "0", "6.3", "0.0428"],
    ["0041196910759", "", "Peanut Butter Creamy", "Skippy", "16.3 oz", "en:united-states,en:canada", "2 tbsp (32 g)",
     "Roasted peanuts, sugar, hydrogenated vegetable oil, salt", "en:peanuts", "", "c", "", "2469", "50", "21.9",
     "9.4", "6.3", "21.9", "0.469"],
    ["0000000000017", "", "", "No name", "", "en:united-states", "", "", "", "", "", "", "", "", "", "", "", "", ""],
]


def off_fixture(path):
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write("\t".join(OFF_HEAD) + "\n")
        for r in OFF_ROWS:
            f.write("\t".join(r) + "\n")


WGER_PAGE1 = {"count": 3, "next": "NEXT", "results": [
    {"id": 192, "category": {"id": 11, "name": "Chest"},
     "muscles": [{"id": 4, "name": "Pectoralis major", "name_en": "Chest"}],
     "muscles_secondary": [{"id": 5, "name": "Triceps brachii", "name_en": "Triceps"},
                           {"id": 2, "name": "Anterior deltoid", "name_en": "Shoulders"}],
     "equipment": [{"id": 1, "name": "Barbell"}, {"id": 8, "name": "Bench"}],
     "license": {"id": 1, "full_name": "Creative Commons Attribution Share Alike 4", "short_name": "CC-BY-SA 4"},
     "license_author": "deadhorse",
     "images": [{"image": "https://wger.de/media/exercise-images/192/Bench-press-1.png", "is_main": True}],
     "translations": [
         {"id": 1, "name": "Bankdrücken", "language": 1, "description": "<p>Langhantel…</p>", "aliases": []},
         {"id": 2, "name": "Bench Press", "language": 2, "license_author": "deadhorse",
          "description": "<p>Lay down on a bench, the bar should be directly above your eyes.</p><ul><li>Lower it "
                         "to your chest</li><li>Push it back up</li></ul>", "aliases": [{"alias": "Flat bench"}]}]},
    {"id": 999, "category": {"name": "Legs"}, "muscles": [], "muscles_secondary": [], "equipment": [],
     "license": {"short_name": "CC-BY-SA 4"}, "images": [],
     "translations": [{"id": 3, "name": "Kniebeuge", "language": 1, "description": "", "aliases": []}]}]}
WGER_PAGE2 = {"count": 3, "next": None, "results": [
    {"id": 111, "category": {"name": "Legs"}, "muscles": [{"name": "Quadriceps femoris", "name_en": "Quads"}],
     "muscles_secondary": [{"name": "Gluteus maximus", "name_en": "Glutes"}], "equipment": [{"name": "Barbell"}],
     "license": {"short_name": "CC-BY-SA 3"}, "images": [],
     "translations": [{"id": 4, "name": "Squats", "language": 2, "description": "<p>Stand with the bar on your "
                       "back.</p>", "aliases": [{"alias": "Back squat"}], "license_author": "wger.de"}]}]}


def rcl_line(campno, make, model, year, comp, mfr="Honda (American Honda Motor Co.)", affected="12345",
             rcdate="20200115", defect="The driver's frontal airbag inflator may explode.",
             conseq="Metal fragments could strike occupants.", remedy="Dealers will replace the inflator, free of charge.",
             dnd="No"):
    f = {k: "" for k in X.RCL_FIELDS}
    f.update(record_id="1", campno=campno, make=make, model=model, year=year, component=comp, mfr=mfr, type="V",
             affected=affected, rcdate=rcdate, defect=defect, consequence=conseq, remedy=remedy, notes="Owners may "
             "contact Honda.", do_not_drive=dnd, park_outside="No")
    return "\t".join(f[k] for k in X.RCL_FIELDS) + "\r\n"


def rcl_fixture(path, lines):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("FLAT_RCL.txt", "".join(lines).encode("cp1252"))


RCL_A = [rcl_line("20V005000", "HONDA", "CIVIC", "2016", "AIR BAGS:FRONTAL:DRIVER SIDE:INFLATOR MODULE"),
         rcl_line("20V005000", "HONDA", "CIVIC", "2017", "AIR BAGS:FRONTAL:DRIVER SIDE:INFLATOR MODULE"),
         rcl_line("20V005000", "HONDA", "ACCORD", "2016", "AIR BAGS:FRONTAL:DRIVER SIDE:INFLATOR MODULE"),
         rcl_line("23V100000", "HONDA", "ACCORD", "2003", "ELECTRICAL SYSTEM:IGNITION:SWITCH", dnd="Yes",
                  defect="The ignition switch may overheat.", conseq="A fire could start, even when parked.",
                  remedy="Dealers will replace the switch.", rcdate="20230301", affected="999"),
         "garbage line without tabs\r\n"]
RCL_B = [rcl_line("05V123000", "FORD", "F-150", "2004", "SERVICE BRAKES, HYDRAULIC", mfr="Ford Motor Company",
                  defect="Brake fluid may leak.", rcdate="20050601")]
# NHTSA's own spellings, as in the real file: hybrids as "RX HYBRID" some years and "RX450H" others, no spaces
RCL_B += [rcl_line("14V054000", "LEXUS", "RX350", "2012", "SERVICE BRAKES, HYDRAULIC:ANTILOCK", mfr="Toyota Motor "
                   "Engineering & Manufacturing", defect="The skid control ECU may fail.", rcdate="20140205"),
          rcl_line("15V100000", "LEXUS", "RX HYBRID", "2012", "FUEL SYSTEM, GASOLINE", mfr="Toyota Motor Engineering "
                   "& Manufacturing", defect="A fuel line may crack.", rcdate="20150301"),
          rcl_line("16V200000", "LEXUS", "RX450H", "2013", "ELECTRICAL SYSTEM", mfr="Toyota Motor Engineering & "
                   "Manufacturing", defect="A wire may short.", rcdate="20160301"),
          rcl_line("17V300000", "LEXUS", "LX570", "2012", "AIR BAGS", mfr="Toyota Motor Engineering & Manufacturing",
                   defect="An inflator may rupture.", rcdate="20170301")]

MP_XML = """<?xml version="1.0" encoding="UTF-8"?>
<health-topics total="3" date-generated="12/19/2026 02:30:00">
<health-topic meta-desc="High blood pressure" title="High Blood Pressure" url="https://medlineplus.gov/highbloodpressure.html" id="15" language="English" date-created="10/22/1998">
<also-called>HBP</also-called><also-called>Hypertension</also-called>
<full-summary>&lt;p&gt;Blood pressure is the force of your blood pushing against the walls of your arteries.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Eat less salt&lt;/li&gt;&lt;/ul&gt;</full-summary>
<group url="https://medlineplus.gov/heartandcirculation.html" id="9">Heart and Circulation</group>
<related-topic url="x" id="20">Heart Diseases</related-topic>
<see-reference>Hypertension</see-reference>
<primary-institute url="https://www.nhlbi.nih.gov/">National Heart, Lung, and Blood Institute</primary-institute>
</health-topic>
<health-topic title="Presión arterial alta" url="https://medlineplus.gov/spanish/highbloodpressure.html" id="16" language="Spanish">
<full-summary>&lt;p&gt;La presión arterial…&lt;/p&gt;</full-summary></health-topic>
<health-topic title="Headache" url="https://medlineplus.gov/headache.html" id="40" language="English">
<full-summary>&lt;p&gt;Almost everyone has had a headache.&lt;/p&gt;</full-summary>
<group id="12">Brain and Nerves</group></health-topic>
</health-topics>"""


def mp_fixture(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mplus_topics_2026-12-19.xml", MP_XML)


tmp = tempfile.mkdtemp()

# ---- the parsers ---------------------------------------------------------------------------------------------------
off_fixture(os.path.join(tmp, "off.csv.gz"))
n = X.parse_off(os.path.join(tmp, "off.csv.gz"), os.path.join(tmp, "foodfacts.db"))
check("Open Food Facts keeps the named US products only", n == 2, n)
rcl_fixture(os.path.join(tmp, "a.zip"), RCL_A)
rcl_fixture(os.path.join(tmp, "b.zip"), RCL_B)
n = X.parse_recalls([os.path.join(tmp, "a.zip"), os.path.join(tmp, "b.zip")], os.path.join(tmp, "recalls.db"))
check("the recall files give their campaigns (a bad line skipped)", n == 7, n)
rows = X.wger_rows(WGER_PAGE1) + X.wger_rows(WGER_PAGE2)
check("wger keeps the exercises with an English name", [r[1] for r in rows] == ["Bench Press", "Squats"], rows)
check("wger muscles and equipment read as names", rows[0][4] == "Chest" and rows[0][5] == "Triceps, Shoulders" and
      rows[0][6] == "Barbell, Bench", rows[0])
check("wger keeps each exercise's licence and author", rows[0][8] == "CC-BY-SA 4" and rows[0][9] == "deadhorse")
check("wger's HTML how-to becomes text", "• Lower it to your chest" in rows[0][7] and "<" not in rows[0][7], rows[0][7])
X.write_exercises(os.path.join(tmp, "exercises.db"), rows)
mp_fixture(os.path.join(tmp, "mp.zip"))
n = X.parse_mplus(os.path.join(tmp, "mp.zip"), os.path.join(tmp, "health.db"), "2026-12-19")
check("MedlinePlus keeps the English topics", n == 2, n)

# VINs
check("a real VIN's check digit passes", X.vin_check("1HGCM82633A004352"))
check("a typo fails the check digit", not X.vin_check("1HGCM82633A004353"))
check("I, O and Q aren't VIN letters", not X.vin_check("1HGCM8263IA004352"))
check("the model year comes from position 10", X.vin_year("1HGCM82633A004352", 2026) == 2003)
check("a letter year picks the recent cycle", X.vin_year("2HGFC2F5XHH000000", 2026) == 2017)
check("barcodes match as UPC or EAN", "0038000138416" in X.barcode_forms("038000138416"))
check("a quoted FTS query can't break out", X.fts_query('bench" OR press NEAR(') == '"bench" "press" "near"*',
      X.fts_query('bench" OR press NEAR('))

# ---- searching through the Databases page ----------------------------------------------------------------------------
ex = X.Extras(tmp, {})
ex.online = False


class Kn:                     # only the extras: every older database reads as not downloaded
    archive = None
    extras = ex

    def food_ready(self):
        return False


kn = Kn()
r = D.ready(kn)
check("the four new databases read as ready", all(r[k] for k in ("foodfacts", "exercises", "recalls", "health")) and
      not r["wiki"], r)
check("they're listed with names", {"foodfacts", "exercises", "recalls", "health"} <= {d["key"] for d in D.listing(kn)})


def first(db, q, n=5):
    g = D.search(kn, q, db, n)["groups"]
    return g[0]["results"] if g and g[0]["results"] else []


p = first("foodfacts", "frosted flakes")
check("a product by name", p and p[0]["title"] == "Frosted Flakes" and "Kellogg's" in p[0]["sub"], p)
check("its label nutrition per 100 g", p and "375 kcal" in p[0]["facts"] and "450 mg sodium" in p[0]["facts"] and
      "Nutri-Score D" in p[0]["facts"], p and p[0]["facts"])
p = first("foodfacts", "038000138416")
check("a product by its 12-digit UPC", p and p[0]["id"] == "0038000138416", p)
p = first("foodfacts", "skippy")
check("a product by brand", p and p[0]["title"] == "Peanut Butter Creamy", p)
check("kcal worked out from kJ when only kJ is given", p and "590.1 kcal" in p[0]["facts"], p and p[0]["facts"])
check("allergens shown", p and "Allergens: peanuts" in p[0]["text"], p and p[0]["text"])
check("a product from another country isn't kept", not first("foodfacts", "nutella"))

e = first("exercises", "bench press")
check("an exercise by name", e and e[0]["title"] == "Bench Press" and "Works Chest" in e[0]["sub"], e)
e = first("exercises", "quads")
check("an exercise by muscle", e and e[0]["title"] == "Squats", e)
e = first("exercises", "back squat")
check("an exercise by another name", e and e[0]["title"] == "Squats", e)

h = first("health", "hypertension")
check("a health topic by another name comes first", h and h[0]["title"] == "High Blood Pressure", h)
check("its summary is plain text", h and h[0]["text"].startswith("Blood pressure is the force") and "<" not in
      h[0]["text"], h and h[0]["text"])
check("Spanish topics aren't kept", not first("health", "presión"))

rc = first("recalls", "2016 honda civic")
check("recalls by year, make and model", rc and rc[0]["id"] == "20V005000" and "2016 Honda Civic" in rc[0]["title"],
      rc)
check("one result per campaign", len(rc) == 1, rc)
rc = first("recalls", "honda airbag inflator")
check("recalls by component words", rc and rc[0]["id"] == "20V005000" and "2016–2017 Honda Civic" in rc[0]["title"],
      rc and rc[0]["title"])
ids = lambda q: [r["id"] for r in first("recalls", q, 10)]  # noqa: E731
check("'RX 450h' with a space is NHTSA's RX HYBRID that year", ids("2012 Lexus RX 450h") == ["15V100000"],
      ids("2012 Lexus RX 450h"))
check("…and its RX450H in another year", ids("2013 lexus rx 450h") == ["16V200000"], ids("2013 lexus rx 450h"))
check("'RX hybrid' finds RX450H too", ids("2013 lexus rx hybrid") == ["16V200000"], ids("2013 lexus rx hybrid"))
check("a model's start finds its versions", set(ids("2012 lexus rx")) == {"14V054000", "15V100000"}, ids("2012 lexus rx"))
check("'RX 350' isn't the hybrid or the LX", ids("2012 Lexus RX 350") == ["14V054000"], ids("2012 Lexus RX 350"))
check("a make alone lists its recalls that year", set(ids("2012 lexus")) == {"14V054000", "15V100000", "17V300000"},
      ids("2012 lexus"))
nr = first("recalls", "2012 lexus is 250")
check("a model NHTSA doesn't list says which ones it does", nr and nr[0]["title"].startswith("No recalls listed for "
      "that 2012 Lexus model") and "Rx Hybrid" in nr[0]["text"] and "Lx570" in nr[0]["text"], nr)
check("component words within a make still work", ids("honda airbag inflator") == ["20V005000"],
      ids("honda airbag inflator"))
rc = first("recalls", "23V100000")
check("a recall by campaign number", rc and rc[0]["id"] == "23V100000" and "DO NOT DRIVE" in rc[0]["facts"], rc)
rc = first("recalls", "1HGCM82633A004352")
check("a VIN offline: year and check digit, and why there's no make", rc and "2003" in rc[0]["title"] and
      "couldn't be reached" in rc[0]["text"], rc)
with open(ex.vin_cache_path, "w") as f:      # as if NHTSA's decoder had answered once
    json.dump({"1HGCM82633A004352": {"make": "HONDA", "model": "Accord", "year": 2003, "trim": "EX",
                                     "source": "NHTSA vPIC"}}, f)
rc = first("recalls", "my vin is 1HGCM82633A004352")
check("a decoded VIN lists that car's recalls", len(rc) == 2 and rc[0]["title"].startswith("VIN 1HGCM82633A004352: 2003 "
      "HONDA Accord".replace("HONDA", "Honda")) and rc[1]["id"] == "23V100000", rc)

# open views
o = D.open_item(kn, "foodfacts", "0041196910759")
check("a product opens with its label", o and o["title"] == "Peanut Butter Creamy" and
      [s["name"] for s in o["sections"]][:3] == ["Per 100 g", "Serving size", "Allergens"], o)
o = D.open_item(kn, "exercises", 192)
check("an exercise opens with how-to, licence and picture", o and "How to do it" in [s["name"] for s in o["sections"]]
      and "CC-BY-SA 4" in o["sub"] and o["image"].endswith("Bench-press-1.png"), o)
o = D.open_item(kn, "health", 15)
check("a health topic opens with its summary and source", o and o["sections"][0]["name"] == "Summary" and
      o["link"] == "https://medlineplus.gov/highbloodpressure.html", o)
o = D.open_item(kn, "recalls", "23V100000")
check("a recall opens with its warning first", o and o["sections"][0]["name"] == "Warning" and
      "Do not drive" in o["sections"][0]["text"], o)
check("something missing doesn't open", D.open_item(kn, "recalls", "99V999999") is None and
      D.open_item(kn, "health", "x") is None and D.open_item(kn, "foodfacts", "123") is None)


# ---- Jeeves' answers: only when the question plainly asks ----------------------------------------------------------
os.remove(ex.vin_cache_path)


def L(q, car=""):
    return ex.lines(q, car)


got = L("any recalls on my car?", "2012 Lexus RX 450h")
check("Jeeves: my_car 'RX 450h' finds the 2012 RX Hybrid recall", got and "15V100000" in got[0], got)
got = L("any recalls on a 2012 lexus is 250?")
check("Jeeves: an unlisted model says so, with NHTSA's models", got and "no recall campaigns found" in got[0] and
      "Rx Hybrid" in got[0], got)

got = L("Are there any recalls on a 2016 Honda Civic?")
check("a recall question with a year, make and model", len(got) == 1 and "NHTSA recall 20V005000" in got[0] and
      "Remedy: Dealers will replace" in got[0], got)
got = L("any recalls on my car?", "2003 Honda Accord")
check("'my car' means the my_car option", got and "23V100000" in got[0] and "DO NOT DRIVE" in got[0], got)
check("'my car' without the option finds nothing", L("any recalls on my car?") == [])
got = L("is there a recall on a 1999 Honda Prelude")
check("a named car with no recalls says so", got and "no recall campaigns found" in got[0], got)
for q in ("do you recall what I said about the dentist?", "recall the meeting notes from Tuesday",
          "can you recall my Honda appointment", "what's the recall on that memory thing"):
    check(f"not a car recall: {q!r}", L(q) == [], L(q))
got = L("what's in barcode 038000138416?")
check("a product by barcode", got and got[0].startswith("- Frosted Flakes (Kellogg's, barcode 0038000138416)") and
      "may contain wheat" in got[0], got)
got = L("what allergens are in Skippy peanut butter?")
check("a product's allergens by name and brand", got and "allergens peanuts" in got[0], got)
check("not a product: an unrelated question with a number", L("set a timer for 12345678 seconds") == [])
check("not a product: a vague name", L("what allergens are in cereal") == [])
got = L("how do I do a bench press?")
check("an exercise how-to", got and got[0].startswith("- Bench Press [wger, CC-BY-SA 4]: works Chest") and
      "How: Lay down on a bench" in got[0], got)
got = L("what muscles does a back squat work")
check("what an exercise works", got and got[0].startswith("- Squats"), got)
check("not an exercise: the user's own workout", L("how do I do my workout from Tuesday") == [])
got = L("What is hypertension?")
check("a health topic by its other name", got and got[0].startswith("- High Blood Pressure [MedlinePlus, NIH]: Blood "
      "pressure is"), got)
check("a health topic by name, plural forms too", L("what are headaches")[:1] and
      L("what are headaches")[0].startswith("- Headache"), L("what are headaches"))
check("not a health topic: the user's own numbers", L("what is my blood pressure") == [] and
      L("what is high blood pressure for me, I have hypertension") == [])
check("not a health topic: a near miss isn't guessed", L("what is blood") == [])
check("nothing for everyday questions", L("what's the capital of France?") == [] and L("turn on the lights") == [])

from homemind.knowledge import Knowledge as _K  # noqa: E402
kk = _K(tempfile.mkdtemp(), {"my_car": "2003 Honda Accord"})
kk.extras = ex
ref = kk.reference_lines("any recalls on my car?")
check("the brain's reference block carries it", "REFERENCE DATA (Open Food Facts" in ref and "23V100000" in ref, ref)
check("the look-up tool (Claude over MCP) gets it too", any("23V100000" in x for x in
      kk.lookup("any recalls on my car?").get("data", [])), kk.lookup("any recalls on my car?"))
check("a code question is left alone", kk.extras_lines("what's the gate code for the Honda dealer recall") == [])
check("but a barcode question isn't a code question", kk.extras_lines("what is bar code 038000138416"))

# ---- end to end: build all four from a local stand-in for the four sites ----------------------------------------------
async def build_all():
    from aiohttp import web
    src = tempfile.mkdtemp()
    off_fixture(os.path.join(src, "off.csv.gz"))
    rcl_fixture(os.path.join(src, "post.zip"), RCL_A)
    rcl_fixture(os.path.join(src, "pre.zip"), RCL_B)
    mp_fixture(os.path.join(src, "mp.zip"))
    seen = []

    async def h(req):
        seen.append((req.path, req.headers.get("User-Agent", "")))
        p = req.path
        if p == "/xml.html":
            return web.Response(text='<a href="/xml/mplus_topics_compressed_2026-12-12.zip">old</a> '
                                     '<a href="/xml/mplus_topics_compressed_2026-12-19.zip">new</a>',
                                content_type="text/html")
        if p == "/xml/mplus_topics_compressed_2026-12-19.zip":
            return web.FileResponse(os.path.join(src, "mp.zip"))
        if p == "/wger":
            page = WGER_PAGE1 if req.query.get("offset") == "0" else WGER_PAGE2
            page = dict(page, next=f"http://127.0.0.1:{port}/wger?limit=100&offset=100" if page["next"] else None)
            return web.json_response(page)
        if p in ("/post.zip", "/pre.zip", "/off.csv.gz"):
            return web.FileResponse(os.path.join(src, p[1:]))
        return web.Response(status=404)

    app = web.Application()
    app.router.add_get("/{tail:.*}", h)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    X.MPLUS_INDEX, X.WGER_API, X.OFF_CSV = base + "/xml.html", base + "/wger?limit=100&offset={}", base + "/off.csv.gz"
    X.RCL_ZIPS = (base + "/post.zip", base + "/pre.zip")
    sleep = asyncio.sleep
    X.asyncio.sleep = lambda s: sleep(0)                      # no 2-second pauses in the test

    async def download(url, dest, key, respect_window=False, headers=None):
        import aiohttp
        async with aiohttp.ClientSession() as s, s.get(url, headers=headers) as r:
            if r.status != 200:
                raise RuntimeError(f"{url}: HTTP {r.status}")
            data = await r.read()
        with open(dest, "wb") as f:
            f.write(data)
        return True

    kdir = tempfile.mkdtemp()
    status = {}
    ex2 = X.Extras(kdir, {"knowledge_medlineplus": True}, status, lambda: None, lambda: True, download)
    check("a fresh machine has all four due", ex2.due())
    ok = await ex2.build(force_window=True)
    parts = status["extras"]["parts"]
    check("the build finishes", ok, status)
    check("every part is ready with its count", ex2.parts_ready() == {p: True for p in X.PARTS} and
          parts["foodfacts"]["count"] == 2 and parts["exercises"]["count"] == 2 and parts["recalls"]["count"] == 7 and
          parts["health"]["count"] == 2, parts)
    check("nothing is left in the download folder", os.listdir(os.path.join(kdir, "extras_raw")) == [],
          os.listdir(os.path.join(kdir, "extras_raw")))
    check("nothing is due right after", not ex2.due())
    check("every request names Home Mind", all(ua.startswith("HomeMind/") for _, ua in seen), seen)
    check("wger was read page by page", [p for p, _ in seen].count("/wger") == 2)
    check("the newest MedlinePlus file was taken", ("/xml/mplus_topics_compressed_2026-12-19.zip" in [p for p, _ in seen])
          and ("/xml/mplus_topics_compressed_2026-12-12.zip" not in [p for p, _ in seen]))

    # a source that's down is reported alone
    status2 = {}
    X.RCL_ZIPS = (base + "/missing.zip",)
    ex3 = X.Extras(tempfile.mkdtemp(), {"knowledge_foodfacts": False, "knowledge_exercises": False,
                                       "knowledge_medlineplus": False, "knowledge_shelf": []}, status2, lambda: None, lambda: True, download)
    await ex3.build(force_window=True)
    check("a source that's down is an error for that part only",
          status2["extras"]["parts"]["recalls"]["state"] == "error" and "404" in status2["extras"]["parts"]["recalls"]
          ["error"] and set(status2["extras"]["parts"]) == {"recalls"}, status2)
    check("a turned-off part isn't due", not X.Extras(tempfile.mkdtemp(), {k: False for k in (
        "knowledge_foodfacts", "knowledge_exercises", "knowledge_recalls", "knowledge_medlineplus")}).due())
    await runner.cleanup()

asyncio.run(build_all())

# ---- wiring ----------------------------------------------------------------------------------------------------------
from homemind.knowledge import Knowledge  # noqa: E402
k = Knowledge(tempfile.mkdtemp(), {})
s = k.summary()
check("the System card gets the four parts", set(s["extras_ready"]) == set(X.PARTS) and all(s["extras_on"].values()), s)
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind")
cfg = open(os.path.join(ROOT, "config.yaml")).read()
check("each part has an option", all(f"knowledge_{o}: bool?" in cfg for o in ("foodfacts", "exercises", "recalls",
                                                                             "medlineplus")))
_ = io

print("\n" + ("all passed" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}"))
sys.exit(1 if FAILS else 0)
