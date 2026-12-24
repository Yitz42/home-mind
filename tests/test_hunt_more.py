"""The 0.91.1 bug hunt, third part: the Home screen, the day's check-in, the journal, the symptom log, the calendar, and
what the panel says when Home Assistant refuses. Every group failed at least one check on 0.91.0. Exits 1 if any fails.

  python tests/test_hunt_more.py
"""
import asyncio
import os
import sys
import tempfile
import types
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
_api = open(os.path.join(HERE, "test_review_api.py")).read().split("\n# ---- the table")[0]
_ns = {"__file__": os.path.join(HERE, "test_review_api.py"), "__name__": "stub"}
exec(compile(_api, _ns["__file__"], "exec"), _ns)          # the real app on the aiohttp stand-in
M, make_app, call = _ns["M"], _ns["make_app"], _ns["call"]
FAILS = []


def check(name, ok, extra=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(extra)[:160]}"))
    if not ok:
        FAILS.append(name)


from homemind import calendars, comfort, connect, day, hub, journal  # noqa: E402
from homemind.mind import Mind  # noqa: E402
from homemind.store import Store  # noqa: E402


def store():
    return Store(os.path.join(tempfile.mkdtemp(), "m.db"))


# ---- the day's check-in, right after it was asked ------------------------------------------------------------------------------
def checkin():
    for said, want in (("not a good day", "low"), ("I'm not feeling great", "low"), ("it isn't a great one", "low"), ("not a bad day", "good"),
                       ("not bad", "good"), ("pretty good", "good"), ("fine, just tired", "low"), ("not tired, good", "good"),
                       ("no complaints, good", "good"), ("rough", "rough")):
        check(f"check-in: {said}", day.parse(said, expecting=True) == want, day.parse(said, expecting=True))


# ---- the symptom log ------------------------------------------------------------------------------------------------------------
def symptoms():
    def said(text):
        return connect.Symptoms(store()).mention(text, "Sam")
    for text in ("I need to get gas on the way home", "I'm almost out of gas", "my car needs gas", "the wind is so loud I can hear it", "my gas bill is so high",
                 "the app keeps crashing on my phone", "my computer crashed again", "I'm annoyed that the printer crashed",
                 "there's so much fog outside my window", "I'm driving in dense fog", "I woke up at 7 and I feel great", "I'm waking up at 6 tomorrow",
                 "I'm not foggy today", "I haven't had a headache in weeks", "I have no headache today", "my mom has a headache", "my dog is so gassy"):
        check(f"not a symptom of the speaker's: {text}", said(text) == [], said(text))
    for text, want in (("I'm so gassy", "gas"), ("why am I so bloated", "gas"), ("I don't know why I'm so gassy", "gas"), ("I've got bad gas", "gas"),
                       ("I keep getting gas after lunch", "gas"), ("I crashed hard after class", "crash"), ("I'm crashing", "crash"),
                       ("I'm exhausted and my computer crashed", "crash"), ("my brain fog is bad", "fog"), ("I feel foggy", "fog"),
                       ("I keep waking up at night", "sleep"), ("I woke up four times last night, I'm annoyed", "sleep"), ("I can't sleep", "sleep"),
                       ("I woke up at 3 am again", "sleep"), ("I have a headache", "headache"), ("my headache is back", "headache"),
                       ("my mom is loud and I have a headache", "headache"), ("it's not just the headache, I'm dizzy", "dizzy")):
        check(f"a symptom: {text}", want in said(text), said(text))


# ---- the Home screen ------------------------------------------------------------------------------------------------------------
def home():
    def notes(hour):
        now = datetime(2026, 11, 4, hour).timestamp()
        kw = {"now": now} if "now" in hub.factors_for.__code__.co_varnames else {}
        fs = hub.factors_for([{"day": "2026-11-04"}], {"protein": 10, "water": 1, "coffee": 0}, "2026-11-04", **kw)
        return " ".join(f["note"] for s in fs.values() for d in s for f in d)
    check("in the morning: before 2:30, before 5 PM", "2:30" in notes(10) and "5 PM" in notes(10), notes(10))
    check("at 9 PM: not a snack before 2:30", "2:30" not in notes(21), notes(21))
    check("at 9 PM: not two glasses before 5 PM", "5 PM" not in notes(21), notes(21))

    def at(*states):
        return hub.place(types.SimpleNamespace(home=types.SimpleNamespace(catalog={f"person.p{i}": {"state": s} for i, s in enumerate(states)})))
    check("nobody's place known isn't away", at("unknown") is None and at("unavailable", "") is None, (at("unknown"), at("unavailable", "")))
    check("home, away, and one with no tracker", (at("home", "unknown"), at("not_home", "unknown"), at("Work")) == ("home", "away", "away"))


# ---- the journal ----------------------------------------------------------------------------------------------------------------
async def nights():
    clock = {"now": datetime(2026, 11, 4, 23, 30, 30)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(clock["now"].timestamp())
    real, journal.datetime = journal.datetime, Clock
    try:
        def book(chat):
            st = store()
            return st, journal.Journal(st, types.SimpleNamespace(models={"m": 1}, get=lambda n: types.SimpleNamespace(chat=chat, cfg={}, name="m")))

        seen = []

        async def chat(system, msgs, **k):
            seen.append(msgs[0]["content"])
            return {"text": "You did things."}

        def note(st, text, *when):
            st.remember(text=text, title=text, shelf="journal", source="voice", at=datetime(2026, 11, *when).timestamp())
        orig, journal.default_model = journal.default_model, lambda models, names: "m"
        priv = sys.modules["homemind.privacy"] if "homemind.privacy" in sys.modules else __import__("homemind.privacy", fromlist=["x"])
        cloud, priv.is_cloud = priv.is_cloud, lambda m: False
        try:
            st, j = book(chat)
            note(st, "planted the garlic", 4, 10)
            await j.tick()
            note(st, "decided to repaint the shed", 4, 23, 45)
            note(st, "bought paint", 5, 12)
            clock["now"] = datetime(2026, 11, 5, 9)
            await j.tick()
            clock["now"] = datetime(2026, 11, 5, 23, 31)
            await j.tick()
            check("said at 11:45 PM, after the summary: in the next one", any("shed" in s for s in seen), seen)
            check("and nothing is summed up twice", sum("garlic" in s for s in seen) == 1, seen)
            seen.clear()
            clock["now"] = datetime(2026, 11, 7, 8)             # switched off at 11:30 PM on the 6th
            st, j = book(chat)
            note(st, "fixed the gate", 6, 15)
            await j.tick()
            await j.tick()
            check("a night missed is summed up in the morning, once", sum("gate" in s for s in seen) == 1 and j.summarized(datetime(2026, 11, 6).date()), seen)
        finally:
            journal.default_model, priv.is_cloud = orig, cloud
    finally:
        journal.datetime = real


# ---- the calendar ---------------------------------------------------------------------------------------------------------------
def trips():
    st = store()
    for title, a, b in (("Trip", (4, 9), (6, 17)), ("Late show", (4, 22), (5, 0))):
        s, e = datetime(2026, 11, *a), datetime(2026, 11, *b)
        st.remember(text=f"Calendar (Home): {title}, {s:%A %b %d %Y}.", title=title, shelf="calendar/home", source="calendar",
                    meta={"event": title, "calendar": "calendar.home", "start": s.isoformat(), "end": e.isoformat(), "all_day": False, "summary": title})
    c = calendars.Calendars(st, None)
    on = {d: [e["title"] for e in c.events_on(datetime(2026, 11, d).date())] for d in (3, 4, 5, 6, 7)}
    check("a trip is on every day it lasts", ["Trip" in on[d] for d in (3, 4, 5, 6, 7)] == [False, True, True, True, False], on)
    check("one that ends at midnight isn't on the next day", "Late show" in on[4] and "Late show" not in on[5], on)
    cal = hub.calendar(types.SimpleNamespace(calendars=c), datetime(2026, 11, 5, 12).timestamp())
    check("the middle day of a trip is all day", [x["all_day"] for x in cal["today"]] == [True], cal)


# ---- comfort control -----------------------------------------------------------------------------------------------------------
async def refused_comfort():
    V = comfort.VARS

    class Ha:
        def __init__(self):
            self.s = {"climate.bedroom_temp": {"state": "heat", "attributes": {"current_temperature": 58, "temperature": 70}}, V["enabled"]: {"state": "on"},
                      V["min"]: {"state": "64"}, V["max"]: {"state": "76"}}
            self.notes = []

        async def state(self, e):
            return self.s.get(e)

        async def call(self, d, sv, data, approved=False):
            return 500

        async def notify(self, *a):
            self.notes.append(a[1])

        async def sensor(self, *a):
            pass
    t = {"now": datetime(2026, 11, 14, 15).timestamp()}
    ha = Ha()
    c = comfort.Comfort(Mind(tempfile.mkdtemp(), None), ha, clock=lambda: t["now"])
    st = await c.cycle()
    check("settings Home Assistant refused aren't called written", not st.get("writes") and "->" not in st["action"], st)
    t["now"] += 3600
    for _ in range(3):
        await c.cycle()
        t["now"] += 300
    check("couldn't switch itself off: said so, once", len(ha.notes) == 1 and "turned comfort control off" not in ha.notes[0], ha.notes)


# ---- the panel, with a Home Assistant that says no -------------------------------------------------------------------------------
def panel():
    a = make_app()
    app = M.build(a)

    class Ha:
        available = True

        async def call(self, *x, **k):
            return 500

        async def states(self):
            return [{"entity_id": "calendar.home", "state": "off", "attributes": {"supported_features": 7, "friendly_name": "Home"}}]

        def __getattr__(self, n):
            async def nothing(*x, **k):
                return None
            return nothing
    a.ha = Ha()
    for op in ({"op": "add", "item": "eggs"}, {"op": "done", "uid": "1"}):
        s, d = call(app, "POST", "/api/todo", dict(op, entity="todo.shopping_list"))
        check(f"shopping list, {op['op']}: refused is an error", s == 502, (s, d))
    ics = b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Dinner\r\nDTSTART:20261110T180000\r\nDTEND:20261110T190000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    try:
        row = a.drive.add("dinner.ics", ics)
        s, d = call(app, "POST", f"/api/files/{row['id']}/calendar", {"i": 0})
        check("an invite's event: refused is an error", s == 502, (s, d))
    except (AttributeError, TypeError) as e:
        check("an invite's event: refused is an error", False, repr(e))
    a.opts["travel_away_entity"] = "input_boolean.away"
    s, d = call(app, "POST", "/api/travel", {"on": True})
    check("away: said when the house didn't go", s == 200 and "away" not in d and d.get("away_error"), (s, d))
    for states, want in ((("unknown", "unknown"), False), (("home", "unavailable"), False), (("home", "not_home"), True), (("home", "home"), False),
                         (("home", "no tracker"), True)):
        a.home.catalog = {f"person.p{i}": {"state": "unknown" if s == "no tracker" else s, "name": f"P{i}",
                                           "attrs": {"device_trackers": [] if s == "no tracker" else [f"device_tracker.p{i}"]}} for i, s in enumerate(states)}
        check(f"private notes aloud with people {states}: {'yes' if want else 'no'}", a.alone("P0") is want, a.alone("P0"))
    r = asyncio.run(a._consent_automation_on({"entity_id": "automation.x"}))
    check("an automation agreed to that didn't switch on is an error", "error" in r, r)


for fn in (checkin, symptoms, home, nights, trips, refused_comfort, panel):
    r = fn()
    if asyncio.iscoroutine(r):
        asyncio.run(r)
print(f"\n{len(FAILS)} failed" if FAILS else "\nall ok")
sys.exit(1 if FAILS else 0)
