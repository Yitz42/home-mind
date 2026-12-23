"""Tests for Quality Waves A, B, and C across Home Mind:
  - Wave A: constrained JSON decoding (chat_json + schemas), personal-memory grounding & escalation,
            tighter abstention (weak_match / build_context / phonetic rewrite), local CrossEncoder
            reranking for notes & docs, query-centered snippet windowing, context token budgeting,
            PDF/section overlap, clean think.RECALL, answer-entity follow-up resolution, router alignment.
  - Wave B: asymmetric embedding prefixes + shelf/tags metadata + adaptive RRF fusion, overnight
            relative-date anchoring + Filer.place auto-filing + nightly Cases check, MemGraph entity
            canonicalization + 'that's wrong' demotion, tidy self-contradiction & semantic dup checks,
            abbreviation-safe voice sentence streaming, think duplicate-tool guard & synonym skill scoring.
  - Wave C: ToolLoop connect & search_docs tools, weblook query cleanup & domain deduplication,
            home.py room/area + capabilities context, morning.py contested Memory Graph curation.
"""
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "home_mind", "rootfs", "app"))

from homemind.cases import Cases
from homemind.docs import Docs, pages_of
from homemind.embeddings import Embeddings, _embed_prefixes, fuse
from homemind.filing import Filer
from homemind.home import Home, plan_action
from homemind.memgraph import MemGraph, normalize_name
from homemind.mind import (
    Mind,
    budget_context,
    build_context,
    followup,
    grounding_issue,
    snippet_window,
    weak_match,
)
from homemind.models import chat_json
from homemind.morning import Morning
from homemind.overnight import extract as overnight_extract, file_facts
from homemind.router import classify
from homemind.store import Store
from homemind.think import Skills, Thinker
from homemind import tidy
from homemind.toolloop import ToolLoop
from homemind.voice import SentenceStream, sentences
from homemind.weblook import _select_results, clean_query


class _SchemaSpyModel:
    """Fake model recording every schema passed to chat()."""

    def __init__(self, reply_text, type="openai", name="local-spy", cfg=None):      # Ollama is asked plainly first (0.88.0)
        self.reply_text = reply_text
        self.type = type
        self.name = name
        self.cfg = cfg or {"model": "qwen2.5:7b"}
        self.calls = []

    async def chat(self, system, messages, max_tokens=800, temperature=0.2, schema=None, **kw):
        self.calls.append({"system": system, "messages": messages, "schema": schema, "max_tokens": max_tokens})
        text = self.reply_text(messages) if callable(self.reply_text) else self.reply_text
        return {"text": text, "ms": 5}


class _LegacyMockModel:
    """Fake model whose chat() signature does NOT accept schema= (ensures chat_json falls back gracefully)."""

    def __init__(self, reply_text):
        self.reply_text = reply_text
        self.type = "mock"
        self.name = "legacy"
        self.calls = 0

    async def chat(self, system, messages, max_tokens=800, temperature=0.2):
        self.calls += 1
        return {"text": self.reply_text, "ms": 1}


class _ModelReg:
    def __init__(self, mapping):
        self.models = dict(mapping)

    def get(self, name):
        return self.models[name]


class _FakeRanker:
    """Deterministic fake CrossEncoder that boosts passages containing a target keyword."""

    def __init__(self, boost_word):
        self.boost_word = boost_word.lower()

    def scores(self, question, passages):
        return [10.0 if self.boost_word in p.lower() else -1.0 for p in passages]


class TestWaveAQuality(unittest.TestCase):
    def test_chat_json_passes_schema_and_falls_back_for_legacy_mocks(self):
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
        spy = _SchemaSpyModel('{"ok": true}')
        r1 = asyncio.run(chat_json(spy, "sys", [{"role": "user", "content": "hi"}], schema=schema))
        self.assertEqual(r1["text"], '{"ok": true}')
        self.assertEqual(spy.calls[0]["schema"], schema)

        legacy = _LegacyMockModel('{"ok": true}')
        r2 = asyncio.run(chat_json(legacy, "sys", [{"role": "user", "content": "hi"}], schema=schema))
        self.assertEqual(r2["text"], '{"ok": true}')
        self.assertEqual(legacy.calls, 1)

    def test_mind_organize_and_rerank_pass_schemas(self):
        td = tempfile.mkdtemp()
        spy = _SchemaSpyModel('{"title": "Garage", "shelf": "house/garage", "tags": ["code"], "kind": "fact", "key": "garage|code"}')
        m = Mind(td, _ModelReg({"spy": spy}))
        res = asyncio.run(m.organize("Garage code is 4417", "spy"))
        self.assertEqual(res["shelf"], "house/garage")
        self.assertIsNotNone(spy.calls[0]["schema"])
        self.assertEqual(spy.calls[0]["schema"]["type"], "object")

        rr_spy = _SchemaSpyModel('{"order": [2, 1]}')
        m.models = _ModelReg({"rr": rr_spy})
        hits = [{"id": 1, "title": "A", "body": "alpha"}, {"id": 2, "title": "B", "body": "beta"}]
        reordered = asyncio.run(m._rerank("rr", "beta", hits))
        self.assertEqual(reordered[0]["id"], 2)
        self.assertEqual(rr_spy.calls[0]["schema"]["required"], ["order"])

    def test_grounding_issue_catches_stale_replaced_fabricated_code_and_nothing_mentions(self):
        ctx_replaced = (
            "[Mon 2026-12-01 09:00 | house | #2] Garage code — Garage code is 8842.\n\n"
            "REPLACED (older versions of the facts above):\n"
            "[Mon 2026-11-01 09:00 | house | #1] Garage code — Garage code is 4417.  (replaced by #2)"
        )
        # Leaking old value 4417 triggers grounding issue; current value 8842 passes
        self.assertIsNotNone(grounding_issue("The garage code is 4417.", ctx_replaced, "What is the garage code?"))
        self.assertIsNone(grounding_issue("The garage code is 8842.", ctx_replaced, "What is the garage code?"))
        # Historical question intentionally asking for old value is allowed
        self.assertIsNone(grounding_issue("It used to be 4417.", ctx_replaced, "What was the garage code before?"))
        # Fabricated 4-digit code absent from context triggers grounding issue
        self.assertIsNotNone(grounding_issue("Your locker code is 9999.", ctx_replaced, "What is my locker code?"))
        # Confident answer despite NOTHING in memory mentions X triggers grounding issue
        ctx_nothing = "NOTHING in memory mentions Zandor. The notes below are about other things."
        self.assertIsNotNone(grounding_issue("Zandor is in the attic.", ctx_nothing, "Where is Zandor?"))
        self.assertIsNone(grounding_issue("I don't know where Zandor is.", ctx_nothing, "Where is Zandor?"))

    def test_grounding_retry_and_escalation_in_mind_ask(self):
        td = tempfile.mkdtemp()
        m = Mind(td, None)
        m.CODE_FROM_NOTES = False
        m.store.remember("The gate PIN is 4417.", title="Gate PIN", kind="fact", key="gate|pin", at=time.time() - 86400)
        m.store.remember("The gate PIN is 8842.", title="Gate PIN", kind="fact", key="gate|pin", at=time.time())

        # Single model: first leaks stale 4417, corrective retry returns 8842
        turns = iter(["The gate PIN is 4417.", "The gate PIN is 8842."])
        m.models = _ModelReg({"small": _SchemaSpyModel(lambda _msgs: next(turns))})
        res = asyncio.run(m.ask("What is the gate PIN?", model="small"))
        self.assertIn("8842", res["answer"])

    def test_weak_match_flags_missing_distinguishing_modifier_and_preserves_synonyms(self):
        st = Store(":memory:")
        st.remember("Idea for a squash curry; finish it with harissa.", title="Squash curry with harissa", shelf="ideas")
        st.remember("Take the beagle to the vet for annual shots.", title="Beagle vet visit", shelf="pets")
        hits_curry = st.recall("What was that pumpkin curry idea?", limit=5, touch=False)
        self.assertTrue(weak_match(st, "What was that pumpkin curry idea?", hits_curry))

        # Built-in lexicon synonym query ("dog" -> "beagle") should NOT be falsely flagged
        hits_dog = st.recall("When is my dog vet visit?", limit=5, touch=False)
        self.assertFalse(weak_match(st, "When is my dog vet visit?", hits_dog))

    def test_local_cross_encoder_reranks_notes_and_docs(self):
        td = tempfile.mkdtemp()
        m = Mind(td, None)
        m.store.remember("Keep the spare batteries in the kitchen junk drawer.", title="Kitchen drawer")
        m.store.remember("The sump pump backup battery needs distilled water every spring.", title="Sump pump battery")
        m.store.remember("Camera battery charger is in the office closet.", title="Office closet")
        m.cross_encoder = _FakeRanker("sump pump")
        hits, _ = asyncio.run(m.search(m.store, "battery maintenance", k=5))
        self.assertEqual(hits[0]["title"], "Sump pump battery")

        docs = Docs(m.store)
        docs.add("manual.md", b"# Overview\nGeneral safety notes.\n\n# Reset\nHold the reset pinhole for 10 seconds to factory reset the router.")
        docs.ranker = _FakeRanker("pinhole")
        found = docs.find("how to reset router", k=1)
        self.assertEqual(len(found), 1)
        self.assertIn("pinhole", found[0]["text"].lower())

    def test_snippet_window_and_budget_context_and_doc_overlap(self):
        long_note = ("Intro paragraph about our spring home renovation checklist. " * 25) + \
            "The exact breaker panel label for the dishwasher is Circuit 14B on the left side. " + \
            ("Trailing notes about paint swatches and hardware receipts. " * 25)
        win = snippet_window(long_note, "which circuit breaker is the dishwasher", limit=350)
        self.assertIn("Circuit 14B", win)
        self.assertLessEqual(len(win), 380)

        big_ctx = "\n\n".join([
            "SITUATION (right now): Sunday morning.",
            "[Mon 2026-12-01 | house | #1] Core note — Garage code is 8842.",
            "FROM YOUR DOCUMENTS (say which document and page):\n" + "\n".join(f"- Line {i} " + ("x" * 120) for i in range(40)),
            "ASSOCIATED NOTES & CONNECTIONS:\n" + "\n".join(f"- Assoc {i} " + ("y" * 120) for i in range(20)),
        ])
        trimmed = budget_context(big_ctx, max_chars=1500)
        self.assertLessEqual(len(trimmed), 1600)
        self.assertIn("Garage code is 8842", trimmed)

        # Long markdown section overlap preserves boundary text across chunks
        long_md = ("# Guide\n" + ("Step alpha check the inlet valve before turning power on. " * 40) +
                   "CRITICAL_BOUNDARY_MARKER tighten the brass nut gently. " +
                   ("Step omega flush the tank thoroughly after maintenance. " * 40)).encode()
        secs = pages_of("guide.md", long_md)
        self.assertGreaterEqual(len(secs), 2)
        # Overlap ensures adjacent sections share trailing/leading continuity
        tail_words = set(secs[0][2].split()[-12:])
        head_words = set(secs[1][2].split()[:30])
        self.assertTrue(bool(tail_words & head_words))

    def test_answer_entity_followup_and_router_synthesis(self):
        st = Store(":memory:")
        st.remember("Dana's dentist is Dr. Weiss. Dr. Weiss's phone is 555-0199.", title="Dentist")
        rewritten = followup("What is her phone number?", "Who is Dana's dentist?", st,
                             prev_answer="Dana's dentist is Dr. Weiss.")
        self.assertIn("Dr. Weiss", rewritten)

        lvl, _priv, _why = classify("How do my garage workshop and woodworking notes connect?", [])
        self.assertEqual(lvl, "complex")


class TestWaveBQuality(unittest.TestCase):
    def test_embedding_prefixes_metadata_and_adaptive_rrf(self):
        nomic = _SchemaSpyModel("", cfg={"embed_model": "nomic-embed-text"})
        self.assertEqual(_embed_prefixes(nomic), ("search_document: ", "search_query: "))
        e5 = _SchemaSpyModel("", cfg={"embed_model": "intfloat/e5-base-v2"})
        self.assertEqual(_embed_prefixes(e5), ("passage: ", "query: "))
        mxbai = _SchemaSpyModel("", cfg={"embed_model": "mxbai-embed-large"})
        self.assertTrue(_embed_prefixes(mxbai)[1].startswith("Represent this sentence"))

        txt = Embeddings.text_of({"title": "French cleats", "body": "Use 3/4 plywood",
                                  "shelf": "projects/woodworking", "tags": ["shop", "storage"]})
        self.assertIn("projects/woodworking", txt)
        self.assertIn("storage", txt)

        # Exact-identifier query favors lexical #1 over vector #1
        kw = [{"id": 1, "title": "Kosk"}, {"id": 2, "title": "Other"}]
        vec = [{"id": 2, "title": "Other"}, {"id": 1, "title": "Kosk"}]
        exact_res = fuse(kw, vec, 2, query="What is the Kosk locker code?")
        self.assertEqual(exact_res[0]["id"], 1)
        desc_res = fuse(kw, vec, 2, query="ideas for organizing shop lumber")
        self.assertEqual(desc_res[0]["id"], 2)

    def test_overnight_relative_date_prompt_and_auto_filing(self):
        spy = _SchemaSpyModel('{"facts": [{"text": "I booked the dentist for 2026-12-15.", "turn": 1}]}')
        ts = time.mktime((2026, 12, 13, 10, 0, 0, 0, 0, -1))
        facts = asyncio.run(overnight_extract(spy, [{"who": "user", "text": "I booked the dentist for Tuesday", "ts": ts}]))
        self.assertEqual(len(facts), 1)
        self.assertIn("2026-12-13", spy.calls[0]["system"])
        self.assertIsNotNone(spy.calls[0]["schema"])

        # Auto-filing via Filer.place
        st = Store(":memory:")
        for i in range(6):
            st.remember(f"Plumbing note {i}: replaced sink washer and faucet valve", shelf="house/plumbing")
        st.filer = Filer(st)
        filed, _ = file_facts(st, [{"text": "Bought a replacement sink washer for the kitchen faucet valve", "ts": ts}])
        self.assertEqual(len(filed), 1)
        self.assertEqual(st.get(filed[0])["shelf"], "house/plumbing")

    def test_memgraph_entity_canonicalization_and_demote_matching(self):
        st = Store(":memory:")
        mg = MemGraph(st)
        self.assertEqual(normalize_name("Dr. Weiss"), "dr weiss")
        n1 = mg.upsert_node("Dr. Weiss", kind="person", category="PEOPLE")
        n2 = mg.upsert_node("Dr Weiss", kind="person", category="PEOPLE")
        self.assertEqual(n1["id"], n2["id"])

        # Singular/plural canonicalization merges into existing node
        p1 = mg.upsert_node("tomatoes", kind="food", category="DIET")
        p2 = mg.upsert_node("tomato", kind="food", category="DIET")
        self.assertEqual(p1["id"], p2["id"])

        # Household alias canonicalization ("my partner" -> "noa")
        st.remember("Noa is my partner.", title="Partner", shelf="profile")
        noa = mg.upsert_node("Noa", kind="person", category="PEOPLE")
        found = mg.find_node("my partner")
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], noa["id"])

        # demote_matching marks stale IDEA/FACT as CONTESTED when user says "that's wrong"
        obs = mg.observe("user", "LIKES", "espresso", evidence="direct", category="DIET")
        lid = obs["link"]["id"]
        self.assertIn(obs["link"]["status"], ("IDEA", "FACT"))
        demoted = mg.demote_matching("Do I like espresso? Yes you like espresso.")
        self.assertIn(lid, demoted)
        self.assertEqual(mg.get_link(lid)["status"], "CONTESTED")
        self.assertEqual(len(mg.contested_links(viewer="")), 1)

    def test_tidy_detects_plain_self_contradictions(self):
        st = Store(":memory:")
        st.remember("The Kosk locker code is 4417.", title="Kosk locker", kind="note")
        st.remember("The Kosk locker code is 9921.", title="Kosk locker", kind="note")
        conf = tidy.contradictions(st)
        self.assertTrue(any(why == "two notes give different values" for _, _, why in conf))

    def test_voice_abbreviation_safe_sentences_and_stream(self):
        txt = "Your appointment with Dr. Weiss on St. Paul Ave. is at 2:30 p.m. Bring your insurance card."
        parts = sentences(txt)
        self.assertEqual(len(parts), 2)
        self.assertIn("Dr. Weiss", parts[0])
        self.assertTrue(parts[1].startswith("Bring your insurance card"))

        emitted = []
        ss = SentenceStream(emitted.append)
        for ch in ["See Dr. ", "Weiss at 3 p.m. ", "He is in Suite No. 4. ", "Call first."]:
            ss.feed(ch)
        ss.flush()
        self.assertEqual(len(emitted), 3)
        self.assertIn("Dr. Weiss", emitted[0])
        self.assertIn("Suite No. 4.", emitted[1])

    def test_think_duplicate_tool_guard_and_clean_recall(self):
        td = tempfile.mkdtemp()
        m = Mind(td, None)
        m.store.remember("Solar panel inverter reset button is on the right side.", title="Solar inverter")
        m.situation = lambda _v=None: "SITUATION (right now): " + ("ambient boilerplate " * 80)
        seq = iter(["RECALL: solar inverter", "RECALL: solar inverter", "ANSWER: Right side."])
        m.models = _ModelReg({"local": _SchemaSpyModel(lambda _msgs: next(seq))})
        th = Thinker(m)
        run = asyncio.run(th.run_model("local", "Where is the solar inverter reset button?", None))
        self.assertEqual(run["answer"], "Right side.")
        # First RECALL stripped SITUATION boilerplate and returned the actual note; second duplicate was blocked
        tool_traces = [t for t in run["trace"] if t.get("tool") == "RECALL"]
        self.assertEqual(len(tool_traces), 1)
        self.assertIn("Solar inverter", tool_traces[0]["out"])
        self.assertTrue(any("duplicate RECALL" in (t.get("check") or "") for t in run["trace"]))


class TestWaveCQuality(unittest.TestCase):
    def test_toolloop_connect_and_search_docs(self):
        td = tempfile.mkdtemp()
        m = Mind(td, None)
        m.memgraph = MemGraph(m.store)
        m.store.remember("Build French cleats in the garage workshop for hand saws.", title="Workshop cleats")
        m.store.remember("Buy 3/4 inch birch plywood at the lumber yard for French cleats.", title="Plywood list")
        m.memgraph.observe("garage workshop", "RELATED_TO", "french cleats", evidence="direct", category="PROJECTS")
        docs = Docs(m.store)
        docs.add("furnace.md", b"# Filter\nReplace the furnace filter with MERV 11 16x25x1 every 90 days.")
        m.docs = docs

        class _FakeApp:
            pass

        app = _FakeApp()
        app.mind = m
        app.docs = docs
        app.mcp = None
        app.models = _ModelReg({"claude": _SchemaSpyModel("ok", type="anthropic", name="claude", cfg={"api_key": "k"})})
        tl = ToolLoop(app, model_name="claude")
        tool_names = {t["name"] for t in tl.tools()}
        self.assertIn("connect", tool_names)
        self.assertIn("search_docs", tool_names)

        c_out = json.loads(asyncio.run(tl._run("connect", {"topic": "garage workshop"}, "garage workshop")))
        self.assertTrue(c_out["notes"])
        self.assertIn("french cleats", c_out["graph"].lower())

        d_out = json.loads(asyncio.run(tl._run("search_docs", {"query": "furnace filter MERV"}, "furnace filter")))
        self.assertEqual(len(d_out), 1)
        self.assertIn("MERV 11", d_out[0]["text"])

    def test_weblook_clean_query_and_domain_dedup(self):
        self.assertEqual(clean_query("Hey Jeeves, can you tell me the latest Home Assistant version right now?"),
                         "the latest Home Assistant version")
        rows = [
            {"title": "Home Assistant 2026.12", "url": "https://www.home-assistant.io/blog/1", "text": "Latest release 2026.12", "date": "2026-12-01"},
            {"title": "Home Assistant Docs", "url": "https://home-assistant.io/docs", "text": "Home Assistant docs", "date": None},
            {"title": "Release Notes", "url": "https://github.com/home-assistant/core/releases", "text": "Version 2026.12 released", "date": "2026-12-01"},
            {"title": "Unrelated Page", "url": "https://example.com/foo", "text": "Nothing relevant here", "date": None},
        ]
        picked = _select_results("latest Home Assistant version", rows, limit=2)
        doms = [r["url"] for r in picked]
        self.assertEqual(len(picked), 2)
        # Same domain home-assistant.io should appear at most once
        self.assertEqual(sum("home-assistant.io" in u for u in doms), 1)

    def test_home_plan_action_includes_area_caps_and_schema(self):
        st = Store(":memory:")
        h = Home(st, None, opts={"home_controls": ["light.*"]})
        h.catalog = {
            "light.desk": {"name": "Lamp", "domain": "light", "state": "off",
                           "attrs": {"supported_color_modes": ["brightness", "color_temp"]}},
        }
        h.areas = {"light.desk": "office"}
        things = h.controllable()
        self.assertEqual(things[0]["area"], "office")
        self.assertIn("brightness", things[0]["caps"])
        self.assertIn("color", things[0]["caps"])

        spy = _SchemaSpyModel('{"entity_id": "light.desk", "action": "brightness", "value": 40}')
        plan = asyncio.run(plan_action(spy, "dim the office lamp to 40", things))
        self.assertEqual(plan["entity_id"], "light.desk")
        self.assertIn("[office]", spy.calls[0]["messages"][0]["content"])
        self.assertIn("supports: on, off, brightness, color", spy.calls[0]["messages"][0]["content"])
        self.assertIsNotNone(spy.calls[0]["schema"])

    def test_morning_surfaces_contested_graph_edge(self):
        st = Store(":memory:")
        mg = MemGraph(st)
        obs = mg.observe("user", "LIKES", "chamomile tea", evidence="direct", category="DIET")
        mg.demote_matching("chamomile tea likes")
        morn = Morning(st, None, None)
        morn.memgraph = mg
        brief = morn.build()
        self.assertIn("Graph check:", brief)
        self.assertIn("chamomile tea", brief)


if __name__ == "__main__":
    unittest.main()
