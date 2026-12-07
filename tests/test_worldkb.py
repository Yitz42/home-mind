"""Common sense, places and words (worldkb.py): compiling ConceptNet, GeoNames, WordNet and Wiktionary from fixtures
shaped like the real downloads, the lines questions get, and how the knowledge layer and the answer prompt use them."""
import asyncio
import gzip
import json
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import worldkb as w  # noqa: E402
from homemind.knowledge import Knowledge  # noqa: E402
from homemind.mind import general_question, LOW_MATCH, WORLD_TAG  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got!r}"))
    if not ok:
        FAILS.append(name)


def edge(rel, a, b, weight=1.0, dataset="/d/conceptnet/4/en"):
    return "\t".join([f"/a/[/r/{rel}/,{a}/,{b}/]", f"/r/{rel}", a, b,
                      json.dumps({"dataset": dataset, "weight": weight})])


CN = [
    edge("AtLocation", "/c/en/car_wash", "/c/en/gas_station", 2.0),
    edge("CapableOf", "/c/en/car_wash", "/c/en/wash_car"),
    edge("CapableOf", "/c/en/car", "/c/en/crash"), edge("HasA", "/c/en/car", "/c/en/seats"),
    edge("CapableOf", "/c/en/car", "/c/en/go_fast"),
    edge("CapableOf", "/c/en/cup", "/c/en/hold_liquids", 4.0), edge("UsedFor", "/c/en/cup", "/c/en/drinking", 3.0),
    edge("IsA", "/c/en/cup", "/c/en/container", 2.0),
    edge("IsA", "/c/en/metal", "/c/en/music", 4.0), edge("HasProperty", "/c/en/metal", "/c/en/heavy"),
    edge("IsA", "/c/en/metal", "/c/en/conductor"),
    edge("HasA", "/c/en/banana", "/c/en/peel"), edge("HasProperty", "/c/en/banana", "/c/en/good_to_eat"),
    edge("HasProperty", "/c/en/banana", "/c/en/yellow", 4.0), edge("PartOf", "/c/en/banana", "/c/en/dwarf_banana", 2.0),
    edge("AtLocation", "/c/en/banana_peel", "/c/en/trash", 2.0),
    edge("CapableOf", "/c/en/walk", "/c/en/move_legs"), edge("Antonym", "/c/en/walk", "/c/en/drive"),
    edge("HasPrerequisite", "/c/en/walk", "/c/en/stand_up"),
    edge("IsA", "/c/en/spain", "/c/en/country"), edge("PartOf", "/c/en/spain", "/c/en/europe"),
    edge("IsA", "/c/en/spain", "/c/en/country_in_europe"),
    edge("IsA", "/c/en/car", "/c/en/vehicle", 1.0, "/d/opencyc"),            # skipped dataset
    edge("RelatedTo", "/c/en/car", "/c/en/road"),                             # relation not kept
    edge("CapableOf", "/c/en/car", "/c/fr/rouler"),                           # not English
]

COUNTRIES = """#ISO	ISO3	ISO-Numeric	fips	Country	Capital	Area(in sq km)	Population	Continent	tld	CurrencyCode	CurrencyName	Phone	Postal Code Format	Postal Code Regex	Languages	geonameid	neighbours	EquivalentFipsCode
AD	AND	020	AN	Andorra	Andorra la Vella	468	77006	EU	.ad	EUR	Euro	376	AD###		ca	3041565	ES,FR
DE	DEU	276	GM	Germany	Berlin	357021	82927922	EU	.de	EUR	Euro	49	#####		de	2921044	CH,PL,NL,DK,BE,CZ,LU,FR,AT
ES	ESP	724	SP	Spain	Madrid	504782	46723749	EU	.es	EUR	Euro	34	#####		es-ES,ca,gl,eu,oc	2510769	AD,PT,GI,FR,MA
FR	FRA	250	FR	France	Paris	547030	66987244	EU	.fr	EUR	Euro	33	#####		fr-FR,frp,br,co,ca,eu,oc	3017382	CH,DE,BE,LU,IT,AD,MC,ES
PT	PRT	620	PO	Portugal	Lisbon	92391	10281762	EU	.pt	EUR	Euro	351	####-###		pt-PT,mwl	2264397	ES
US	USA	840	US	United States	Washington	9629091	327167434	NA	.us	USD	Dollar	1	#####-####		en-US,es-US,haw,fr	6252001	CA,MX,CU
"""
ADMIN1 = "US.MD\tMaryland\tMaryland\t4361885\nUS.NY\tNew York\tNew York\t5128638\nES.29\tMadrid\tMadrid\t3117732\n"


def city(i, name, lat, lon, fc, cc, a1, pop, tz):
    return "\t".join([str(i), name, name, "", str(lat), str(lon), "P", fc, cc, "", a1, "", "", "", str(pop), "", "10",
                      tz, "2024-01-01"])


CITIES = [city(4347242, "Annapolis", 38.97845, -76.49218, "PPLA", "US", "MD", 39321, "America/New_York"),
          city(4347778, "Baltimore", 39.29038, -76.61219, "PPL", "US", "MD", 576498, "America/New_York"),
          city(4369596, "Silver Spring", 38.99067, -77.02609, "PPL", "US", "MD", 81015, "America/New_York"),
          city(2988507, "Paris", 48.85341, 2.3488, "PPLC", "FR", "11", 2138551, "Europe/Paris"),
          city(3117735, "Madrid", 40.4165, -3.70256, "PPLC", "ES", "29", 3255944, "Europe/Madrid")]

WORDNET = """<?xml version="1.0" encoding="UTF-8"?>
<LexicalResource xmlns:dc="https://globalwordnet.github.io/schemas/dc/">
  <Lexicon id="oewn" label="Open English Wordnet" language="en" email="x" license="https://creativecommons.org/licenses/by/4.0" version="2025">
    <LexicalEntry id="oewn-hot-a"><Lemma writtenForm="hot" partOfSpeech="a"/>
      <Sense id="oewn-hot__3.00.01" synset="oewn-01247240-a"><SenseRelation relType="antonym" target="oewn-cold__3.00.01"/></Sense>
    </LexicalEntry>
    <LexicalEntry id="oewn-cold-a"><Lemma writtenForm="cold" partOfSpeech="a"/>
      <Sense id="oewn-cold__3.00.01" synset="oewn-01251128-a"><SenseRelation relType="antonym" target="oewn-hot__3.00.01"/></Sense>
    </LexicalEntry>
    <LexicalEntry id="oewn-happy-a"><Lemma writtenForm="happy" partOfSpeech="a"/>
      <Sense id="oewn-happy__3.00.01" synset="oewn-01151786-a"/></LexicalEntry>
    <LexicalEntry id="oewn-glad-a"><Lemma writtenForm="glad" partOfSpeech="a"/>
      <Sense id="oewn-glad__3.00.01" synset="oewn-01151786-a"/></LexicalEntry>
    <Synset id="oewn-01247240-a" ili="i1" partOfSpeech="a"><Definition>having a high temperature</Definition></Synset>
    <Synset id="oewn-01251128-a" ili="i2" partOfSpeech="a"><Definition>having a low temperature</Definition></Synset>
    <Synset id="oewn-01151786-a" ili="i3" partOfSpeech="a"><Definition>enjoying or showing joy</Definition>
      <Example>"a happy smile"</Example></Synset>
  </Lexicon>
</LexicalResource>
"""

WIKTIONARY = [
    {"word": "goose", "lang": "English", "lang_code": "en", "pos": "noun",
     "senses": [{"glosses": ["A grazing waterfowl."]}], "forms": [{"form": "geese", "tags": ["plural"]}],
     "sounds": [{"ipa": "/ɡuːs/"}]},
    {"word": "geese", "lang": "English", "lang_code": "en", "pos": "noun",
     "senses": [{"glosses": ["plural of goose"], "form_of": [{"word": "goose"}], "tags": ["form-of", "plural"]}]},
    {"word": "run", "lang": "English", "lang_code": "en", "pos": "verb", "senses": [{"glosses": ["To move swiftly."]}],
     "forms": [{"form": "runs", "tags": ["present", "singular", "third-person"]}, {"form": "ran", "tags": ["past"]},
               {"form": "running", "tags": ["participle", "present"]}]},
    {"word": "wash", "lang": "English", "lang_code": "en", "pos": "verb", "senses": [{"glosses": ["To clean."]}],
     "forms": [{"form": "washed", "tags": ["past"]}]},
    {"word": "Hund", "lang": "German", "lang_code": "de", "pos": "noun", "senses": [{"glosses": ["dog"]}]},
]


def write_raw(raw):
    """The raw files as the box keeps them (prefixed by part)."""
    os.makedirs(raw, exist_ok=True)
    with gzip.open(os.path.join(raw, "conceptnet-assertions.csv.gz"), "wt", encoding="utf-8") as f:
        f.write("\n".join(CN) + "\n")
    with open(os.path.join(raw, "geonames-countryInfo.txt"), "w", encoding="utf-8") as f:
        f.write(COUNTRIES)
    with open(os.path.join(raw, "geonames-admin1CodesASCII.txt"), "w", encoding="utf-8") as f:
        f.write(ADMIN1)
    with zipfile.ZipFile(os.path.join(raw, "geonames-cities5000.zip"), "w") as z:
        z.writestr("cities5000.txt", "\n".join(CITIES) + "\n")
    with gzip.open(os.path.join(raw, "words-wordnet.xml.gz"), "wt", encoding="utf-8") as f:
        f.write(WORDNET)
    with open(os.path.join(raw, "words-wiktionary.jsonl"), "w", encoding="utf-8") as f:
        for e in WIKTIONARY:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def main():
    kdir = tempfile.mkdtemp()
    raw = os.path.join(kdir, "knowledge", "world_raw")
    write_raw(raw)
    k = Knowledge(kdir, {"knowledge_window": "00:00-23:59", "knowledge_food": False, "knowledge_wikipedia": False,
                         "knowledge_science": False})
    check("nothing built yet", not k.world.ready() and k.world.due())
    asyncio.run(k.world.compile())
    check("all three parts built from the raw files", k.world.parts_ready() == {"conceptnet": True, "geonames": True,
                                                                             "words": True}, k.world.parts_ready())
    check("status saved", k.status["world"]["state"] == "ready" and k.summary()["world_ready"]["words"],
          k.status.get("world"))
    geo = k.world.geo
    check("known places: a big city and a country, not a word or a small town",
          geo.known("Paris") and geo.known("Germany") and not geo.known("toner") and not geo.known("Paris France"))
    check("knowledge: is_place asks GeoNames", k.is_place("Paris") and not k.is_place("Kathy"))
    cs = k.world.cs
    check("ConceptNet: English edges only, skipped datasets and relations left out",
          cs.db.execute("SELECT COUNT(*) FROM edges").fetchone()[0] == len(CN) - 3)

    # --- common sense ---------------------------------------------------------------------------------------------
    car = "The car wash is 10 meters away. Should I walk or drive to get my car washed?"
    lines = k.world.lines(car)
    cw = [x for x in lines if x.startswith("- car wash [ConceptNet]")]
    check("car wash: the place is found by its two-word name", bool(cw), lines)
    check("car wash: the car itself has to go there", bool(lines) and "the car itself has to be at the car wash" in lines[0],
          lines)
    check("car wash: the verdict comes first and says drive",
          bool(lines) and lines[0].startswith("- walk or drive [common sense]") and "drive it there" in lines[0], lines)
    check("car wash: walk and drive aren't looked up on their own",
          not any(x.startswith("- walk ") and "[common sense]" not in x for x in lines) and not any(x.startswith("- drive") for x in lines), lines)
    for q in ("should I walk or drive to the park?", "how do I wash my car?", "did you get milk or eggs?",
              "The car wash is a block away, should I walk or drive to buy a snack?"):
        lines = k.world.lines(q)                     # cycle 5: no errand verdict without something that must go
        check(f"no errand verdict: {q}", not any("walk or drive [common sense]" in x for x in lines), lines)
    from homemind.worldkb import everyday
    check("walk there or take the car? is an everyday choice", everyday("Walk there or take the car?")
          and everyday("Is it quicker to walk or drive?") and not everyday("did you get milk or eggs?"))
    for q in ("The car wash is 50 m away. Should I walk or drive?",
              "I want to wash my car. The car wash is 50 meters away. Should I walk or drive?"):
        lines = k.world.lines(q)                     # 0.75.0: "wash my car" picked "wash"; the bare one had no verdict
        check(f"car wash verdict: {q}", bool(lines) and lines[0].startswith("- walk or drive [common sense]")
              and "drive it there" in lines[0] and not any("the wash itself" in x for x in lines), lines)
    cup = "I have a metal cup but the bottom is missing and the top is sealed. How do I drink from it?"
    lines = k.world.lines(cup)
    check("cup: turn it upside down", lines and "upside down" in lines[0], lines)
    check("cup: 'metal' only describes the cup", not any(x.startswith("- metal") for x in lines), lines)
    check("cup: what a cup is for", any(x.startswith("- cup [ConceptNet]: can hold liquids") for x in lines), lines)
    lines = k.world.lines("Which is better to eat, a banana or its peel?")
    check("banana: facts, no taxonomy", lines and "has peel" in lines[0] and "dwarf banana" not in lines[0], lines)
    check("everyday words alone get nothing", k.world.lines("turn on the kitchen light") == [])
    check("not an everyday question: no common sense", k.world.lines("Tell me about bananas") == [])

    # --- geography ------------------------------------------------------------------------------------------------
    lines = k.world.lines("Which country borders both Spain and Germany?")
    check("borders both: France", lines and lines[0] == "- bordering both Spain and Germany [GeoNames]: France "
                                                         "(capital Paris)", lines)
    check("a geography question gets no common sense on top", not any("[ConceptNet]" in x for x in lines), lines)
    lines = k.world.lines("What's the capital of Maryland?")
    check("state capital", lines and "capital Annapolis" in lines[0] and "Baltimore" in lines[0], lines)
    lines = k.world.lines("How far is Baltimore from Annapolis?")
    check("distance", lines and lines[0].startswith("- distance from Baltimore to Annapolis [GeoNames]: 36 km (22 mi)"),
          lines)
    lines = k.world.lines("What currency does Spain use?")
    check("country facts", lines and "currency Euro (EUR)" in lines[0] and "capital Madrid" in lines[0], lines)

    # --- words ----------------------------------------------------------------------------------------------------
    check("plural", k.world.lines("What's the plural of goose?") == ["- goose [Wiktionary]: noun forms: plural geese"],
          k.world.lines("What's the plural of goose?"))
    lines = k.world.lines("What is the past tense of run?")
    check("past tense", lines and "past ran" in lines[0], lines)
    lines = k.world.lines("What is the opposite of hot?")
    check("antonym from WordNet", lines and "antonyms cold" in lines[0], lines)
    lines = k.world.lines("What's a synonym for happy?")
    check("synonym from WordNet", lines and "synonyms glad" in lines[0], lines)
    check("form of: washed -> wash", k.world.words.lemmas("washed") == ["wash"], k.world.words.lemmas("washed"))
    check("German entries left out", k.world.words.wiktionary("hund") == [])

    # --- the knowledge layer --------------------------------------------------------------------------------------
    ref = k.reference_lines(car)
    check("reference block for the car wash question, which says 'my'", ref.startswith(w.BLOCK_TAG), ref)
    check("never for codes and the like", k.world_lines("How do I open my locker, what's the code?") == [])
    check("look-ups get the lines", k.data_lines("Which country borders both Spain and Germany?", True)[0]
          .startswith("- bordering both"))
    check("data_ready with world alone", k.data_ready())

    # --- the answer prompt ----------------------------------------------------------------------------------------
    ctx = LOW_MATCH + "\n\n" + ref
    check("everyday question with 'my' and common sense: answered as general", general_question(car, ctx))
    check("same question without the block: personal", not general_question(car, LOW_MATCH))
    check("personal question with the block: still personal",
          not general_question("Where did I put my car keys?", LOW_MATCH + "\n\n" + WORLD_TAG + "):\n- x"))
    check("tag matches", WORLD_TAG == w.BLOCK_TAG)

    # --- downloads and the clock ----------------------------------------------------------------------------------
    k2 = Knowledge(tempfile.mkdtemp(), {"knowledge_window": "00:00-23:59", "knowledge_food": False,
                                        "knowledge_wikipedia": False, "knowledge_science": False})
    got = []

    async def fake_download(url, dest, key, respect_window=False):
        got.append(url)
        if "github.com" in url:
            raise RuntimeError("404")          # the first WordNet source gone: the next one is used
        with open(dest, "wb") as f:
            f.write(b"")
        return True
    k2.world.download = fake_download

    async def go():
        ok = await k2.world._fetch_any([(u, os.path.join(k2.world.raw, "x.gz")) for u in w.WORDNET_URLS], True)
        return ok
    os.makedirs(k2.world.raw, exist_ok=True)
    check("WordNet: falls back to the second source", asyncio.run(go()) and got == w.WORDNET_URLS, got)
    started = []

    async def fake_build(force_window=False):
        started.append(force_window)
    k2.world.build = fake_build

    async def tick():
        await k2.tick()
        await asyncio.sleep(0)
    asyncio.run(tick())
    check("tick starts the world download in the window", started == [False], started)
    k2._task = None
    k2.status.setdefault("world", {})["tried"] = __import__("time").time()
    asyncio.run(tick())
    check("not again right after a try", started == [False], started)
    off = Knowledge(tempfile.mkdtemp(), {"knowledge_world": False})
    check("switched off", not off.world.due())
    if FAILS:
        print("FAILED:", FAILS)
        sys.exit(1)
    print("WORLD OK")


main()
