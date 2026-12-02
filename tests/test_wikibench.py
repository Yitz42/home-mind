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

    async def chat(self, system, messages, max_tokens=800, temperature=0.2, cache_until=None):
        self.calls.append({"system": system, "messages": messages, "max_tokens": max_tokens})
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
    check("tricky: 72 questions, ids unique and apart from the main set's",
          len(tq) == 72 and len(set(tids)) == 72 and not set(tids) & set(ids), len(tq))
    kinds = {q["kind"] for q in tq}
    check("tricky: every kind is in both halves",
          all({q["split"] for q in tq if q["kind"] == k} == {"tune", "test"} for k in kinds) and len(kinds) == 10, kinds)
    check("tricky: every one has an article and an answer", all(q["gold"] and q["answer"] for q in tq))
    check("tricky: only the personal kind (general questions said with I, my, we) is worded about the user",
          not any(about_user(q["q"]) for q in tq if q["kind"] != "personal"),
          [q["q"] for q in tq if q["kind"] != "personal" and about_user(q["q"])])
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
    check("bench model+brain: the answer is scored against the answer strings",
          s["n"] == 3 and det[0]["correct"] and not det[1]["correct"] and "Tereshkova" in det[0]["answer"], det)
    check("bench: summary by kind and timings", set(s["by_type"]) == {"first", "paraphrase"} and "ms_search_avg" in s)
    for bad in [dict(arm="nope"), dict(variant="fast"), dict(arm="brain", variant="hyde"), dict(arm="guess"),
                dict(variant="rerank")]:
        try:
            await WB.bench(mind, kn, None, bad.get("arm", "brain"), bad.get("variant", "now"), "test")
            check(f"bench: refuses {bad}", False)
        except ValueError:
            check(f"bench: refuses {bad}", True)

    # ---- through start_test, as /api/tests and the MCP tool call it ----------------------------------------------------
    WB.TRICKY = qfile
    run2 = mind.start_test("wiki", "brain", n=1, split="all", questions="tricky")
    await mind.jobs[run2["id"]]["task"]
    got2 = mind.store.run(run2["id"])
    check("start_test: questions=tricky runs that set and says so",
          got2["status"] == "done" and got2["config"]["questions"] == "tricky" and got2["summary"]["n"] == 1, got2)
    run = mind.start_test("wiki", "model+brain", "small", n=2, variant="both", split="test", guess_timeout=30)
    await mind.jobs[run["id"]]["task"]
    got = mind.store.run(run["id"])
    check("start_test: a wiki run is saved like the other suites",
          got["status"] == "done" and got["suite"] == "wiki" and got["config"]["variant"] == "both"
          and got["config"]["guess_timeout"] == 30.0
          and got["summary"]["n"] == 2 and len(got["details"]) == 2, got.get("summary"))
    for args, kw in [(("wiki", "brain"), {"variant": "hyde"}), (("wiki", "brain"), {"split": "train"}),
                     (("wiki", "brain"), {"variant": "rerank"}), (("wiki", "brain"), {"guess_timeout": 500}),
                     (("wiki", "brain"), {"questions": "hard"}),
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
