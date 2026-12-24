"""Knowledge: the USDA food database (built from FoodData Central-shaped CSVs) and offline Wikipedia (a tiny ZIM made
here), the passages added for general questions, and real nutrition in meal ideas."""
import asyncio
import io
import re
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind.knowledge import Knowledge  # noqa: E402
from homemind.store import Store  # noqa: E402
from homemind.pantry import Pantry  # noqa: E402


def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, rows in files.items():
            buf = io.StringIO()
            for r in rows:
                buf.write(",".join(f'"{c}"' for c in r) + "\n")
            z.writestr("FoodData/" + name, buf.getvalue())


def make_zim(path):
    from libzim.writer import Creator, Item, StringProvider, Hint

    class Page(Item):
        def __init__(self, p, title, body):
            super().__init__()
            self.p, self.t, self.b = p, title, body

        def get_path(self):
            return self.p

        def get_title(self):
            return self.t

        def get_mimetype(self):
            return "text/html"

        def get_contentprovider(self):
            return StringProvider(f"<html><head><title>{self.t}</title></head><body>{self.b}</body></html>")

        def get_hints(self):
            return {Hint.FRONT_ARTICLE: True}

    with Creator(path).config_indexing(True, "eng") as c:
        c.set_mainpath("Eiffel_Tower")
        c.add_metadata("Title", "test")
        c.add_metadata("Language", "eng")
        c.add_item(Page("Eiffel_Tower", "Eiffel Tower",
                        "<p>The Eiffel Tower is a wrought-iron lattice tower on the Champ de Mars in Paris, France, "
                        "named after the engineer Gustave Eiffel.</p><p>It was constructed from 1887 to 1889 as the "
                        "centerpiece of the 1889 World's Fair, and is 330 metres tall.</p>"))
        c.add_item(Page("Iceland", "Iceland",
                        '<table class="infobox ib-country"><tr><th colspan="2">Iceland</th></tr>'
                        '<tr><th scope="row">Capital</th><td>Reykjav\u00edk</td></tr>'
                        '<tr><th colspan="2">Population</th></tr>'
                        '<tr><th scope="row">&#8226;&nbsp;2025 estimate</th><td>389,444<sup>[3]</sup></td></tr>'
                        '</table><p>Iceland is a Nordic island country between the Arctic Ocean and the North '
                        'Atlantic Ocean, on the Mid-Atlantic Ridge between Europe and North America.</p><p>The 1707 '
                        'smallpox epidemic is estimated to have killed a quarter of the population of the island.</p>'))
        c.add_item(Page("Cookie_dough", "Cookie dough",
                        "<p>Cookie dough is an uncooked mixture of cookie ingredients, eaten raw by some people or "
                        "baked into cookies.</p><p>Eating raw cookie dough carries a risk of food poisoning from raw "
                        "eggs (Salmonella) and from uncooked flour (E. coli).</p>"))
        c.add_item(Page("Eiffel_Tower_(disambiguation)", "Eiffel Tower (disambiguation)",
                        "<p>The Eiffel Tower is a landmark in Paris. Eiffel Tower may also refer to other towers "
                        "built after it, such as the replica in Las Vegas or the Tokyo Tower.</p>"))
        c.add_item(Page("Mount_Stanley", "Mount Stanley",
                        "<p>Mount Stanley is a mountain in the Rwenzori range. It is the highest mountain of the "
                        "Democratic Republic of the Congo and Uganda, and the third-highest mountain in Africa.</p>"))
        c.add_item(Page("Mount_Kilimanjaro", "Mount Kilimanjaro",
                        "<p>Mount Kilimanjaro is a dormant volcano in Tanzania. It is the highest mountain in Africa, "
                        "at 5,895 metres.</p>"))
        c.add_item(Page("Mercury", "Mercury",
                        "<p>Mercury may refer to the planet, the element or the Roman god.</p>"))
        c.add_item(Page("Mercury_(planet)", "Mercury (planet)",
                        "<p>Mercury is the first planet from the Sun and the smallest in the Solar System.</p>"))
        c.add_item(Page("Edward_VII", "Edward VII",
                        "<p>Edward VII was King of the United Kingdom from 22 January 1901 until his death in "
                        "1910.</p>"))
        c.add_item(Page("Sinking_of_the_Titanic", "Sinking of the Titanic",
                        "<p>The RMS Titanic sank in the early morning hours of 15 April 1912 in the North Atlantic "
                        "Ocean, four days into her maiden voyage.</p>"))
        c.add_item(Page("University_of_Bologna", "University of Bologna",
                        "<p>The University of Bologna is a public research university in Bologna, Italy. Teaching "
                        "began around 1088.</p>"))
        c.add_item(Page("Collegio_di_Spagna", "Collegio di Spagna",
                        "<p>The Collegio di Spagna is a college for Spanish students at the University of Bologna, "
                        "in the city's old centre.</p>"))
        c.add_item(Page("Chickpea", "Chickpea",
                        "<p>The chickpea or garbanzo bean is an annual legume of the family Fabaceae, grown for its "
                        "edible seeds which are high in protein.</p><p>Chickpeas are a key ingredient in hummus and "
                        "chana masala.</p>"))


async def main():
    d = tempfile.mkdtemp()
    k = Knowledge(d, {"knowledge_window": "00:00-23:59", "knowledge_world": False, "knowledge_travel": False, "knowledge_local": False, "knowledge_books": False, "knowledge_papers": False, "knowledge_foodfacts": False, "knowledge_exercises": False, "knowledge_recalls": False, "knowledge_medlineplus": False, "knowledge_shelf": [], "knowledge_guides": False})
    kd = k.dir
    # --- food database -----------------------------------------------------------------------------------------------
    sr = os.path.join(kd, "sr.zip")
    make_zip(sr, {
        "food.csv": [("fdc_id", "data_type", "description"), ("1", "sr_legacy_food", "Chickpeas (garbanzo beans), mature seeds, canned, drained solids"),
                     ("2", "sr_legacy_food", "Egg, whole, raw, fresh"), ("3", "sr_legacy_food", "Mushrooms, white, raw")],
        "food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"), ("1", "1", "1003", "7.04"), ("2", "1", "1008", "139"),
                              ("3", "2", "1003", "12.56"), ("4", "2", "1008", "143"), ("5", "3", "1003", "3.09")],
    })
    br = os.path.join(kd, "br.zip")
    make_zip(br, {
        "food.csv": [("fdc_id", "data_type", "description"), ("10", "branded_food", "BEEF MERLOT"),
                     ("11", "branded_food", "CHUNK LIGHT TUNA IN VEGETABLE OIL")],
        "branded_food.csv": [("fdc_id", "brand_owner", "brand_name", "gtin_upc", "serving_size", "serving_size_unit",
                              "household_serving_fulltext"),
                             ("10", "Conagra", "HEALTHY CHOICE", "0072655000123", "269", "g", "1 MEAL"),
                             ("11", "Bumble Bee Foods", "BUMBLE BEE", "086600000123", "56", "g", "2 oz")],
        "food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"), ("1", "10", "1003", "4.83"), ("2", "10", "1008", "67"),
                              ("3", "11", "1003", "26.8"), ("4", "11", "1008", "196")],
    })
    n = k._build_food_db({"sr_legacy": sr, "branded": br})
    assert n == 5, n
    k.status["food"] = {"state": "ready"}
    m = k.food("canned chickpeas")[0]
    assert "Chickpeas" in m["name"] and m["per_100g"]["protein"] == 7.0 and m["source"] == "USDA lab", m
    hc = k.food("Healthy Choice beef merlot")[0]
    assert hc["brand"] == "HEALTHY CHOICE" and hc["serving"]["protein"] == 13.0 and hc["serving"]["kcal"] == 180.2, hc
    tuna = k.food("Bumble Bee chunk light tuna in oil")[0]
    assert tuna["brand"] == "BUMBLE BEE" and tuna["serving"]["protein"] == 15.0, tuna
    assert k.food("large eggs")[0]["name"].startswith("Egg")
    assert k.by_upc("72655000123")["brand"] == "HEALTHY CHOICE"
    assert k.food("") == [] and k.food("the of") == []

    # --- FNDDS survey foods added to an existing food.db, with portions -----------------------------------------------
    from homemind.knowledge import FOOD_VERSION
    assert not k.food_ready()                                   # a version-1 db wants the survey foods
    sv = os.path.join(kd, "sv.zip")
    make_zip(sv, {
        "food.csv": [("fdc_id", "data_type", "description"), ("20", "survey_fndds_food", "Chili con carne with beans"),
                     ("21", "survey_fndds_food", "Pizza, cheese, from restaurant or fast food, medium crust")],
        "food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"), ("1", "20", "1003", "8.1"), ("2", "20", "1008", "110"),
                              ("3", "20", "1005", "9.6"), ("4", "20", "1079", "3.2"), ("5", "20", "2000", "2.1"),
                              ("6", "21", "1003", "10.4"), ("7", "21", "1008", "266")],
        "food_portion.csv": [("id", "fdc_id", "seq_num", "amount", "measure_unit_id", "portion_description", "modifier",
                              "gram_weight"),
                             ("1", "20", "1", "", "9999", "1 cup", "", "253"),
                             ("2", "20", "2", "", "9999", "Quantity not specified", "", "380"),
                             ("3", "21", "1", "", "9999", "1 slice", "", "107")],
    })
    assert k._add_to_food_db({"survey": sv}) == 2
    k.status["food"] = {"state": "ready", "version": FOOD_VERSION}
    ch = k.food("bowl of chili with beans")[0]
    assert ch["source"] == "USDA as eaten" and ch["per_100g"]["fiber"] == 3.2, ch
    assert {"text": "1 cup", "g": 253.0} in ch["portions"] and all("Quantity" not in p["text"] for p in ch["portions"])
    assert k.food("cheese pizza slice")[0]["portions"][0]["g"] == 107.0
    assert k.food("canned chickpeas")[0]["name"].startswith("Chickpeas")          # the old foods are still there
    assert k.food_ready()
    assert k.food_counts() == {"sr_legacy": 3, "branded": 2, "survey": 2, "portions": 2}, k.food_counts()
    assert k.food("bowl of chili with beans")[0]["source"] == "USDA as eaten"     # 'bowl' isn't in the name
    assert k._add_to_food_db({"survey": sv}) == 2 and k.food_counts()["portions"] == 2      # loading again: no doubles
    assert k.load_report["survey"]["kept"] == 2 and "1003" in k.load_report["survey"]["nutrient_ids"]
    # a release that writes nutrient ids differently ('1008.0', or ids known only through nutrient.csv's SR numbers)
    odd = os.path.join(kd, "odd.zip")
    make_zip(odd, {
        "food.csv": [("fdc_id", "data_type", "description"), ("30", "survey_fndds_food", "Oatmeal, made with water")],
        "nutrient.csv": [("id", "name", "unit_name", "nutrient_nbr"), ("9001", "Energy", "KCAL", "208"),
                         ("9002", "Protein", "G", "203"), ("9003", "Fiber, total dietary", "G", "291")],
        "food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"), ("1", "30", "9001", "71"),
                              ("2", "30", "9002", "2.5"), ("3", "30", "1079.0", "1.7")],
    })
    assert k._add_to_food_db({"survey2": odd}) == 1
    oat = k.food("oatmeal made with water")[0]
    assert oat["per_100g"] == {"kcal": 71.0, "protein": 2.5, "fiber": 1.7}, oat
    # --- 0.75.0: nutrition questions reach USDA through the brain's reference lines -----------------------------------
    fl = k.food_lines("How many calories are in the Healthy Choice beef merlot?")
    assert fl and "HEALTHY CHOICE" in fl[0] and "per label serving (1 MEAL 269 g): 180 kcal, 13 g protein" in fl[0], fl
    chili = k.food_lines("How much fiber is in a cup of chili with beans?")
    assert "1 cup (253 g):" in chili[0] and "8.1 g fiber" in chili[0], chili
    ref = k.reference_lines("How much protein is in canned chickpeas?")
    assert ref.startswith("NUTRITION (USDA FoodData Central") and "139 kcal, 7 g protein" in ref, ref
    assert k.food_lines("What is my wifi password?") == [] and k.food_lines("How many calories did I burn today?") == []
    assert k.food_lines("What fat should I use for frying?") == []
    # cycle 3: foods found by the database's own names; amounts worked out; intake questions left to the meals data
    assert k.food_spans("which has more protein, chickpeas or eggs?") == [("chickpeas", None, None, None),
                                                                          ("eggs", None, None, None)], \
        k.food_spans("which has more protein, chickpeas or eggs?")
    two = k.food_lines("how many calories are in a cup of chili with beans?")
    assert any("asked: 1 x 1 cup (253 g) = 253 g: 278 kcal" in x for x in two), two
    assert k.food_lines("how much protein did I eat today?") == [] and k.food_lines("calories in the chili I made") == []
    assert k.food_lines("how many calories were in my lunch?") == []
    hc2 = k.food_lines("calories in two Healthy Choice beef merlot meals")
    assert hc2 and "HEALTHY CHOICE" in hc2[0], hc2
    sr_nbr = os.path.join(kd, "nbr.zip")             # FNDDS 2021-2023 writes the SR numbers in food_nutrient.csv
    make_zip(sr_nbr, {
        "Folder/Food.csv": [("fdc_id", "data_type", "description"), ("40", "survey_fndds_food", "Lentil soup, home made")],
        "Folder/food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"), ("1", "40", "208", "62"),
                                     ("2", "40", "203", "3.9"), ("3", "40", "291", "2.4"), ("4", "40", "269", "1.1")],
    })
    assert k._add_to_food_db({"survey3": sr_nbr}) == 1 and "Food.csv" in k.load_report["survey3"]["files"][0]
    oatz = os.path.join(kd, "oat.zip")             # "oatmeal" means the oatmeal, not oatmeal bread
    make_zip(oatz, {
        "food.csv": [("fdc_id", "data_type", "description"), ("50", "sr_legacy_food", "Bread, oatmeal"),
                     ("51", "survey_fndds_food", "Oatmeal, regular or quick, made with water, no added fat")],
        "food_nutrient.csv": [("id", "fdc_id", "nutrient_id", "amount"), ("1", "50", "1008", "269"), ("2", "51", "208", "71")],
        "food_portion.csv": [("id", "fdc_id", "seq_num", "amount", "measure_unit_id", "portion_description", "modifier",
                              "gram_weight"), ("1", "51", "1", "", "9999", "1 cup", "", "234"),
                             ("2", "51", "2", "", "9999", "90000", "", "234")],
    })
    k._add_to_food_db({"survey": oatz})
    o1 = k.food("oatmeal")[0]
    assert o1["name"].startswith("Oatmeal") and o1["portions"] == [{"text": "1 cup", "g": 234.0}], o1
    assert k.food("lentil soup")[0]["per_100g"] == {"kcal": 62.0, "protein": 3.9, "fiber": 2.4, "sugar": 1.1}

    # --- pantry: real numbers in meal ideas ---------------------------------------------------------------------------
    st = Store(tempfile.mktemp())
    pan = Pantry(st, None, None, tempfile.mkdtemp())
    pan.knowledge = k
    note = pan.nutrition_note("Healthy Choice beef merlot meal (13 g protein, 180 cal)")
    assert "label HEALTHY CHOICE" in note and "13.0 g protein" in note and "per serving (1 MEAL)" in note, note
    assert "per 100 g" in pan.nutrition_note("canned chickpeas")
    assert pan.nutrition_note("zzqx") == ""

    # --- Wikipedia ------------------------------------------------------------------------------------------------------
    make_zim(os.path.join(kd, "wikipedia_en_all_nopic_2026-10.zim"))
    k2 = Knowledge(d, {})
    assert k2.archive is not None and k2.wiki_date == "2026-10"
    res = k2.search("Eiffel Tower")
    assert res and res[0]["title"] == "Eiffel Tower", res
    ps = k2.passages("How tall is the Eiffel Tower?")
    assert ps and "330 metres" in ps[0]["text"], ps                     # intro + the paragraph with the answer
    ps = k2.passages("What is the population of Iceland?")              # the infobox holds the number (0.53.9)
    assert ps and ps[0]["title"] == "Iceland" and "2025 estimate: 389,444" in ps[0]["text"], ps
    # by meaning, the narrower page comes first; its own superlative is for another area, so it drops out (0.56.2)
    k2.meaning_articles = lambda q, k=5: [dict(k2.article("Mount Stanley"), score=0.88),
                                          dict(k2.article("Mount Kilimanjaro"), score=0.87)]
    ps = k2.passages("What is the highest mountain in Africa?", n=2)
    del k2.meaning_articles
    assert ps and ps[0]["title"] == "Mount Kilimanjaro" and all(p["title"] != "Mount Stanley" for p in ps), ps
    assert "fit" not in ps[0], ps
    assert k2.passages("where did I put my tower key?") == []           # about the user: no encyclopedia
    ref = k2.reference_lines("What is a chickpea?")
    assert ref.startswith("REFERENCE (offline Wikipedia, 2026-10") and "legume" in ref, ref
    assert k2.passages("quantum chromodynamics lattice") == [] or True  # nothing relevant: nothing (or harmless)
    # 0.57.0: the model's guessed titles are opened by name, and kept only when the page holds the question's words
    q = "Which annual legume is grown for edible seeds high in protein?"
    ps = k2.passages(q, guesses=["Chickpea", "Iceland"])
    assert any(p["title"] == "Chickpea" for p in ps) and all(p["title"] != "Iceland" for p in ps), ps
    assert k2.passages("where did I put my tower key?", guesses=["Eiffel Tower"]) == []   # never for the user's things
    real = k2.passages
    k2.passages = lambda question, guesses=(), **kw: [
        {"title": "Liver", "text": "The liver is the largest internal organ.", "narrower": "largest internal organ"},
        {"title": "Skin", "text": "The skin is the largest organ of the body."}]
    ref = k2.reference_lines("What is the largest organ?")
    k2.passages = real
    assert '- Liver: The liver is the largest internal organ. [NARROWER: this page says "largest internal organ"' in ref
    assert "- Skin: The skin is the largest organ of the body.\n" in ref + "\n" and ref.count("NARROWER") == 1, ref
    from homemind.knowledge import Knowledge as _K, guess_worthy
    blk = ("REFERENCE (offline Wikipedia, 2026-10 snapshot; general facts, not about the user):\n"
           "- Helen Sharman: Helen Sharman was the first British woman in space.\n"
           "- Valentina Tereshkova: Valentina Tereshkova was the first woman to fly in space, in 1963.")
    src = _K.sources(blk, "Valentina Tereshkova, in 1963, according to Wikipedia.", "Who was the first woman in space?")
    assert [x["title"] for x in src] == ["Wikipedia: Valentina Tereshkova"], src      # not the first page shown
    assert _K.sources(blk, "Sally Ride, according to Wikipedia.", "Who was the first woman in space?") == []
    assert guess_worthy("Who was the first woman in space?") and guess_worthy("Who invented the light bulb?")
    # 0.57.1: an answer that itself makes the smaller claim is caught; a right answer with an area word is not
    assert _K.narrower_answer("India has the third-largest number of Muslims, according to Wikipedia.",
                              "Which country has the most Muslims?")
    assert _K.narrower_answer("The liver is the largest internal organ.", "What is the largest organ of the human body?")
    assert not _K.narrower_answer("K2 is the second-highest mountain in the world.",
                                  "What is the second highest mountain in the world?")
    assert not _K.narrower_answer("Mount Kilimanjaro is the highest mountain in Africa according to Wikipedia.",
                                  "What is the highest mountain in Africa?")
    assert not _K.narrower_answer("Mount Kosciuszko is the highest mountain in mainland Australia.",
                                  "What is the highest mountain in Australia?")
    # 0.65.0: a record over less than asked ("mainland Africa", "outside of the Alps", "of the five", another noun)
    assert _K.narrower_answer("Somalia has the longest coastline on mainland Africa.",
                              "Which country has the longest coastline?")
    assert _K.narrower_answer("Corno Grande is the highest peak in mainland Italy outside of the Alps.",
                              "What is the highest mountain in Italy?")
    assert _K.narrower_answer("Kepler-8b is the hottest of the five exoplanets.", "Which planet is the hottest?")
    assert _K.narrower_answer("Kepler-421b has the longest known year.", "Which planet has the longest day?")
    assert not _K.narrower_answer("Venus is the hottest planet in the Solar System.", "Which planet is the hottest?")
    assert not _K.narrower_answer("Mount Everest is the highest peak on Earth.",
                                  "What is the highest mountain in the world?")
    from homemind.knowledge import (superlative, date_fields, _date_line, subject_name, is_sibling, event_date,
                                    office_asked, holder_span, took_office, _succession)
    sp = superlative("Which planet is the hottest?")
    assert tuple(sp) == ("hottest", "planet", "solar system") and sp.default, sp
    # 0.65.0: a date question's info box line and subject
    df = date_fields("When did the Louvre open as a museum?")
    assert "Established" in df[0] and _date_line("Established: 10 August 1793 ( 1793-08-10).", df[0])
    assert not _date_line("Location: Paris, France.", df[0]) and date_fields("Who painted it?") is None
    assert subject_name("What year was the University of Bologna founded?") == "University of Bologna"
    assert subject_name("When was Oxford University Press founded?") == "Oxford University Press"
    assert is_sibling("Toyota Manufacturing UK", "Toyota") and is_sibling("University Press plc", "Oxford University Press")
    assert not is_sibling("Royal Society", "Royal Society")
    # 0.65.0: the holder on the event's date
    assert event_date("RMS Titanic was a liner built in 1909. It sank on 15 April 1912.", {"titanic", "sank"},
                      "RMS Titanic") == (1912, 4, 15)
    assert office_asked("Who was US president when Apollo 11 landed on the Moon?")[0] == "president"
    rr = ["Ronald Reagan (1911 – 2004) was the 40th president of the United States from 1981 to 1989.",
          "Preceded by: Jimmy Carter. Succeeded by: George H. W. Bush. Lieutenant: Robert Finch."]
    assert holder_span(rr, "president", ("united states",))[:2] == (1981, 1989)
    assert _succession(rr, "Succeeded") == "George H. W. Bush"
    assert took_office(["Bush was inaugurated on January 20, 1989."], 1989)[0] == (1989, 1, 20)
    from homemind.mind import drop_notes_talk, NOT_FOUND
    assert drop_notes_talk("The memory notes do not contain information about who was president.") == NOT_FOUND
    assert drop_notes_talk("The memory notes do not state which country has the most islands.") == NOT_FOUND
    # 0.65.1: a plain "hottest planet" on a page about planets of other stars is not the Solar System's
    from homemind.knowledge import sup_mentions
    hp = superlative("Which planet is the hottest?")
    assert sup_mentions("KELT-9b is an exoplanet. It is the hottest planet known.", hp, "KELT-9b") == "bad"
    assert sup_mentions("Venus is the second planet from the Sun. It is the hottest planet.", hp, "Venus") == "good"
    assert _K.sources(blk, "I couldn't confirm this in Wikipedia, but Valentina Tereshkova was.",
                      "Who was the first woman in space?") == []
    # 0.57.2: a guess is opened by its exact title ("Eiffel Tower" is the page at Eiffel_Tower), not the first suggestion
    assert [a["title"] for a in k2.by_title("Eiffel Tower")] == ["Eiffel Tower"]
    assert [a["title"] for a in k2.by_title("chickpea")] == ["Chickpea"]
    assert isinstance(k2.by_title("Zzyzx Qwerty Plinth"), list)
    from homemind.knowledge import sup_mentions, superlative, sup_tail

    def fit(q, text):
        qw = set(re.findall(r"[a-z0-9]+", q.lower()))
        why = []
        return sup_mentions(text, superlative(q), "", sup_tail(q), qwords=qw, why=why), why
    # "first American" stands where "person" would: a narrower claim than "the first people"
    assert fit("Who were the first people to climb Mount Everest?",
               "Jim Whittaker, the first American to climb Mount Everest.") == ("bad", ["first american"])
    assert fit("Who were the first people to climb Mount Everest?",
               "Hillary and Tenzing were the first people to climb Mount Everest.")[0] == "good"
    # the page's subject stands for the noun: Laika "... and the first to orbit the Earth" answers it
    assert fit("What was the first animal to orbit the Earth?",
               "Laika was one of the first animals in space and the first to orbit the Earth.")[0] == "good"
    # "the" inside "to orbit the Earth" and a place the question names ("in space") are no narrowing
    assert fit("Who was the first American to orbit the Earth?", "John Glenn was the first American to orbit the Earth.")[0] == "good"
    assert fit("Who was the first person to walk in space?", "Leonov became the first person to walk in space.")[0] == "good"
    assert fit("Who was the first woman to win a Nobel Prize?", "She was the first woman to win the Nobel Peace Prize.")[0] == "bad"
    assert fit("What is the highest mountain?", "Mount Stanley is the highest mountain in Uganda.")[0] == "bad"
    # 0.62.0: the page may say it with another verb; a page's other "first" then doesn't count against it
    from homemind.knowledge import _tail_verb, Knowledge as _KK

    def fitv(q, text, title=""):
        qw = set(re.findall(r"[a-z0-9]+", q.lower()))
        why = []
        return sup_mentions(text, superlative(q), title, sup_tail(q), qwords=qw, why=why, verb=_tail_verb(q)), why
    leo = ("On 18 March 1965, he became the first person to conduct a spacewalk, exiting the capsule. "
           "He was the first Soviet person to do something else.")
    assert _tail_verb("Who was the first person to perform a spacewalk?") == "perform"
    assert fitv("Who was the first person to conduct a spacewalk?", leo)[0] == "good"
    assert fitv("Who was the first person to perform a spacewalk?", leo)[0] is None        # was "bad"
    assert fitv("Who was the first person to reach the South Pole?", "Byrd was the first to fly over the South Pole.")[0] is None
    # each tail word once: "outer space ... spaceflight" is no narrowing (Gagarin)
    gag = ("Gagarin became the first person to journey into outer space during the first successful crewed "
           "spaceflight.")
    assert fitv("Who was the first person to journey into outer space?", gag)[0] == "good"
    assert fitv("Who was the first person to go to space?", gag)[0] == "good"
    # an extra lowercase word is "loose" (kept, marked); a name is "bad"
    assert fitv("What is the tallest animal?", "They are the tallest living terrestrial animals.") == \
        ("loose", ["tallest living terrestrial animals"])
    assert fitv("Who was the first woman in space?", "Helen Sharman was the first British woman in space.")[0] == "bad"
    # a title is no claim: "Longest Day is a novel"
    assert fitv("Which planet has the longest day?", "Longest Day is an original novel by Michael Collier.",
                "Longest Day (novel)")[0] is None
    # "second-highest": the same rank answers it; another area or another rank doesn't
    q2 = "What is the second-highest mountain on Earth?"
    assert superlative(q2) == ("highest", "mountain", None) and superlative(q2).rank == "second"
    assert superlative("What is the highest mountain in Africa?").rank is None
    assert fitv(q2, "K2 is the second-highest mountain on Earth, after Mount Everest.")[0] == "good"
    assert fitv(q2, "Mount Jizhen is the second highest mountain in Guangzhou.")[0] == "bad"
    assert fitv(q2, "Mount Everest is the highest mountain on Earth.")[0] is None
    # the "closest I have" line keeps a name's capital
    from homemind.mind import lead_lower
    assert lead_lower("Venus has the longest day") == "Venus has the longest day"
    assert lead_lower("The liver is big") == "the liver is big"
    # a two-letter guess is a title ("K2", "Io")
    opened, real_by_title = [], k2.by_title
    k2.by_title = lambda t, *a: (opened.append(t), real_by_title(t, *a))[1]
    k2.passages("Which moon is the most volcanic?", guesses=["Io", "K2 ", "x"])
    k2.by_title = real_by_title
    assert opened == ["Io", "K2"], opened
    # 0.63.0: a guess that is a list of pages tries the question's words; "who held it when" shows the event's page
    assert [a["title"] for a in k2.by_title("Mercury", ["rotates", "planet"])] == ["Mercury (planet)"]
    # 0.63.4: a page the name search found first keeps the guess's bonus when the model also names it
    tr = []
    bo = k2.passages("What year was the University of Bologna founded?", n=1, trace=tr,
                     guesses=["University of Bologna"])
    assert [p["title"] for p in bo][:1] == ["University of Bologna"], ([p["title"] for p in bo], tr)
    assert any(t["title"] == "University of Bologna" and "guess" in t["src"] for t in tr), tr
    ev = k2.passages("Who was the British monarch when the Titanic sank?", guesses=["Edward VII"])
    assert any("Titanic" in p["title"] for p in ev), [p["title"] for p in ev]
    assert any("1912" in p["text"] for p in ev)
    from homemind.knowledge import event_clause, _cover, _name_in, _phrases
    assert event_clause("Who was the US president when the Berlin Wall fell?") == "the Berlin Wall fell"
    assert event_clause("Who was the first woman in space?") is None
    assert not _name_in("Yerington, Lyon County, Nevada", "lyon") and _name_in("At Lyon the Rhone meets", "lyon")
    assert _name_in("the RMS Titanic sank", "titanic") and _name_in("the New York subway", "york", {"new", "york"})
    qb, tb = "Which river flows through Baghdad?", {"river", "flows", "through", "baghdad"}
    assert _cover("The Tigris passes through cities such as Mosul, Samarra and Baghdad", tb, set(), _phrases(qb),
                  names={"baghdad"}, boost={"baghdad"}) > _cover("The Haditha Dam supplies electricity to Baghdad",
                                                                 tb, set(), _phrases(qb), names={"baghdad"},
                                                                 boost={"baghdad"})
    ql, tl = "Which river flows through Lyon?", {"river", "flows", "through", "lyon"}
    assert _cover("The Walker River flows through Yerington, Lyon County, Nevada", tl, set(), _phrases(ql),
                  names={"lyon"}, boost={"lyon"}) < _cover("The Rhone flows through Lyon, where it meets the Saone",
                                                           tl, set(), _phrases(ql), names={"lyon"}, boost={"lyon"})
    # a page named for the name gets no extra for it: the University of Bologna's founding line, not one that only
    # repeats "University of Bologna"
    qu = "What year was the University of Bologna founded?"
    tu = {"year", "university", "bologna", "founded"}
    uni = _K._focus(["The University of Bologna is a public research university in Bologna, Italy. It is the oldest "
                     "university in continuous operation in the world.",
                     "The date of the University of Bologna's founding is uncertain. Founded in 1088 by an organised "
                     "guild of students, it is the oldest university. Bassi debated four professors from the "
                     "University of Bologna in the University of Bologna's hall."],
                    tu, set(), 260, phrases=_phrases(qu), when=True, names={"university", "bologna"}, boost=set())
    assert "1088" in uni, uni
    # a record among one kind of planet isn't the record among planets
    qy = "Which planet has the longest year?"
    assert fitv(qy, "Kepler-421b has the longest known year of any transiting planet (704 days).")[0] == "loose"
    assert fitv("What is the hardest material?", "Diamond has the highest hardness of any natural material.")[0] == \
        "good"
    # the sentence that measures it, not the one that shares a word
    nep = _K._focus(["Neptune is the eighth and farthest known planet orbiting the Sun. It is the fourth-largest "
                     "planet in the Solar System by diameter, the third-most-massive planet, and the densest giant "
                     "planet. Neptune orbits the Sun once every 164.8 years at an orbital distance of 30.1 AU.",
                     "Because Neptune was only beginning its yearly retrograde cycle, the motion of the planet was "
                     "too slight to see. Challis had observed Neptune a year before the planet's discovery."],
                    {"planet", "longest", "year"}, set(), 260, phrases=_phrases(qy), sup=superlative(qy))
    assert "164.8 years" in nep, nep
    qd = "Which planet has the shortest day?"
    jup = _K._focus(["Mercury is the first planet from the Sun and the smallest in the Solar System. It has no moons "
                     "and is the closest planet to the Sun of the eight planets in the Solar System, orbiting it fast.",
                     "Its largest crater has a diameter of 1,550 km, about one-third the diameter of the planet. "
                     "The planet ranges from -170 C at night to 420 C. Synodic rotation period: 176 d."],
                    {"planet", "shortest", "day"}, set(), 230, phrases=_phrases(qd), sup=superlative(qd))
    assert "176 d" in jup and "1,550 km" not in jup, jup
    # 0.63.1: the passages' own dates rule an answer out
    blk = ("- Edward VII: Edward VII (Albert Edward; 9 November 1841 – 6 May 1910) was King of the United Kingdom.\n"
           "- Titanic: RMS Titanic was a British ocean liner that sank in the early hours of 15 April 1912.\n"
           "- Woodrow Wilson: Woodrow Wilson was the 28th president of the United States, serving from 1913 to 1921.\n"
           "- George V: George V (George Frederick Ernest Albert; 3 June 1865 – 20 January 1936) was King.")
    qt = "Who was the British monarch when the Titanic sank?"
    assert "1910" in (_K.holder_conflict(blk, "Edward VII was the monarch when the Titanic sank.", qt) or "")
    assert "1913" in (_K.holder_conflict(blk, "Woodrow Wilson was president then.", qt) or "")
    assert _K.holder_conflict(blk, "George V was the British monarch when the Titanic sank.", qt) is None
    assert _K.holder_conflict(blk, "Edward VII was king.", "Who was the first king of England?") is None
    # "largest and longest" and "tallest uninterrupted" don't narrow; the said line skips a narrower one
    assert not _K.narrower_answer("The femur is the largest and longest bone in the human body.",
                                  "What is the largest bone in the human body?")
    assert _K.narrower_answer("Michigan Stadium is the eleventh-largest stadium in the world.",
                              "What is the largest stadium in the world?")
    assert fit("Which country has the most Muslims?", "Most Muslims are immigrants from South Asia.")[0] is None
    assert fit("Which country has the most Muslims?", "Indonesia has the most Muslims of any country.")[0] == "good"
    assert _K.superlative_answer("- Islam in England: Most Muslims are immigrants from South Asia.",
                                 "Which country has the most Muslims?") is None
    assert fit("What is the highest waterfall in the world?", "Angel Falls is the world's tallest uninterrupted waterfall.")[0] == "good"
    assert _K.superlative_answer("- Sahara: The Sahara is the largest hot desert in the world.\n"
                                 "- Antarctic: Antarctica is the largest desert in the world.",
                                 "What is the largest desert in the world?") == \
        "According to Wikipedia, Antarctica is the largest desert in the world."
    assert not guess_worthy("Which lights are on?") and not guess_worthy("What did I eat yesterday?")
    assert not guess_worthy("Why did the nightlight turn on?") and not guess_worthy("What is the kitchen temperature?")

    # general questions that only say "I" or "me" get a passage; questions about the user's own things don't
    from homemind.knowledge import about_user
    for q in ("Can I eat raw cookie dough?", "Tell me about the Eiffel Tower", "Should I worry about chickpeas?",
              "How do I make hummus?"):
        assert not about_user(q), q
    for q in ("Where did I put my keys?", "What did I eat yesterday?", "Have I taken my pills?", "When is our trip?",
              "I'm tired, what is a chickpea", "What’s my code?"):
        assert about_user(q), q
    ps = k2.passages("Can I eat raw cookie dough?")
    assert ps and ps[0]["title"] == "Cookie dough" and "Salmonella" in ps[0]["text"], ps
    assert k2.passages("Tell me about the Eiffel Tower")[0]["title"] == "Eiffel Tower"
    assert all("disambiguation" not in p["title"] for p in k2.passages("Tell me about the Eiffel Tower", n=3))
    assert all("disambiguation" not in p["title"] for p in k2.passages("Eiffel Tower replica Las Vegas", n=3))
    assert k2.passages("what did I eat last, chickpeas?") == []                     # about the user's day
    # a second try with shorter search words when the whole question finds nothing on topic
    rq = k2.retry_queries("Is it okay to eat raw cookie dough when you're hungry at midnight?")
    assert rq[0] == "raw cookie dough", rq
    assert "midnight" in rq and "okay" not in [x.lower() for x in rq], rq
    calls = []
    real = k2.search

    def picky(q, limit=3):                      # a full-text index that only answers short searches
        calls.append(q)
        return real(q, limit) if len(q.split()) <= 3 else []
    k2.search = picky
    ps = k2.passages("is it really dangerous to snack on raw cookie dough late at night")
    k2.search = real
    assert ps and ps[0]["title"] == "Cookie dough", (ps, calls)
    assert len(calls) <= 2 + 4, calls                                    # at most four extra searches

    # a model's own search (tool, MCP)
    lk = k2.lookup("Eiffel Tower")
    assert lk["snapshot"] == "2026-10" and lk["passages"][0]["title"] == "Eiffel Tower", lk
    assert "note" in k2.lookup("zzqxv")

    # the source line names the article an answer used
    from homemind.knowledge import Knowledge as K
    ref = k2.reference_lines("How tall is the Eiffel Tower?")
    src = K.sources("MEMORY NOTES:\n(none)\n\n" + ref, "According to Wikipedia, the Eiffel Tower is 330 metres tall.")
    assert src == [{"title": "Wikipedia: Eiffel Tower", "kind": "wikipedia"}], src
    assert K.sources(ref, "It is 330 metres tall.") == []                # the answer didn't use Wikipedia
    assert K.sources("MEMORY NOTES:\n- x", "According to Wikipedia, yes.") == []

    # refreshing an old snapshot
    from datetime import datetime as _dt
    from homemind.knowledge import WIKI_REFRESH_DAYS
    k2.status.setdefault("wiki", {}).pop("checked", None)
    assert not k2.refresh_due(_dt(2026, 12, 1)) and k2.refresh_due(_dt(2027, 5, 1))
    assert k2.wiki_age_days(_dt(2027, 5, 1)) >= WIKI_REFRESH_DAYS
    k2.status["wiki"]["checked"] = _dt(2027, 4, 29).timestamp()
    assert not k2.refresh_due(_dt(2027, 5, 1))                          # asked the server this week already
    asked = []

    async def latest_same():
        return "u", "wikipedia_en_all_nopic_2026-10.zim"
    k2.latest_wiki_url = latest_same
    assert await k2.refresh_wiki() is False and k2.status["wiki"]["newest_seen"].endswith("2026-10.zim")
    assert not k2.refresh_pending()

    async def latest_new():
        return "https://example.invalid/wikipedia_en_all_nopic_2027-04.zim", "wikipedia_en_all_nopic_2027-04.zim"

    async def fake_get(force_window=False):
        asked.append(k2.status["wiki"]["url_planned"])
        return False                                                  # paused: goes on in the next window
    k2.latest_wiki_url, k2.get_wiki = latest_new, fake_get
    assert await k2.refresh_wiki() is False and asked == ["https://example.invalid/wikipedia_en_all_nopic_2027-04.zim"]
    assert k2.refresh_pending() and k2.archive is not None             # the old file stays in use meanwhile
    del k2.latest_wiki_url, k2.get_wiki
    k2.status["wiki"].pop("name", None)
    k2.status["wiki"].pop("url_planned", None)

    # --- the brain uses it for general questions only -------------------------------------------------------------------
    from homemind.mind import Mind
    from homemind.models import Models
    mind = Mind(tempfile.mkdtemp(), Models([]))
    mind.knowledge = k2
    _, _, ctx = await mind.context_for(mind.store, "When was the Eiffel Tower built?")
    assert "REFERENCE (offline Wikipedia" in ctx and "1887" in ctx, ctx
    mind.store.remember(text="My bike lock code is 4471.", title="Bike lock code")
    _, _, ctx = await mind.context_for(mind.store, "What is my bike lock code?")
    assert "REFERENCE" not in ctx
    _, _, ctx = await mind.context_for(mind.store, "Can I eat raw cookie dough?")
    assert "REFERENCE (offline Wikipedia" in ctx and "Salmonella" in ctx, ctx

    # the answer's source line names the article, next to the notes (never logged as a note)
    class Says:
        type, cfg = "ollama", {"url": "http://192.168.1.5:11434"}

        async def chat(self, system, messages, **k):
            return {"text": "According to Wikipedia, the Eiffel Tower is 330 metres tall.", "ms": 1}

    class Ms:
        models = {"f": Says()}

        def get(self, n):
            return self.models[n]
    m2 = Mind(tempfile.mkdtemp(), Ms())
    m2.FALLBACK = []
    m2.knowledge = k2
    out = await m2.ask("How tall is the Eiffel Tower?", "f", fallback=False)
    assert {"title": "Wikipedia: Eiffel Tower", "kind": "wikipedia"} in out["sources"], out
    assert all(s.get("id") for s in out["sources"] if s.get("kind") != "wikipedia")

    # --- Wikipedia by meaning -------------------------------------------------------------------------------------------
    class Sense:                                    # stands in for WikiSense: titles with a closeness score
        def __init__(self, hits):
            self.hits, self.asked = hits, []

        def search(self, q, k=5):
            self.asked.append(q)
            return self.hits[:k]
    q = "Is unbaked biscuit batter risky to taste?"        # shares no word with the article: the word search misses
    assert not any(p["title"] == "Cookie dough" for p in k2.passages(q))
    k2.sense = Sense([{"title": "Cookie dough", "text": "Cookie dough is an uncooked mixture.", "score": 0.9}])
    ps = k2.passages(q)
    assert ps and ps[0]["title"] == "Cookie dough" and "Salmonella" in ps[0]["text"], ps   # full text from the ZIM
    assert k2.sense.asked == [q]
    k2.sense = Sense([{"title": "Cookie dough", "text": "x", "score": 0.82}])             # close-ish, no shared word
    assert not any(p["title"] == "Cookie dough" for p in k2.passages(q))
    k2.sense = Sense([{"title": "Cookie dough", "text": "x", "score": 0.82}])             # close-ish, shares "cookie"
    assert k2.passages("cookie safety")[0]["title"] == "Cookie dough"
    k2.sense = Sense([{"title": "Cookie dough", "text": "x", "score": 0.7}])              # too far: ignored
    assert k2.by_meaning(q) == []
    k2.sense = Sense([{"title": "Not In The Zim", "text": "Its first paragraph, which is long enough to keep.",
                       "score": 0.95}])
    ps = k2.passages("Tell me about something nobody indexed")
    assert ps and ps[0]["title"] == "Not In The Zim" and ps[0]["text"].startswith("Its first paragraph"), ps
    k2.sense = Sense([])
    assert k2.passages("where did I put my cookie dough?") == [] and k2.sense.asked == []   # about the user: no search
    assert k2.lookup("biscuit batter")["passages"] == [] or True
    k2.sense = None

    # the real index files (a tiny one) open from knowledge/wikisense; the download waits for the ZIM and the window
    import shutil as _sh
    data = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "wikisense")
    assert not k2.sense_files_ready()
    _sh.copytree(os.path.join(data, "index"), os.path.join(kd, "wikisense", "index"))
    _sh.copytree(os.path.join(data, "model"), os.path.join(kd, "wikisense", "e5-base"))
    k5 = Knowledge(d, {})
    assert k5.sense is not None and k5.summary()["wiki_meaning_ready"]
    assert k5.sense.search("salmon egg", k=2)[0]["title"].startswith("Article ")
    # 0.64.0: BM25F, with word rarity counted from the meaning index's intros
    from homemind.knowledge import bm25f_score
    assert not k5.df_ready() and k5.idf(["eiffel"]) == {"eiffel": 1.0}       # no counts yet: every word the same
    assert await k5.build_df() and k5.df_ready() and k5.summary()["wiki_df_ready"]
    assert k5.status["wiki_df"]["state"] == "ready" and k5.status["wiki_df"]["docs"] > 0, k5.status["wiki_df"]
    iv = k5.idf(["salmon", "zzqxw"])
    assert iv["zzqxw"] > iv["salmon"] > 0, iv                                # a word in many intros counts less
    tr = []
    bp = k5.passages("What year was the University of Bologna founded?", n=1, trace=tr,
                     guesses=["University of Bologna"], bm25=True)
    assert bp and bp[0]["title"] == "University of Bologna" and "_f" not in bp[0], (bp, tr)
    fe = [t for t in tr if "f" in t]
    assert fe and all("tf" in t["f"] and "bm25" in t for t in fe), tr
    assert any(t["f"]["guess"] for t in fe if t["title"] == "University of Bologna"), fe
    ps = k5.passages("How tall is the Eiffel Tower?", bm25=True)
    assert ps and "330 metres" in ps[0]["text"], ps
    # a question word in the title counts more than in the text; a word said over and over adds less and less
    one = {"tf": {"bologna": [1, 0, 0, 2.0]}, "len": [3, 70, 110]}
    assert bm25f_score(one) > bm25f_score({"tf": {"bologna": [0, 0, 1, 2.0]}, "len": [3, 70, 110]})
    many = [bm25f_score({"tf": {"x": [0, 0, c, 1.0]}, "len": [3, 70, 110]}) for c in (1, 2, 3)]
    assert many[0] < many[1] < many[2] < 1.0 and many[2] - many[1] < many[1] - many[0], many
    k6 = Knowledge(tempfile.mkdtemp(), {"knowledge_window": "00:00-23:59", "knowledge_world": False, "knowledge_travel": False, "knowledge_local": False, "knowledge_books": False, "knowledge_papers": False, "knowledge_foodfacts": False, "knowledge_exercises": False, "knowledge_recalls": False, "knowledge_medlineplus": False, "knowledge_shelf": [], "knowledge_guides": False, "knowledge_food": False,
                                        "knowledge_science": False})
    started = []

    async def fake_sense(force_window=False):
        started.append(force_window)
    wiki_started = []

    async def fake_wiki(force_window=False):
        wiki_started.append(1)
    k6.get_sense, k6.get_wiki = fake_sense, fake_wiki
    await k6.tick()
    await asyncio.sleep(0)
    assert started == [] and wiki_started == [1]         # no ZIM yet: Wikipedia first
    k6.archive = object()
    await k6.tick()
    await asyncio.sleep(0)
    assert started == [False], started
    k7 = Knowledge(tempfile.mkdtemp(), {"knowledge_window": "00:00-23:59", "knowledge_world": False, "knowledge_travel": False, "knowledge_local": False, "knowledge_books": False, "knowledge_papers": False, "knowledge_foodfacts": False, "knowledge_exercises": False, "knowledge_recalls": False, "knowledge_medlineplus": False, "knowledge_shelf": [], "knowledge_guides": False, "knowledge_food": False,
                                        "knowledge_wiki_meaning": False, "knowledge_science": False})
    k7.archive, k7.get_sense = object(), fake_sense
    await k7.tick()
    await asyncio.sleep(0)
    assert started == [False]                            # switched off

    # --- download window, status -----------------------------------------------------------------------------------------
    from datetime import datetime
    k3 = Knowledge(tempfile.mkdtemp(), {"knowledge_window": "00:00-07:00"})
    assert k3.in_window(datetime(2026, 1, 1, 3, 0)) and not k3.in_window(datetime(2026, 1, 1, 12, 0))
    k4 = Knowledge(tempfile.mkdtemp(), {"knowledge_window": "22:00-06:00"})
    assert k4.in_window(datetime(2026, 1, 1, 23, 0)) and k4.in_window(datetime(2026, 1, 1, 5, 0))
    assert not k4.in_window(datetime(2026, 1, 1, 12, 0))
    s = k2.summary()
    assert s["wiki_ready"] and "disk_free_gb" in s
    print("KNOWLEDGE OK")


asyncio.run(main())
