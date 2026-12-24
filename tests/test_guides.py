"""Survival and emergency guides (guides.py): the Army manual's OCR text, a CDC page and a small PDF cut into
passages, the full-text search, which questions get them, and the answer prompt."""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import guides as g  # noqa: E402
from homemind.knowledge import Knowledge  # noqa: E402
from homemind.mind import general_question, LOW_MATCH, GUIDES_TAG  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got!r}"))
    if not ok:
        FAILS.append(name)


ARMY = """FM 21-76 US ARMY SURVIVAL MANUAL

Page 45 of 277

CHAPTER 6 - WATER PROCUREMENT

Water is one of your most urgent needs in a survival situation. You can't live long
without it, especially in hot areas where you lose water rapidly through perspiration.

WATER PURIFICATION

Rainwater collected in clean containers or in plants is usually safe for drinking.
However, purify water from lakes, ponds, swamps, springs, or streams, especially the
water near human settlements or in the tropics.

Boiling water for 1 minute at sea level, adding 1 minute for each additional 300 meters
above sea level, or boil for 10 minutes no matter where you are.

Page 46 of 277

CHAPTER 7 - FIRECRAFT

In many survival situations, the ability to start a fire can make the difference between
living and dying. Fire can fulfill many needs.
"""

CDC = """<!DOCTYPE html><html><head><title>What to Do During a Power Outage | Natural Disasters | CDC</title></head>
<body><header><nav><a href="/natural-disasters/index.html">Natural Disasters</a> Menu</nav></header>
<main><h1>What to Do During a Power Outage</h1>
<h2>Keep food safe</h2><p>Keep refrigerator and freezer doors closed. A refrigerator keeps food cold for about
<strong>4 hours</strong> if it is unopened.</p>
<ul><li>A full freezer will keep the temperature for about 48 hours.</li>
<li>Throw away perishable food that has been above 40&deg;F for 2 hours or more.</li></ul>
<h2>Prevent carbon monoxide poisoning</h2><p>Never use a generator, grill, or camp stove inside a home, basement, or
garage, or less than 20 feet from a window.</p>
<a href="/natural-disasters/psa-toolkit/use-a-generator-safely.html">Use a generator safely</a>
<a href="https://www.cdc.gov/natural-disasters/psa-toolkit/boil-water-advisory.html#top">Boil water</a>
<a href="/travel/index.html">Travel</a> <a href="https://example.com/natural-disasters/x.html">Elsewhere</a></main>
<footer>Page last reviewed: May 2024</footer></body></html>
"""


def main():
    secs = g.army_sections(ARMY)
    check("army: chapters and headings, page furniture dropped",
          [t for t, _ in secs] == ["Water Procurement", "Water Procurement - Water Purification", "Firecraft"], secs)
    check("army: wrapped lines joined", "lose water rapidly through perspiration" in secs[0][1], secs[0][1])
    title, csecs, _ = g.cdc_sections(CDC)
    check("cdc: title from h1", title == "What to Do During a Power Outage", title)
    check("cdc: sections by h2", [s for s, _ in csecs] == ["What to Do During a Power Outage - Keep food safe",
                                                          "What to Do During a Power Outage - Prevent carbon monoxide "
                                                          "poisoning"], csecs)
    check("cdc: list items kept, bold text joined", "about 4 hours if it is unopened.\n- A full freezer" in csecs[0][1],
          csecs[0][1])
    check("cdc: bare link lines and the footer dropped",
          "Travel" not in csecs[1][1] and "reviewed" not in csecs[1][1], csecs[1][1])
    links = g.cdc_links(CDC, "https://www.cdc.gov/natural-disasters/response/x.html")
    check("cdc: only the section's own pages are followed",
          links == ["https://www.cdc.gov/natural-disasters/index.html",
                    "https://www.cdc.gov/natural-disasters/psa-toolkit/use-a-generator-safely.html",
                    "https://www.cdc.gov/natural-disasters/psa-toolkit/boil-water-advisory.html"], links)
    long = " ".join(f"Sentence number {i} says something useful about storms." for i in range(40))
    parts = g.chunks("S", long)
    check("chunks: a few hundred characters, cut between sentences",
          len(parts) > 2 and all(len(c) <= g.PASSAGE + 60 and c.endswith(".") for _, c in parts), parts[:2])

    kdir = tempfile.mkdtemp()
    raw = os.path.join(kdir, "knowledge", "guides_raw")
    os.makedirs(os.path.join(raw, "cdc"))
    with open(os.path.join(raw, "army.txt"), "w") as f:
        f.write(ARMY)
    with open(os.path.join(raw, "cdc", "natural-disasters-power-outage.html"), "w") as f:
        f.write(CDC)
    k = Knowledge(kdir, {"knowledge_window": "00:00-23:59", "knowledge_food": False, "knowledge_wikipedia": False,
                         "knowledge_science": False, "knowledge_world": False, "knowledge_travel": False, "knowledge_local": False, "knowledge_books": False, "knowledge_papers": False, "knowledge_foodfacts": False, "knowledge_exercises": False, "knowledge_recalls": False, "knowledge_medlineplus": False, "knowledge_shelf": []})
    check("nothing built yet", not k.guides.ready() and k.guides.due())
    check("compiled from the raw files", asyncio.run(k.guides.compile()) and k.guides.ready())
    check("counts kept", k.status["guides"]["counts"]["army"] == 3 and k.status["guides"]["counts"]["cdc"] == 2,
          k.status["guides"])

    def top(q):
        ps = k.guide_passages(q)
        return ps[0]["section"] if ps else None
    check("purify stream water -> Army manual", top("How do I purify water from a stream?") ==
          "Water Procurement - Water Purification", top("How do I purify water from a stream?"))
    q = "My power is out, how long will the food in my fridge stay safe?"
    check("power out, says 'my' -> CDC food", top(q) == "What to Do During a Power Outage - Keep food safe", top(q))
    check("generator in the garage -> carbon monoxide",
          "carbon monoxide" in (top("Can I run a generator in the garage?") or ""))
    sc = [("x", "Survival Planning And Survival Kits", "People who live in snow regions carry a shovel, salt and a blanket. "
                                                       "Finally, emergency planning is essential for any kit."),
          ("y", "16 Ready.gov", "Vehicle: keep a kit of emergency supplies in your car: water, food, a flashlight.")]
    import sqlite3 as _sq
    db = _sq.connect(os.path.join(kdir, "phrase.db"))
    db.execute("CREATE TABLE passages (id INTEGER PRIMARY KEY, source TEXT, title TEXT, section TEXT, text TEXT)")
    db.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")
    db.executemany("INSERT INTO passages (source, title, section, text) VALUES (?, 'T', ?, ?)", sc)
    db.execute("INSERT INTO meta VALUES ('fts', 'false')")
    db.commit()
    db.close()
    ph = g.GuideDB(os.path.join(kdir, "phrase.db")).search("What should I put in an emergency kit?")
    check("emergency kit: the passage with the words together wins", ph and ph[0]["source"] == "y",
          [p["source"] for p in ph])
    check("not an emergency question: nothing", k.guide_passages("What's the capital of France?") == [])
    check("codes: nothing", k.guide_passages("What's the code for my emergency kit locker?") == [])
    ref = k.reference_lines(q)
    check("reference block", ref.startswith(g.BLOCK_TAG) and "call 911" in ref.split("\n")[0], ref[:200])
    check("look-ups get them", any("Keep food safe" in x for x in k.data_lines(q, True)))
    check("personal emergency question with passages: answered as general",
          general_question(q, LOW_MATCH + "\n\n" + ref))
    check("personal question without them: personal", not general_question(q, LOW_MATCH))
    check("tag matches", GUIDES_TAG == g.BLOCK_TAG)

    # the clock
    k2 = Knowledge(tempfile.mkdtemp(), {"knowledge_window": "00:00-23:59", "knowledge_food": False,
                                        "knowledge_wikipedia": False, "knowledge_science": False,
                                        "knowledge_world": False, "knowledge_travel": False, "knowledge_local": False, "knowledge_books": False, "knowledge_papers": False, "knowledge_foodfacts": False, "knowledge_exercises": False, "knowledge_recalls": False, "knowledge_medlineplus": False, "knowledge_shelf": []})
    started = []

    async def fake_build(force_window=False):
        started.append(force_window)
    k2.guides.build = fake_build

    async def tick():
        await k2.tick()
        await asyncio.sleep(0)
    asyncio.run(tick())
    check("tick starts the guides in the window", started == [False], started)
    check("switched off", not Knowledge(tempfile.mkdtemp(), {"knowledge_guides": False}).guides.due())
    check("polite user agent", g.UA.startswith("HomeMind/") and "@" not in g.UA)
    if FAILS:
        print("FAILED:", FAILS)
        sys.exit(1)
    # --- Ready.gov PDF with no capital headings: contents lines dropped, one passage per page --------------------
    import types
    import pypdf

    class _FakePage:
        def __init__(self, text):
            self.text = text

        def extract_text(self):
            return self.text

    pages = ["Contents\nFloods ........ 12\nFires . . . . . 14\n3",
             "Floods\nMove to higher ground and stay off flooded roads; six inches of moving water can knock you down.",
             "Home fires\nKeep a working smoke alarm on every level and practice two ways out of every room."]
    real = pypdf.PdfReader
    pypdf.PdfReader = lambda path: types.SimpleNamespace(pages=[_FakePage(t) for t in pages])
    try:
        rep = {}
        secs = g.pdf_sections("unused.pdf", rep)
    finally:
        pypdf.PdfReader = real
    check("ready PDF: a passage per page when no headings read as headings",
          [t for t, _ in secs] == ["Floods", "Home fires"], secs)
    check("ready PDF: contents lines dropped", not any("...." in b or ". . ." in b for _, b in secs), secs)
    check("ready PDF: pages and characters reported", rep.get("ready_pages") == 3 and rep.get("ready_chars", 0) > 100, rep)

    print("GUIDES OK")


main()
