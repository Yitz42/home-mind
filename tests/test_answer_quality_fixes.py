"""Tests for live small-LLM answer-quality fixes (prompt cleanliness, routing, context order,
sampling/thinking guards, answer_quality_issue retry/escalation, and conversational lead-in / followup)."""
import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))

from homemind import mind as M  # noqa: E402
from homemind import models as MOD  # noqa: E402
from homemind import persona as P  # noqa: E402


class _FakeAdapter:
    def __init__(self, replies, adapter_type="fake"):
        self.type = adapter_type
        self.cfg = {"model": "qwen3:4b"}
        self._replies = list(replies)
        self.sent = []

    async def chat(self, system, messages, **kw):
        self.sent.append((system, messages, kw))
        text = self._replies.pop(0) if len(self._replies) > 1 else self._replies[0]
        return {"text": text, "ms": 5, "tokens": 12}


class _Models:
    def __init__(self, **ms):
        self.models = ms

    def get(self, name):
        return self.models[name]

    def names(self):
        return list(self.models)


class AnswerQualityFixesTest(unittest.TestCase):
    def _make_mind(self, adapter, with_persona=True, **extra_adapters):
        d = tempfile.mkdtemp()
        mods = {"fast": adapter, **extra_adapters}
        m = M.Mind(d, _Models(**mods))
        if with_persona:
            m.PERSONA = P.Persona(m.store)
        m.store.remember(text="Passport is in the blue fireproof safe in the closet.", kind="fact")
        m.store.remember(text="Kosk locker code is 4417.", kind="fact")
        m.store.remember(text="Trash goes out Thursday night.", kind="fact")
        m.situation = lambda viewer=None: (
            "SITUATION (right now):\n- It's 4:15 PM\n- Next: Dentist tomorrow at 9:00 AM"
        )
        return m

    def test_1_general_prompt_clean_and_compact(self):
        fake = _FakeAdapter(["Canberra is the capital of Australia."])
        m = self._make_mind(fake, with_persona=True)
        asyncio.run(m.ask("Why is Sydney the capital of Australia?", "fast", fallback=False))
        sys_msg, msgs, _ = fake.sent[-1]
        user_msg = msgs[-1]["content"]

        self.assertIn("Speak as Jeeves", sys_msg)
        self.assertIn("GENERAL QUESTION", sys_msg)
        self.assertLess(len(sys_msg.split()), 320, f"general open-ended prompt too bloated: {len(sys_msg.split())} words")
        self.assertNotIn("dated memory notes", sys_msg)
        self.assertNotIn("take facts only from the notes", sys_msg)
        self.assertNotIn("passport", sys_msg.lower())
        self.assertNotIn("MEMORY:", user_msg)
        self.assertNotIn("REFERENCE", user_msg)      # nothing to look up: no heading over an empty shelf (0.88.0)
        self.assertNotIn("notes below are about other things", user_msg)
        self.assertNotIn(M.LOW_MATCH, user_msg)

        # Crisp factual general question is even tighter (<270 words vs ~670 before)
        asyncio.run(m.ask("What is the capital of Australia?", "fast", fallback=False))
        sys_fact = fake.sent[-1][0]
        self.assertIn("Speak as Jeeves", sys_fact)
        self.assertLess(len(sys_fact.split()), 270, f"general factual prompt too bloated: {len(sys_fact.split())} words")

        # Persona shots trimmed to 3 concise examples (dropped passport/wifi/trash/furnace/door collisions)
        shots = m.PERSONA.shots_text()
        self.assertEqual(shots.count("Q: "), 3)
        self.assertNotIn("passport", shots.lower())
        self.assertNotIn("wifi", shots.lower())
        self.assertNotIn("furnace", shots.lower())

    def test_2_personal_advice_and_open_ended_routing(self):
        fake = _FakeAdapter(["Dense sourdough usually comes from underproofing, weak starter, or low hydration."])
        m = self._make_mind(fake, with_persona=True)

        # Personal-phrased troubleshooting/advice question rescues to general + open-ended
        asyncio.run(m.ask("Why did my sourdough bread come out dense?", "fast", fallback=False))
        sys_msg, msgs, _ = fake.sent[-1]
        user_msg = msgs[-1]["content"]
        self.assertIn("GENERAL QUESTION", sys_msg)
        self.assertIn(M.OPEN_ENDED_SYSTEM, sys_msg)
        self.assertNotIn(M.MISSING_SYSTEM.strip(), sys_msg)
        self.assertNotIn(M.LOW_MATCH, user_msg)

        # Broad open-ended queries no longer forced into ONE SHORT SENTENCE
        for q in (
            "Compare heat pumps vs gas furnaces",
            "Tell me about the history of Rome",
            "What is the best way to sharpen a kitchen knife?",
            "What should I know before buying an espresso machine?",
        ):
            self.assertTrue(M.OPEN_ENDED_Q.search(q), f"expected OPEN_ENDED_Q match for: {q}")

        # Personal fact queries MUST remain strictly grounded (never general)
        for q in (
            "What is my locker code?",
            "Where is my passport?",
            "Why did my doctor prescribe this medication?",
            "When is my dentist appointment?",
            "What happened to my car keys?",
        ):
            self.assertFalse(M.general_question(q, M.LOW_MATCH), f"must NOT route as general: {q}")

    def test_3_context_order_notes_first_on_direct_lookup(self):
        fake = _FakeAdapter(["Your passport is in the blue fireproof safe in the closet."])
        m = self._make_mind(fake, with_persona=True)

        asyncio.run(m.ask("Where is my passport?", "fast", fallback=False))
        user_msg = fake.sent[-1][1][-1]["content"]
        idx_note = user_msg.lower().find("fireproof safe")
        idx_sit = user_msg.find("SITUATION (right now):")
        self.assertGreater(idx_note, -1)
        self.assertGreater(idx_sit, -1)
        self.assertLess(idx_note, idx_sit, "primary matching note should precede SITUATION on direct fact lookups")

        # Ambient schedule/today question keeps SITUATION before notes
        asyncio.run(m.ask("What's on my schedule today?", "fast", fallback=False))
        user_sched = fake.sent[-1][1][-1]["content"]
        idx_sit2 = user_sched.find("SITUATION (right now):")
        idx_mem2 = user_sched.find("Dentist tomorrow")
        self.assertGreater(idx_sit2, -1)
        self.assertLess(idx_sit2, idx_mem2)

    def test_4_models_sampling_and_qwen3_thinking_suppression(self):
        o = MOD.Model({"name": "q3", "type": "ollama", "url": "http://127.0.0.1:11434", "model": "qwen3:4b"}, None)
        opts = o._ollama_options(max_tokens=400, temperature=0.25)
        self.assertEqual(opts["num_predict"], 400)
        self.assertEqual(opts["num_ctx"], 8192)
        self.assertAlmostEqual(opts["top_p"], 0.9)
        self.assertAlmostEqual(opts["min_p"], 0.05)
        self.assertAlmostEqual(opts["repeat_penalty"], 1.05)

        opts_det = o._ollama_options(max_tokens=200, temperature=0)
        self.assertNotIn("top_p", opts_det)
        self.assertAlmostEqual(opts_det["repeat_penalty"], 1.02)

        o_custom = MOD.Model({"name": "q3c", "type": "ollama", "url": "http://127.0.0.1:11434", "model": "qwen3:4b",
                              "num_ctx": 16384, "top_p": 0.85, "repeat_penalty": 1.1, "num_gpu": 99}, None)
        c_opts = o_custom._ollama_options(max_tokens=300, temperature=0.3)
        self.assertEqual(c_opts["num_ctx"], 16384)
        self.assertAlmostEqual(c_opts["top_p"], 0.85)
        self.assertAlmostEqual(c_opts["repeat_penalty"], 1.1)
        self.assertEqual(c_opts["num_gpu"], 99)

        # OpenAI-compatible body disables thinking automatically on Qwen3/DeepSeek-R1 while leaving empty model alone
        oa_qwen = MOD.Model({"name": "oaq", "type": "openai", "url": "http://127.0.0.1:8080", "model": "qwen3:4b"}, None)
        body_q = oa_qwen._openai_body({"model": "qwen3:4b", "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(body_q.get("chat_template_kwargs"), {"enable_thinking": False})

        oa_bare = MOD.Model({"name": "oab", "type": "openai", "url": "http://127.0.0.1:8080", "model": ""}, None)
        body_b = oa_bare._openai_body({"model": "", "messages": [{"role": "user", "content": "hi"}]})
        self.assertNotIn("chat_template_kwargs", body_b)

        oa_think = MOD.Model({"name": "oat", "type": "openai", "url": "http://127.0.0.1:8080",
                              "model": "qwen3:4b", "think": True}, None)
        body_t = oa_think._openai_body({"model": "qwen3:4b", "messages": [{"role": "user", "content": "hi"}]})
        self.assertNotIn("chat_template_kwargs", body_t)

        # Mind._ask passes calibrated temperature & expanded max_tokens for typed open-ended on real adapters
        real_like = _FakeAdapter(["Heat pumps move heat efficiently; gas furnaces burn fuel."], adapter_type="ollama")
        m = self._make_mind(real_like, with_persona=True)
        asyncio.run(m.ask("Compare heat pumps vs gas furnaces", "fast", fallback=False))
        _, _, kw = real_like.sent[-1]
        self.assertEqual(kw.get("max_tokens"), 1000)
        self.assertAlmostEqual(kw.get("temperature"), 0.35)

    def test_5_answer_quality_issue_and_retry_escalation(self):
        hits = [{"id": 1, "title": "Passport", "body": "Passport is in the blue fireproof safe."}]
        self.assertIsNotNone(M.answer_quality_issue("MEMORY:\n- Passport is in the safe.", "Where is my passport?", hits))
        self.assertIsNotNone(M.answer_quality_issue("It's in your notes.", "Where is my passport?", hits))
        self.assertIsNotNone(M.answer_quality_issue("Where is my passport?", "Where is my passport?", hits))
        self.assertIsNotNone(M.answer_quality_issue(
            "Heat pumps transfer heat from the outside air into the house and",
            "How do heat pumps work?", [], general=True, open_ended=True))
        self.assertIsNone(M.answer_quality_issue("It's in the blue fireproof safe in the closet.", "Where is my passport?", hits))
        self.assertIsNone(M.answer_quality_issue("I don't know.", "Where is my passport?", hits))

        # Single corrective retry fixes a vague deflection in place
        flaky = _FakeAdapter([
            "It's in your notes.",
            "Your passport is in the blue fireproof safe in the closet.",
        ])
        m = self._make_mind(flaky, with_persona=True)
        res = asyncio.run(m.ask("Where is my passport?", "fast", fallback=False))
        self.assertIn("fireproof safe", res["answer"])
        self.assertEqual(len(flaky.sent), 2)

        # Escalation to warm fallback when local model hits quality issue
        local = _FakeAdapter(["It's in your notes."])
        big = _FakeAdapter(["Your passport is in the blue fireproof safe in the closet."])
        m2 = self._make_mind(local, with_persona=True, big=big)
        m2.route_lists = lambda: (["fast"], ["big"], None)
        m2.routed = lambda q, h=None, v=False: (["fast", "big"], {"route": "fast", "private": False})
        res2 = asyncio.run(m2.ask("Where is my passport?", "auto", fallback=True))
        self.assertIn("fireproof safe", res2["answer"])
        self.assertEqual(res2["model"], "big")

    def test_6_conv_leadin_and_elaboration_followup(self):
        fake = _FakeAdapter(["Your passport is in the blue fireproof safe in the closet."])
        m = self._make_mind(fake, with_persona=True)
        hits = m.store.recall("Hey Jeeves, can you remind me where my passport is?", limit=5, touch=False)
        self.assertFalse(M.weak_match(m.store, "Hey Jeeves, can you remind me where my passport is?", hits))

        prev_q = "Compare heat pumps vs gas furnaces"
        prev_a = "Heat pumps move heat; gas furnaces burn fuel."
        rewritten = M.followup("Tell me more", prev_q, m.store, prev_a)
        self.assertIn(prev_q, rewritten)
        rewritten2 = M.followup("Elaborate?", prev_q, m.store, prev_a)
        self.assertIn(prev_q, rewritten2)


if __name__ == "__main__":
    unittest.main()
