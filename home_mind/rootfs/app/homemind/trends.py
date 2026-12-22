"""Trends: the daily record (patterns.py) as lines over time, and which two measures move together (0.83).

One value a day for each measure, on the day it is about: the record keeps "yesterday's steps" with today's brain fog, so
steps move back a day here. A day with no reading is None, never filled in: the page leaves a gap.

Moving together. Two lines that both drift (a month getting colder, a month of later nights) line up without having
anything to do with each other: in simulated homes where nothing is related, plain correlation showed a "link" in every
one (tests/sims/trend_sim.py). So each day is compared with the days around it (3 before, 3 after), the ranks are
correlated, and the bar allows for every pair that was tried. Then about 2 in 100 such homes are shown a false one. What passes is
"worth a look", never a cause.
"""
import math
from datetime import date, timedelta

import numpy as np

BODY, HOME, DAY, WEATHER = "You", "Bedroom overnight", "Your day", "Weather"
# key, label, unit, group, how many days later the record keeps it, kind (None or "clock": hours since midnight)
MEASURES = [
    ("sleep_h", "Sleep", "h", BODY, 0, None),
    ("bedtime", "Bedtime", "", BODY, 0, "clock"),
    ("wake", "Wake-up time", "", BODY, 0, "clock"),
    ("wakeups", "Wake-ups in the night", "times", BODY, 0, None),
    ("nap_min", "Naps", "min", BODY, 0, None),
    ("resting_hr", "Resting heart rate", "bpm", BODY, 0, None),
    ("night_low_hr", "Lowest heart rate at night", "bpm", BODY, 0, None),
    ("hrv", "HRV", "ms", BODY, 0, None),
    ("readiness", "Readiness", "/100", BODY, 0, None),
    ("recovery", "Recovery", "/100", BODY, 0, None),
    ("steps", "Steps", "steps", BODY, 1, None),
    ("calm", "Calm", "% of the day", BODY, 1, None),
    ("stress", "Stress alerts", "alerts", BODY, 1, None),
    ("fog", "Brain fog rating", "/5", BODY, 0, None),
    ("away_h", "Time away from home", "h", DAY, 0, None),
    ("events", "Calendar events", "events", DAY, 0, None),
    ("room_night_temp", "Bedroom temperature", "°F", HOME, 0, None),
    ("room_night_hum", "Bedroom humidity", "%", HOME, 0, None),
    ("room_night_aqi", "Bedroom air quality index", "AQI", HOME, 0, None),
    ("room_night_pm", "Bedroom particles", "µg/m³", HOME, 0, None),
    ("room_night_voc", "Bedroom VOCs", "index", HOME, 0, None),
    ("night_votes", "Too hot or cold votes", "votes", HOME, 0, None),
    ("temp_max", "Outdoor high", "°F", WEATHER, 0, None),
    ("temp_min", "Outdoor low", "°F", WEATHER, 0, None),
    ("humidity", "Outdoor humidity", "%", WEATHER, 0, None),
    ("pressure", "Air pressure", "inHg", WEATHER, 0, None),
    ("pressure_change", "Air pressure change", "inHg", WEATHER, 0, None),
    ("cloud", "Clouds", "%", WEATHER, 0, None),
    ("daylight_h", "Daylight", "h", WEATHER, 0, None),
    ("outdoor_aqi", "Outdoor air quality", "AQI", WEATHER, 0, None),
]
STORED = {"steps": "steps_prev", "calm": "calm_prev", "stress": "stress_prev"}       # the record's name for it
PRIVATE = (BODY, DAY)           # not for a voice or a token nobody knows
MIN_PAIR, MIN_R, ALPHA, AROUND = 20, 0.4, 0.002, 3
MAX_DAYS = 730


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def table(rows, days=90, today=None, private=True, units=None):
    """{"days": [iso...], "measures": [{key, label, unit, group, kind, n, last}], "values": {key: [number or None]}} for
    the last `days` days, from the first day that has anything. Measures with nothing in that time are left out."""
    today = today or date.today()
    first = today - timedelta(days=max(1, min(MAX_DAYS, int(days))) - 1)
    by = {}
    for r in rows:
        try:
            by[date.fromisoformat(str(r.get("day")))] = r
        except ValueError:
            continue
    got = {}
    for key, label, unit, group, late, kind in MEASURES:
        if group in PRIVATE and not private:
            continue
        col, vals = STORED.get(key, key), {}
        for d, r in by.items():
            v, on = _num(r.get(col)), d - timedelta(days=late)
            if v is not None and first <= on <= today:
                vals[on] = v
        if vals:
            got[key] = vals
    if not got:
        return {"days": [], "measures": [], "values": {}}
    start = min(min(v) for v in got.values())
    days_ = [start + timedelta(days=i) for i in range((today - start).days + 1)]
    ms = [{"key": k, "label": lb, "unit": (units or {}).get(k, u), "group": g, "kind": kd, "n": len(got[k]),
           "last": max(got[k]).isoformat()} for k, lb, u, g, _, kd in MEASURES if k in got]
    return {"days": [d.isoformat() for d in days_], "measures": ms,
            "values": {k: [v.get(d) for d in days_] for k, v in got.items()}}


# ---- moving together ---------------------------------------------------------------------------------------------------
def local(x, w=AROUND):
    """Each value less the average of the days around it: what was unusual about that day, not where the month was going."""
    y = np.full(len(x), np.nan)
    for i in np.flatnonzero(~np.isnan(x)):
        a = np.concatenate([x[max(0, i - w):i], x[i + 1:i + w + 1]])
        a = a[~np.isnan(a)]
        if len(a) >= 2:
            y[i] = x[i] - a.mean()
    return y


def ranks(x):
    _, inv, n = np.unique(x, return_inverse=True, return_counts=True)
    end = np.cumsum(n)
    return (end - (n - 1) / 2.0)[inv]


def correlate(u, v):
    """(r, p, days) of the ranks of two local() series, or None with too few days or no change in one."""
    m = ~(np.isnan(u) | np.isnan(v))
    n = int(m.sum())
    if n < MIN_PAIR:
        return None
    a, b = ranks(u[m]), ranks(v[m])
    if a.std() == 0 or b.std() == 0:
        return None
    r = float(np.corrcoef(a, b)[0, 1])
    z = math.atanh(min(0.999, abs(r))) * math.sqrt((n - 3) / 1.06)
    return r, math.erfc(z / math.sqrt(2)), n


def together(tab, most=4):
    """{"pairs": [{a, b, r, days, text}], "tried": n}: measures from two different groups that move together from day to
    day, the clearest first. Two of the same group (high and low, heart rate and HRV) are one thing measured twice."""
    ms = tab["measures"]
    loc = {m["key"]: local(np.array([np.nan if v is None else v for v in tab["values"][m["key"]]], dtype=float)) for m in ms}
    got, tried = [], 0
    for i, a in enumerate(ms):
        for b in ms[i + 1:]:
            if a["group"] == b["group"]:
                continue
            t = correlate(loc[a["key"]], loc[b["key"]])
            if t is None:
                continue
            tried += 1
            got.append((t[1], t[0], t[2], a, b))
    out = []
    for p, r, n, a, b in sorted(got, key=lambda x: x[0]):
        if p >= ALPHA / tried or abs(r) < MIN_R or len(out) >= most:
            continue
        if a["group"] == BODY:
            a, b = b, a                 # the room, the day or the weather first: "when the bedroom is warmer, sleep ..."
        up, how = _way(a)[0], _way(b)[0 if r > 0 else 1]
        out.append({"a": a["key"], "b": b["key"], "r": round(r, 2), "days": n,
                    "text": f"When {_low(a['label'])} is {up} than on the days around it, {_low(b['label'])} tends to be {how}."})
    return {"pairs": out, "tried": tried}


def _way(m):
    """The words for more and less of it."""
    return ("later", "earlier") if m["kind"] == "clock" else ("longer", "shorter") if m["unit"] == "h" else \
        ("warmer", "cooler") if m["unit"] in ("°F", "°C") else ("higher", "lower")


def _low(label):
    """A label inside a sentence: "Bedroom temperature" is "bedroom temperature", "HRV" stays."""
    return label if label[:2].isupper() else label[0].lower() + label[1:]


FOG_KEY = {"steps_prev": "steps", "steps_prev2": "steps", "stress_prev": "stress", "nap_prev": "nap_min",
           "away_prev": "away_h", "away_prev2": "away_h"}


def from_patterns(findings, tab):
    """The links the brain-fog patterns found (patterns.analyze), as pairs to chart."""
    have = {m["key"] for m in tab["measures"]}
    out = []
    for f in findings or []:
        k = FOG_KEY.get(f["factor"], f["factor"])
        if f.get("status") in ("holding", "candidate") and k in have and "fog" in have:
            out.append({"a": k, "b": "fog", "days": f["n_risk"] + f["n_base"], "from": "patterns",
                        "text": f"With {f['label']}, brain fog averaged {f['fog_risk']} instead of {f['fog_base']} "
                                f"({f['n_risk']} days against {f['n_base']})."})
    return out
