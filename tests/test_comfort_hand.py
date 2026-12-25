"""Comfort learns from the heater being set by hand, and a setting by hand stands for a while (0.92). Suggestions for
habits aren't blocked by automations that are switched off. Exits 1 if any check fails.

  python tests/test_comfort_hand.py
"""
import asyncio
import os
import sys
import tempfile
import types
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import house, main  # noqa: E402
from homemind.comfort import VARS, Comfort, ComfortModel, hand_settings  # noqa: E402
from homemind.decisions import DecisionLog  # noqa: E402
from homemind.mind import Mind  # noqa: E402

FAILS = []


def check(name, ok, extra=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(extra)[:200]}"))
    if not ok:
        FAILS.append(name)


def at(day, h, m=0):
    return datetime(2026, 11, day, h, m).timestamp()


# ---- the preference ------------------------------------------------------------------------------------------------------------
rows = [(at(d, 15), 74.0) for d in range(2, 8)] + [(at(d, 23), 69.0) for d in range(2, 6)]
m = ComfortModel([], hand=hand_settings(rows, (7, 0)))
check("set to 74 by day and 69 at night: that's the target", (m.pref("day"), m.pref("night")) == (74.0, 69.0), (m.pref("day"), m.pref("night")))
check("a part of the day never set keeps the default", m.pref("morning") == 72.0, m.pref("morning"))
one = ComfortModel([], hand=hand_settings([(at(2, 15), 80.0)], (7, 0)))
check("the default gives way to a setting by hand", one.pref("day") == 80.0, one.pref("day"))
boost = hand_settings([(at(2, 15), 80.0), (at(2, 15, 20), 72.0)], (7, 0))
check("turned up to warm quickly, then back down: the second counts", [v["room"] for v in boost] == [72.0], boost)
old = hand_settings([(at(d, 15), 66.0) for d in range(1, 13)] + [(at(d, 15), 73.0) for d in range(13, 26)], (7, 0))
check("the latest settings count, not last month's", ComfortModel([], hand=old).pref("day") == 73.0, ComfortModel([], hand=old).pref("day"))
check("nonsense is left out", hand_settings([(at(2, 15), 20.0), (at(3, 15), 200.0), (at(4, 15), None)]) == [])
votes = [{"room": 74.0, "feeling": "cold", "situation": "day", "signals": {}} for _ in range(12)]
check("votes still count: cold at 74, twelve times over", ComfortModel(votes, hand=hand_settings(rows, (7, 0))).pref("day") >= 75.0)


# ---- from the decision log -------------------------------------------------------------------------------------------------------
log = DecisionLog(os.path.join(tempfile.mkdtemp(), "log.db"))
now = datetime.now().timestamp()
for src, act, val, data, status in (("panel", "set_temperature", None, '{"temperature": 74}', "done"), ("assist", "temperature", "73", None, "done"),
                                    ("automation.wake", "set_temperature", None, '{"temperature": 60}', "done"),
                                    ("api", "temperature", "90", None, "refused"), ("panel", "set_hvac_mode", None, '{"hvac_mode": "off"}', "done")):
    log.db.execute("INSERT INTO decisions (ts, source, entity_id, action, value, data, status) VALUES (?,?,?,?,?,?,?)",
                   (now, src, "climate.den", act, val, data or "{}", status))
check("what a person set, not an automation, a refusal or on/off", sorted(v for _, v in log.set_by_hand("climate.den")) == [73.0, 74.0], log.set_by_hand("climate.den"))
check("another heater's settings aren't this one's", log.set_by_hand("climate.attic") == [])


# ---- the live part ----------------------------------------------------------------------------------------------------------------
async def live():
    s = {"climate.bedroom_temp": {"state": "heat", "attributes": {"current_temperature": 70, "temperature": 76}}, VARS["enabled"]: {"state": "on"},
         VARS["min"]: {"state": "64"}, VARS["max"]: {"state": "76"}, "input_datetime.alarm": {"state": "07:00:00"}}
    clock = {"now": at(9, 15)}

    class Ha:
        async def state(self, e):
            return s.get(e)

        async def call(self, d, sv, data, approved=False):
            s[data["entity_id"]] = {"state": str(data.get("value", "off"))}

        async def notify(self, *a):
            pass

        async def sensor(self, *a):
            pass
    c = Comfort(Mind(tempfile.mkdtemp(), None), Ha(), clock=lambda: clock["now"])
    hand = list(rows)
    c.by_hand = lambda climate: hand
    st = await c.cycle()
    check("the target is where it's usually set by hand", float(s[VARS["target"]]["state"]) == 74.0 and "by hand" in st["action"], st)
    check("and counted apart from votes", c.status()["by_hand"]["day"] == 6 and st["votes"] == 0, c.status()["by_hand"])
    hand.append((at(9, 15, 10), 70.0))
    clock["now"] = at(9, 15, 40)
    await c.cycle()
    check("set to 70 just now: left at 70", float(s[VARS["target"]]["state"]) == 70.0, s[VARS["target"]])
    clock["now"] = at(9, 19)
    await c.cycle()
    check("hours later: back to the usual", float(s[VARS["target"]]["state"]) == 74.0, s[VARS["target"]])
    hand.append((at(9, 19, 30), 80.0))
    clock["now"] = at(9, 19, 35)
    await c.cycle()
    check("never above the limit, by hand or not", float(s[VARS["target"]]["state"]) <= 76.0, s[VARS["target"]])
    c.by_hand = lambda climate: 1 / 0
    check("no decision log: the votes alone", (await c.cycle())["votes"] == 0)
asyncio.run(live())


async def too_hot(temp, mode, status=200):
    s = {"climate.bedroom_temp": {"state": mode, "attributes": {"current_temperature": temp, "temperature": 70}}, VARS["enabled"]: {"state": "on"},
         VARS["min"]: {"state": "64"}, VARS["max"]: {"state": "76"}}
    clock, calls, notes = {"now": at(9, 15)}, [], []

    class Ha:
        async def state(self, e):
            return s.get(e)

        async def call(self, d, sv, data, approved=False):
            calls.append((d, sv, data.get("hvac_mode")))
            return status if d == "climate" else 200

        async def notify(self, *a):
            notes.append(a[1])

        async def sensor(self, *a):
            pass
    c = Comfort(Mind(tempfile.mkdtemp(), None), Ha(), clock=lambda: clock["now"])
    await c.cycle()
    clock["now"] += 31 * 60
    await c.cycle()
    return ("climate", "set_hvac_mode", "off") in calls, " ".join(notes)
off, said = asyncio.run(too_hot(85, "heat"))
check("85 degrees for half an hour with the heater on: the heater goes off", off and "heater is off" in said, said)
off, said = asyncio.run(too_hot(85, "heat", 500))
check("and if it wouldn't: said so", off and "did NOT switch off" in said, said)
check("too cold: the heater is left alone", not asyncio.run(too_hot(50, "heat"))[0])
check("already off: nothing to do", not asyncio.run(too_hot(85, "off"))[0])


# ---- suggestions --------------------------------------------------------------------------------------------------------------------
def blocked(ha_state, owned=()):
    seen = []
    real, house.learn = house.learn, lambda st, now, cfgs, done: seen.append(cfgs) or {"habits": [], "suggestions": [], "baselines": []}
    files, house.file_habits = house.file_habits, lambda st, model: None
    try:
        a = types.SimpleNamespace(mind=types.SimpleNamespace(store=types.SimpleNamespace(kv_get=lambda k: None, kv_set=lambda k, v: None)),
                                  home=types.SimpleNamespace(),
                                  engine=types.SimpleNamespace(owned=set(owned), autos={"automation.x": {"config": {"alias": "x"}, "ha_state": ha_state}}))
        main.App.learn_house(a)
    finally:
        house.learn, house.file_habits = real, files
    return bool(seen[0])


check("an automation that runs already does it", blocked("on"))
check("one that's switched off doesn't", not blocked("off"))
check("one Home Mind runs, with Home Assistant's copy off, does", blocked("off", ["automation.x"]))
print(f"\n{len(FAILS)} failed" if FAILS else "\nall ok")
sys.exit(1 if FAILS else 0)
