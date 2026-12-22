"""Trends (homemind/trends.py): each value on the day it is about, gaps left as gaps, pairs that move together, and what
someone nobody knows isn't shown.

  python tests/test_trends.py
"""
import os
import random
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import trends as T  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


TODAY = date(2027, 3, 20)
day = lambda i: (TODAY - timedelta(days=i)).isoformat()      # noqa: E731

rows = [{"day": day(3), "sleep_h": 7.5, "steps_prev": 4000, "temp_min": 30}, {"day": day(2), "steps_prev": 9000, "temp_min": 0},
        {"day": day(0), "sleep_h": 6, "steps_prev": None, "temp_min": float("nan"), "condition": "sunny"}, {"day": "rubbish"}]
t = T.table(rows, 30, TODAY)
check("the days run without holes, from the first reading to today", t["days"] == [day(4), day(3), day(2), day(1), day(0)], t["days"])
check("yesterday's steps are on yesterday", t["values"]["steps"] == [4000, 9000, None, None, None], t["values"]["steps"])
check("a day with no reading is None, a zero is a reading", t["values"]["temp_min"] == [None, 30, 0, None, None], t["values"]["temp_min"])
check("nothing is filled in", t["values"]["sleep_h"] == [None, 7.5, None, None, 6])
check("a measure with no reading at all isn't listed", "hrv" not in t["values"] and "condition" not in t["values"])
check("each says how many days it has", {m["key"]: m["n"] for m in t["measures"]} == {"sleep_h": 2, "steps": 2, "temp_min": 2})
check("only the days asked for", T.table(rows, 2, TODAY)["days"] == [day(0)], T.table(rows, 2, TODAY)["days"])
check("no record: empty, not an error", T.table([], 30, TODAY) == {"days": [], "measures": [], "values": {}} and
      T.together(T.table([], 30, TODAY)) == {"pairs": [], "tried": 0})
check("units from Home Assistant", next(m for m in T.table(rows, 30, TODAY, units={"temp_min": "°C"})["measures"] if m["key"] == "temp_min")["unit"] == "°C")
g = T.table([dict(r, away_h=5, room_night_temp=70) for r in rows[:3]], 30, TODAY, private=False)
check("someone nobody knows sees the house and the weather, nothing about a person", {m["group"] for m in g["measures"]} == {T.HOME, T.WEATHER} and
      set(g["values"]) == {"room_night_temp", "temp_min"}, g["measures"])
check("every stored name in the list is one the record keeps", all(k in open(os.path.join(os.path.dirname(T.__file__), "patterns.py")).read()
                                                                   for k in [T.STORED.get(m[0], m[0]) for m in T.MEASURES]))

# ---- the watch's old numbers, sent again ----
from homemind.patterns import without_carried as WC  # noqa: E402
w = [{"day": day(5), "hrv": 43, "recovery": 85, "night_low_hr": 52, "resting_hr": 60, "wakeups": 1, "steps_prev": 5000, "calm_prev": 90},
     {"day": day(4)},
     {"day": day(3), "hrv": 43, "recovery": 85, "night_low_hr": 52, "resting_hr": 71, "wakeups": 1, "steps_prev": 5000, "calm_prev": 90, "temp_min": 40},
     {"day": day(2), "hrv": 43, "recovery": 60, "night_low_hr": 58, "resting_hr": 66, "wakeups": 1, "steps_prev": 5100, "calm_prev": 90},
     {"day": day(1), "hrv": 43, "recovery": 60, "steps_prev": 5100, "edited": ["steps_prev", "hrv", "recovery"]}]
c = WC(w)
check("a night sent again isn't a reading; what is new that day stays", [c[2][k] for k in ("hrv", "recovery", "night_low_hr", "resting_hr", "wakeups", "temp_min")] ==
      [None, None, None, 71, None, 40], c[2])
check("the same step count again isn't a reading", c[2]["steps_prev"] is None and c[2]["calm_prev"] is None, c[2])
check("one number that happens to be the same stays", c[3]["hrv"] == 43 and c[3]["calm_prev"] == 90 and c[3]["wakeups"] == 1, c[3])
check("what someone typed in stays", c[4]["steps_prev"] == 5100 and c[4]["hrv"] == 43, c[4])
check("the record itself isn't changed", w[2]["hrv"] == 43)

# ---- moving together ----
rnd = random.Random(3)


def record(n, f):
    return T.table([dict(f(i), day=day(n - i)) for i in range(n + 1)], n + 1, TODAY)


drift = record(60, lambda i: {"sleep_h": 8 - i * .03 + rnd.gauss(0, .4), "temp_min": 60 - i * .5 + rnd.gauss(0, 3), "temp_max": 75 - i * .5 + rnd.gauss(0, 3)})
check("two lines that only drift the same way aren't a pair", T.together(drift)["pairs"] == [], T.together(drift))


def odd_nights(i):
    x = rnd.gauss(0, 1)
    return {"room_night_temp": 70 + 2 * x, "sleep_h": 7 - .8 * x + rnd.gauss(0, .3), "bedtime": 24 + .9 * x + rnd.gauss(0, .3), "temp_min": rnd.gauss(40, 5)}


tab = record(60, odd_nights)
p = T.together(tab)
got = {(x["a"], x["b"]): x["text"] for x in p["pairs"]}
check("nights that move together are found, the room first, with the direction in words", got.get(("room_night_temp", "sleep_h")) ==
      "When bedroom temperature is warmer than on the days around it, sleep tends to be shorter.", got)
check("a time of day is later, not higher", got.get(("room_night_temp", "bedtime"), "").endswith("bedtime tends to be later."), got)
check("two measures of the same person aren't a finding", not any(set(k) == {"sleep_h", "bedtime"} for k in got))
check("the weather, which had nothing to do with it, isn't in one", not any("temp_min" in k for k in got), got)
check("under 20 days in common nothing is compared", T.together(record(18, odd_nights)) == {"pairs": [], "tried": 0})

# ---- what the brain-fog patterns found ----
f = [{"factor": "steps_prev", "label": "a busier day than usual the day before", "status": "candidate", "fog_risk": 3.1, "fog_base": 2.0, "n_risk": 6, "n_base": 7},
     {"factor": "hrv", "label": "x", "status": "no link", "n_risk": 9, "n_base": 9}, {"factor": "fluid", "label": "x", "status": "holding", "fog_risk": 1,
                                                                                      "fog_base": 1, "n_risk": 5, "n_base": 5}]
tab = T.table([{"day": day(1), "steps_prev": 1, "fog": 2}], 9, TODAY)
q = T.from_patterns(f, tab)
check("a found pattern can be charted; one that can't be drawn isn't offered", [(x["a"], x["b"]) for x in q] == [("steps", "fog")] and
      "3.1 instead of 2.0 (6 days against 7)" in q[0]["text"], q)

print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
