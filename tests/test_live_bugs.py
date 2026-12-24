"""Bugs found in the running house (0.89.1): false alarms, "on" that meant 5%, a comfort crash, a heater command that did
nothing. Most of these checks failed on 0.89.0. Exits 1 if any fails."""
import asyncio
import logging
import os
import sys
import tempfile
import types
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
import aiohttp  # noqa: E402
from homemind import ask_actions, automations, heat, nowboard, outbox, ownfacts, prefs as P, printing, rooms  # noqa: E402
from homemind.body import Body  # noqa: E402
from homemind.comfort import Comfort, ComfortModel  # noqa: E402
from homemind.day import Day  # noqa: E402
from homemind.decisions import DecisionLog  # noqa: E402
from homemind.ha import HA  # noqa: E402
from homemind.meds import MedsHabits  # noqa: E402
from homemind.pantry import Pantry  # noqa: E402
from homemind.speakers import VIEWER  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got}"))
    if not ok:
        FAILS.append(name)


def store():
    return Store(os.path.join(tempfile.mkdtemp(), "mind.db"))


T = [datetime(2026, 11, 2, 19, 0).timestamp()]


# ---- a command replaced by a newer one hasn't failed --------------------------------------------------------------------
async def outcomes():
    log = DecisionLog(os.path.join(tempfile.mkdtemp(), "log.db"), clock=lambda: T[0])
    states = {}

    async def get(e):
        return states.get(e)

    def did(e, svc, **data):
        T[0] += 5
        return log.record(entity_id=e, action=svc.split(".")[1], service=svc, data=data)
    a = did("light.strip", "light.turn_on", brightness_pct=5)
    b = did("light.strip", "light.turn_off")
    c = did("light.desk", "light.turn_on", brightness_pct=30)
    d = did("humidifier.room", "humidifier.turn_on")
    e = did("humidifier.room", "humidifier.set_humidity", humidity=45)
    states.update({"light.strip": {"state": "off", "attributes": {}}, "light.desk": {"state": "on", "attributes": {"brightness": 255}},
                   "humidifier.room": {"state": "off", "attributes": {"humidity": 45}}})
    q = rooms.Surprises(store(), clock=lambda: T[0])
    q.collect(log)
    check("a decision not checked yet isn't skipped for good", not q.open())
    T[0] += 300
    await log.sweep(get)
    seen = {k: log.get(i)["seen"] for k, i in dict(a=a, b=b, c=c, d=d, e=e).items()}
    check("on at 5%, then off: the first isn't a failure", seen["a"] == "unknown" and seen["b"] == "match", seen)
    check("a light that stayed at the wrong brightness still is", seen["c"] == "mismatch", seen)
    check("a humidifier told to come on and to hold 45%: still off is still a failure", seen["d"] == "mismatch" and seen["e"] == "match", seen)
    q.collect(log)
    check("a miss found after the first look is reported", {x["ref"] for x in q.open()} == {f"d{c}", f"d{d}"}, q.open())
    x, y = did("light.shelf", "light.turn_on"), did("light.shelf", "light.turn_on", brightness_pct=50)
    states["light.shelf"] = {"state": "off", "attributes": {}}
    T[0] += 300
    await log.sweep(get)
    check("a lamp that ignored it twice failed twice", [log.get(i)["seen"] for i in (x, y)] == ["mismatch"] * 2)
    q = rooms.Surprises(q.store, clock=lambda: T[0])
    q.collect(log)
    q.collect(log)
    check("and only once", len(q.open()) == 4, q.open())


# ---- how you like it: only what a person set --------------------------------------------------------------------------------
def preferences():
    def lamp(b, ctx=None):
        return {"light.desk": {"domain": "light", "state": "on", "attrs": {"brightness": b}, "ctx": ctx or {}}}

    def week(ctx, channel_of=None):
        pf = P.Prefs(store())
        for d in range(5):
            t = datetime(2026, 11, 2, 8).timestamp() + d * 86400
            pf.observe(lamp(255), now=t - 3600, channel_of=channel_of)
            pf.observe(lamp(13, ctx), now=t, channel_of=channel_of)
        return pf.learned(now=datetime(2026, 11, 6, 23).timestamp())
    check("a lamp dimmed by Adaptive Lighting (no user) teaches nothing", not week({"id": "al:1"}))
    check("a lamp a person dimmed does", [p["value"] for p in week({"id": "x", "user_id": "u1"})] == [5])
    check("a press on Home Mind's own page counts", len(week({"id": "x", "user_id": "sup"}, lambda c: "panel")) == 1)
    check("a quick action or an automation it ran doesn't", not week({"id": "x", "user_id": "sup"}, lambda c: "scene") and
          not week({"id": "x", "user_id": "sup"}, lambda c: "automation"))
    st = store()
    st.db.execute("CREATE TABLE pref_obs (eid TEXT, ts REAL, value REAL, band TEXT)")
    for d in range(6):
        t = datetime(2026, 11, 2, 8).timestamp() + d * 86400
        st.db.execute("INSERT INTO pref_obs VALUES ('light.desk', ?, 5, ?)", (t, P.band(t)))
    st.db.commit()
    pf = P.Prefs(st)
    check("what was learned before, from nobody in particular, isn't used", not pf.learned(now=datetime(2026, 11, 7, 9).timestamp()))
    check("nor deleted", st.db.execute("SELECT COUNT(*) FROM pref_obs").fetchone()[0] == 6)
    log = DecisionLog(os.path.join(tempfile.mkdtemp(), "log.db"))
    log.record(entity_id="light.a", action="turn_on", service="light.turn_on", channel="panel", source="scene", context_id="c1")
    log.record(entity_id="light.a", action="turn_on", service="light.turn_on", channel="panel", source="panel", context_id="c2")
    check("a context's own call is known", (log.channel_of("c1"), log.channel_of("c2"), log.channel_of("c3"), log.channel_of(None)) ==
          ("scene", "panel", None, None))


# ---- comfort ------------------------------------------------------------------------------------------------------------------
async def comfort():
    votes = []
    for i in range(40):
        x = 4 + (i * 7 % 40) / 8
        p, r = 70 - 1.2 * (x - 6.5), 64 + (i * 11 % 40) * 0.3
        votes.append({"room": r, "feeling": "cold" if r < p - 1 else "hot" if r > p + 1 else "ok", "situation": "night",
                      "signals": {"sleep": x}})
    check("(setup) the signal is confirmed", ComfortModel(votes).signals()["sleep"]["confirmed"])
    votes.append({"room": 70, "feeling": "ok", "situation": "night", "signals": {"sleep": None}})
    try:
        t = ComfortModel(votes).target("night", {"sleep": 5})[0]
    except TypeError as e:
        t = e
    check("a vote from a night the watch was off doesn't stop comfort", isinstance(t, float), repr(t))

    class Room(Comfort):
        n = 0

        async def vote(self, feeling, source="api"):
            Room.n += 1
            raise RuntimeError("Home Assistant went away halfway")
    press = {"state": "2026-11-02T10:00:00"}

    class Ha:
        async def state(self, e):
            return dict(press)
    c = Room(types.SimpleNamespace(store=store()), Ha())
    await c.poll_buttons()
    press["state"] = "2026-11-02T11:00:00"
    for _ in range(4):
        try:
            await c.poll_buttons()
        except RuntimeError:
            pass
    check("a press whose vote failed isn't voted again every minute", Room.n <= 3, Room.n)     # three buttons, once each


# ---- words -------------------------------------------------------------------------------------------------------------------------
def words():
    h = types.SimpleNamespace(catalog={"climate.room": {"name": "Bedroom Heater", "state": "heat", "attrs": {"temperature": 70, "temperature_unit": "°F"}}},
                              areas={"climate.room": "Bedroom"})
    for t in ("Set heater to 75°", "set thermostat to 75", "set heat to 75 degrees", "bedroom heater 75", "Set bedroom to 75°", "heat to 75", "the heat at 75", "turn heat up to 75"):
        r = heat.read(t, h) or {}
        check(f"heater: {t}", r.get("value") == 75, r)
    check("heater: a light isn't one", heat.read("set the bedroom to 75", h) is None)


async def timers():
    app = types.SimpleNamespace(ha=None)
    for t, secs in (("Set time for ten minutes", 600), ("set a timer for 5 minutes", 300), ("start time for one hour.", 3600), ("set a timer for twenty five minutes", 1500),
                    ("set a ten minute timer", 600), ("set a timer for an hour and a half", 5400), ("set a timer for half an hour", 1800),
                    ("set a timer for an hour and 10 minutes", 4200), ("set a timer for two and a half minutes", 150), ("set a pasta timer for nine minutes", 540)):
        r = await ask_actions._handle_timer(app, t, None)
        check(f"timer: {t}", ((r or {}).get("timer") or {}).get("seconds") == secs or str(secs // 60) in str(r and r["answer"]), r)
    for t in ("set time for dinner", "set the time for my dentist visit"):
        check(f"not a timer: {t}", await ask_actions._handle_timer(app, t, None) is None)
    for x in app.__dict__.get("_ask_timers", {}).values():
        x.cancel()


async def drive():
    st = store()
    app = types.SimpleNamespace(mind=types.SimpleNamespace(store=st), wake_alarm=types.SimpleNamespace(enabled=True, days=[], _int=lambda k, d: 25))
    own = ownfacts.OwnFacts(app)
    for q in ("How far is it to work?", "how long does it take to get to work", "how long is my commute?"):
        r = await own.answer(q)
        check(f"drive: {q}", r and "25 minutes" in r["answer"] and "don't have the distance" in r["answer"], r)
    for q in ("how long until I have to go to work?", "how far is it to Boston?", "how long did it take to get to work"):
        r = await own.answer(q)
        check(f"not the drive: {q}", not r or "25 minutes" not in r["answer"], r)
    st.remember(text="My drive to work is 14 miles.", shelf="inbox")
    check("a note that says it wins", await own.answer("How far is it to work?") is None)


# ---- phone messages, the board, streaks, the scale -----------------------------------------------------------------------------------
async def messages():
    now = [datetime(2026, 11, 2, 21, 0).timestamp()]
    ha = HA.__new__(HA)
    ha.outbox, up, sent = outbox.Outbox(store(), clock=lambda: now[0]), [False], []

    async def call(dom, svc, data, approved=False):
        sent.append(data["message"]) if up[0] else None
        return 200 if up[0] else 502
    ha.call, quiet = call, [False]
    ha.in_quiet = lambda *a: quiet[0]
    type(ha).available, was = True, type(ha).__dict__.get("available")
    try:
        for tier in ("important", "safety"):
            ha.outbox.mark(ha.outbox.add("notify.phone", {"message": tier}, tier, "sending"), "failed")
        for _ in range(45):
            now[0] += 60
            await ha.retry_failed()
        check("45 minutes without Home Assistant: still being tried", len(ha.outbox.take("failed")) == 2, ha.outbox.stats())
        quiet[0], up[0] = True, True
        await ha.retry_failed()
        check("back in quiet hours: only the safety message goes out", sent == ["safety"], sent)
        ha.outbox.mark(ha.outbox.add("notify.phone", {"message": "approve?"}, "important", "sending"), "failed")
        await ha.retry_failed()
        check("one meant for right now still does", sent == ["safety", "approve?"], sent)
        quiet[0] = False
        await ha.retry_failed()
        check("the rest when quiet hours end", sent[-1] == "important", sent)
    finally:
        if was is None:
            del type(ha).available
        else:
            type(ha).available = was


def board():
    now = [datetime(2026, 11, 2, 23, 0).timestamp()]
    st = store()
    day, b = Day(st, clock=lambda: now[0]), nowboard.NowBoard(st, clock=lambda: now[0])
    app = types.SimpleNamespace(day=day, people=lambda: [{"name": "Sam", "persons": []}], home=types.SimpleNamespace(catalog={}))
    day.set("rough", "Sam")
    now[0] = datetime(2026, 11, 3, 4, 59).timestamp()
    b.refresh(app)
    was = [x["value"] for x in b.snapshot("Sam")]
    now[0] += 3600
    b.refresh(app)
    check("yesterday's rough day isn't this morning's", was == ["Sam's day: rough"] and not b.snapshot("Sam"), (was, b.snapshot("Sam")))


def streak():
    m = MedsHabits(store())
    h = m.add("walk", kind="habit")["id"]
    for i in range(120):
        r = m.toggle(h, day=(date(2026, 6, 1) + timedelta(days=i)).isoformat(), done=True)
    check("a streak goes past 90", r["streak"] == 120, r)


async def scale():
    vals = {"sensor.sam_last_weigh_in": "2026-11-02T08:00:00+00:00", "sensor.sam_weight": "unavailable"}

    class Ha:
        async def state(self, e):
            return {"state": vals[e], "attributes": {"unit_of_measurement": "lb"}} if e in vals else None
    b = Body(store(), Ha(), person="sam")
    await b.poll()
    vals["sensor.sam_weight"] = "150"
    check("a weigh-in whose weight came a minute late is filed", await b.poll() is not None)
    check("once", await b.poll() is None)
    await b.poll()
    check("and is filed one time", b.store.db.execute("SELECT COUNT(*) FROM items WHERE shelf='body/weight'").fetchone()[0] == 1)


async def weight_private():
    st = store()
    st.remember(text="Weigh-in: my weight 150 lb.", shelf="body/weight", meta={"weight": 150.0, "scope": "personal", "owner": "*"})

    class Ha:
        async def state(self, e):
            return None
    p = Pantry(st, Ha(), None, tempfile.mkdtemp())
    mine = (await p.today())["weight"]
    tok = VIEWER.set("")
    try:
        guest = await p.today()
    finally:
        VIEWER.reset(tok)
    check("a weigh-in is told to its people, not to a guest", mine and guest["weight"] is None and guest["protein_target_g"] is None, (mine, guest))


# ---- connections -------------------------------------------------------------------------------------------------------------------------
async def connections():
    pr = printing.Printing(os.path.join(tempfile.mkdtemp(), "p.json"))
    s = pr.session()
    await pr.stop()
    check("the printer's connection is closed at shutdown", s.closed)
    await pr.stop()

    e = automations.Engine.__new__(automations.Engine)
    said = []

    class H(logging.Handler):
        def emit(self, r):
            said.append((r.levelname, bool(r.exc_info)))

    async def gone():
        raise aiohttp.ClientConnectionError("502")
    e._session = gone
    h = H()
    automations.log.addHandler(h)
    t = asyncio.create_task(e.run_forever())
    await asyncio.sleep(0.05)
    t.cancel()
    automations.log.removeHandler(h)
    check("Home Assistant restarting is one line, not a crash report", said == [("WARNING", False)], said)


async def main():
    await outcomes()
    preferences()
    await comfort()
    words()
    await timers()
    await drive()
    await messages()
    board()
    streak()
    await scale()
    await weight_private()
    await connections()
    print(f"\n{len(FAILS)} failures" if FAILS else "\nall ok")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
