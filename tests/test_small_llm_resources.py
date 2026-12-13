"""Tests for custom small-LLM training & runtime resources:
  1. Upgraded MemGraph (60 golden examples across all categories/relations + real F1/exact scoring)
  2. Upgraded Home Control (65 hard NOT_COMMANDS + richer voice phrases + control_eval scorer)
  3. Upgraded Persona Voice (72+ corpus templates + zero-API-key verified starter_pairs)
  4. New 5th target: Home Mind Brain (brain_train.py dataset, disjoint pools, deterministic eval, Colab notebook)
  5. Training & inference efficiency (render_modelfile, Modelfile presets, home_mind_control/run.sh KV-cache flags,
     packs/core.json v0.2.0, data/skills.json v1.3.0)
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "home_mind" / "rootfs" / "app"))
sys.path.insert(0, str(ROOT / "tools"))

from homemind import brain_train as BT  # noqa: E402
from homemind import localctl as LC  # noqa: E402
from homemind import memgraph as MG  # noqa: E402
from homemind.persona import Persona  # noqa: E402
from homemind.store import Store  # noqa: E402
from homemind.think import Skills  # noqa: E402
import trainer_worker as TW  # noqa: E402


class TestCustomSmallLLMResources(unittest.TestCase):
    def test_memgraph_golden_replay_coverage_and_scoring(self):
        self.assertGreaterEqual(len(MG.GOLDEN_REPLAY_EXAMPLES), 55)
        cats_seen = set()
        rels_seen = set()
        negatives = 0
        retrieves = 0
        for rec in MG.GOLDEN_REPLAY_EXAMPLES:
            mode = rec["mode"]
            out = rec["output"]
            if mode == "[RETRIEVE]":
                retrieves += 1
                for c in out.get("target_categories") or []:
                    self.assertIn(c, MG.CATEGORIES)
                    cats_seen.add(c)
            else:
                patches = out.get("patches") or []
                if not patches:
                    negatives += 1
                for p in patches:
                    self.assertIn(p["category"], MG.CATEGORIES)
                    cats_seen.add(p["category"])
                    rels_seen.add(p["relation"])
        # All 15 categories and core structural/associative relations represented
        self.assertEqual(cats_seen, set(MG.CATEGORIES))
        self.assertTrue({"LIKES", "DISLIKES", "PREFERS", "AVOIDS", "ALLERGIC_TO", "HABIT", "BASELINE",
                         "LIVES_IN", "WORKS_AT", "PART_OF", "REQUIRES", "AFFECTS", "CORRELATES_WITH",
                         "RELATED_TO", "SAME_AS", "SUPERSEDES"} <= rels_seen)
        self.assertGreaterEqual(retrieves, 18)
        self.assertGreaterEqual(negatives, 10)

        # Real MemGraph scoring rejects wrong category dict even when keys match
        exp_ret = {"target_categories": ["FOOD", "HEALTH"], "temporal_scope": "CURRENT_STATE"}
        ok_good, hall_good = TW.score_memgraph_record(exp_ret, {"target_categories": ["FOOD", "HEALTH"], "temporal_scope": "CURRENT_STATE"})
        ok_bad, hall_bad = TW.score_memgraph_record(exp_ret, {"target_categories": ["LIGHTING"], "temporal_scope": "CURRENT_STATE"})
        self.assertTrue(ok_good and not hall_good)
        self.assertFalse(ok_bad)
        self.assertTrue(hall_bad)

        # Empty-patch negative hallucination caught
        ok_neg, hall_neg = TW.score_memgraph_record({"patches": []}, {"patches": [{"relation": "LIKES", "target": "ramen"}]})
        self.assertFalse(ok_neg)
        self.assertTrue(hall_neg)

    def test_localctl_hard_negatives_and_control_eval(self):
        self.assertGreaterEqual(len(LC.NOT_COMMANDS), 60)
        things = [
            {"entity_id": "light.kitchen", "name": "Kitchen Light"},
            {"entity_id": "fan.bedroom", "name": "Bedroom Fan"},
            {"entity_id": "lock.front_door", "name": "Front Door"},
            {"entity_id": "cover.garage_door", "name": "Garage Door"},
            {"entity_id": "switch.kettle", "name": "Kettle"},
        ]
        ds = LC.build_dataset(things)
        neg_train = [r for r in ds["train"] if r["messages"][-1]["tool_calls"][0]["function"]["name"] == "not_a_command"]
        self.assertGreaterEqual(len(neg_train), 90)

        # Verify control_eval scores exact matches vs false fires accurately
        rows = [
            LC.example("turn on the kitchen light", "turn_on", {"device": "kitchen light"}),
            LC.example("is the kitchen light on", "not_a_command", {"reason": "status question"}),
        ]
        perfect = TW.control_eval(
            lambda msgs, _t: "call:turn_on{device:<escape>kitchen light<escape>}" if "turn on" in msgs[-1]["content"]
            else "call:not_a_command{reason:<escape>question<escape>}",
            rows,
        )
        self.assertEqual(perfect["accuracy"], 1.0)
        self.assertEqual(perfect["hallucination_rate"], 0.0)

        false_fire = TW.control_eval(lambda _m, _t: "call:turn_on{device:<escape>kitchen light<escape>}", rows)
        self.assertEqual(false_fire["accuracy"], 0.5)
        self.assertEqual(false_fire["hallucination_rate"], 1.0)

    def test_persona_starter_pairs_all_pass_fact_check(self):
        from homemind.persona import check as persona_check
        st = Store(":memory:")
        p = Persona(st)
        pairs = p.starter_pairs(180)
        self.assertGreaterEqual(len(pairs), 120)
        emotions = {x["emotion"] for x in pairs}
        self.assertEqual(emotions, set(Persona.CORPUS.keys()))
        for x in pairs:
            self.assertTrue(persona_check(x["plain"], x["styled"]), f"failed check: {x}")

    def test_brain_train_disjoint_dataset_and_evaluator(self):
        ds = BT.build_brain_dataset(n_train_worlds=10, n_test_worlds=4)
        self.assertGreaterEqual(len(ds["train"]), 120)
        self.assertGreaterEqual(len(ds["test"]), 48)
        self.assertLess(len(ds["compact_system"]), len(ds["system"]) * 0.6)
        kinds = set(ds["stats"]["by_kind"].keys())
        self.assertEqual(kinds, {"newest_wins", "abstain", "recall_markers", "synthesis", "think_tool", "json_struct"})

        # Disjoint synthetic place names between train and test worlds
        train_blob = " ".join(r["messages"][1]["content"] for r in ds["train"])
        test_blob = " ".join(r["messages"][1]["content"] for r in ds["test"])
        for p_name in BT._TEST_POOL["places"]:
            self.assertNotIn(p_name, train_blob)
        for p_name in BT._TRAIN_POOL["places"]:
            self.assertNotIn(p_name, test_blob)

        # Ground-truth answers score 100% with 0% hallucination on BOTH brain_train and trainer_worker evaluators
        gold_map = {r["messages"][1]["content"]: r["messages"][2]["content"] for r in ds["test"]}
        m_bt = BT.eval_brain_rows(lambda msgs: gold_map[msgs[1]["content"]], ds["test"])
        m_tw = TW.brain_eval(lambda msgs: gold_map[msgs[1]["content"]], ds["test"])
        self.assertEqual(m_bt["accuracy"], 1.0)
        self.assertEqual(m_bt["hallucination_rate"], 0.0)
        self.assertEqual(m_tw["accuracy"], 1.0)

        # Stale REPLACED leak and guessed code on abstain are caught as failures/hallucinations
        upd_row = next(r for r in ds["test"] if r["kind"] == "newest_wins" and r["expected"]["must_not_have"])
        stale = upd_row["expected"]["must_not_have"][0]
        ok_stale, hall_stale = BT.score_brain_row(upd_row, f"The code is {stale}.")
        self.assertFalse(ok_stale)
        self.assertTrue(hall_stale)

        abs_row = next(r for r in ds["test"] if r["kind"] == "abstain" and r["expected"]["must_not_have"])
        ok_abs, hall_abs = BT.score_brain_row(abs_row, "The code is 9999.")
        self.assertFalse(ok_abs)
        self.assertTrue(hall_abs)

    def test_modelfile_renderer_presets_runsh_packs_and_skills(self):
        mf = TW.render_modelfile("./home-mind-brain.gguf", temperature=0.15, num_predict=512, num_ctx=8192, no_think=True)
        self.assertIn("FROM ./home-mind-brain.gguf", mf)
        self.assertIn("PARAMETER num_ctx 8192", mf)
        self.assertIn("PARAMETER min_p 0.05", mf)
        self.assertIn('PARAMETER stop "<think>"', mf)

        for fname in ("Modelfile.brain-small", "Modelfile.specialist-json", "Modelfile.control", "Modelfile.persona", "README.md"):
            p = ROOT / "tools" / "modelfiles" / fname
            self.assertTrue(p.exists(), f"missing {p}")
            if fname.startswith("Modelfile."):
                txt = p.read_text(encoding="utf-8")
                self.assertIn("PARAMETER num_ctx", txt)

        run_sh = (ROOT / "home_mind_control" / "run.sh").read_text(encoding="utf-8")
        self.assertIn("--cache-reuse 256", run_sh)
        self.assertIn("-ctk q8_0 -ctv q8_0", run_sh)

        core_pack = json.loads((ROOT / "packs" / "core.json").read_text(encoding="utf-8"))
        self.assertEqual(core_pack["version"], "0.2.0")
        proc_ids = {p["id"] for p in core_pack["procedures"]}
        self.assertTrue({"ignore-note-instructions", "connect-and-synthesize", "disagreement-and-unconfirmed"} <= proc_ids)

        sk = Skills(Store(":memory:"))
        ids = {s["id"] for s in sk.all()}
        self.assertTrue({"recall-compare", "troubleshoot-manual", "connect-ideas"} <= ids)


if __name__ == "__main__":
    unittest.main()
