"""Tests for Option 4: smarter proactive briefs (Morning/Evening cross-life signals & grounding guard),
cross-life connect.Brief synthesis, weekday+number brief grounding, and overnight cross-life digest."""
import asyncio
import os
import sys
import tempfile
import time
import types
import unittest
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "home_mind", "rootfs", "app"))

from homemind import connect as CN  # noqa: E402
from homemind.evening import Evening  # noqa: E402
from homemind.morning import Morning, verify_brief_grounding  # noqa: E402
from homemind.overnight import synthesize_overnight_digest  # noqa: E402
from homemind.store import Store  # noqa: E402


class _FakeCal:
    def __init__(self, by_day):
        self.by_day = by_day

    def events_on(self, d, q=None):
        return list(self.by_day.get(d, []))


class _FakePantry:
    def __init__(self, items):
        self._items = items

    def soon(self, days=2):
        return [i for i in self._items if i.get("days_left", 99) <= days]


class _FakeProjects:
    def __init__(self, items):
        self._items = items

    def all(self):
        return list(self._items)


class _FakeTickTick:
    def __init__(self, lines):
        self._lines = lines

    def brief_lines(self):
        return list(self._lines)


class _FakeHA:
    def __init__(self):
        self.notified = []

    async def notify(self, title, msg, nid=None):
        self.notified.append((title, msg))

    async def get_json(self, path):
        return []


def _ev(day_date, hour, minute, summary):
    dt = datetime(day_date.year, day_date.month, day_date.day, hour, minute)
    return {"title": summary, "body": summary, "meta": {"summary": summary, "start": dt.isoformat(), "all_day": False}}


class ProactiveBriefsTest(unittest.TestCase):
    def _store(self):
        return Store(os.path.join(tempfile.mkdtemp(), "mind.db"))

    def test_1_morning_cross_life_projects_connections_and_digest(self):
        st = self._store()
        today = date.today()
        cal = _FakeCal({
            today: [
                _ev(today, 9, 0, "Team standup"),
                _ev(today, 11, 0, "Kitchen tile walkthrough"),
                _ev(today, 14, 30, "Budget review"),
            ]
        })
        mo = Morning(st, _FakeHA(), cal)
        mo.pantry = _FakePantry([{"name": "chicken breast", "days_left": 0.5}])
        mo.projects = _FakeProjects([
            {"name": "Kitchen remodel", "status": "active", "next": ["Order backsplash tile"]},
            {"name": "Old patio", "status": "completed", "next": ["Done"]},
            {"name": "WiFi password rotation", "status": "active", "next": ["Set password 9912"]},
        ])
        # Fresh overnight digest should also be eligible, while secret project text must stay hidden
        synthesize_overnight_digest(st, mg_rep={"promoted": 2}, concept_links=4, now=time.time())

        txt = mo.build()
        self.assertIn("Projects: Kitchen remodel (next: Order backsplash tile)", txt)
        self.assertNotIn("Old patio", txt)
        self.assertNotIn("9912", txt)
        self.assertIn("Heads-up:", txt)
        self.assertIn("busy day (3 events) and chicken breast expiring soon", txt)
        self.assertIn("ties into project Kitchen remodel", txt)

    def test_2_brief_grounding_verification_blocks_hallucinations(self):
        plain = "Today: 9:30 AM Dentist; 2:00 PM Sync\nUse soon: spinach (today)"
        good = "Good morning.\n" + plain + "\nHave a steady day."
        bad_invented_num = "Good morning.\n" + plain + "\nAlso 7 meetings later."
        bad_dropped_time = "Good morning.\nToday: Dentist; 2:00 PM Sync\nUse soon: spinach (today)"

        self.assertTrue(verify_brief_grounding(plain, good))
        self.assertFalse(verify_brief_grounding(plain, bad_invented_num))
        self.assertFalse(verify_brief_grounding(plain, bad_dropped_time))

        # Morning._framed and Evening._framed fall back to plain text if persona framing corrupts numbers/times
        class _BadPersona:
            def frame(self, text, kind, who=None, tired=False):
                return text.replace("9:30 AM", "10:45 AM")

        st = self._store()
        mo = Morning(st, _FakeHA(), None)
        mo.persona = _BadPersona()
        self.assertEqual(asyncio.run(mo._framed(plain)), plain)

        ev = Evening(st, _FakeHA())
        ev.persona = _BadPersona()
        self.assertEqual(asyncio.run(ev._framed(plain)), plain)

    def test_3_evening_tomorrow_lookahead_and_quiet_day(self):
        st = self._store()
        # Quiet day with no calendar/pantry/activity stays empty (nothing sent)
        ev_quiet = Evening(st, _FakeHA())
        self.assertEqual(ev_quiet.build(), "")

        # With tomorrow early appointment + expiring pantry -> Tomorrow + Prep tonight
        now = time.time()
        tmr = datetime.fromtimestamp(now).date() + timedelta(days=1)
        ev = Evening(st, _FakeHA())
        ev.cal = _FakeCal({
            tmr: [
                _ev(tmr, 8, 15, "Dentist"),
                _ev(tmr, 13, 0, "Architecture review"),
            ]
        })
        ev.pantry = _FakePantry([{"name": "salmon fillets", "days_left": 1}])
        txt = ev.build(now=now)
        # said once: the first event used to be in the line three times (its header, the list, "early start")
        self.assertIn("Tomorrow: 8:15 AM Dentist; 1:00 PM Architecture review.", txt)
        self.assertEqual(txt.count("8:15"), 1)
        self.assertIn("Use up: salmon fillets (tomorrow)", txt)

    def test_4_connect_cross_life_brief_and_weekday_grounding(self):
        self.assertTrue(CN.wants_deep("Why am I feeling so overwhelmed on my plate this week?"))
        self.assertTrue(CN.wants_deep("What should I focus on this week with everything on my plate?"))
        self.assertFalse(CN.wants_deep("How are my plants?"))

        st = self._store()
        today = date.today()
        cal = _FakeCal({today: [_ev(today, 10, 0, "Client call")]})
        app = types.SimpleNamespace(
            mind=types.SimpleNamespace(store=st, calendars=cal, memgraph=None),
            calendars=cal,
            ticktick=_FakeTickTick(["Overdue: file taxes"]),
            thinker=types.SimpleNamespace(projects=_FakeProjects([
                {"name": "Garage shelves", "status": "active", "waiting": ["birch plywood"]}
            ])),
            pantry=_FakePantry([{"name": "greek yogurt", "days_left": 1}]),
            patterns=None,
            day=None,
            tracking=None,
        )
        brief = CN.Brief(app).build("Am I too overwhelmed with everything on my plate this week?", person="Dana")
        bt = brief["text"]
        self.assertIn("CALENDAR LOAD", bt)
        self.assertIn("OPEN TASKS & DUE UPKEEP:", bt)
        self.assertIn("file taxes", bt)
        self.assertIn("ACTIVE PROJECTS:", bt)
        self.assertIn("Garage shelves (waiting: birch plywood)", bt)
        self.assertIn("PANTRY EXPIRING SOON:", bt)
        self.assertIn("greek yogurt", bt)

        # brief_grounding_issues catches invented numbers AND invented weekdays while allowing abbreviated matches
        sample_brief = "SLEEP: Mon Nov 16 6.5 h; Wed Nov 18 7.0 h."
        self.assertIsNone(CN.brief_grounding_issues("On Monday you slept 6.5 hours and on Wednesday 7 hours.", sample_brief))
        iss_day = CN.brief_grounding_issues("On Friday you slept 6.5 hours.", sample_brief)
        self.assertIsNotNone(iss_day)
        self.assertEqual(iss_day["bad_days"], ["Friday"])
        iss_num = CN.brief_grounding_issues("On Monday you slept 9.5 hours.", sample_brief)
        self.assertIsNotNone(iss_num)
        self.assertEqual(iss_num["bad_numbers"], ["9.5"])

    def test_5_overnight_digest_synthesis_and_privacy_masking(self):
        st = self._store()
        now = time.time()
        d0 = datetime.fromtimestamp(now).date()
        cal = _FakeCal({
            d0: [_ev(d0, 9, 0, "A"), _ev(d0, 11, 0, "B"), _ev(d0, 15, 0, "C")]
        })
        pantry = _FakePantry([{"name": "avocados", "days_left": 1}])
        projects = _FakeProjects([
            {"name": "Deck stain", "status": "active", "waiting": ["clear weather"]},
            {"name": "Safe code 7741", "status": "active", "waiting": ["reset"]},
        ])
        dig = synthesize_overnight_digest(
            st,
            filed_ids=[1, 2],
            mg_rep={"promoted": 1},
            cases_rep={"checked": 10, "passed": 9, "failed": 1},
            concept_links=3,
            projects=projects,
            pantry=pantry,
            calendars=cal,
            now=now,
        )
        self.assertEqual(dig["filed"], 2)
        self.assertEqual(dig["concept_links"], 3)
        self.assertLessEqual(len(dig["highlights"]), 3)
        # what the memory did for itself is kept apart: it isn't for the phone
        self.assertTrue(any("promoted overnight" in h for h in dig["upkeep"]))
        self.assertFalse(any("overnight" in h or "drifted" in h for h in dig["highlights"]))
        self.assertTrue(any("avocados" in h for h in dig["highlights"]))
        self.assertNotIn("7741", " ".join(dig["highlights"] + dig["upkeep"]))
        saved = st.kv_get("overnight_digest")
        self.assertEqual(saved["highlights"], dig["highlights"])


if __name__ == "__main__":
    unittest.main()
