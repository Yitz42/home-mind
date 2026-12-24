"""Questions about how the house is right now, answered from its live state, with no model and no memory search: "is my
bedroom light on?", "which lights are on?", "how warm is it in the nursery?", "what's the tablet battery?", "is the
robot on the charger?".

answer(question, home) -> {"answer", "entities", "personal"} or None. None is the usual case: anything about the past,
the reasons, the plans, the world outside, or a name that isn't one of the house's goes to the brain as before. Every
answer names the device it read, so a wrong reading can be heard.
"""
import re

from .localctl import _sing, _words
from .planner import NOUN_DOMAINS

ASK = re.compile(r"^(?:(?:hey|ok|okay|so|um|please)\b[\s,]*)*(?:(?:can|could|would) you (?:please )?(?:tell me|check|see)"
                 r"|tell me|check|do you know)?\s*(?:if|whether)?\s*", re.I)
NOW = re.compile(r"\b(?:right now|at the moment|currently|at present|still|now|current|please|already)\b", re.I)
# not about now, or not about the state: the brain's
NOT_NOW = re.compile(r"\b(?:was|were|when|why|who|whose|how long|how often|how do|how does|how many times|last|yesterday|ago|"
                     r"since|usually|normally|ever|average|tomorrow|tonight|later|will|should|would|history|trend|always|"
                     r"supposed|need|worth|yet|next|every|worst|best|highest|lowest|normal|outside|outdoors?|forecast|"
                     r"week|month|year|morning|than|because|if|too)\b", re.I)
PRED = {"on": ("on",), "off": ("off",), "running": ("on",), "open": ("open",), "opened": ("open",), "closed": ("closed",),
        "shut": ("closed",), "locked": ("locked",), "unlocked": ("unlocked",)}
ONOFF = {"light", "switch", "fan", "humidifier", "input_boolean", "media_player", "climate"}
PRED_DOMAINS = {"on": ONOFF, "off": ONOFF, "running": ONOFF, "open": {"cover"}, "opened": {"cover"},
                "closed": {"cover"}, "shut": {"cover"}, "locked": {"lock"}, "unlocked": {"lock"}}
OPPOSITE = {"on": "off", "off": "on", "open": "closed", "closed": "open", "locked": "unlocked", "unlocked": "locked"}
PREDS = "|".join(sorted(PRED, key=len, reverse=True))
IS = re.compile(rf"^(?:is|are)\s+(?P<d>.+?)\s+(?:turned |switched )?(?P<p>{PREDS})$", re.I)
LEFT = re.compile(rf"^(?:did|have)\s+(?:i|we)\s+(?:leave|left)\s+(?P<d>.+?)\s+(?:turned |switched )?(?P<p>{PREDS})$", re.I)
DID = re.compile(r"^(?:did|have)\s+(?:i|we)\s+(?P<v>turn(?:ed)? off|turn(?:ed)? on|lock(?:ed)?|close[d]?|shut)\s+(?P<d>.+)$", re.I)
DID_P = {"turn off": "off", "turned off": "off", "turn on": "on", "turned on": "on", "lock": "locked", "locked": "locked",
         "close": "closed", "closed": "closed", "shut": "closed"}
WHICH = re.compile(rf"^(?:(?:which|what)\s+(?P<n>lights|lamps|switches|fans|blinds|shades|curtains|doors|locks)\s+(?:are|did i leave)"
                   rf"|(?:are there |is there |are |did (?:i|we) leave )?any\s+(?P<n2>lights?|lamps?|switches|fans?|blinds|shades|"
                   rf"curtains|doors?|locks?)(?: are| left)?)\s+(?:turned |switched |left )?(?P<p>{PREDS})$", re.I)
GROUPS = dict(NOUN_DOMAINS, doors={"cover", "lock"}, door={"cover", "lock"}, locks={"lock"}, lock={"lock"})
# what a sensor measures, by the words people use: (words, the units it comes in, device class)
MEASURES = {
    "temperature": (r"temperature|temp|how (?:warm|hot|cold|cool)", ("°F", "°C", "°"), "temperature"),
    "humidity": (r"humidity|how (?:humid|damp|dry)", ("%",), "humidity"),
    "battery": (r"battery(?: level| percentage| charge)?|how charged|how much (?:battery|charge)", ("%",), "battery"),
    "co2": (r"co2|carbon dioxide", ("ppm",), "carbon_dioxide"),
    "power": (r"power|how many watts", ("W", "kW"), "power"),
}
MEASURE = {k: re.compile(rf"\b(?:{w})\b", re.I) for k, (w, _u, _d) in MEASURES.items()}
FILLER = set("""what whats is are how much many does do have has got it there s the a my our in on of at for to and level percentage
charge charged percent reading left i we warm hot cold cool humid damp dry temperature temp humidity battery weight weigh co2
carbon dioxide power watts room here inside house home indoors use using""".split())
PERSONAL = re.compile(r"weight|weigh|body|heart|\bhrv?\b|sleep|stress|fog|steps|recovery|readiness|blood|glucose|muscle|"
                      r"\bfat\b|protein|metabolic|bone|happiness", re.I)
GONE = ("unavailable", "unknown", "", None)
SAY_MAX = 6


def _live(home, eid):
    """(state, attributes) as last heard: the live event stream where there is one, else the catalog."""
    live = getattr(home, "live", None)
    s = live(eid) if live else None
    c = home.catalog.get(eid) or {}
    return (s.get("state"), s.get("attributes") or {}) if s else (c.get("state"), c.get("attrs") or {})


def _name(home, eid):
    return (home.catalog[eid].get("name") or eid).replace("’", "'")


def _set(s):
    return {_sing(w) for w in _words((s or "").replace("’", "'").replace("'s ", " ")) if w != "s"}


def _find(home, said, domains):
    """Every device of these domains the words could mean: an exact name alone if there is one, else all that hold every
    word said. No partial matches."""
    want = _set(said)
    if not want:
        return []
    full = []
    for eid, c in home.catalog.items():
        if eid.split(".")[0] not in domains:
            continue
        name = _set(c.get("name"))
        if want <= name or want <= _set(eid.split(".", 1)[1].replace("_", " ")):
            full.append((len(name - want), eid))
    full.sort()
    exact = [e for x, e in full if x == 0]
    return exact if len(exact) == 1 else [e for _x, e in full]


def _be(name):
    last = name.split()[-1].lower() if name.split() else ""
    return "are" if last.endswith("s") and not last.endswith("ss") and len(last) > 3 else "is"


def _list(xs):
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _num(st, unit=""):
    try:
        v = float(st)
    except (TypeError, ValueError):
        return str(st)
    s = f"{v:.1f}".rstrip("0").rstrip(".")
    return s + (unit if unit in ("%", "°F", "°C", "°") else f" {unit}" if unit else "")


def _on(dom, st):
    """The state as on/off (a heater set to heat is on)."""
    return "on" if dom == "climate" and st not in ("off",) + GONE else st


def _say_state(home, eid, st, a):
    dom = eid.split(".")[0]
    x = ""
    if dom == "light" and st == "on" and a.get("brightness"):
        x = f" at {round(a['brightness'] / 2.55)}%"
    elif dom == "fan" and st == "on" and a.get("percentage"):
        x = f" at {a['percentage']}%"
    return f"{_name(home, eid)} {_be(_name(home, eid))} {st}{x}"


def _yes_no(home, said, pred):
    want = PRED[pred.lower()][0]
    dom = PRED_DOMAINS[pred.lower()]
    words = set(_words(said))
    many = words & {k for k in GROUPS if k.endswith("s")}
    if many and not _exact(home, said, dom):
        return _which(home, next(iter(many)), pred, rest=words - many - {"all", "any", "every"}, yes=True)
    ids = _find(home, said, dom)
    if not ids or len(ids) > SAY_MAX:
        return None
    got = [(e, *_live(home, e)) for e in ids]
    got = [(e, _on(e.split(".")[0], st), a) for e, st, a in got]
    if len(got) > 1:                             # several could be meant: say each, claim nothing about "the" one
        got = [g for g in got if g[1] not in GONE] or got
    if len(got) > 1:
        return {"answer": "; ".join(_say_state(home, *g) for g in got) + ".", "entities": [g[0] for g in got]}
    e, st, a = got[0]
    n = _name(home, e)
    if st in GONE:
        return {"answer": f"I can't tell: {n} isn't reporting right now.", "entities": [e]}
    if st not in (want, OPPOSITE[want]):
        return {"answer": f"{n} says {st}.", "entities": [e]} if e.split(".")[0] in ("cover", "lock", "media_player") else None
    return {"answer": ("Yes, " if st == want else "No, ") + _say_state(home, e, st, a) + ".", "entities": [e]}


def _exact(home, said, domains):
    ids = _find(home, said, domains)
    return len(ids) == 1 and _set(said) == _set(home.catalog[ids[0]].get("name"))


def _which(home, noun, pred, rest=(), yes=False):
    """Which lights are on: every one of that kind (whose name or room holds the other words), groups left out when
    their members are there."""
    want = PRED[pred.lower()][0]
    doms = GROUPS.get(noun.lower()) or GROUPS.get(noun.lower() + "s")
    if not doms:
        return None
    areas = getattr(home, "areas", None) or {}
    rest = {_sing(w) for w in rest}
    ids = [e for e in home.catalog if e.split(".")[0] in doms and
           rest <= _set(home.catalog[e].get("name")) | _set(areas.get(e))]
    if noun.lower().startswith("door"):
        ids = [e for e in ids if e.startswith("lock.") or "door" in _name(home, e).lower() or
               (home.catalog[e].get("attrs") or {}).get("device_class") in ("garage", "door", "gate")]
    if not ids:
        return None
    if want in ("open", "closed"):          # a lock says nothing of whether its door stands open, nor a door of its lock
        ids = [e for e in ids if not e.startswith("lock.")]
    elif want in ("locked", "unlocked"):
        ids = [e for e in ids if not e.startswith("cover.")]
    if not ids:
        return None
    ids = [e for e in ids if not (isinstance((home.catalog[e].get("attrs") or {}).get("entity_id"), list) and
                                  set(home.catalog[e]["attrs"]["entity_id"]) & set(ids))]
    ok = getattr(home, "allowed", lambda e: True)
    hit = sorted((e for e in ids if _live(home, e)[0] == want), key=lambda e: (not ok(e), _name(home, e)))
    what = noun.lower() if noun.lower().endswith("s") else noun.lower() + "s"
    # a lock or door that isn't reporting is never counted as shut
    quiet = [_name(home, e) for e in ids if e.split(".")[0] in ("lock", "cover") and _live(home, e)[0] in GONE]
    if not hit and quiet and len(quiet) == len(ids):
        return {"answer": f"I can't tell: {_list(quiet[:SAY_MAX])} {'are' if len(quiet) > 1 else _be(quiet[0])}n't reporting right now.",
                "entities": ids}
    but = f", but I can't tell about {_list(quiet[:SAY_MAX])} (not reporting)" if quiet else ""
    if not hit:
        room = (" ".join(sorted(rest)) + " ") if rest else ""
        return {"answer": f"No, none of the {room}{what} are {want}{but}." if yes or not rest else f"No {room}{what} are {want}{but}.",
                "entities": ids}
    names = [_name(home, e) for e in hit]
    if len(names) > SAY_MAX:
        s = f"{len(names)} {what} are {want}: " + ", ".join(names[:SAY_MAX]) + f" and {len(names) - SAY_MAX} more"
    else:
        s = f"{_list(names)} {'are' if len(names) > 1 else _be(names[0])} {want}"
    return {"answer": ("Yes, " if yes else "") + s + but + ".", "entities": hit}


def _reading(home, q, area=None, who=None):
    """A sensor by what it measures and the room or thing it's for. None unless the rest of the words name one."""
    kinds = [k for k, rx in MEASURE.items() if rx.search(q)]
    if len(kinds) != 1:
        return None
    k = kinds[0]
    _w, units, cls = MEASURES[k]
    areas = getattr(home, "areas", None) or {}
    want = {_sing(w) for w in re.findall(r"[a-z0-9]+", q.lower().replace("'s ", " ")) if w not in FILLER}
    mine = re.search(r"\b(?:my|i)\b", q, re.I)
    if not want and not mine and k == "battery":
        return None                              # "what's the battery": of what?
    rows = []
    for e, c in home.catalog.items():
        dom, a = e.split(".")[0], c.get("attrs") or {}
        st, live = _live(home, e)
        if dom == "sensor" and (c.get("unit") or "") in units and (a.get("device_class") == cls or cls in _set(c.get("name"))):
            val = _num(st, c.get("unit"))
        elif dom == "climate" and k == "temperature" and live.get("current_temperature") is not None:
            st = live["current_temperature"]
            val = _num(st, "°")
        else:
            continue
        name = _set(c.get("name"))
        if all(any(w == n or (len(w) >= 5 and n.endswith(w)) for n in name | _set(areas.get(e))) for w in want):
            rows.append((dom != "sensor", len(name - want - FILLER), e, st, val))
    rows = [r for r in rows if r[3] not in GONE]
    if not want and mine and who:
        w = _set(who)
        rows = [r for r in rows if w <= _set(home.catalog[r[2]].get("name"))] or rows
    if not want and area:                        # "how warm is it in here?": the room it was said in, if it has one
        rows = [r for r in rows if (areas.get(r[2]) or "") == area.lower()] or rows
    if any(not r[0] for r in rows):
        rows = [r for r in rows if not r[0]]     # a real sensor before a thermostat's own reading
    rows.sort()
    if not rows or len(rows) > 4:
        return None
    ids = [r[2] for r in rows]
    if len(rows) == 1:
        s = f"{_name(home, ids[0])}: {rows[0][4]}."
    else:
        s = "; ".join(f"{_name(home, r[2])}: {r[4]}" for r in rows) + "."
    return {"answer": s, "entities": ids}


def _in_words(home, q):
    """"Is the robot on the charger?": a thing whose state is told in words ("on the charger, battery about 100%"). Yes
    when the words asked about are in it, no when it says not; otherwise nothing is claimed."""
    m = re.match(r"^(?:is|are)\s+(?:the\s+|my\s+)?(?P<r>.+)$", q, re.I)
    if not m:
        return None
    ws = [w for w in re.findall(r"[a-z0-9']+", m.group("r").lower())]
    for eid, c in home.catalog.items():
        if eid.split(".")[0] != "sensor" or c.get("unit"):
            continue
        st = _live(home, eid)[0]
        if st in GONE or re.fullmatch(r"-?[\d.]+", str(st)):
            continue
        name = _set(c.get("name"))
        n = next((i for i in range(min(3, len(ws) - 1), 0, -1) if _set(" ".join(ws[:i])) and _set(" ".join(ws[:i])) <= name), 0)
        pred = {_sing(w) for w in ws[n:]} - {"the", "a", "an", "his", "her", "its", "their", "my"}
        if not n or not pred:
            continue
        for part in re.split(r"[,;.]\s+|,", str(st)):
            pw = [_sing(w) for w in re.findall(r"[a-z0-9']+", part.lower())]
            if pred <= set(pw):
                no = set(pw) & {"no", "not", "isn't", "never"} and not pred & {"no", "not"}
                return {"answer": f"{'No' if no else 'Yes'}. {_name(home, eid)}: {st}.", "entities": [eid]}
    return None


def answer(question, home, area=None, who=None):
    q = (question or "").replace("’", "'").strip()
    if not q or len(q) > 120 or not getattr(home, "catalog", None):
        return None
    lead = ASK.match(q).group()
    q = q[len(lead):]
    if re.search(r"\b(?:if|whether)\s*$", lead, re.I):       # "tell me if the fan is on" -> "is the fan on"
        q = re.sub(r"^(.+?)\s+(is|are)\s+(.+)$", r"\2 \1 \3", q, flags=re.I)
    q = re.sub(r"\s+", " ", NOW.sub(" ", q)).strip(" ?.!,")
    if NOT_NOW.search(q):
        return None
    r = None
    m = WHICH.match(q)
    if m:
        r = _which(home, m.group("n") or m.group("n2"), m.group("p"), yes=bool(m.group("n2")))
    if r is None:
        m = IS.match(q) or LEFT.match(q)
        if m:
            r = _yes_no(home, m.group("d"), m.group("p"))
    if r is None:
        m = DID.match(q)
        if m:
            r = _yes_no(home, m.group("d"), DID_P[re.sub(r"\s+", " ", m.group("v").lower())])
    if r is None:
        r = _in_words(home, q)
    if r is None and re.match(r"^(?:what|how|(?:the |my )?\S+(?: \S+){0,4}$)", q, re.I):
        r = _reading(home, q, area, who)
    if r is None:
        return None
    r["personal"] = any(PERSONAL.search(home.catalog[e].get("name") or "") for e in r["entities"])
    return r
