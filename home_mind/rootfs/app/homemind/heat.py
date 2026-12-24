"""Setting the heater in words: "set the heater to 70", "bedroom to 72 degrees", "turn the heat up a bit" (option
voice_heater, off unless the owner turns it on).

Read by code, never by a model, and only ever a temperature (or off) for a climate device; the general planners still
don't see the heater, so "turn everything on" can't reach it. The limits are the owner's own numbers
(input_number.mind_temp_min and mind_temp_max); outside them nothing is set. It always needs a yes (approval.py): a spoken one
while the heater is on; the owner's phone when it is off, because then setting it starts it.
"""
import re

from . import planner

LIMITS = {"°F": (64.0, 76.0), "°C": (18.0, 24.0)}        # when the two helpers aren't there
STEP = {"°F": 2.0, "°C": 1.0}                             # "a bit warmer"
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_ONES = {w: i + 1 for i, w in enumerate("one two three four five six seven eight nine".split())}
_HEAT = r"(?:heat(?:er|ing)?|thermostat|temperature|temp)"
_N = r"(-?\d{1,3}(?:\.\d)?)"
_DEG = r"(?:\s*(?:°\s*[fc]?|degrees?(?: (?:fahrenheit|celsius))?|deg|f|c))"
_WHERE = r"(?:(?:the |my )?(?P<where>[a-z' ]+?))"
OTHER = re.compile(r"\b(?:oven|stove|hob|fridge|freezer|nozzle|hot ?end|bed|plate|filament|printer|dryer|water|boiler|kettle|humidif\w+|"
                   r"humidity|lights?|lamps?|fans?|volume|brightness|timer|alarm|outside|car)\b", re.I)
SET = re.compile(rf"^(?:set|put|turn|change|make|bring|crank|bump|raise|lower|drop|move|adjust|get|heat|warm)\s+{_WHERE}(?:\s+(?:up|down))?\s+"
                 rf"(?:to |at |up to |down to )?{_N}(?P<deg>{_DEG})?(?: in here)?$", re.I)
BARE = re.compile(rf"^(?!(?:set|put|turn|change|make|bring|crank|bump|raise|lower|drop|move|adjust|get)\s)"   # "set heater" isn't a name
                  rf"(?:the |my )?(?P<where>(?:[a-z']+ )?{_HEAT}|[a-z']+(?: room)?)\s+(?:to |at |up to |down to )?{_N}(?P<deg>{_DEG})?$", re.I)
MOVE = re.compile(rf"^(?:(?:turn|crank|bump|bring|put)\s+(?:up|down)\s+{_WHERE}|(?:turn|crank|bump|bring|put)\s+{_WHERE.replace('where', 'w2')}\s+(?:up|down)|"
                  rf"(?:raise|lower)\s+{_WHERE.replace('where', 'w3')})(?:\s+(?:by )?(?:{_N}{_DEG}?|a (?:bit|little|touch|notch)(?: more)?|some|slightly))?$", re.I)
OFF = re.compile(rf"^(?:turn|switch|shut)\s+(?:off\s+(?:the |my )?((?:[a-z']+ )?{_HEAT})|(?:the |my )?((?:[a-z']+ )?{_HEAT})\s+off)$", re.I)
HERE = {"it", "it in here", "in here", "room", "this room", "bedroom", "house", "here"}


def _digits(t):
    """"seventy two degrees" -> "72 degrees"."""
    return re.sub(rf"\b({'|'.join(_TENS)})(?:[- ]({'|'.join(_ONES)}))?\b", lambda m: str(_TENS[m.group(1).lower()] + _ONES.get((m.group(2) or "").lower(), 0)), t, flags=re.I)


def heaters(home):
    return sorted(e for e in home.catalog if e.startswith("climate."))


def _which(home, where):
    """(entity, None), or (None, the names to choose from), or (None, None): the words name something that isn't a heater."""
    es = heaters(home)
    words = [w for w in planner._words(where or "") if not re.fullmatch(_HEAT, w) and w not in ("the", "my", "room", "in", "it", "here", "this", "up", "down")]
    areas = getattr(home, "areas", None) or {}

    def of(e):
        return set(planner._words((home.catalog[e] or {}).get("name") or "")) | set(planner._words(str(areas.get(e) or ""))) | set(planner._words(e.split(".")[1].replace("_", " ")))
    if words:
        es = [e for e in es if set(words) <= of(e)]
    if len(es) == 1:
        return es[0], None
    return None, [(home.catalog[e] or {}).get("name") or e for e in es] or None


def read(text, home):
    """What a heating request asks for, or None when it isn't one:
    {"entity_id", "action": "temperature"|"off", "value"} or {"answer"} (understood, but it can't be done as said)."""
    if not heaters(home):
        return None
    t = _digits(planner._clean(text)).rstrip(".!")
    if planner.QUESTION.match(t) or OTHER.search(t) or "%" in t or "percent" in t.lower():
        return None
    later = planner.LATER.search(t)
    if later:
        t = (t[:later.start()] if later.start() > 5 else t[later.end():]).strip(" ,")
    m = OFF.match(t)
    if m:
        got = {"action": "off", "value": None, "where": m.group(1) or m.group(2)}
    elif (m := MOVE.match(t)) and re.search(rf"\b{_HEAT}\b", t, re.I):
        by = float(m.group(4)) if m.group(4) is not None else None
        got = {"action": "temperature", "by": (by, -1 if re.search(r"\b(?:down|lower)\b", t, re.I) else 1), "where": m.group("where") or m.group("w2") or m.group("w3")}
    elif m := BARE.match(t) or SET.match(t):
        where = (m.group("where") or "").strip().lower()
        heat = re.search(rf"\b{_HEAT}\b", where) or t.lower().startswith(("heat ", "warm "))
        if not heat and not m.group("deg"):
            return None                 # "set the bedroom to 70": a light's brightness, as likely as not
        if not heat and where not in HERE and not _which(home, where)[0]:
            return None
        got = {"action": "temperature", "value": float(m.group(2)), "where": where, "deg": (m.group("deg") or "").lower()}
    else:
        return None
    eid, names = _which(home, got["where"])
    if not eid:
        return {"answer": "Which heater: " + ", ".join(names) + "?"} if names else None
    if later:
        return {"answer": "I can only set the heater right now, not for later, so I didn't change anything."}
    live = getattr(home, "live", None)
    ls = live(eid) if live else None
    a = (ls.get("attributes") if isinstance(ls, dict) else None) or home.catalog[eid].get("attrs") or {}
    unit = a.get("temperature_unit") or "°F"
    if got.get("by"):
        try:
            now = float(a.get("temperature"))
        except (TypeError, ValueError):
            return {"answer": "I can't tell what the heater is set to. Give me a temperature instead."}
        by, way = got["by"]
        if by == 0:
            return {"answer": f"The {home.catalog[eid].get('name') or 'heater'} is already at {now:g} degrees, so I didn't change anything."}
        got["value"] = now + way * (STEP.get(unit, 2.0) if by is None else by)
    elif got.get("deg"):
        deg = got["deg"]
        if "F" in unit and re.search(r"(?:°\s*c|\bc(?:elsius)?)\b", deg):
            got["value"] = round((got["value"] * 9 / 5 + 32) * 2) / 2
        elif "C" in unit and re.search(r"(?:°\s*f|\bf(?:ahrenheit)?)\b", deg):
            got["value"] = round(((got["value"] - 32) * 5 / 9) * 2) / 2
    v = got["value"]
    return {"entity_id": eid, "action": got["action"], "value": int(v) if v is not None and v == int(v) else v}


async def refusal(home, eid, value):
    """Why this temperature won't be set, or None. The limits are the owner's helpers, read fresh."""
    c = home.catalog.get(eid) or {}
    unit = (c.get("attrs") or {}).get("temperature_unit") or "°F"
    lo, hi = LIMITS.get(unit, LIMITS["°F"])
    for i, h in enumerate(("input_number.mind_temp_min", "input_number.mind_temp_max")):
        s = await home.ha.state(h) or {}
        if ((s.get("attributes") or {}).get("unit_of_measurement") or unit) != unit:
            continue
        try:
            v = float(s.get("state"))
        except (TypeError, ValueError):
            continue
        lo, hi = (v, hi) if i == 0 else (lo, v)
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "Give me a temperature."
    if not lo <= v <= hi:            # also false for nan
        return f"I can only set the heater between {lo:g} and {hi:g} degrees, so I didn't change anything."
    return None
