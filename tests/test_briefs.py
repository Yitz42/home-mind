"""The phone messages say what matters, once (briefs.py, morning.py, evening.py, house.MATTERS, store.MACHINE_SOURCES).

  python tests/test_briefs.py
"""
import ast
import asyncio
import glob
import json
import os
import sys
import time
import types
from datetime import datetime, timedelta

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
APP = os.path.join(ROOT, "home_mind", "rootfs", "app")
sys.path.insert(0, APP)
from homemind import briefs, house, overnight, patterns, tidy, wakealarm  # noqa: E402
from homemind.day import AskBatch, Day  # noqa: E402
from homemind.evening import Evening  # noqa: E402
from homemind.home import Home  # noqa: E402
from homemind.morning import Morning  # noqa: E402
from homemind.store import MACHINE_SOURCES, Store  # noqa: E402

FAILS = []
DAY = 86400
run = lambda c: asyncio.new_event_loop().run_until_complete(c)


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  got {got!r}"))
    if not ok:
        FAILS.append(name)


T = {"now": time.time()}
fresh = lambda: Store(":memory:", clock=lambda: T["now"])


class Phone:
    """Home Assistant with one phone; result: what ha.push() answers."""
    def __init__(self, result="sent", sensors=None, forecast=None):
        self.result, self.sensors, self.forecast = result, sensors or {}, forecast or {}
        self.got, self.tiers, self.batcher, self.day = [], [], None, None

    async def notify(self, *a, **k):
        pass

    async def push(self, target, data, tier="routine", **k):
        if self.result == "sent":
            self.got.append(data)
        self.tiers.append(tier)
        return self.result

    async def state(self, eid):
        return self.sensors.get(eid)

    async def post_json(self, path, payload, timeout=30):
        return {"service_response": {payload["entity_id"]: {"forecast": self.forecast.get(payload["type"]) or []}}}


class Cal:
    def __init__(self, **by):
        self.by = by

    def events_on(self, day, q=None):
        off = (day - datetime.now().date()).days
        return [{"title": t, "meta": {"summary": t, "all_day": False, "start": datetime.combine(day, datetime.min.time())
                                      .replace(hour=h).isoformat()}} for h, t in self.by.get({0: "today", 1: "tomorrow"}.get(off), [])]


class Pantry:
    def __init__(self, *items):
        self.rows = [{"name": n, "days_left": d} for n, d in items]

    def soon(self, days=2):
        return [i for i in self.rows if i["days_left"] <= days]


def ledger():
    st = fresh()
    says = []
    t0 = T["now"]
    for d in range(30):
        T["now"] = t0 + d * DAY
        for name, gaps, forever in (("once", (), False), ("backs off", (3, 7), False), ("stays", (3, 7), True)):
            s = briefs.Said(st)
            if s.due(name, "x", gaps, forever):
                says.append((name, d))
                s.mark(name, "x")
                s.commit()
    days = lambda n: [d for k, d in says if k == n]
    check("said once is once", days("once") == [0], days("once"))
    check("a nag backs off, then stops", days("backs off") == [0, 3, 10], days("backs off"))
    check("what must not be dropped backs off to weekly", days("stays") == [0, 3, 10, 17, 24], days("stays"))
    check("changed is news again", briefs.Said(st).due("once", "y"))
    T["now"] = t0


def food_and_tasks():
    st = fresh()
    mo = Morning(st, Phone(), Cal(), notify="notify.p")
    mo.pantry = Pantry(("instant oats", -449), ("plum jam", -3))
    texts = []
    t0 = T["now"]
    for d in range(12):
        T["now"] = t0 + d * DAY
        texts.append(mo.build(commit=True))
    T["now"] = t0
    check("food long past its date is asked about once, differently", [i for i, t in enumerate(texts) if "instant oats" in t] == [0]
          and "Long past" in texts[0], texts[0])
    check("food just past its date twice, then no more", [i for i, t in enumerate(texts) if "plum jam" in t] == [0, 4],
          [i for i, t in enumerate(texts) if "plum jam" in t])
    st = fresh()
    mo = Morning(st, Phone(), None, notify="notify.p")
    mo.ticktick = types.SimpleNamespace(brief_lines=lambda: ["Overdue tasks 1: Pay the gas bill", "Tasks due today: Call the bank"])
    texts = []
    for d in range(12):
        T["now"] = t0 + d * DAY
        texts.append(mo.build(commit=True))
    T["now"] = t0
    check("due today is always said", all("Call the bank" in t for t in texts))
    check("overdue comes back after 3 days, then weekly", [i for i, t in enumerate(texts) if "gas bill" in t] == [0, 3, 10])


def quiet_and_not_seen():
    st = fresh()
    ph = Phone()
    mo = Morning(st, ph, Cal(), notify="notify.p")
    for src, title in (("comfort", "Comfort action (cycle)"), ("weather", "Weather Mon Mar 1 2027"), ("morning", "Morning summary"),
                       ("calendar", "Lunch"), ("automations", "Ran Porch light")):
        st.remember(text=title + ": all fine", title=title, source=src, shelf="home/automations" if src == "automations" else "x",
                    meta={"result": "done"})
    r = run(mo.send())
    check("only machine-filed notes: no morning message", not ph.got and r.get("skipped"), (ph.got, r))
    st.remember(text="The blue tent is in the loft.", source="chat")
    r = run(mo.send())
    check("what you said yourself brings no message by itself", not ph.got and "blue tent" in mo.build(), (ph.got, r))
    ev = Evening(st, ph, notify="notify.p")
    r = run(ev.send())
    check("... nor in the evening", not ph.got and r.get("skipped"), r)
    mo.pantry = Pantry(("plum jam", -3))
    ph.result = "capped"
    run(mo.send())
    ph.result = "sent"
    run(mo.send())
    check("a message the phone never got is said the next time", ph.got and "plum jam" in ph.got[-1]["message"], ph.got)
    check("the asides come along", "blue tent" in ph.got[-1]["message"])
    ph.got.clear()
    run(mo.send())
    check("... and then it has been said", not ph.got, ph.got)
    dy = Day(st, clock=lambda: T["now"])
    mo.day = dy
    asks, t0 = [], T["now"]
    for d in range(6):
        T["now"] = t0 + (d + 6) * DAY
        ph.got.clear()
        run(mo.send())
        asks.append(any("rough today?" in g["message"] for g in ph.got))
    T["now"] = t0
    check("the check-in question stops after three mornings without an answer", asks == [True] * 3 + [False] * 3, asks)


def pressing():
    st = fresh()
    st.remember(text="Hall Door: open.", title="Hall Door: open", kind="fact", shelf="home/devices", source="home",
                meta={"entity_id": "cover.hall_door", "state": "open", "salience": 2, "why": ["cover open"]})
    st.remember(text="Blind: open.", title="Blind: open", kind="fact", shelf="home/devices", source="home",
                meta={"entity_id": "cover.blind", "state": "open", "salience": 2, "why": ["cover open"]})
    st.remember(text="Lamp: on.", title="Lamp: on", kind="fact", shelf="home/devices", source="home",
                meta={"entity_id": "light.lamp", "state": "on", "salience": 2, "why": ["unusual time"]})
    ph = Phone()
    ev = Evening(st, ph, notify="notify.p")
    T["now"] += 1
    run(ev.send())
    msg = ph.got[-1]["message"] if ph.got else ""
    check("a door left open is said; a blind and a lamp aren't", "Still open: Hall Door" in msg and "Blind" not in msg and "Lamp" not in msg, msg)
    check("... and isn't lost to the day's limit", ph.tiers[-1] == "important", ph.tiers)
    st2 = fresh()
    ev = Evening(st2, ph, notify="notify.p")
    ev.cal = Cal(tomorrow=[(9, "Pottery class")])
    run(ev.send())
    check("tomorrow alone is a routine notice", ph.tiers[-1] == "routine" and "Tomorrow: 9:00 AM Pottery class." in ph.got[-1]["message"])


def automations():
    st = fresh()
    t0 = T["now"]
    ran = lambda res: st.remember(text=f"Home Mind ran my automation \"Pump\": {res}; nothing to do", title="Ran Pump", kind="fact",
                                  shelf="home/automations", source="automations", meta={"result": res})
    ran("done")
    ev = Evening(st, Phone())
    T["now"] = t0 + 1
    check("a run that worked is not news", ev.build() == "", ev.build())
    ran("error: no answer")
    check("one that failed is", "Automation failed: Pump" in ev.build(commit=True), ev.build())
    check("... and the morning doesn't repeat it", "Pump" not in Morning(st, Phone(), None).build())
    T["now"] = t0


def readings():
    s = {"lo": 40, "hi": 45, "med": 42, "mad": 1, "n": 99}
    m = lambda name, unit, attrs, v, how="high", st=s: house.matters(name, unit, attrs, v, how, st)
    check("humidity far outside matters", m("Attic", "%", {"device_class": "humidity"}, 70))
    check("humidity a little outside doesn't", not m("Attic", "%", {"device_class": "humidity"}, 47))
    for dc, unit in (("signal_strength", "dBm"), ("data_rate", "MB/s"), ("battery", "%"), ("voltage", "V"), ("distance", "m"),
                     ("speed", "m/s"), ("illuminance", "lx")):
        check(f"{dc} never does", not m("Thing", unit, {"device_class": dc}, 9e5))
    check("a unit nobody lives by (mm/s²) never does", not m("Gadget X", "mm/s²", {"state_class": "measurement"}, 9e5))
    check("a counter never does", not m("Meter", "W", {"device_class": "power", "state_class": "total_increasing"}, 9e5))
    check("a watch without a device_class still does", m("Pulse", "bpm", {}, 140) == "heart_rate")
    check("too little power use doesn't", not m("Heater", "W", {"device_class": "power"}, 0, "low"))
    check("degrees Celsius use a smaller step", m("Room", "°C", {"device_class": "temperature"}, 48.5) and
          not m("Room", "°F", {"device_class": "temperature"}, 48.5))
    st = fresh()
    h = Home(st, None)
    names = {"sensor.gadget": ("Gadget X", "mm/s²", {}), "sensor.attic": ("Attic Humidity", "%", {"device_class": "humidity"})}
    h.model = {"baselines": {e: {"name": n[0], "all": s} for e, n in names.items()}}
    h.catalog = {e: {"name": n, "kind": "reading", "domain": "sensor", "unit": u, "attrs": a, "state": "90"} for e, (n, u, a) in names.items()}
    t0, told = T["now"], []
    for d in range(12):
        T["now"] = t0 + d * DAY
        h.noticed = {}
        for e in names:
            for _ in range(2):
                out = h._salience(e, h.catalog[e], "90", T["now"])
        told += [d] * len(h.notices)
        if d == 0:
            check("the gadget is filed as an ordinary change", h.notices and "Gadget" not in str(h.notices), h.notices)
        h.notices = []
    check("a reading that stays high is noticed when it starts, then backs off", told == [0, 3, 10], told)
    check("... and is still filed as unusual", "higher than usual" in out.get("unusual", ""), out)
    T["now"] = t0
    # a reading that stays put is looked at twice
    st = fresh()
    h = Home(st, None)
    h.model = {"baselines": {"sensor.attic": {"name": "Attic Humidity", "all": s}}}
    h.seen["sensor.attic"] = ("42", time.time() - 9000)
    for age in (9000, 9000):
        h.catalog = {"sensor.attic": {"name": "Attic Humidity", "kind": "reading", "domain": "sensor", "unit": "%",
                                      "attrs": {"device_class": "humidity"}, "state": "88"}}
        h.log_changes()
        h.seen["sensor.attic"] = (h.seen["sensor.attic"][0], time.time() - age)
    check("a steady unusual reading is noticed too", len(h.notices) == 1, h.notices)
    # carbon monoxide: first in line, and to the phone at once; the rest waits for the morning
    from homemind import main as M
    st = fresh()
    h = Home(st, None)
    co = {"name": "Hall Carbon Monoxide", "kind": "reading", "domain": "sensor", "unit": "ppm", "attrs": {"device_class": "carbon_monoxide"}}
    h.catalog = {"sensor.co": co, "sensor.attic": {"name": "Attic Humidity", "kind": "reading", "domain": "sensor", "unit": "%",
                                                   "attrs": {"device_class": "humidity"}}}
    h.model = {"baselines": {"sensor.co": {"name": co["name"], "all": dict(s, lo=0, hi=2)}, "sensor.attic": {"name": "Attic Humidity", "all": s}}}
    for eid, v in (("sensor.attic", "88"), ("sensor.co", "60")):
        for _ in range(2):
            h._salience(eid, h.catalog[eid], v, T["now"])
    sent = []

    class Night:
        async def notify(self, *a):
            pass

        async def push(self, target, data, tier="routine", now=False, batch=False):
            sent.append((data["message"].split(" is ")[0], tier, now, batch))
    app = types.SimpleNamespace(home=h, house_notices=True, evening=types.SimpleNamespace(notify="notify.p"), ha=Night())
    asyncio.run(M.App.tell_house_notices(app))
    check("carbon monoxide is told now, humidity in the morning", sent == [
        ("Hall Carbon Monoxide", "important", True, False), ("Attic Humidity", "routine", False, True)], sent)
    # flagged by the old rules, before the update: not said tonight either
    st = fresh()
    for eid, extra in (("sensor.gadget", {}), ("sensor.attic", {"measures": "humidity"})):
        st.remember("x", title=f"{eid}: 9", source="home", shelf="home/readings", meta=dict(
            entity_id=eid, state="9", unusual=f"{eid} is 9, higher than usual", salience=9, **extra))
    b = briefs.Brief(briefs.Said(st))
    Evening(st, Phone(), notify="notify.p")._house(b, time.time() - 600, time.time() + 60)
    check("a reading flagged before the update isn't repeated", "attic" in b.text() and "gadget" not in b.text(), b.text())
    # said in the evening: not again the next morning
    ph = Phone()
    ph.batcher = AskBatch(st, clock=lambda: T["now"])
    ph.batcher.add("Home Mind: something unusual", "Attic Humidity is 88 %, higher than usual for this time of day (usually 40 to 45 %).")
    ev = Evening(st, ph, notify="notify.p")
    ev._drop_held("House: Attic Humidity is 91 %, higher than usual for this time of day (usually 40 to 45 %)")
    check("a notice the evening brief said doesn't wait for the morning", ph.batcher.pending() == 0)


def weather_and_alarm():
    now = datetime.now().replace(minute=0, second=0, microsecond=0)
    today, st = now.date(), fresh()
    iso = lambda h: datetime.combine(today, datetime.min.time()).replace(hour=h).astimezone().isoformat()

    def words(hourly, daily=(), day=today, only=None, unit="°F"):
        b = briefs.Brief(briefs.Said(st))
        briefs.add_weather(b, {"hourly": hourly, "daily": list(daily), "unit": unit}, day, only)
        return b.text()
    dry = [{"t": iso(h), "temp": 50, "state": "cloudy", "rain": 10} for h in (8, 10, 12, 14)]
    check("an ordinary day has no weather line", words(dry, [{"t": iso(0), "hi": 55, "lo": 40, "state": "cloudy"}]) == "")
    wet = dry[:2] + [dict(dry[2], state="rainy")]
    check("rain, and from when", words(wet) == "Rain from about 12:00 PM: take an umbrella.", words(wet))
    check("snow goes before rain", words(wet + [dict(dry[3], state="snowy")]).startswith("Snow from about 2:00 PM"))
    check("the evening only warns of snow", words(wet, only="snow") == "")
    ice = [dict(x, temp=8) for x in dry]
    check("bitter cold", words(ice, [{"t": iso(0), "hi": 20}]) == "Very cold today: high 20°, low 8°.", words(ice, [{"t": iso(0), "hi": 20}]))
    check("20 degrees Celsius isn't cold", words([dict(x, temp=20) for x in dry], [{"t": iso(0), "hi": 22}], unit="°C") == "")
    # the wake alarm's sensor -> leave by, and tomorrow's alarm
    d1 = today + timedelta(days=1)
    evs = [{"summary": "Pottery class", "location": "Kiln Lane", "start": {"dateTime": datetime.combine(x, datetime.min.time())
            .replace(hour=10).astimezone().isoformat()}} for x in (today, d1)]
    ph = Phone()

    async def get_json(path, params=None):
        return evs

    async def sensor(eid, state, attrs=None):
        ph.sensors[eid] = {"state": state, "attributes": attrs}
    ph.get_json, ph.sensor = get_json, sensor
    run(wakealarm.WakeAlarm(ph, {"wake_alarm_calendars": ["calendar.x"]}).tick())
    cal = Cal(today=[(10, "Pottery class"), (19, "Quiz night")], tomorrow=[(10, "Pottery class")])
    run(Morning(st, ph, cal, notify="notify.p").send())
    check("when to leave for the first thing", "Today: 10:00 AM Pottery class (leave by 9:40 AM); 7:00 PM Quiz night" in ph.got[-1]["message"], ph.got[-1:])
    ev = Evening(st, ph, notify="notify.p")
    ev.cal = cal
    run(ev.send())
    check("tomorrow's alarm", "Tomorrow: 10:00 AM Pottery class. Alarm 8:10 AM." in ph.got[-1]["message"], ph.got[-1:])


def machine_filed():
    """Every note source written in the code is known to be a person's or the machine's: a new logger that is on
    neither list would come back as "Remembered: ..." news, duplicates and links."""
    person = {"api", "voice", "mcp", "claude", "panel", "telegram", "email", "web", "said", "confirmed", "correction", "edit",
              "journal", "overnight", "", "photo", "added", "you", "button", "ask", "markdown", "organize", "scene", "safety"}
    test_only = {"test", "test-extract"}
    unknown = {}
    for f in glob.glob(os.path.join(APP, "homemind", "*.py")):
        for n in ast.walk(ast.parse(open(f, encoding="utf-8").read())):
            if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "remember":
                for k in n.keywords:
                    if k.arg == "source" and isinstance(k.value, ast.Constant) and \
                            k.value.value not in {*person, *test_only, *MACHINE_SOURCES}:
                        unknown[k.value.value] = os.path.basename(f)
    check("every note source is a person's or in store.MACHINE_SOURCES", not unknown, unknown)
    st = fresh()
    for k in range(6):
        T["now"] += 60
        st.remember(text="day: preferred 68.0°F from 12 votes, target 68, humidity 45", title="Comfort action (cycle)", kind="episode",
                    shelf="comfort/actions", tags=["comfort"], source="comfort")
        st.remember(text=f"Weather day {k}: cloudy, pressure steady, humidity high", title=f"Weather {k}", source="weather", tags=["weather"])
        st.remember(text="Morning workout: bench press and rowing.", title="Workout", shelf="body/workouts", source="chat")
    a = st.remember(text="The velvet curtains came from the Aldford market.", source="chat", tags=["curtains"])["id"]
    b = st.remember(text="Wash the velvet curtains from Aldford market cold.", source="chat", tags=["curtains"])["id"]
    check("logs, and things that happened again, aren't duplicates", tidy.duplicates(st) == [], tidy.duplicates(st))
    st.backfill_concept_links(days=30)
    linked = {r[0] for r in st.db.execute("SELECT i.source FROM links l JOIN items i ON i.id=l.a")}
    check("logs aren't linked to each other; your notes are", linked == {"chat"} and b in st.linked(a), linked)
    dig = overnight.synthesize_overnight_digest(st, mg_rep={"promoted": 2}, cases_rep={"checked": 9, "failed": 1}, concept_links=278)
    check("the digest's bookkeeping isn't a highlight", not dig["highlights"] and len(dig["upkeep"]) == 3, dig)
    check("... so it never reaches the phone", "overnight" not in Morning(st, Phone(), None).build())


def weekly():
    st, sent = fresh(), []
    p = patterns.Patterns.__new__(patterns.Patterns)
    p.store = st

    async def notify(title, text, tag, actions=None):
        sent.append(text)
    p._notify = notify
    p.report = lambda record=False: {"text": "This week: fog rated on 0 of 7 days\nPatterns: 0 days with a fog rating so far; "
                                             "comparisons start at 10 and get useful around 21.\nMissing: fog rating on 7 days"}
    run(p.send_report())
    check("a week with nothing in it sends no report, but keeps it", not sent and st.db.execute(
        "SELECT COUNT(*) FROM items WHERE shelf='summaries/patterns'").fetchone()[0] == 1, sent)
    p.report = lambda record=False: {"text": "This week: fog rated on 5 of 7 days, average 2.0/5\nMissing: sleep on 2 days"}
    run(p.send_report())
    check("one with ratings does, without the gaps", sent == ["This week: fog rated on 5 of 7 days, average 2.0/5"], sent)


for f in (ledger, food_and_tasks, quiet_and_not_seen, pressing, automations, readings, weather_and_alarm, machine_filed, weekly):
    f()
print(f"\n{len(FAILS)} failed" if FAILS else "\nALL BRIEF CHECKS PASSED")
sys.exit(1 if FAILS else 0)
