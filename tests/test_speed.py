"""Faster answers (0.75.12): no title-guessing model call when the question names its article, no rewording call
when the answer already reads naturally, the answering model kept loaded, house readings kept out of unrelated
questions, and where each answer's time went. Exits 1 on a failure."""
import asyncio
import os
import sys
import tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import mind as M  # noqa: E402
from homemind.knowledge import Knowledge  # noqa: E402
from homemind.models import Models  # noqa: E402
from homemind.persona import reads_stiff  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(got)[:300]}"))
    if not ok:
        FAILS.append(name)


# ---- house readings only for questions about them ------------------------------------------------------------------
batt = [{"id": i, "title": "Yitz’s iPhone Battery State: Charging", "shelf": "home/readings"} for i in range(7)]
talk = {"id": 99, "title": "Food, Empire, & Global History talk", "shelf": "calendar/umbc"}
out = M.house_log_trim("how tall is the Empire State Building?", [talk] + batt)
check("'state' alone doesn't bring in battery readings", out == [talk], out)
out = M.house_log_trim("is my phone charging?", batt)
check("a question about the reading keeps them all (its history)", len(out) == 7, out)

# ---- the question names its article: no guessing call -------------------------------------------------------------
class Archive:
    paths = {"Empire_State_Building", "New_York_City", "Eiffel_Tower"}

    def get_entry_by_path(self, p):
        if p in self.paths:
            return object()
        raise KeyError(p)


kn = Knowledge.__new__(Knowledge)
kn.archive = Archive()
check("named: 'how tall is the Empire State Building?'",
      kn.named_titles("how tall is the Empire State Building?") == ["Empire State Building"],
      kn.named_titles("how tall is the Empire State Building?"))
check("named: two in one question", kn.named_titles("Is the Eiffel Tower taller than anything in New York City?")
      == ["Eiffel Tower", "New York City"], kn.named_titles("Is the Eiffel Tower taller than anything in New York City?"))
check("the first word's capital doesn't count", kn.named_titles("Who was the first woman in space?") == [])
check("no archive: nothing", Knowledge.named_titles(type("K", (), {"archive": None})(), "Empire State Building") == [])

# ---- an earlier answer isn't said again (watch, 0.75.12) ----------------------------------------------------------
prior = [("what's on tomorrow?", "Tomorrow you have two events scheduled: the final at 1 PM, then the dinner at 5:30 PM.")]
got = M.drop_repeats("The Empire State Building is 1,454 feet tall. It was the tallest until 1970. Tomorrow you have "
                     "two events scheduled; the final begins at 1 PM, followed by the dinner at 5:30 PM.", prior,
                     "how tall is the Empire State Building?")
check("an earlier answer tacked on is dropped", got == "The Empire State Building is 1,454 feet tall. It was the "
      "tallest until 1970.", got)
got = M.drop_repeats("The final is at 1 PM. Then the dinner at 5:30 PM.", prior, "and after the final?")
check("... but a follow-up that answers with it keeps it", "dinner" in got, got)

# ---- the rewording call only when the answer reads stiff ----------------------------------------------------------
check("stiff: 'I am afraid there is no note'", reads_stiff("I am afraid there is no note regarding that."))
check("stiff: 'You do not have a class scheduled'", reads_stiff("You do not have a class scheduled."))
check("natural: skipped", not reads_stiff("In the garage, top shelf. The bits are in the drawer beneath it."))


# ---- the answering model kept loaded ---------------------------------------------------------------------------------
async def main():
    ms = Models([{"name": "g", "type": "ollama", "model": "gemma4:e4b", "url": "http://dell:11434"},
                 {"name": "c", "type": "openai", "model": "x", "url": "http://x/v1"}])
    from homemind.models import Model
    ms.models = {c["name"]: Model(c, None) for c in ms.configs}
    sent = []

    async def fake(method, url, body=None, timeout=None):
        sent.append((method, url, body))
        return {}
    ms._ollama = fake
    check("an Ollama model is loaded with keep_alive", await ms.keep_loaded("g", "30m") is True and
          sent == [("POST", "http://dell:11434/api/generate", {"model": "gemma4:e4b", "keep_alive": "30m",
                                                                        "options": {"num_ctx": 8192}})], sent)
    check("... with the same runner options as a question sends, so Ollama doesn't load it twice",
          sent[0][2]["options"].items() <= ms.get("g")._ollama_options(50, 0.1).items(), sent)
    check("... and subsequent /api/chat calls keep that keep_alive so Ollama doesn't reset to 5m",
          ms.get("g")._keep_alive() == "30m", ms.get("g")._keep_alive())
    check("other kinds: nothing sent", await ms.keep_loaded("c") is False and len(sent) == 1)

    # where the time went + SQLite indexes + KV-cache prefix stability
    class F:
        type, cfg = "fake", {}

        def __init__(self):
            self.sysmsgs = []

        async def chat(self, system, messages, max_tokens=800, temperature=0.2, **k):
            self.sysmsgs.append(system)
            await asyncio.sleep(0.05)
            return {"text": "In the garage.", "ms": 50}

    class Ms:
        def __init__(self):
            self.models = {"f": F()}

        def get(self, n):
            return self.models[n]
    ms2 = Ms()
    m = M.Mind(tempfile.mkdtemp(), ms2)
    idxs = {r[0] for r in m.store.db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    check("SQLite items_source and items_series indexes exist",
          "items_source" in idxs and "items_series" in idxs, idxs)
    m.store.remember(text="The drill is in the garage.", kind="fact")
    r = await m.ask("where's the drill?", "f", fallback=False)
    t = r.get("timing") or {}
    check("each answer says where its time went", "search" in t or "context" in t, t)
    check("... the model's share by name", t.get("model f", 0) >= 40, t)

    # KV-cache prefix stability: personal queries share the static personal + butler prefix, and general queries
    # share their own compact, contradiction-free general + butler prefix.
    from homemind.persona import Persona
    m.PERSONA = Persona(m.store)
    m.store.remember(text="The passport is in the blue safe.", kind="fact")
    ms2.models["f"].sysmsgs.clear()
    await m.ask("where's the drill?", "f", fallback=False)
    await m.ask("where's the passport?", "f", fallback=False)
    await m.ask("how tall is the Empire State Building?", "f", fallback=False)
    await m.ask("what is the capital of Australia?", "f", fallback=False)
    s1, s2, g1, g2 = ms2.models["f"].sysmsgs
    def _prefix_ratio(a, b):
        n = 0
        while n < min(len(a), len(b)) and a[n] == b[n]:
            n += 1
        return n / max(len(a), 1)
    p_ratio = _prefix_ratio(s1, s2)
    g_ratio = _prefix_ratio(g1, g2)
    check("personal system prompt keeps >=80% shared static prefix across questions",
          p_ratio >= 0.80, f"{round(100 * p_ratio, 1)}%")
    check("general system prompt keeps >=80% shared static prefix and stays compact",
          g_ratio >= 0.80 and len(g1) < len(s1), f"{round(100 * g_ratio, 1)}%, len={len(g1)} vs {len(s1)}")

    # Banter fast path skips all retrieval in context_for
    called = []
    m.situation = lambda viewer=None: called.append("situation") or "SITUATION"
    hits_b, procs_b, ctx_b = await m.context_for(m.store, "tell me a joke", voice=True)
    check("banter skips retrieval completely", hits_b == [] and procs_b == [] and ctx_b == "" and not called,
          (hits_b, ctx_b, called))

    # Named Wikipedia fast path skips meaning_articles when the named page covers the question,
    # and falls back to meaning_articles when extra question terms are missing from the named page.
    class FakeItem:
        def __init__(self, html_bytes):
            self.content = html_bytes

    class FakeEntry:
        is_redirect = False

        def __init__(self, title, path, html_bytes):
            self.title, self.path, self._item = title, path, FakeItem(html_bytes)

        def get_item(self):
            return self._item

    esb_html = (b"<html><body><table class=\"infobox\"><tr><th>Height</th><td>1,454 ft (443.2 m)</td></tr></table>"
                b"<p>The Empire State Building is a 102-story Art Deco skyscraper in Midtown Manhattan, New York City, "
                b"standing 1,454 feet tall.</p></body></html>")
    us_html = b"<html><body><p>The United States is a country primarily located in North America with fifty states.</p></body></html>"

    class FakeArchive2:
        def __init__(self):
            self.entries = {
                "Empire_State_Building": FakeEntry("Empire State Building", "Empire_State_Building", esb_html),
                "United_States": FakeEntry("United States", "United_States", us_html),
            }

        def get_entry_by_path(self, p):
            if p in self.entries:
                return self.entries[p]
            raise KeyError(p)

    kn2 = Knowledge.__new__(Knowledge)
    kn2.archive = FakeArchive2()
    kn2.fusion = False
    kn2.fusion_weight = 0.5
    kn2.wiki_spell = False
    kn2.wiki_bm25f = False
    kn2.wiki_neighbors = False
    kn2.want_rerank = False
    kn2.ranker = None
    kn2.sense = None
    meaning_calls = []
    kn2.search = lambda *a, **kw: []
    kn2.meaning_articles = lambda *a, **kw: (meaning_calls.append(a[0]) or [])
    ps_fast = kn2.passages("how tall is the Empire State Building?", guesses=["Empire State Building"], named=True)
    check("named fast path returns the article and skips meaning_articles",
          len(ps_fast) == 1 and ps_fast[0]["title"] == "Empire State Building" and len(meaning_calls) == 0,
          (ps_fast, meaning_calls))
    kn2.passages("Who was the 13th president of the United States?", guesses=["United States"], named=True)
    check("named fast path falls back to meaning_articles when extra terms are missing",
          len(meaning_calls) == 1, meaning_calls)

    # MemGraph cached routing index reflects newly added nodes automatically
    from homemind.memgraph import MemGraph
    mg = MemGraph(m.store)
    mg.upsert_node("oolong tea", aliases=["green oolong"], category="FOOD")
    r1 = mg.route_deterministic("do I like green oolong?")
    check("MemGraph cached index matches alias", "oolong tea" in r1["extracted_entities"], r1)
    mg.upsert_node("standing desk", aliases=["sit stand desk"], category="HOME")
    r2 = mg.route_deterministic("adjust my sit stand desk")
    check("MemGraph cached index refreshes after insert", "standing desk" in r2["extracted_entities"], r2)


asyncio.run(main())
if FAILS:
    print(f"\n{len(FAILS)} failed")
    sys.exit(1)
print("\nall speed checks passed")
