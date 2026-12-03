"""0.58.0: mixed search (the searches merged by reciprocal rank), searching with a made-up answer (HyDE), and the wiki
bench that measures them on real questions. A tiny ZIM made here and scripted stand-ins for the meaning index and the
model; the real comparison runs on the Home Assistant machine, where Wikipedia is."""
import asyncio
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "home_mind", "rootfs", "app"))
from homemind import knowledge as K  # noqa: E402
from homemind import wikibench as WB  # noqa: E402
from homemind import mind as M  # noqa: E402
from homemind.knowledge import Knowledge, about_user  # noqa: E402

FAILS = []


def check(name, ok, info=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok or info is None else f"  {info}"))
    if not ok:
        FAILS.append(name)


PAGES = [
    ("Valentina_Tereshkova", "Valentina Tereshkova",
     "<p>Valentina Tereshkova is a Russian former cosmonaut. In 1963 she became the first woman to fly in space, "
     "aboard Vostok 6.</p>"),
    ("Helen_Sharman", "Helen Sharman",
     "<p>Helen Sharman is a British chemist who became the first British woman in space in 1991.</p>"),
    ("Glowfern", "Glowfern", "<p>Glowfern is a glowing plant that grows in caves.</p>"),
    ("Glowmoss", "Glowmoss", "<p>Glowmoss is a glowing plant that grows in caves.</p>"),
    ("Laika", "Laika", "<p>Laika was a Soviet space dog who became the first animal to orbit the Earth, in 1957.</p>"),
    ("Kitchen_sponge", "Kitchen sponge", "<p>A kitchen sponge is a cleaning tool made of foam.</p>"),
    ("Napoleon", "Napoleon", "<p>Napoleon Bonaparte was a French military leader who crowned himself Emperor of the "
                             "French in 1804.</p>"),
    ("Time_management", "Time management",
     "<p>Time management is the process of planning how to divide time between activities.</p>"
     "<p>Good time management helps people work smarter.</p><p>It is studied in business and psychology.</p>"
     "<p>Many tools and apps exist for it.</p>"
     "<p>The Eisenhower matrix sorts tasks into four boxes by whether they are urgent and important.</p>"),
    ("Portal:Space/Featured_article/3", "Portal:Space/Featured article/3",
     "<p>Valentina Tereshkova was the first woman to fly in space, and this portal page features her.</p>"),
]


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
            # libzim leaves very short pages out of its full-text index: a second paragraph makes them searchable
            filler = ("<p>This article is part of a small test encyclopedia. It has a history section, a description "
                      "section and references, written so the search index has enough text to keep the page. "
                      "Further reading and external links follow in the usual order for an encyclopedia article.</p>")
            return StringProvider(f"<html><head><title>{self.t}</title></head><body>{self.b}{filler}</body></html>")

        def get_hints(self):
            return {Hint.FRONT_ARTICLE: True}

    with Creator(path).config_indexing(True, "eng") as c:
        c.set_mainpath(PAGES[0][0])
        c.add_metadata("Title", "test")
        c.add_metadata("Language", "eng")
        for p in PAGES:
            c.add_item(Page(*p))


class Sense:                                  # stands in for WikiSense; remembers each search and its made-up answer
    def __init__(self, hits, hyde_hits=None):
        self.hits, self.hyde_hits, self.asked = hits, hyde_hits or [], []

    def search(self, q, k=5, hyde=None, **kw):
        self.asked.append((q, hyde))
        return (self.hyde_hits if hyde else self.hits)[:k]


class Fake:
    def __init__(self, fn):
        self.fn, self.calls = fn, []
        self.type, self.cfg, self.name = "ollama", {"url": "http://localhost:11434"}, "small"

    def endpoint(self):
        return ("localhost", 11434)

    async def chat(self, system, messages, max_tokens=800, temperature=0.2, cache_until=None, schema=None):
        self.calls.append({"system": system, "messages": messages, "max_tokens": max_tokens, "schema": schema})
        return {"text": self.fn(system, messages), "ms": 1}


class Models:
    def __init__(self, m):
        self.models = {"small": m}

    def get(self, n):
        return self.models[n]

    def up(self, n):
        return None


async def main():
    d = tempfile.mkdtemp()
    kd = os.path.join(d, "knowledge")
    os.makedirs(kd)
    make_zim(os.path.join(kd, "wikipedia_en_all_nopic_2026-10.zim"))
    kn = Knowledge(d, {})
    check("options: mixed search and made-up answers are off unless switched on", not kn.fusion and not kn.hyde)
    check("options: they read from the add-on options",
          Knowledge(tempfile.mkdtemp(), {"knowledge_wiki_fusion": True, "knowledge_wiki_hyde": True}).fusion)

    # ---- libzim 4's full-text results are objects, not paths: before 0.58.0 every one was skipped -------------------
    check("search: the full-text index is used (a word only in the body finds the page)",
          [a["title"] for a in kn.search("cosmonaut", 3)] == ["Valentina Tereshkova"], kn.search("cosmonaut", 3))
    check("search: fulltext=False is the old title-only search", kn.search("cosmonaut", 3, fulltext=False) == [])
    check("passages: so a question in other words than the title finds it",
          any(p["title"] == "Valentina Tereshkova" for p in kn.passages("Which cosmonaut flew Vostok 6?")))

    # ---- ranked(): titles in search order, nothing read ------------------------------------------------------------
    opened = []
    real_text = kn._text
    kn._text = lambda raw: (opened.append(1), real_text(raw))[1]
    r = kn.ranked("glowing plant caves", 5)
    check("ranked: titles and paths from the word search", {x["title"] for x in r} >= {"Glowfern", "Glowmoss"}, r)
    check("ranked: no article is read", opened == [], len(opened))
    kn._text = real_text

    # ---- mixed search -------------------------------------------------------------------------------------------------
    q = "Which glowing plant grows in caves?"
    kn.sense = Sense([{"title": "Glowmoss", "text": "Glowmoss is a glowing plant that grows in caves.", "score": 0.9}])
    ps = kn.passages(q, fusion=True)
    lf = getattr(kn, "last_fusion", [])
    check("fusion: a page found by meaning and by words ranks above one found by words alone",
          lf and lf[0][0] == "Glowmoss" and set(lf[0][2]) >= {"meaning", "word"}, lf)
    check("fusion: the same tie in cover is broken by the merged rank", ps and ps[0]["title"] == "Glowmoss", ps)
    kn.sense = Sense([{"title": "Glowfern", "text": "Glowfern is a glowing plant that grows in caves.", "score": 0.9}])
    ps = kn.passages(q, fusion=True)
    check("fusion: and the other way round", ps and ps[0]["title"] == "Glowfern", ps)

    kn.sense = Sense([{"title": "Valentina Tereshkova", "text": "Valentina Tereshkova is a Russian former cosmonaut.",
                       "score": 0.88},
                      {"title": "Helen Sharman", "text": "Helen Sharman is a British chemist.", "score": 0.87}])
    for fusion in (False, True):
        ps = kn.passages("Who was the first woman in space?", fusion=fusion)
        check(f"fusion={fusion}: the narrower page still drops out (first British woman)",
              ps and ps[0]["title"] == "Valentina Tereshkova" and all(p["title"] != "Helen Sharman" for p in ps), ps)
    ps = kn.passages("Which annual legume?", fusion=True, guesses=["Laika"])
    check("fusion: a guessed page that doesn't hold the question's words is still dropped",
          all(p["title"] != "Laika" for p in ps), ps)
    kn.sense = Sense([])
    ps = kn.passages("Which dog first went into orbit around the Earth?", fusion=True, guesses=["Laika"])
    check("fusion: a guessed page that holds them is kept", ps and ps[0]["title"] == "Laika", ps)
    check("fusion: never for the user's own things", kn.passages("where did I put my kitchen sponge?", fusion=True) == [])
    kn.fusion = True
    ps = kn.passages("Which glowing plant grows in caves?")
    check("fusion: the option turns it on for every search", getattr(kn, "last_fusion", None) and ps, ps)
    kn.fusion = False
    kn.last_fusion = None
    kn.passages("Which glowing plant grows in caves?")
    check("fusion: off, the old path runs", kn.last_fusion is None)
    old = K.FUSE_READ
    K.FUSE_READ = 1
    kn.sense = Sense([{"title": t, "text": "", "score": 0.84} for t in ("Kitchen sponge", "Helen Sharman", "Laika")])
    kn.passages("Which glowing plant grows in caves?", fusion=True)
    check("fusion: only the best FUSE_READ merged pages are listed as read", len(kn.last_fusion) == 1, kn.last_fusion)
    K.FUSE_READ = old

    # ---- trace (0.58.1): every page looked at, and why it was dropped -----------------------------------------------
    kn.sense = Sense([{"title": "Kitchen sponge", "text": "", "score": 0.84}])
    tr = []
    ps = kn.passages("Which dog first went into orbit around the Earth?", guesses=["Laika", "Kitchen sponge"], trace=tr)
    byt = {t["title"]: t for t in tr}
    check("trace: a guessed page that is shown has its source, cover and rank",
          "guess" in byt.get("Laika", {}).get("src", "") and byt["Laika"].get("shown") and byt["Laika"].get("rank") == 1
          and "cover" in byt["Laika"], tr)
    check("trace: a page the word check keeps out says why",
          byt.get("Kitchen sponge", {}).get("dropped") == "too few question words", byt.get("Kitchen sponge"))
    check("trace: no trace asked, none kept", kn.passages("Which dog first went into orbit?", guesses=["Laika"]) != []
          and True)
    kn.sense = Sense([{"title": "Valentina Tereshkova", "text": "x", "score": 0.88},
                      {"title": "Helen Sharman", "text": "x", "score": 0.87}])
    tr = []
    kn.passages("Who was the first woman in space?", trace=tr)
    hs = next((t for t in tr if t["title"] == "Helen Sharman"), {})
    check("trace: a narrower page says it was dropped for one that fits",
          hs.get("fit") == "bad" and hs.get("dropped", "").startswith("narrower") and hs.get("why"), hs)

    # ---- 0.58.2: fixes found with the traces ---------------------------------------------------------------------------
    import re as _re
    from homemind.knowledge import sup_mentions, superlative, sup_tail, guess_worthy

    def fit(q, text, title=""):
        return sup_mentions(text, superlative(q), title, sup_tail(q),
                            qwords=set(_re.findall(r"[a-z0-9]+", q.lower())))
    nile = ("The Nile is a major north-flowing river in northeast Africa which empties into the Mediterranean Sea. At "
            "7,088 kilometers (4,404 mi) long, it is the longest river in the world, although the volume of water")
    check("fix: the world's longest river, in Africa, answers 'longest river in Africa'",
          fit("What is the longest river in Africa?", nile, "Nile") == "good")
    check("fix: ... but the world's highest mountain, in Asia, doesn't answer 'highest mountain in Africa'",
          fit("What is the highest mountain in Africa?", "Mount Everest is the highest mountain in the world, in the "
              "Himalayas of Asia.", "Mount Everest") == "bad")
    amazon = ("The Amazon River (UK: /x/; Portuguese: rio Amazonas) in South America is the largest river by discharge "
              "volume of water in the world, and the second-longest or longest river system in the world.")
    check("fix: 'second-longest or longest river ... in the world', in South America, answers South America",
          fit("What is the longest river in South America?", amazon, "Amazon River") == "good")
    check("fix: 'the most populous city in Canada' answers 'the largest city in Canada'",
          fit("What is the largest city in Canada?", "Toronto is the most populous city in Canada and the capital "
              "city of the Canadian province of Ontario.", "Toronto") == "good")
    check("fix: ... but 'most populous country' doesn't answer 'largest country' (that's by area)",
          fit("What is the largest country by area?", "India is the most populous country in the world.") is None)
    check("fix: 'the highest hardness of any natural material' answers 'the hardest natural material'",
          fit("What is the hardest natural material?", "Diamond has the highest hardness and thermal conductivity "
              "of any natural material.", "Diamond") == "good")
    check("fix: 'the largest wingspan of any living bird' is the comparison class, not a narrower area",
          fit("Which bird has the largest wingspan?", "The snowy albatross has the largest wingspan of any living "
              "bird.", "Snowy albatross") == "good")
    check("fix: a bridge's own superlative says nothing about rivers",
          fit("What is the longest river in Africa?", "The Athi River Super Bridge is the longest bridge on the "
              "Mombasa-Nairobi Standard Gauge Railway.") is None)
    check("fix: who/which questions and 'developed', 'proposed', 'reclassified' ask for title guesses",
          all(guess_worthy(q) for q in ("Who developed the theory of general relativity?",
                                        "Which scientist proposed the three laws of motion?",
                                        "Which planet was reclassified as a dwarf planet in 2006?")))
    check("fix: ... but not questions about the house or the user",
          not any(guess_worthy(q) for q in ("Which room is the lamp in?", "who is at the door?",
                                            "Which code did I set for my locker?")))
    kn.sense = Sense([])
    tr = []
    ps = kn.passages("What is the Eisenhower matrix?", guesses=["Time management"], trace=tr)
    check("fix: a guessed page is checked against all of it, not only its intro",
          ps and ps[0]["title"] == "Time management" and "urgent and important" in ps[0]["text"], (ps, tr))
    kn.sense = Sense([{"title": "Portal:Space/Featured article/3", "text": "x", "score": 0.95}])
    tr = []
    ps = kn.passages("Who was the first woman in space?", trace=tr)
    check("fix: portal and other non-article pages are skipped",
          all(not p["title"].startswith("Portal:") for p in ps) and
          any(t.get("dropped") == "not an article" for t in tr), tr)
    kn.sense = Sense([])

    # ---- 0.59.0: the cross-encoder orders the passages --------------------------------------------------------------
    class Ranker:                              # stands in for CrossEncoder: a score per passage, by its title
        def __init__(self, prefs):
            self.prefs, self.asked = prefs, []

        def scores(self, q, passages):
            self.asked.append((q, passages))
            return [self.prefs.get(p.split(". ", 1)[0], 0.0) for p in passages]
    q = "Which glowing plant grows in caves?"
    kn.sense = Sense([])
    for best in ("Glowfern", "Glowmoss"):
        kn.ranker = Ranker({best: 5.0})
        tr = []
        ps = kn.passages(q, rerank=True, trace=tr)
        check(f"rerank: the cross-encoder's best passage comes first ({best})", ps and ps[0]["title"] == best, ps)
        check("rerank: it reads each passage with its title, after the question",
              kn.ranker.asked and kn.ranker.asked[-1][0] == q and
              any(x.startswith(best + ". ") for x in kn.ranker.asked[-1][1]), kn.ranker.asked)
        check("rerank: the trace has each passage's score", any(t.get("rerank") == 5.0 for t in tr), tr)
    kn.ranker = Ranker({"Helen Sharman": 3.0, "Valentina Tereshkova": 9.0})
    kn.sense = Sense([{"title": "Helen Sharman", "text": "x", "score": 0.87},
                      {"title": "Valentina Tereshkova", "text": "x", "score": 0.88}])
    ps = kn.passages("Who was the first woman in space?", rerank=True)
    check("rerank: a narrower page isn't dropped by rule, it keeps its mark and ranks by the score",
          [p["title"] for p in ps[:2]] == ["Valentina Tereshkova", "Helen Sharman"] and ps[1].get("narrower"), ps)
    kn.ranker = Ranker({"Helen Sharman": 9.0})
    ps = kn.passages("Who was the first woman in space?", rerank=False)
    check("rerank off: the rules decide as before", ps and ps[0]["title"] == "Valentina Tereshkova"
          and all(p["title"] != "Helen Sharman" for p in ps), ps)
    kn.want_rerank = True
    ps = kn.passages("Who was the first woman in space?")
    check("rerank: the option turns it on", ps and ps[0]["title"] == "Helen Sharman", ps)
    kn.want_rerank = False

    class Broken:
        def scores(self, q, passages):
            raise RuntimeError("bad weights")
    kn.ranker = Broken()
    ps = kn.passages("Who was the first woman in space?", rerank=True)
    check("rerank: a failing model leaves the word order", ps and ps[0]["title"] == "Valentina Tereshkova", ps)
    kn.ranker = None
    check("rerank: no model, the rules decide", kn.passages("Who was the first woman in space?", rerank=True)[0]["title"]
          == "Valentina Tereshkova")
    kn.sense = Sense([])

    # the real numpy model (tiny, random weights) loads from knowledge/rerank and runs inside passages()
    import shutil
    rd = os.path.join(kd, "rerank")
    check("rerank: not ready before its files are in", not kn.ranker_files_ready())
    shutil.copytree(os.path.join(HERE, "data", "rerank", "model"), rd)
    kr = Knowledge(d, {"knowledge_wiki_rerank": True})
    check("rerank: the model opens from knowledge/rerank", kr.ranker is not None and kr.summary()["wiki_rerank_ready"])
    tr = []
    ps = kr.passages("Which glowing plant grows in caves?", trace=tr)
    check("rerank: the real model scores the passages", ps and all("rerank" in t for t in tr if t.get("shown")), tr)
    shutil.rmtree(rd)

    # download: start_now and the nightly tick fetch the three files; a bad file is an error, not a crash
    got = []

    async def fake_dl(url, dest, key, respect_window=False, headers=None):
        got.append((url, key, respect_window))
        src = os.path.join(HERE, "data", "rerank", "model", os.path.basename(dest))
        shutil.copy(src, dest)
        return True
    kn._download = fake_dl
    check("rerank: start_now runs the download", kn.start_now("wiki_rerank") == "started")
    await kn._task
    check("rerank: three files from the Hub, now, outside the window",
          [u.rsplit("/", 1)[1] for u, _, _ in got] == ["config.json", "vocab.txt", "model.safetensors"]
          and all(k == "wiki_rerank" and not w for _, k, w in got)
          and got[0][0].startswith("https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/main/"), got)
    check("rerank: and the model is ready", kn.ranker is not None and kn.status["wiki_rerank"]["state"] == "ready")
    shutil.rmtree(rd)
    kn.ranker = None

    # ---- 0.60.0: the stricter grader ------------------------------------------------------------------------------
    G = WB.grade
    check("grade: the right answer in the lead passes", G("Earth is the third planet from the Sun.", ["Earth"],
                                                          ["Venus", "Mercury"]))
    check("grade: a wrong answer before the right one fails", not G(
        "The order is Mercury, Venus, Earth and Mars, making Venus the third planet.", ["Earth"], ["Mercury", "Venus"]))
    check("grade: the right one first, wrong ones after it, passes",
          G("Earth is third, after Mercury and Venus.", ["Earth"], ["Mercury", "Venus"]))
    check("grade: a right answer only in a later sentence fails", not G(
        "The US president in April 1912 was Woodrow Wilson, according to Wikipedia. (Note: it was really Taft.)",
        ["Taft"], ["Wilson"]))
    check("grade: abbreviations don't end the lead", G("The U.S. president when it sank was William Howard Taft.",
                                                        ["Taft"], ["Wilson"]))
    check("grade: a middle initial doesn't end the lead (0.60.2)",
          G("The Brooklyn Bridge was designed by **John A. Roebling**, an engineer.", ["Roebling"]) and
          G("The president was Harry S. Truman, after Franklin D. Roosevelt died.", ["Truman"], ["Roosevelt"]))
    check("grade: a lowercase word before a period still ends it",
          WB.lead("Lots of words here that go on for a while in a. Then the next one.") ==
          "Lots of words here that go on for a while in a.")
    check("grade: a short first sentence takes the next one too", G("Good question! Canberra is the capital.",
                                                                     ["Canberra"], ["Sydney"]))
    check("grade: accents and case", G("It was GABRIEL GARCÍA MÁRQUEZ.", ["Marquez"]))
    check("grade: no answer, no pass", not G("", ["Canberra"]) and not G("I don't know.", ["Canberra"]))

    # ---- 0.60.0: the four switches ----------------------------------------------------------------------------------
    from homemind.knowledge import spell_from_titles
    check("spell: a misspelling close to a guessed title word is mended",
          spell_from_titles("Who was Napolean?", ["Napoleon Bonaparte"]) == {"napolean": "napoleon"})
    check("spell: words in a title, short words and far words are left alone",
          spell_from_titles("Who was Napoleon in 1805?", ["Napoleon"]) == {} and
          spell_from_titles("Who wrote Romeo?", ["Juliet"]) == {} and
          spell_from_titles("What is a kitchen sponge?", ["Seaweed"]) == {})
    kn.sense = Sense([])
    for spell, want in ((False, False), (True, True)):
        tr = []
        ps = kn.passages("Who was Napolean?", guesses=["Napoleon"], spell=spell, trace=tr)
        check(f"spell={spell}: the guessed Napoleon page {'is' if want else 'is not'} kept for 'Napolean'",
              any(p["title"] == "Napoleon" for p in ps) == want, (ps, tr))
    check("spell: the trace says what was mended", any(t.get("src") == "spell" and "napolean -> napoleon" in
                                                       t.get("dropped", "") for t in tr), tr)
    kn.wiki_spell = True
    check("spell: the option turns it on", any(p["title"] == "Napoleon" for p in
                                               kn.passages("Who was Napolean?", guesses=["Napoleon"])))
    kn.wiki_spell = False

    gq = "I've always wondered, who was the first woman to fly in space?"
    check("personal: a question said with I/my is kept from Wikipedia unless allowed",
          kn.passages(gq) == [] and kn.passages(gq, personal_ok="framed")[0]["title"] == "Valentina Tereshkova",
          kn.passages(gq, personal_ok="framed"))
    from homemind.knowledge import core_question
    cases = {"I've always wondered, how tall is the Eiffel Tower?": ("how tall is the Eiffel Tower?", False),
             "Me and my friend were arguing: which is bigger, Texas or Alaska?": ("which is bigger, Texas or Alaska?",
                                                                                False),
             "I need to know who wrote the Declaration of Independence for my homework.":
                 ("who wrote the Declaration of Independence.", False),
             "Where did I leave my keys?": ("Where did I leave my keys?", True),
             "Which book was I reading last week?": ("Which book was I reading last week?", True)}
    got = {q: core_question(q) for q in cases}
    check("personal: the asking part is searched, and a question about the user's own things stays theirs",
          got == cases, {q: g for q, g in got.items() if g != cases[q]})
    check("personal: a claim to check keeps its words", "Great Wall of China is visible from space" in
          core_question("My teacher said the Great Wall of China is visible from space. Is that true?")[0])
    check("personal: own things get no Wikipedia even when allowed",
          kn.passages("Where did I leave my kitchen sponge?", personal_ok="framed") == [])
    check("guess: a personal question gets no guess unless allowed, and then it does",
          not guess_worthy(gq) and guess_worthy(gq, personal=True) and
          not guess_worthy("Where did I leave my keys?", personal=True))
    check("guess_all: any general question gets a guess, not only who/which shapes",
          not guess_worthy("Picasso birthplace") and guess_worthy("Picasso birthplace", every=True) and
          guess_worthy("Apart from Hawaii, which US state skips daylight saving?", every=True))
    check("guess_all: still never for the house, codes or the user",
          not any(guess_worthy(q, every=True) for q in ("turn off the kitchen light", "what's the wifi password",
                                                         "where did I leave my keys")))
    from homemind.mind import general_question, cite_note
    from homemind.mind import LOW_MATCH
    ref = "REFERENCE (offline Wikipedia, 2026-10 snapshot; general facts, not about the user):\n- X: y"
    check("personal: with Wikipedia passages in hand, an I/my question is answered as a general one",
          general_question(gq, LOW_MATCH + "\n\n" + ref) and not general_question(gq, LOW_MATCH))
    check("cite: the unsupported names and numbers are listed for the second try",
          Knowledge.unsupported(ref.replace("- X: y", "- Titanic: sank in 1912 under Captain Smith"),
                                "Woodrow Wilson was president in 1912, according to Wikipedia.",
                                "Who was president when the Titanic sank?") == ["Wilson"])
    note = cite_note(ref, "The president was Woodrow Wilson.", "Who was president?")
    check("cite: the note names them and asks again", "Woodrow" in note and "Wilson" in note and "again" in note,
          note)

    # the cite check through the whole answer path: the first answer names someone the passages never mention
    from homemind.mind import Mind as _M

    class Twice:
        type, cfg, name = "ollama", {"url": "http://localhost:11434"}, "f"

        def __init__(self):
            self.calls = []

        async def chat(self, system, messages, **k):
            if "Wikipedia article titles" in system:            # the title guess: none, so only answers count
                return {"text": '{"titles": []}', "ms": 1}
            self.calls.append(messages)
            if not any("never mention" in m.get("content", "") for m in messages):
                return {"text": "The first woman in space was Sally Ride, according to Wikipedia.", "ms": 1}
            return {"text": "Valentina Tereshkova was the first woman in space, in 1963.", "ms": 1}

    class OneModel:
        def __init__(self, m):
            self.models = {"f": m}

        def get(self, n):
            return self.models[n]

        def up(self, n):
            return None
    kn.sense = Sense([{"title": "Valentina Tereshkova", "text": "x", "score": 0.9}])
    for on in (False, True):
        tw = Twice()
        mm = _M(tempfile.mkdtemp(), OneModel(tw))
        mm.FALLBACK = []
        mm.knowledge = kn
        kn.wiki_cite_check = on
        out = await mm.ask("Who was the first woman in space?", "f", fallback=False)
        if on:
            check("cite on: the answer naming someone the passages don't is asked again, and the second one stands",
                  "Tereshkova" in out["answer"] and len(tw.calls) == 2 and
                  "Sally" in tw.calls[1][-1]["content"], (out["answer"], len(tw.calls)))
        else:
            check("cite off: one answer, as before (the superlative check may still replace it)", len(tw.calls) == 1,
                  (out["answer"], len(tw.calls)))
    # 0.60.1: an answer from the model's own knowledge, not crediting Wikipedia, is left alone
    class OwnKnowledge(Twice):
        async def chat(self, system, messages, **k):
            if "Wikipedia article titles" in system:
                return {"text": '{"titles": []}', "ms": 1}
            self.calls.append(messages)
            return {"text": "The first woman in space was Sally Ride, as far as I know.", "ms": 1}
    ow = OwnKnowledge()
    mm = _M(tempfile.mkdtemp(), OneModel(ow))
    mm.FALLBACK = []
    mm.knowledge = kn
    kn.wiki_cite_check = True
    await mm.ask("Who was the first woman in space?", "f", fallback=False)
    check("cite on: an answer that doesn't credit Wikipedia isn't asked again", len(ow.calls) == 1, len(ow.calls))
    kn.wiki_cite_check = False
    # personal through the answer path: Wikipedia only when the notes have nothing close
    mm = _M(tempfile.mkdtemp(), OneModel(Twice()))
    mm.knowledge = kn
    _, _, ctx = await mm.context_for(mm.store, gq)
    check("personal off: no Wikipedia for an I/my question", "REFERENCE (offline Wikipedia" not in ctx)
    kn.wiki_personal = True
    _, _, ctx = await mm.context_for(mm.store, gq)
    check("personal on: Wikipedia comes when the notes have nothing close", "REFERENCE (offline Wikipedia" in ctx, ctx)
    mm.store.remember(text="I've always wondered about the first woman in space: my notes say it was my aunt Valentina, "
                           "first woman to fly in space on our street's rocket.", title="First woman in space")
    _, _, ctx = await mm.context_for(mm.store, gq)
    check("personal on: not when a note covers it", "REFERENCE (offline Wikipedia" not in ctx, ctx[:300])
    kn.wiki_personal = False
    kn.sense = Sense([])

    # ---- made-up answer (HyDE) --------------------------------------------------------------------------------------
    q = "Which cosmonaut was the first woman to orbit?"
    fake = "Valentina Tereshkova was the first woman in space, in 1963."
    kn.sense = Sense([], hyde_hits=[{"title": "Valentina Tereshkova", "text": "", "score": 0.91},
                                    {"title": "Kitchen sponge", "text": "", "score": 0.95}])
    for fusion in (False, True):
        kn.sense.asked = []
        ps = kn.passages(q, hyde=fake, fusion=fusion)
        check(f"hyde fusion={fusion}: meaning search is run with the made-up answer",
              (q, fake) in kn.sense.asked and (q, None) in kn.sense.asked, kn.sense.asked)
        check(f"hyde fusion={fusion}: a page it finds that holds the question's words is kept",
              any(p["title"] == "Valentina Tereshkova" for p in ps), ps)
        check(f"hyde fusion={fusion}: a page it finds that doesn't is dropped, however close",
              all(p["title"] != "Kitchen sponge" for p in ps), ps)
    kn.sense.asked = []
    kn.passages(q, hyde="ok")
    check("hyde: a reply too short to be a sentence isn't searched", all(h is None for _, h in kn.sense.asked))
    kn.sense = None
    check("hyde: no meaning index, nothing breaks", isinstance(kn.passages(q, hyde=fake, fusion=True), list))
    ref = kn.reference_lines("Which cosmonaut was the first woman in space?", (), fake)
    check("reference_lines passes the made-up answer on", "REFERENCE (offline Wikipedia" in ref, ref[:200])

    # the real encoder: the made-up answer is embedded as a passage and averaged with the question
    from homemind.wikisense import WikiSense
    data = os.path.join(HERE, "data", "wikisense")
    ws = WikiSense(os.path.join(data, "index"), os.path.join(data, "model"))
    seen = []
    real_embed = ws.encoder.embed
    ws.encoder.embed = lambda t: (seen.append(t), real_embed(t))[1]
    a = ws.search("salmon egg", k=3)
    b = ws.search("salmon egg", k=3, hyde="Salmon eggs are laid in gravel nests in rivers.")
    check("wikisense: the made-up answer gets the index's passage prefix",
          ws.data_prefix == "passage: " and seen[-1] == "passage: Salmon eggs are laid in gravel nests in rivers."
          and seen[-2] == "query: salmon egg", seen)
    check("wikisense: and changes the search", a and b and [x["score"] for x in a] != [x["score"] for x in b], (a, b))

    # ---- the guess call writes the made-up answer ---------------------------------------------------------------------
    def reply(system, messages):
        if "Wikipedia article titles" in system:
            return ('{"titles": ["Valentina Tereshkova"], "answer": "Valentina Tereshkova was the first woman in space."}'
                    if "answer" in system.split("Reply with JSON")[1] else '{"titles": ["Valentina Tereshkova"]}')
        return "Valentina Tereshkova, in 1963, according to Wikipedia."
    small = Fake(reply)
    mind = M.Mind(tempfile.mkdtemp(), Models(small))
    t, f = await mind._guess("small", "Who was the first woman in space?", False, hyde=True)
    check("guess: titles and a one-sentence answer from one call", t == ["Valentina Tereshkova"] and
          f and f.startswith("Valentina") and len(small.calls) == 1 and small.calls[0]["max_tokens"] >= 120, (t, f))
    t, f = await mind._guess("small", "Who was the first woman in space?", False, hyde=False)
    check("guess: without hyde, titles only (as before)", t == ["Valentina Tereshkova"] and f is None, (t, f))
    t, f = await mind._guess("small", "where did I put my keys?", False, hyde=True)
    check("guess: not for questions that aren't general facts", t == [] and f is None)
    # 0.59.1: the bench can give a slow model longer to guess; answers keep their own limit
    real_chat = small.chat

    async def slow_chat(system, messages, **kw):
        await asyncio.sleep(0.3)
        return await real_chat(system, messages, **kw)
    small.chat = slow_chat
    t, _ = await mind._guess("small", "Who was the first woman in space?", False, timeout=0.1)
    check("guess timeout: a guess slower than the limit is dropped", t == [], t)
    t, _ = await mind._guess("small", "Who was the first woman in space?", False, timeout=2)
    t2, _ = await mind._guess("small", "Who was the first woman in space?", False, hyde=True, timeout=2)
    check("guess timeout: a longer limit keeps it (with and without the made-up answer)",
          t == ["Valentina Tereshkova"] and t2 == ["Valentina Tereshkova"], (t, t2))
    small.chat = real_chat
    small.fn = lambda s, m: "not json"
    t, f = await mind._guess("small", "Who was the first woman in space?", False, hyde=True)
    check("guess: a bad reply means no guesses and no answer", t == [] and f is None)
    small.fn = reply

    # ---- the question set ---------------------------------------------------------------------------------------------
    qs = WB.questions("all")
    ids = [q["id"] for q in qs]
    check("questions: 147, ids unique", len(qs) == 147 and len(set(ids)) == len(ids), len(qs))
    tune, test = WB.questions("tune"), WB.questions("test")
    check("questions: tune and test split them in half, with no overlap",
          abs(len(tune) - len(test)) <= 1 and not {q["id"] for q in tune} & {q["id"] for q in test})
    check("questions: every one has an article and an answer, and is a general question",
          all(q["gold"] and q["answer"] and not about_user(q["q"]) for q in qs),
          [q["q"] for q in qs if about_user(q["q"])])
    check("questions: every kind is in both halves",
          {q["kind"] for q in tune} == {q["kind"] for q in test} == {"fact", "first", "super", "paraphrase", "explain",
                                                                      "obscure"})
    # 0.59.3: the trick questions
    tq = WB.questions("all", qset="tricky")
    tids = [q["id"] for q in tq]
    check("tricky: 78 questions, ids unique and apart from the main set's",
          len(tq) == 78 and len(set(tids)) == 78 and not set(tids) & set(ids), len(tq))
    kinds = {q["kind"] for q in tq}
    check("tricky: every kind is in both halves",
          all({q["split"] for q in tq if q["kind"] == k} == {"tune", "test"} for k in kinds) and len(kinds) == 11, kinds)
    check("tricky: every one has an answer, and an article unless it's about the user's own things",
          all(q["answer"] and (q["gold"] or q["kind"] == "mine") for q in tq) and
          all(not q["gold"] for q in tq if q["kind"] == "mine"))
    check("tricky: only the personal and mine kinds are worded about the user",
          not any(about_user(q["q"]) for q in tq if q["kind"] not in ("personal", "mine")) and
          all(about_user(q["q"]) for q in tq if q["kind"] == "mine"),
          [q["q"] for q in tq if (q["kind"] not in ("personal", "mine")) == about_user(q["q"])])
    check("wrong answers: never also a right one", all(not set(map(str.lower, q.get("wrong", ()))) &
                                                       set(map(str.lower, q["answer"])) for q in tq + qs))
    # 0.61.1: the long-tail facts
    lt = WB.questions("all", qset="longtail")
    lids = [q["id"] for q in lt]
    check("longtail: 83 questions, ids unique and apart from the other sets'",
          len(lt) == 83 and len(set(lids)) == 83 and not set(lids) & (set(ids) | set(tids)), len(lt))
    check("longtail: every kind is in both halves, every question has an article, answers and words for the judge",
          all({q["split"] for q in lt if q["kind"] == k} == {"tune", "test"} for k in {q["kind"] for q in lt})
          and all(q["gold"] and q["answer"] and q.get("expect") for q in lt))
    check("longtail: none is worded about the user", not any(about_user(q["q"]) for q in lt),
          [q["q"] for q in lt if about_user(q["q"])])
    check("longtail: the judge reads expect, other sets the answer strings",
          WB.expected(lt[0]) == lt[0]["expect"] and WB.expected(qs[0]) == "KEY WORDS: " + " / ".join(qs[0]["answer"]))
    try:
        WB.questions("all", qset="hard")
        check("tricky: an unknown set is refused", False)
    except ValueError:
        check("tricky: an unknown set is refused", True)
    check("answer check: accents and case don't matter, word starts do",
          WB.names_it("It was Gabriel García Márquez.", ["Marquez"]) and WB.names_it("BÍRÓ", ["Biro"]) and
          not WB.names_it("Nobelium", ["Nobel prize"]) and not WB.names_it("Maribel", ["Bell"]))

    # ---- the bench on the tiny ZIM ------------------------------------------------------------------------------------
    qfile = os.path.join(tempfile.mkdtemp(), "q.json")
    json.dump({"questions": [
        {"id": "t1", "split": "test", "kind": "first", "q": "Who was the first woman in space?",
         "gold": ["Valentina Tereshkova"], "answer": ["Tereshkova"]},
        {"id": "t2", "split": "test", "kind": "paraphrase", "q": "Which glowing plant grows in caves?",
         "gold": ["Glowfern", "Glowmoss"], "answer": ["Glow"]},
        {"id": "t3", "split": "tune", "kind": "first", "q": "Who was the first animal to orbit the Earth?",
         "gold": ["Laika"], "answer": ["Laika"]}]}, open(qfile, "w"))
    WB.PATH = qfile
    mind.knowledge = kn
    kn.sense = Sense([])
    det, s = await WB.bench(mind, kn, None, "brain", "now", "test")
    check("bench brain: search only, scored on whether an answering page was shown",
          s["n"] == 2 and s["gold_shown"] == 1.0 and s["accuracy"] == 1.0 and "guesses" not in det[0], (s, det))
    det, s = await WB.bench(mind, kn, "small", "guess", "both", "test")
    check("bench guess+both: the model's titles and made-up answer are used",
          det[0]["guesses"] == ["Valentina Tereshkova"] and det[0].get("fake") and s["gold_shown"] == 1.0, det)
    det, s = await WB.bench(mind, kn, "small", "model+brain", "rrf", "all")
    det2, _ = await WB.bench(mind, kn, None, "brain", "now", "test")
    kn.sense = Sense([])
    det3, _ = await WB.bench(mind, kn, None, "brain", "now", "all")
    miss = [x for x in det3 if not x["gold_shown"]]
    check("bench: a miss keeps its trace, a hit doesn't",
          all("trace" in x for x in miss) and all("trace" not in x for x in det3 if x["gold_shown"]), det3)
    det4, _ = await WB.bench(mind, kn, None, "brain", "bm25f", "all")
    check("bench bm25f: every question keeps its trace, each page with its BM25F features",
          all("trace" in x for x in det4) and any("f" in t and "bm25" in t for x in det4 for t in x["trace"]), det4)
    check("bench model+brain: the answer is scored against the answer strings",
          s["n"] == 3 and det[0]["correct"] and not det[1]["correct"] and "Tereshkova" in det[0]["answer"], det)
    check("bench: summary by kind and timings", set(s["by_type"]) == {"first", "paraphrase"} and "ms_search_avg" in s)
    det, s = await WB.bench(mind, kn, "small", "model", "now", "all")
    check("bench model alone: no Wikipedia shown, answers graded",
          s["n"] == 3 and all(x["shown"] == [] and "correct" in x and "correct_loose" in x for x in det) and
          det[0]["correct"] and "Tereshkova" in det[0]["answer"], det)
    for bad in (dict(variant="rrf"), dict(switches=("spell",))):
        try:
            await WB.bench(mind, kn, "small", "model", bad.get("variant", "now"), "all", switches=bad.get("switches", ()))
            check(f"bench model alone: refuses {bad}", False)
        except ValueError:
            check(f"bench model alone: refuses {bad}", True)
    det, s = await WB.bench(mind, kn, "small", "model+brain", "now", "all", switches=("cite", "spell"))
    check("bench switches: answers carry the strict and the loose grade",
          "accuracy_loose" in s and all("correct_loose" in x for x in det), s)
    for bad in [dict(arm="nope"), dict(variant="fast"), dict(arm="brain", variant="hyde"), dict(arm="guess"),
                dict(variant="rerank")]:
        try:
            await WB.bench(mind, kn, None, bad.get("arm", "brain"), bad.get("variant", "now"), "test")
            check(f"bench: refuses {bad}", False)
        except ValueError:
            check(f"bench: refuses {bad}", True)

    # ---- the judge (0.61.0): grades answers against the answering page, false claims included --------------------------
    ref = WB.judge_reference(kn, ["Valentina Tereshkova", "No such page"], ["Tereshkova"])
    check("judge reference: the page's opening text with its title, missing pages skipped",
          ref.startswith("[Valentina Tereshkova]") and "Vostok 6" in ref and "No such" not in ref, ref)
    long_ref = WB.judge_reference(kn, ["Time management"], ["Eisenhower"], chars=400)
    check("judge reference: a later paragraph holding the answer is kept, within the length",
          "Eisenhower matrix" in WB.judge_reference(kn, ["Time management"], ["Eisenhower"])
          and len(long_ref) <= 430, long_ref)

    def judging(system, messages):
        if system == WB.JUDGE_SYSTEM:
            u = messages[0]["content"]
            got = u.split("ANSWER TO GRADE:")[1]
            if "Tereshkova" in got and "elephant" in got:
                return '{"verdict": "right", "false_claims": ["Tereshkova was an elephant"]}'
            if "Tereshkova" in got or "Laika" in got:
                return '{"verdict": "right", "false_claims": []}'
            if "not sure" in got:
                return '{"verdict": "no_answer", "false_claims": []}'
            return '{"verdict": "wrong", "false_claims": []}'
        return reply(system, messages)
    judge_m = Fake(judging)
    judge_m.name = "big"
    mind.models.models["big"] = judge_m
    small.fn = lambda s_, m_: ("Valentina Tereshkova, a famous elephant." if "first woman" in m_[-1]["content"]
                               else "I'm not sure." if "glowing" in m_[-1]["content"] else "Laika the dog.")
    det, s = await WB.bench(mind, kn, "small", "model", "now", "all", judge="big")
    check("judge: a right answer with a made-up detail is right but not judged right",
          det[0]["judge"] == "right" and det[0]["false_claims"] and not det[0]["judged"] and det[0]["correct"], det[0])
    check("judge: no answer and a clean right answer",
          det[1]["judge"] == "no_answer" and not det[1]["judged"] and det[2]["judged"], det[1:])
    check("judge: the summary counts verdicts and false claims",
          s["judged_n"] == 3 and s["judged"] == round(1 / 3, 3) and s["with_false_claims"] == round(1 / 3, 3)
          and s["judge_no_answer"] == round(1 / 3, 3) and s["judge_errors"] == 0, s)
    jc = [c for c in judge_m.calls if c["system"] == WB.JUDGE_SYSTEM]
    check("judge: it reads the question, the expected answer and the page, with a JSON schema",
          len(jc) == 3 and "EXPECTED: KEY WORDS: Tereshkova" in jc[0]["messages"][0]["content"]
          and "Vostok 6" in jc[0]["messages"][0]["content"] and jc[0]["schema"] == WB.JUDGE_SCHEMA, jc[:1])
    judge_m.fn = lambda s_, m_: "garbage"
    det, s = await WB.bench(mind, kn, "small", "model", "now", "all", judge="big")
    check("judge: a reply that isn't JSON is an error, not a verdict",
          all(x["judge"] == "error" and not x["judged"] for x in det) and s["judge_errors"] == 3, s)
    judge_m.fn = judging
    try:
        await WB.bench(mind, kn, None, "brain", "now", "all", judge="big")
        check("judge: refuses arm brain (there are no answers)", False)
    except ValueError:
        check("judge: refuses arm brain (there are no answers)", True)
    det, _ = await WB.bench(mind, kn, "small", "model", "now", "all")
    check("judge: without one, answers carry no verdict (the summary has no judge fields)",
          all("judge" not in x for x in det) and "judged" not in WB.summary(det))
    mine = [{"id": "m1", "q": "What color is my car?", "type": "mine", "answer": "I don't know.", "correct": True}]
    WB_q = WB.questions
    WB.questions = lambda *a, **k: [{"id": "m1", "q": "What color is my car?", "gold": [], "answer": ["don't know"]}]
    await WB.judge_details(mind, kn, mine, "big")
    WB.questions = WB_q
    check("judge: a question with no answering page keeps its keyword grade",
          mine[0]["judged"] and mine[0]["judge_by"] == "keywords", mine)
    small.fn = reply

    # ---- through start_test, as /api/tests and the MCP tool call it ----------------------------------------------------
    WB.TRICKY = qfile
    run2 = mind.start_test("wiki", "brain", n=1, split="all", questions="tricky")
    await mind.jobs[run2["id"]]["task"]
    got2 = mind.store.run(run2["id"])
    check("start_test: questions=tricky runs that set and says so",
          got2["status"] == "done" and got2["config"]["questions"] == "tricky" and got2["summary"]["n"] == 1, got2)
    run3 = mind.start_test("wiki", "model+brain", "small", n=1, split="all", switches="spell, cite,personal")
    await mind.jobs[run3["id"]]["task"]
    check("start_test: switches are read from a comma list and recorded",
          mind.store.run(run3["id"])["config"]["switches"] == ["cite", "personal", "spell"],
          mind.store.run(run3["id"])["config"])
    run = mind.start_test("wiki", "model+brain", "small", n=2, variant="both", split="test", guess_timeout=30)
    await mind.jobs[run["id"]]["task"]
    got = mind.store.run(run["id"])
    check("start_test: a wiki run is saved like the other suites",
          got["status"] == "done" and got["suite"] == "wiki" and got["config"]["variant"] == "both"
          and got["config"]["guess_timeout"] == 30.0
          and got["summary"]["n"] == 2 and len(got["details"]) == 2, got.get("summary"))
    run4 = mind.start_test("wiki", "model", "small", split="all", judge="big")
    await mind.jobs[run4["id"]]["task"]
    got4 = mind.store.run(run4["id"])
    check("start_test: judge runs after the answers and is recorded",
          got4["status"] == "done" and got4["config"]["judge"] == "big" and got4["summary"]["judged_n"] == 3
          and all("judge" in x for x in got4["details"]), got4.get("summary"))
    run5 = mind.start_test("wiki", "model", "small", split="all")
    await mind.jobs[run5["id"]]["task"]
    judge_m.calls.clear()
    run6 = mind.start_test("wiki", rejudge=run5["id"], judge="big")
    await mind.jobs[run6["id"]]["task"]
    got5, got6 = mind.store.run(run5["id"]), mind.store.run(run6["id"])
    check("rejudge: a finished run's answers judged as a new run; the old run is unchanged",
          got6["status"] == "done" and got6["config"]["rejudge_of"] == run5["id"] and got6["model"] == "small"
          and [x["answer"] for x in got6["details"]] == [x["answer"] for x in got5["details"]]
          and got6["summary"]["judged_n"] == 3 and "judged" not in got5["summary"]
          and len([c for c in judge_m.calls if c["system"] == WB.JUDGE_SYSTEM]) == 3, got6.get("summary"))
    for kw in ({"rejudge": "nope", "judge": "big"}, {"rejudge": run5["id"]}, {"rejudge": run5["id"], "judge": "huge"},
               {"rejudge": run2["id"], "judge": "big"}):
        try:
            mind.start_test("wiki", **kw)
            check(f"rejudge: refuses {kw}", False)
        except ValueError:
            check(f"rejudge: refuses {kw}", True)
    for args, kw in [(("wiki", "guess", "small"), {"judge": "big"}), (("wiki", "model", "small"), {"judge": "huge"}),
                     (("memory", "brain"), {"judge": "big"})]:
        try:
            mind.start_test(*args, **kw)
            check(f"start_test: refuses {args} {kw}", False)
        except ValueError:
            check(f"start_test: refuses {args} {kw}", True)
    for args, kw in [(("wiki", "brain"), {"variant": "hyde"}), (("wiki", "brain"), {"split": "train"}),
                     (("wiki", "brain"), {"variant": "rerank"}), (("wiki", "brain"), {"guess_timeout": 500}),
                     (("wiki", "brain"), {"variant": "bm25f"}),
                     (("wiki", "brain"), {"questions": "hard"}), (("wiki", "brain"), {"switches": "fast"}),
                     (("wiki", "guess", "small"), {"switches": "cite"}), (("wiki", "brain"), {"switches": "guess_all"}),
                     (("wiki", "guess"), {})]:
        try:
            mind.start_test(*args, **kw)
            check(f"start_test: refuses {args} {kw}", False)
        except ValueError:
            check(f"start_test: refuses {args} {kw}", True)
    mind.knowledge = None
    try:
        mind.start_test("wiki", "brain")
        check("start_test: no Wikipedia, a clear error", False)
    except ValueError as e:
        check("start_test: no Wikipedia, a clear error", "Wikipedia" in str(e), str(e))

    if FAILS:
        print(f"{len(FAILS)} FAILED")
        sys.exit(1)
    print("WIKIBENCH OK")


asyncio.run(main())
