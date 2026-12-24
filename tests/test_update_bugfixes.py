"""Regression tests for bugs found auditing updates 0.76.0-0.88.0. Exits 1 on a failure.

  python tests/test_update_bugfixes.py
"""
import asyncio
import os
import sys
import tempfile
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import daysheet, heat, home as H, housestate, mind as M, models as MD, ownfacts, projects, wakealarm  # noqa: E402
from homemind.speakers import VIEWER  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got}"))
    if not ok:
        FAILS.append(name)


# ---- 1. mind._record_turn stale src/raw & follow_src NOTHING cleanup ----------------------------------------------
class FakeModel:
    type, cfg = "fake", {}

    def __init__(self):
        self.sent, self.reply = [], "ok"

    async def chat(self, system, messages, max_tokens=800, temperature=0.2, **k):
        self.sent.append((system, messages))
        return {"text": self.reply, "ms": 1, "tokens": 0}


class FakeModels:
    def __init__(self, **ms):
        self.models = ms

    def get(self, n):
        return self.models[n]


async def test_mind_turn_state():
    f = FakeModel()
    m = M.Mind(tempfile.mkdtemp(), FakeModels(f=f))
    m.store.remember(text="The garage keypad code is 4821.", kind="fact")
    m.store.remember(text="To reset the smoke alarm, hold the reset pin for 12 seconds.", kind="fact")

    f.reply = "4821."
    r1 = await m.ask("what is the garage keypad code?", "f", fallback=False, conversation_id="conv1")
    check("turn 1 recorded source note", bool(r1.get("sources")), r1)

    # Turn 2: non-memory handler (ownfacts/daysheet/housestate/heat) calls _record_turn without sources
    m._record_turn("conv1", "what is the weather tomorrow?", "Sunny and 55F.")
    conv = m._conversations(m.store)["conv1"]
    check("turn 2 clears stale src from turn 1", not conv.get("src"), conv)
    check("turn 2 updates raw to turn 2 question", conv.get("raw") == "what is the weather tomorrow?", conv)
    check("repeating turn 1 isn't rewritten to turn 2",
          m.resolve("what is the garage keypad code?", "conv1", m.store, save=False) == "what is the garage keypad code?",
          m.resolve("what is the garage keypad code?", "conv1", m.store, save=False))

    # Saying "that's wrong" after a non-memory turn must NOT mark turn 1's note wrong
    f.reply = "ok"
    r_wrong = await m.ask("that's wrong", "f", fallback=False, conversation_id="conv1")
    check("'that's wrong' after non-memory turn doesn't mark turn 1 note wrong", not r_wrong.get("marked_wrong"), r_wrong)


asyncio.run(test_mind_turn_state())


# ---- 2. heat.py safety limits, _TENS, C/F conversion, zero-delta, live state --------------------------------------
class FakeHeatHA:
    def __init__(self, states):
        self._s = {s["entity_id"]: s for s in states}

    async def state(self, eid):
        return self._s.get(eid)


class FakeHeatHome:
    def __init__(self, states, unit="°F", catalog_temp=70, live_temp=None):
        self.ha = FakeHeatHA(states)
        self.catalog = {"climate.den": {"name": "Den Heater", "state": "heat",
                                        "attrs": {"temperature": catalog_temp, "temperature_unit": unit}}}
        self._live_temp = live_temp

    def live(self, eid):
        if self._live_temp is None:
            return None
        a = dict(self.catalog[eid]["attrs"], temperature=self._live_temp)
        return {"state": "heat", "attributes": a}


async def test_heat_fixes():
    h_none = FakeHeatHome([{"entity_id": "input_number.mind_temp_max", "state": "73", "attributes": {"unit_of_measurement": None}}])
    h_blank = FakeHeatHome([{"entity_id": "input_number.mind_temp_max", "state": "73", "attributes": {"unit_of_measurement": ""}}])
    h_mismatch = FakeHeatHome([{"entity_id": "input_number.mind_temp_max", "state": "23", "attributes": {"unit_of_measurement": "°C"}}])
    check("heat.refusal honours limit when unit_of_measurement is None",
          "between 64 and 73" in (await heat.refusal(h_none, "climate.den", 75) or ""),
          await heat.refusal(h_none, "climate.den", 75))
    check("heat.refusal honours limit when unit_of_measurement is empty string",
          "between 64 and 73" in (await heat.refusal(h_blank, "climate.den", 75) or ""),
          await heat.refusal(h_blank, "climate.den", 75))
    check("heat.refusal still ignores genuinely mismatched °C limit on °F heater",
          await heat.refusal(h_mismatch, "climate.den", 72) is None)

    check("heat.read parses 'ninety', 'thirty', 'forty'",
          heat.read("set the heater to ninety", h_none)["value"] == 90
          and heat.read("set the heater to thirty", h_none)["value"] == 30
          and heat.read("set the heater to forty", h_none)["value"] == 40)
    r_c = heat.read("set the heater to 22 C", h_none)
    check("heat.read converts explicit Celsius on °F heater", r_c and r_c["value"] == 71.5, r_c)
    h_c = FakeHeatHome([], unit="°C", catalog_temp=20)
    r_f = heat.read("set the heater to 70 F", h_c)
    check("heat.read converts explicit Fahrenheit on °C heater", r_f and r_f["value"] == 21, r_f)
    r_zero = heat.read("turn the heat up by 0", h_none)
    check("heat.read 'up by 0' doesn't bump by default step",
          r_zero and "already at 70" in (r_zero.get("answer") or "") and "action" not in r_zero, r_zero)
    h_live = FakeHeatHome([], catalog_temp=68, live_temp=72)
    r_live = heat.read("turn the heat up by 2", h_live)
    check("heat.read uses live setpoint rather than stale catalog", r_live and r_live["value"] == 74, r_live)


asyncio.run(test_heat_fixes())


# ---- 3. models.json_in, home.plan_action, projects.chat_json -------------------------------------------------------
check("json_in skips lead-in bracketed note",
      MD.json_in('[Note: desk] {"entity_id": "light.desk", "action": "on", "value": null}') ==
      {"entity_id": "light.desk", "action": "on", "value": None})
check("json_in handles trailing curly-brace remark",
      MD.json_in('{"entity_id": "light.desk", "action": "on", "value": null} (note: {desk} already on)') ==
      {"entity_id": "light.desk", "action": "on", "value": None})


class PlainOllama:
    type = "ollama"

    def __init__(self, reply):
        self.reply, self.held = reply, []

    async def chat(self, system, messages, schema=None, **kw):
        self.held.append(schema is not None)
        return {"text": self.reply}


async def test_json_callers():
    m = PlainOllama('{"entity_id": "light.desk", "action": "on", "value": null} (note: {desk} ok)')
    plan = await H.plan_action(m, "turn on desk", [{"entity_id": "light.desk", "name": "Desk", "state": "off", "caps": []}])
    check("home.plan_action succeeds when reply has trailing braces",
          plan == {"entity_id": "light.desk", "action": "on", "value": None} and m.held == [False], (plan, m.held))

    mp = PlainOllama('{"project": "Deck", "ask": "summary"}')
    rp = await projects.chat_json(mp, "Reply with JSON.", [{"role": "user", "content": "q"}],
                                  schema={"type": "object", "required": ["project", "ask"]})
    check("projects.chat_json uses plain-first Ollama path", mp.held == [False] and "Deck" in rp["text"], (mp.held, rp))


asyncio.run(test_json_callers())


# ---- 4. daysheet: point-event rain, prompt without leading newline, now forwarding ---------------------------------
class FakeCal:
    quiet = set()

    def __init__(self, evs):
        self._evs = evs

    def _active_events(self):
        return self._evs


class FakeOwn:
    def __init__(self, app):
        self.app = app

    def _events(self, ahead=None, now=None, quiet=False):
        return ownfacts.OwnFacts._events(self, ahead=ahead, now=now, quiet=quiet)

    async def forecast(self):
        return None


class FakeSheetApp:
    def __init__(self, evs):
        self.calendars = FakeCal(evs)
        self.pantry = None
        self.ticktick = None


now = datetime(2026, 12, 24, 10, 0)
ev_point = (datetime(2026, 12, 24, 14, 0), None, {"title": "Walk", "body": "", "meta": {}})
app_s = FakeSheetApp([ev_point])
own_s = FakeOwn(app_s)
ds = daysheet.DaySheet(app_s, own_s)
page_lines = ["Thu Dec 24, today: high 50°F, low 40°F, rain from 2:00 PM to 4:00 PM", "NOW: Thursday December 24 2026, 10:00 AM."]
foc = "\n".join(ds._focus("will it rain during my walk?", now, page_lines))
check("daysheet point event starting at rain start reports rain, not dry",
      "at that time: rain" in foc and "dry, no rain" not in foc, foc)
sysm, msgs, _ = daysheet.prompt("NOW: Thu Dec 24\nWalk: 2:00 PM", "when is walk?", "Alex", how="short")
check("daysheet.prompt handles page starting directly with NOW:", "NOW: Thu Dec 24" in msgs[0]["content"], msgs)
past_ev = (datetime(2024, 6, 10, 9, 0), datetime(2024, 6, 10, 10, 0), {"title": "Pottery", "body": "", "meta": {}})
app_past = FakeSheetApp([past_ev])
check("daysheet.wants forwards custom now", daysheet.wants("pottery", FakeOwn(app_past), now=datetime(2024, 6, 9, 10, 0)))


# ---- 5. ownfacts: multi-day where-question & malformed weather timestamps ------------------------------------------
class FakeWxHA:
    async def post_json(self, path, body, timeout=6):
        return {"service_response": {"weather.forecast_home": {"forecast": [
            {"datetime": "not-a-date", "temperature": 50},
            {"datetime": "2026-12-24T12:00:00Z", "temperature": 55, "condition": "sunny"},
        ]}}}


class FakeOwnApp:
    def __init__(self):
        self.calendars = FakeCal([
            (datetime(2026, 12, 26, 15, 0), datetime(2026, 12, 26, 16, 0),
             {"title": "Dentist", "body": "Dentist on Saturday Dec 26 2026, at 123 Oak St.", "meta": {}}),
        ])
        self.ha = FakeWxHA()
        self.home = type("H", (), {"catalog": {"weather.forecast_home": {"state": "sunny", "attrs": {"temperature_unit": "°F"}}}})()


of = ownfacts.OwnFacts(FakeOwnApp())
ans_where = of._calendar("where is the dentist this week?", ownfacts.Frame("where is the dentist this week?", now), "Alex")
check("ownfacts multi-day where-question finds event on later day of week",
      ans_where and "123 Oak St" in ans_where["answer"], ans_where)
wx = asyncio.run(of.forecast())
check("ownfacts.forecast skips malformed datetime instead of crashing",
      wx and len(wx["hourly"]) == 1 and wx["hourly"][0]["temperature"] == 55, wx)


# ---- 6. housestate who scoping & wakealarm malformed timestamps ----------------------------------------------------
hs_home = type("H", (), {
    "catalog": {
        "sensor.alex_phone_battery": {"name": "Alex Phone Battery", "state": "82", "unit": "%", "attrs": {"device_class": "battery"}},
        "sensor.sam_phone_battery": {"name": "Sam Phone Battery", "state": "41", "unit": "%", "attrs": {"device_class": "battery"}},
    },
    "areas": {},
})()
ans_bat = housestate.answer("what's my battery?", hs_home, who="Alex")
check("housestate 'my battery' scopes to speaker when who is known",
      ans_bat and ans_bat["entities"] == ["sensor.alex_phone_battery"], ans_bat)

plan_wa = wakealarm.plan([
    {"summary": "Broken", "start": {"dateTime": "not-a-timestamp"}},
    {"summary": "Shift", "start": {"dateTime": "2026-12-24T09:00:00"}},
], date(2026, 12, 24), days=1)
check("wakealarm.plan skips malformed event timestamp instead of crashing",
      len(plan_wa) == 1 and plan_wa[0]["event"] == "Shift", plan_wa)


# ---- 7. main._noted respects VIEWER visibility and escapes LIKE wildcards ------------------------------------------
from homemind import main as MAIN  # noqa: E402

store_n = M.Mind(tempfile.mkdtemp(), FakeModels()).store
store_n.remember(text="Secret diary entry about Zorblax.", kind="fact", meta={"scope": "personal", "owner": "Alex"})
store_n.remember(text="Shared note about 100% cotton sheets.", kind="fact")
fake_app_n = object.__new__(MAIN.App)
fake_app_n.mind = type("M", (), {"store": store_n})()
tok = VIEWER.set("")
try:
    check("_noted hides personal notes from unknown speaker", not fake_app_n._noted("Zorblax"))
    check("_noted escapes SQL LIKE wildcard '%'", not fake_app_n._noted("%") is False and not fake_app_n._noted("100_cotton"))
finally:
    VIEWER.reset(tok)
tok = VIEWER.set("Alex")
try:
    check("_noted sees own personal note for owner", fake_app_n._noted("Zorblax"))
finally:
    VIEWER.reset(tok)

print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
