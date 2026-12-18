"""Unit tests for agentic/voice small-LLM hardening, PII-safe bad-answer inspector,
and the live small-LLM benchmark harness (tools/live_eval.py)."""
import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "home_mind", "rootfs", "app"))

from homemind import mind as M  # noqa: E402
from homemind import persona as P  # noqa: E402
from homemind import talk as TK  # noqa: E402
from homemind import think as TH  # noqa: E402
from homemind import toolloop as TL  # noqa: E402
from homemind import voice as V  # noqa: E402


def _load_live_eval():
    spec = importlib.util.spec_from_file_location("live_eval", os.path.join(ROOT, "tools", "live_eval.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _ScriptModel:
    type = "ollama"
    cfg = {"model": "qwen3:4b"}

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def chat(self, system, messages, **kw):
        self.calls.append((system, messages, kw))
        txt = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return {"text": txt, "ms": 3, "tokens": 8}


class _Mods:
    def __init__(self, **ms):
        self.models = ms

    def get(self, name):
        return self.models[name]

    def names(self):
        return list(self.models)


class AgenticVoiceEvalTest(unittest.TestCase):
    def test_1_think_parse_check_and_run_model_hardening(self):
        # CONNECT stripped after ANSWER and unwrapped when nested
        kind, arg, _ = TH.parse_step("ANSWER: Both projects use plywood.\nCONNECT: garage | lighting")
        self.assertEqual((kind, arg), ("ANSWER", "Both projects use plywood."))
        kind2, arg2, _ = TH.parse_step("RECALL: CONNECT: sleep | coffee")
        self.assertEqual((kind2, arg2), ("CONNECT", "sleep | coffee"))

        # Parenthesized small-LLM calls and trailing '= guess' on CALC
        self.assertEqual(TH.parse_step("CALC(24 * 3 = 72)")[:2], ("CALC", "24 * 3"))
        self.assertEqual(TH.parse_step("CALC: 18 * 4 = 72")[:2], ("CALC", "18 * 4"))
        self.assertEqual(TH.parse_step('CONVERT("350 F to C")')[:2], ("CONVERT", "350 F to C"))

        # check_answer catches protocol leaks and mid-sentence cutoffs
        self.assertIsNotNone(TH.check_answer("Explain solar panels", "RESULT: Solar panels convert light.", "text", [], []))
        self.assertIsNotNone(TH.check_answer(
            "Explain solar panels",
            "Solar panels convert sunlight into direct current electricity using photovoltaic cells and",
            "text", [], [],
        ))

        # run_model calibrates temperature/max_tokens and exits cleanly on step-0 empty reply
        blank = _ScriptModel(["   "])
        d = tempfile.mkdtemp()
        m = M.Mind(d, _Mods(local=blank))
        th = TH.Thinker(m, opts={"think_model": "local"})
        run_blank = asyncio.run(th.run_model("local", "What is 17 * 23?", None, voice=True))
        self.assertEqual(run_blank["problem"], "empty reply")
        self.assertTrue(run_blank.get("error"))
        self.assertEqual(blank.calls[0][2]["max_tokens"], 220)
        self.assertAlmostEqual(blank.calls[0][2]["temperature"], 0.1)

        # Direct skill (no tools) uses 0.35 temperature
        direct_m = _ScriptModel(["Quiet dawn breaks soft\nCool breeze drifts over tall pines\nMorning wakes the house"])
        m2 = M.Mind(tempfile.mkdtemp(), _Mods(local=direct_m))
        th2 = TH.Thinker(m2, opts={"think_model": "local"})
        no_tool_skill = {"id": "haiku", "title": "Haiku", "steps": ["Write 3 lines."], "tools": [], "check": "text"}
        run_dir = asyncio.run(th2.run_model("local", "Write a haiku about morning", no_tool_skill))
        self.assertTrue(run_dir["ok"])
        self.assertAlmostEqual(direct_m.calls[0][2]["temperature"], 0.35)

    def test_2_toolloop_duplicate_guard_and_deadline(self):
        class _DupClaude:
            type, name, cfg = "anthropic", "claude", {"api_key": "k"}

            def __init__(self, script, delay=0.0):
                self.script = list(script)
                self.delay = delay
                self.calls = []

            async def messages_tools(self, system, messages, tools, max_tokens=700, tool_choice=None):
                self.calls.append(messages)
                if self.delay:
                    await asyncio.sleep(self.delay)
                return self.script.pop(0)

        class _MCP:
            def __init__(self):
                self.n = 0

            async def call(self, name, a, scope="admin"):
                self.n += 1
                return [{"id": 1, "title": "Shed", "body": "Key is under the blue pot.", "updated": 1}]

        m = M.Mind(tempfile.mkdtemp(), _Mods())
        mcp = _MCP()
        claude = _DupClaude([
            {"content": [{"type": "tool_use", "id": "t1", "name": "recall", "input": {"query": "shed key"}}],
             "stop_reason": "tool_use"},
            {"content": [{"type": "tool_use", "id": "t2", "name": "recall", "input": {"query": "shed key"}}],
             "stop_reason": "tool_use"},
            {"content": [{"type": "text", "text": "It is under the blue pot."}], "stop_reason": "end_turn"},
        ])
        app = types.SimpleNamespace(models=_Mods(claude=claude), mcp=mcp, mind=m, knowledge=None, docs=None)
        tl = TL.ToolLoop(app, model_name="claude")
        res = asyncio.run(tl.answer("Where is the shed key?", "Question"))
        self.assertEqual(res["text"], "It is under the blue pot.")
        # MCP should have been executed only ONCE (duplicate second call skipped!)
        self.assertEqual(mcp.n, 1)

        # Deadline timeout returns None cleanly
        slow = _DupClaude([{"content": [{"type": "text", "text": "Late"}], "stop_reason": "end_turn"}], delay=1.0)
        app2 = types.SimpleNamespace(models=_Mods(claude=slow), mcp=mcp, mind=m, knowledge=None, docs=None)
        tl2 = TL.ToolLoop(app2, model_name="claude")
        self.assertIsNone(asyncio.run(tl2.answer("Where?", "Q", deadline=0.4)))

    def test_3_voice_speakable_newline_streaming_and_talk_fallback(self):
        self.assertEqual(
            V.speakable("## Header\n- Check **the fuse** and `breaker 4` on [this guide](https://example.com)."),
            "Header\nCheck the fuse and breaker 4 on this guide.",
        )

        # SentenceStream flushes newline-delimited lines immediately and strips markdown
        got = []
        ss = V.SentenceStream(got.append)
        ss.feed("- **Step one**: turn off power\n- **Step two**: check breaker")
        self.assertEqual(got, ["Step one: turn off power"])
        ss.flush()
        self.assertEqual(got, ["Step one: turn off power", "Step two: check breaker"])

        # converse emits trailing check-in even when streamed answer had markdown/whitespace cleaned
        class _VoiceApp:
            mind = types.SimpleNamespace(VOICE_SECONDS=8)

            async def answer(self, b, scope="admin"):
                if b.get("on_sentence"):
                    b["on_sentence"]("The bins go out Tuesday.")
                return {"answer": "**The bins go out Tuesday.**  How's your energy today?", "checkin_asked": True}

        async def _collect():
            return [e async for e in V.converse(_VoiceApp(), {"text": "when are bins?"}, ack_seconds=5)]

        evs = asyncio.run(_collect())
        deltas = [e["text"] for e in evs if e["type"] == "delta"]
        self.assertEqual(deltas, ["The bins go out Tuesday.", "How's your energy today?"])

        # Talk.turn provides non-empty fallback answer when upstream returns error + empty answer
        d = tempfile.mkdtemp()
        m = M.Mind(d, _Mods())

        async def _err_answer(b, scope="admin"):
            return {"answer": "", "error": "timeout"}

        tk = TK.Talk(types.SimpleNamespace(mind=m, answer=_err_answer))
        out = asyncio.run(tk.turn("hello", "Dana"))
        self.assertTrue(len(out["answer"]) > 5)
        self.assertEqual(out["error"], "timeout")

    def test_4_pii_safe_bad_answer_inspector_and_feedback_persistence(self):
        d = tempfile.mkdtemp()
        fake = _ScriptModel([
            "The WiFi password is sk-1234567890abcdef1234567890 and email alice@example.com.",
        ])
        m = M.Mind(d, _Mods(fast=fake))
        m.CODE_FROM_NOTES = False
        m.PERSONA = P.Persona(m.store)
        m.store.remember(text="Account backup key is sk-1234567890abcdef1234567890 for alice@example.com.", kind="fact")

        res = asyncio.run(m.ask("What is my account backup key?", "fast", fallback=False, conversation_id="c1"))
        self.assertTrue(res["answer"])
        bundle = m.inspect_answers(limit=5)
        self.assertTrue(bundle["redacted"])
        self.assertEqual(bundle["count"], 1)
        blob = json.dumps(bundle)
        self.assertNotIn("sk-1234567890abcdef1234567890", blob)
        self.assertNotIn("alice@example.com", blob)
        self.assertGreater(bundle["items"][0]["prompt"]["sys_words"], 50)

        # Saying "that's wrong" flags and persists the redacted trace across restarts
        asyncio.run(m.ask("that's wrong", "fast", fallback=False, conversation_id="c1"))
        flagged = m.inspect_answers(limit=5, flagged_only=True)
        self.assertEqual(flagged["count"], 1)
        self.assertTrue(flagged["items"][0]["flagged"])

        # Reload Mind on same directory — flagged redacted trace persists via KV store
        m_reloaded = M.Mind(d, _Mods(fast=fake))
        persisted = m_reloaded.inspect_answers(limit=5, flagged_only=True)
        self.assertEqual(persisted["count"], 1)
        self.assertNotIn("sk-1234567890abcdef1234567890", json.dumps(persisted))

    def test_5_live_eval_harness_and_compare_reports(self):
        le = _load_live_eval()
        rep = asyncio.run(le.run_eval(le._MockModel()))
        self.assertEqual(rep["passed"], rep["total"])
        self.assertEqual(rep["total"], 16)
        self.assertEqual(set(rep["categories"]), {"lookup", "recency", "abstain", "advice", "open_ended", "think", "injection"})

        # Compare reports detects improvements and regressions
        d = tempfile.mkdtemp()
        p_a = os.path.join(d, "a.json")
        p_b = os.path.join(d, "b.json")
        rep_a = json.loads(json.dumps(rep))
        rep_a["model"] = "base-4b"
        rep_a["results"][0]["passed"] = False
        rep_a["passed"] -= 1
        rep_a["score"] = round(rep_a["passed"] / rep_a["total"], 3)
        rep_a["categories"]["lookup"]["passed"] -= 1
        with open(p_a, "w", encoding="utf-8") as f:
            json.dump(rep_a, f)
        rep_b = json.loads(json.dumps(rep))
        rep_b["model"] = "home-mind-brain"
        with open(p_b, "w", encoding="utf-8") as f:
            json.dump(rep_b, f)
        diff_txt = le.compare_reports(p_a, p_b)
        self.assertIn("IMPROVED", diff_txt)
        self.assertIn("delta +1", diff_txt)


if __name__ == "__main__":
    unittest.main()
