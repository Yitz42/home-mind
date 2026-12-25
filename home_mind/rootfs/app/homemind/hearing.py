"""What was probably said, when a command names something the house doesn't have: "turn off better lights" where there
are Bedroom Lights. Speech-to-text writes the closest common word, so a house command that nothing on the control list
fits is compared, by sound, with the house's own words. No model.

repair() swaps the words the house doesn't know for ones it does, plans the result with the ordinary rules, and says
how sure that is:
  sure      done straight away: it sounds clearly like one device, clearly more than any other, the rest of the name was
            heard right ("lights"), and the word heard isn't an ordinary room or device word that means something else
            ("bathroom lights" in a house without them is never the bedroom)
  not sure  asked: "Did you mean the Bedroom Lights?". A yes is remembered (kv heard_as), so it's asked once.
The caller (App._before_model) lets only open-level actions be "sure": a lock, garage door or heater is always asked, then
goes through its usual approval.
"""
import itertools
import re
import time
from difflib import SequenceMatcher

from .localctl import _sing, _words

# ACT is where the simulated misheard names stop producing wrong actions (0.62: 0.8-1.0% wrong; 0.70: 0.2%, all of it
# the planner's own; more questions in exchange). A wrong action costs more than a question.
ACT, ASK, MARGIN = 0.70, 0.45, 0.12
COMMON = 5.7             # zipf frequency: "their", "other", "there" are heard for what they are, so they're asked about
UNSAID = 0.05            # taken off for each word of a device's name that wasn't said at all
KV = "heard_as"
# ordinary words for rooms, places and things in a home: heard clearly, they name something, so one that isn't in this
# house is asked about, never taken for a sound-alike
ROOMS = frozenset("""attic backyard balcony barn basement bathroom bedroom cellar cloakroom closet conservatory corridor
den dining driveway entry entrance entryway family foyer front garage garden greenhouse guest hall hallway kitchen
landing laundry library living loft lounge mudroom nursery office outside pantry patio pool porch room shed stable
staircase stairs stairway study studio sunroom terrace toilet upstairs downstairs utility veranda yard workshop""".split())
THINGS = frozenset("""alarm aquarium blender camera car charger clock coffee computer cooker couch counter cupboard desktop
dishwasher door doorbell dryer extractor fireplace fountain freezer fridge furnace gate grill heater hob iron island
kettle laptop lock microwave mirror mixer monitor oven phone piano playstation printer projector pump radiator radio
router sauna shelf shower sink soundbar speaker sprinkler sprinklers stereo stove table telly television thermostat
toaster tree tub tv vacuum vent wardrobe washer washing window xbox christmas wall ceiling floor bed sofa""".split())
ORDINARY = ROOMS | THINGS
# words of the command itself, never a misheard name
COMMAND_WORDS = frozenset("""turn turned switch flip put set make change bring dim brighten adjust shut kill cut toggle
open close raise lower lock unlock run start activate trigger stop on off out up down to at and then also but except
leave keep all every everything the a an my our your this that these those in of for from with please can could would
will you hey ok okay now right just more less bit little some percent brightness level speed color colour half full
light lights lamp lamps fan fans switches blind blinds shade shades curtain curtains scene script routine mode is are
it me i we red orange yellow green blue purple pink white cyan magenta teal lavender warm cool daylight""".split())
NEAR = {frozenset(p): c for p, c in (("PF", .4), ("T0", .3), ("MN", .3), ("XS", .4), ("LR", .5), ("JX", .3), ("KT", .6),
                                     ("TX", .5), ("JK", .5), ("TJ", .5), ("0S", .5), ("0F", .5), ("KX", .6), ("FA", .5),
                                     ("HA", .3))}


def _codes(w):
    from .store import sound_key
    return sound_key(w) or [w.upper()]


def _apart(a, b):
    """Edit distance between two sound codes, with sounds that are easily confused (p/f, m/n, t/th) counted less."""
    prev = [0.8 * j for j in range(len(b) + 1)]
    for x in a:
        cur = [prev[0] + 0.8]
        for j, y in enumerate(b):
            cur.append(min(prev[j] + (0 if x == y else NEAR.get(frozenset((x, y)), 1.0)), prev[j + 1] + 0.8, cur[j] + 0.8))
        prev = cur
    return prev[-1]


def alike(a, b):
    """0 to 1: how much two words sound (mostly) and look (a little) alike."""
    a, b = a.lower(), b.lower()
    if _sing(a) == _sing(b):
        return 1.0
    code = max(1 - _apart(x, y) / max(len(x), len(y)) for x in _codes(a) for y in _codes(b))
    return max(0.0, 0.7 * code + 0.3 * SequenceMatcher(None, a, b).ratio())


def house_words(catalog, allowed=None):
    """The words of the names (and ids) of these devices, longer than two letters."""
    out = set()
    for e, c in catalog.items():
        if allowed is None or allowed(e):
            out |= {w for w in _words(c.get("name")) if len(w) > 2 and not w.isdigit()}
    return out


def aliases(store):
    try:
        return dict(store.kv_get(KV) or {})
    except Exception:  # noqa: BLE001 - no memory of earlier questions only means asking again
        return {}


def remember(store, swaps):
    """A person said yes to "did you mean": what was heard means that, from now on."""
    d = aliases(store)
    d.update({h: m for h, m in swaps})
    store.kv_set(KV, dict(list(d.items())[-200:]))


def forget(store, heard):
    """Take back a learned mishearing. True if there was one."""
    d = aliases(store)
    had = d.pop((heard or "").strip().lower(), None) is not None
    if had:
        store.kv_set(KV, d)
    return had


def repair(text, catalog, allowed, plan, known_as=None):
    """A command the rules can't read -> the closest thing the house has, or None:
    {"best": {"text", "steps", "score", "swaps": [(heard, meant)]}, "others": [same...], "sure": bool}.
    plan(text) -> the rule planner's steps for these words, or None."""
    said = [(m.group(), m.start(), m.end()) for m in re.finditer(r"[a-z0-9']+", (text or "").lower())]
    if not 2 <= len(said) <= 14:
        return None
    known_as = known_as or {}
    everything = {_sing(w) for w in house_words(catalog)} | {w for w in COMMAND_WORDS}
    targets = sorted(house_words(catalog, allowed) - COMMAND_WORDS)
    slots = []                                  # (start, end, heard, [(score, house word)])
    skip = set()
    for i, (w, s, e) in enumerate(said):
        if i in skip:
            continue
        if i + 1 < len(said):                   # "bed room", "hall way": one word heard as two
            both = w + said[i + 1][0]
            hit = [t for t in targets if t == both]
            if hit and not (w in everything and _sing(said[i + 1][0]) in everything and said[i + 1][0] != "room"):
                slots.append((s, said[i + 1][2], both, [(0.97, hit[0])]))
                skip.add(i + 1)
                continue
        if len(w) < 3 or w.isdigit() or w in COMMAND_WORDS or _sing(w) in everything:
            continue
        if known_as.get(w) in targets:
            slots.append((s, e, w, [(1.0, known_as[w])]))
            continue
        c = sorted(((alike(w, t), t) for t in targets), reverse=True)[:5]
        c = [x for x in c if x[0] >= ASK]
        if not c:
            return None                         # a word that sounds like nothing here: not ours to guess
        slots.append((s, e, w, c))
    if not 1 <= len(slots) <= 2:
        return None
    found = {}
    for combo in itertools.product(*(c for *_x, c in slots)):
        t, swaps = text, []
        for (s, e, heard, _c), (_score, word) in sorted(zip(slots, combo), key=lambda z: -z[0][0]):
            t = t[:s] + word + t[e:]
            swaps.append((heard, word))
        steps = plan(t)
        if not steps or not all(x.get("entity_id") for x in steps):
            continue
        key = tuple(sorted((x["entity_id"], x.get("action"), str(x.get("value"))) for x in steps))
        # "bedroom lights" is a device's whole name; "bed lights" leaves "under" of "Under Bed Light" unsaid
        said_now = {_sing(w) for w in _words(t)}
        unsaid = min(len({_sing(w) for w in _words((catalog.get(x["entity_id"]) or {}).get("name"))} - said_now) for x in steps)
        score = min(x[0] for x in combo) - UNSAID * unsaid
        if key not in found or score > found[key]["score"]:
            found[key] = {"text": t, "steps": steps, "score": round(score, 3), "swaps": swaps}
    if not found:
        return None
    rank = sorted(found.values(), key=lambda r: -r["score"])
    best = rank[0]
    heard = {_sing(w) for w, _s, _e in said}
    # the rest of the name was heard right: "lights" in "better lights"
    anchored = all(heard & {_sing(w) for w in _words((catalog.get(x["entity_id"]) or {}).get("name"))} for x in best["steps"])
    from .store import english_words
    plain = [h for h, m in best["swaps"] if (h in ORDINARY or _sing(h) in ORDINARY or
                                             english_words().get(h, 0) >= COMMON) and known_as.get(h) != m]
    learned = all(known_as.get(h) == m for h, m in best["swaps"])
    clear = len(rank) == 1 or best["score"] - rank[1]["score"] >= MARGIN
    return {"best": best, "others": [r for r in rank[1:] if best["score"] - r["score"] < MARGIN][:3],
            "sure": bool(learned or (best["score"] >= ACT and clear and anchored and not plain))}


# "Turn off." and nothing more: the device's name was the part speech-to-text lost ("turn off desk" also comes back as
# "turn off this", "turn off please" and "turn off, the")
CUT = re.compile(r"^(?P<verb>turn|switch|shut)\s+(?:(?:it|this|that|these|those|the|them)\s+)?(?P<way>on|off)"
                 r"(?:[\s,]+(?:the|a|an|my|this|that|these|those|it|them|please|now))*$", re.I)


def cut(text):
    """"turn off" when that's all that was said, else None."""
    m = CUT.match(re.sub(r"[\s.!?,]+$", "", text or ""))
    return f"turn {m.group('way').lower()}" if m else None


def usual(log, home, way, conversation_id=None, days=30, now=None):
    """The device a cut-off "turn off" most likely meant: the one just switched in this conversation, or the one that makes
    up most of the spoken "off"s of the last month. Only one that isn't off already and needs no approval. None if unclear."""
    now = now or time.time()
    try:
        rows = [d for d in log.recent(400, since=now - days * 86400, status="done")
                if d.get("source") in ("assist", "voice") and d.get("entity_id") and (d.get("action") or "").lower() in ("on", "off")]
    except Exception:  # noqa: BLE001 - no log: ask without a guess
        return None

    def fits(e):
        c = home.catalog.get(e)
        state = home.state_now(e) if hasattr(home, "state_now") else (c or {}).get("state")      # not the five-minute list
        return bool(c) and state not in (way, "unavailable") and home.allowed(e) and home.level(e, way, None)[0] == "open"
    if conversation_id:
        last = next((d for d in rows if d.get("conversation_id") == conversation_id and now - d["ts"] < 300), None)
        if last and fits(last["entity_id"]):
            return last["entity_id"]
    said = [d["entity_id"] for d in rows if d["action"].lower() == way]
    if len(said) < 3:
        return None
    e = max(set(said), key=said.count)
    return e if said.count(e) * 2 > len(said) and fits(e) else None


GARBLED = re.compile(r"^(?P<w>[a-z']+(?:\s+[a-z']+)?)\s+(?P<way>on|off)\s+(?:the\s+|my\s+)?(?P<d>[a-z0-9' ]{3,40})$", re.I)
VERB_LIKE = frozenset("cut put come then than and an in tor her earn learn done tone".split())


def garbled(text, catalog, allowed):
    """"then on desk", "curn off the bedroom lights": the verb came back as another word, and the rest is exactly one of the
    house's names -> (step, "turn on"). It is only ever asked, never done."""
    m = GARBLED.match(re.sub(r"[.!?,]+", " ", text or "").strip())
    if not m:
        return None
    w = [x for x in m.group("w").lower().split()]
    # "I turned off the kettle", "turned off the kettle" tell what was done
    if w[-1] in ("turn", "switch", "shut", "turned", "turning", "turns") or len(w) > 1 and w[0] not in ("to", "and", "a", "please", "hey", "so"):
        return None
    if not (w[-1] in VERB_LIKE or alike(w[-1], "turn") >= 0.6):
        return None
    want = {_sing(x) for x in _words(m.group("d"))}
    hits = [e for e, c in catalog.items() if allowed(e) and e.split(".")[0] in ("light", "switch", "fan", "humidifier", "media_player")
            and want and want == {_sing(x) for x in _words(c.get("name"))}]
    way = m.group("way").lower()
    return ({"entity_id": hits[0], "action": way, "value": None}, f"turn {way}") if len(hits) == 1 else None


def unknown_room(text, catalog, areas=None):
    """An ordinary room word the house has nothing by ("the study lights"), or None. No model can know it either."""
    have = {_sing(w) for w in house_words(catalog)} | {_sing(w) for a in (areas or {}).values() for w in _words(a)}
    for w in _words(text):
        if _sing(w) in ROOMS | {_sing(r) for r in ROOMS} and w != "room" and _sing(w) not in have and w not in COMMAND_WORDS:
            return w
    return None
