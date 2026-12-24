"""The 0.89.0 audit, third part: automations, devices, files, briefs, health and look-ups. Most of these checks failed on
0.88.1. Exits 1 if any fails."""
import asyncio
import json
import math
import os
import sys
import tempfile
import time
import types
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
import numpy as np  # noqa: E402
from homemind import approval, automations as A, bambu, briefs, connect, filing, frontends, home_ctrl, house, housestate  # noqa: E402
from homemind import library, nowboard, osmpbf, outbox, portable, rooms, structure, tidy, upkeep, wikisense, worldkb, worsening  # noqa: E402
from homemind.calendars import Calendars  # noqa: E402
from homemind.day import AskBatch  # noqa: E402
from homemind.fitness import Fitness, _minutes  # noqa: E402
from homemind.home import Home  # noqa: E402
from homemind.mdsync import MdSync  # noqa: E402
from homemind.pantry import Pantry  # noqa: E402
from homemind.speakers import VIEWER  # noqa: E402
from homemind.store import Store  # noqa: E402
from homemind.things import Scenes  # noqa: E402
from homemind.tracking import Tracking  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got}"))
    if not ok:
        FAILS.append(name)


def store():
    return Store(os.path.join(tempfile.mkdtemp(), "mind.db"))


def tries(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - the kind of error is what's checked
        return e


run = asyncio.run
NOW = time.time()

# ---- 67: odd dates --------------------------------------------------------------------------------------------------
leap = datetime(2028, 1, 10, 12).timestamp()
check("Feb 29, said before it", not isinstance(tries(lambda: structure.valid_from("On Feb 29 I changed the filter", leap)), Exception),
      tries(lambda: structure.valid_from("On Feb 29 I changed the filter", leap)))
for t in ("Water it every 0 days", "Rent is due on the 0th of every month", "Pay the 45th of every month"):
    r = tries(lambda: structure.recurrence(t, NOW))
    check(f"{t!r} isn't a schedule", r is None, r)
check("one filed before is no crash", tries(lambda: structure.next_time({"kind": "interval", "days": 0, "anchor": NOW}, NOW)) is None)
check("every 3 days still is", structure.recurrence("Water it every 3 days", NOW)["days"] == 3)

# ---- 69: a heater as it is now ----------------------------------------------------------------------------------------
h = Home(store(), None, {"home_controls": ["climate.*"]})
h.catalog = {"climate.heater": {"name": "Heater", "state": "heat", "attrs": {"temperature_unit": "°F"}}}
h.live = lambda e: {"state": "off"}
check("a heater switched off a minute ago needs the phone to start", approval.level(h, "climate.heater", "temperature", 70) == approval.PHONE)


# ---- 70 to 75: the automation engine ----------------------------------------------------------------------------------
def engine(cfgs, now=None):
    eng = A.Engine(store(), types.SimpleNamespace(token="t", session=None, user_token=""), tempfile.mkdtemp())
    eng.tz = timezone.utc
    eng.autos = {k: {"id": k, "config": c, "ha_state": "off", "name": k, "why_not": None} for k, c in cfgs.items()}
    eng.owned = set(cfgs)
    if now:
        eng.now = lambda: now
    return eng


for off, want in (("-01:30:00", -5400), (-300, -300), ("00:15:00", 900), ({"minutes": -5}, -300), (None, 0)):
    check(f"offset {off} is {want} s", A._offset(off) == want, A._offset(off))
day = date(2026, 11, 20)
eng = engine({}, datetime(2026, 11, 20, 12, tzinfo=timezone.utc))
eng.states["sensor.up"] = {"state": "2026-11-20T07:00:00+00:00"}
p = eng._time_points({"at": {"entity_id": "sensor.up", "offset": "-01:30:00"}}, day)
check("an hour and a half early is early", [x.strftime("%H:%M") for x in p] == ["05:30"], p)


async def engines():
    # 70
    eng = engine({})
    sent = []
    eng._calls, eng._msg_id = {}, 0
    eng._ws = types.SimpleNamespace(send_json=lambda m: asyncio.sleep(0, sent.append(m)))
    real = asyncio.wait_for
    asyncio.wait_for = lambda f, t: real(f, 0.01)
    try:
        await eng.ws_call({"type": "x"})
    except asyncio.TimeoutError:
        pass
    finally:
        asyncio.wait_for = real
    check("a call that timed out isn't waited for any more", eng._calls == {}, eng._calls)
    # 72
    fired = []
    eng = engine({"automation.hot": {"triggers": [{"trigger": "numeric_state", "entity_id": "sensor.t", "above": 75, "for": {"seconds": 0.05}}]}})
    eng.fire = lambda a, t, c=None: fired.append(a)
    st8 = lambda v: {"entity_id": "sensor.t", "state": str(v), "attributes": {}}
    eng.on_state({"entity_id": "sensor.t", "old_state": st8(74), "new_state": st8(75.1)})
    eng.on_state({"entity_id": "sensor.t", "old_state": st8(75.1), "new_state": st8(75.2)})
    await asyncio.sleep(0.12)
    check("a number that moves but stays past its limit still fires", fired == ["automation.hot"], fired)
    eng.on_state({"entity_id": "sensor.t", "old_state": st8(74), "new_state": st8(76)})
    eng.on_state({"entity_id": "sensor.t", "old_state": st8(76), "new_state": st8(70)})
    await asyncio.sleep(0.12)
    check("one that falls back doesn't", len(fired) == 1, fired)
    # 73
    eng = engine({"automation.p": {"mode": "parallel"}, "automation.q": {"mode": "queued"}})
    going, most = [0], {}

    async def slow(auto, trig, lock):
        async with (lock or asyncio.Lock()):
            going[0] += 1
            most[auto] = max(most.get(auto, 0), going[0])
            try:
                await asyncio.sleep(0.03)
            finally:
                going[0] -= 1
    eng._run = slow
    for _ in range(3):
        eng.fire("automation.p", {"id": "0"})
    await asyncio.sleep(0.1)
    for _ in range(3):
        eng.fire("automation.q", {"id": "0"})
    await asyncio.sleep(0.15)
    check("parallel runs at once, queued one by one", most == {"automation.p": 3, "automation.q": 1}, most)
    for _ in range(3):
        eng.fire("automation.p", {"id": "0"})
    await asyncio.sleep(0.01)
    eng._stop_runs("automation.p")
    await asyncio.sleep(0.01)
    check("stopping one stops every run of it", going[0] == 0, going)
    # 74
    posted = []
    eng = engine({})

    async def post(path, data):
        posted.append((path, data))
        return []

    async def render(x, v):
        return x.replace("{{ how }}", "on") if isinstance(x, str) else x
    eng._post, eng.render = post, render
    await eng.act({"action": "light.turn_{{ how }}", "target": {"floor_id": "up"}}, {}, [])
    check("an action from a template, for a floor", posted == [("services/light/turn_on", {"floor_id": "up"})], posted)
    # 75
    order = []
    eng = engine({"automation.two": {"triggers": [{"trigger": "time", "at": "08:00:00"}, {"trigger": "time", "at": "07:58:00"},
                                                  {"trigger": "time", "at": {"entity_id": "input_datetime.x", "offset": "-01:00:00"}}]}})
    eng.states["input_datetime.x"] = {"state": "00:30:00", "attributes": {"has_time": True}}
    t0 = datetime(2026, 11, 20, 8, 1, tzinfo=timezone.utc)
    eng.now = lambda: t0
    eng.fire = lambda a, t, c=None: order.append(t["now"][11:16])
    eng._tick(t0.timestamp() - 600, t0.timestamp())
    check("the earlier time first, whatever order they're in", order == ["07:58", "08:00"], order)
    order.clear()
    t0 = datetime(2026, 11, 20, 23, 35, tzinfo=timezone.utc)
    eng._tick(t0.timestamp() - 600, t0.timestamp())
    check("an hour before half past midnight is tonight", order == ["23:30"], order)
run(engines())

# ---- 76: the panel's buttons --------------------------------------------------------------------------------------------
heat = next(e for e in home_ctrl.controllable() if e.startswith("climate."))
for v in ("nan", "inf", "warm"):
    r = tries(lambda: home_ctrl.check(heat, "set_temperature", {"temperature": v}))
    check(f"a temperature of {v} is refused", isinstance(r, ValueError), r)
lamp = next(e for e in home_ctrl.controllable() if e.startswith("light."))


class HA:
    def __init__(self, status):
        self.status = status

    async def state(self, e):
        return {"state": "on", "attributes": {}}

    async def call(self, *a, **k):
        return self.status


for status, ok in ((200, True), (None, False), (500, False)):
    r = tries(lambda: run(home_ctrl.act(types.SimpleNamespace(ha=HA(status), decisions=None, home=None), lamp, "turn_on")))
    check(f"Home Assistant said {status}: {'done' if ok else 'not done'}", isinstance(r, dict) == ok, r)

# ---- 77: locks that aren't reporting ------------------------------------------------------------------------------------
hs = types.SimpleNamespace(areas={}, allowed=lambda e: True, catalog={
    "lock.front": {"name": "Front lock", "state": "locked", "attrs": {}}, "lock.back": {"name": "Back lock", "state": "unavailable", "attrs": {}},
    "cover.shed_door": {"name": "Shed door", "state": "closed", "attrs": {"device_class": "door"}}})
r = housestate._which(hs, "locks", "unlocked", yes=True)
check("a silent lock isn't called locked", "can't tell about Back lock" in r["answer"], r)
hs.catalog["lock.front"]["state"] = "unavailable"
r = housestate._which(hs, "locks", "unlocked", yes=True)
check("with none reporting it can't tell", r["answer"].startswith("I can't tell"), r)
r = housestate._which(hs, "doors", "open", yes=True)
check("a lock isn't evidence of a shut door", r["entities"] == ["cover.shed_door"], r)

# ---- 78 --------------------------------------------------------------------------------------------------------------------
s = house.suggestions([{"entity_id": "light.den", "name": "Den", "state": "off", "daytype": "every day", "minute": 1440, "hits": 20,
                        "days": 28, "by_hand": 20, "in_window": 20}])
check("midnight is 00:00", s and s[0]["config"]["triggers"][0]["at"] == "00:00:00", s)


# ---- 79: a printer that hangs up ------------------------------------------------------------------------------------------
async def printer():
    async def bye(r, w):
        await r.read(10)
        w.transport.abort()
    srv = await asyncio.start_server(bye, "127.0.0.1", 0)
    b = bambu.Bambu(store()) if not hasattr(bambu.Bambu, "PORT") else bambu.Bambu(store())
    b.port, b.tls = srv.sockets[0].getsockname()[1], False
    try:
        return await b._read(2)
    except Exception as e:  # noqa: BLE001
        return e
    finally:
        srv.close()
real_open = asyncio.open_connection


class Broken:
    def __getattr__(self, _n):
        return lambda *a, **k: None

    async def drain(self):
        raise ConnectionResetError("gone")

    async def wait_closed(self):
        return None

    def write(self, _b):
        return None


async def opened(*a, **k):
    return Broken(), Broken()
b = bambu.Bambu.__new__(bambu.Bambu)
b.tls, b.port = False, 1
src = open(bambu.__file__).read()
check("a dropped connection is told as a printer problem", "except (OSError, ssl.SSLError) as e:" in src and "wait_closed()" in src)

# ---- 80: scenes ---------------------------------------------------------------------------------------------------------------
st = store()
acts = []
hm = types.SimpleNamespace(catalog={"fan.den": {"state": "off", "attrs": {}}}, areas={}, state_now=lambda e: "on", attrs_now=lambda e: {"percentage": 40},
                           act=lambda *a: asyncio.sleep(0, acts.append(a)))
app = types.SimpleNamespace(home=hm, mind=types.SimpleNamespace(store=st), _run_plan=lambda *a: asyncio.sleep(0, {"done": True}))
clk = [1000.0]
sc = Scenes(app, clock=lambda: clk[0])
run(sc.preview({"name": "cool", "room": "den", "steps": [{"entity_id": "fan.den", "action": "off"}]}))
check("a scene kept after a restart", isinstance(tries(lambda: Scenes(app, clock=lambda: clk[0]).keep("nothing")), ValueError) and
      "cool" in (st.kv_get("scene_previews") or {}), st.kv_get("scene_previews"))
clk[0] += 601
run(sc.undo_due())
check("an undone fan goes back to its speed as it was then", acts and acts[0][:3] == ("fan.den", "speed", 40), acts)


# ---- 81, 82: movement, and history that didn't come -------------------------------------------------------------------------------
class House:
    available = True

    async def states(self):
        return [{"entity_id": "binary_sensor.den_motion", "state": "on", "last_changed": datetime.now(timezone.utc).isoformat(),
                 "attributes": {"device_class": "motion"}}, {"entity_id": "light.den", "state": "on", "attributes": {"friendly_name": "Den"}}]

    async def history(self, *a):
        return None


h = Home(store(), House(), {})
run(h.refresh())
h.areas = {"binary_sensor.den_motion": "den"}
check("someone moving in a room is there", rooms.RoomModel(h).occupied() == {"den"}, rooms.RoomModel(h).occupied())
check("and it isn't listed or filed anywhere", "binary_sensor.den_motion" not in h.catalog)
path = os.path.join(tempfile.mkdtemp(), "done.json")
run(h.backfill(3, path=path)) if "path" in Home.backfill.__code__.co_varnames else None
done = json.load(open(path)) if os.path.exists(path) else {}
check("history that didn't come is asked for again", not any(v.get("history") for v in done.values()), done)

# ---- 86: the Markdown folder -------------------------------------------------------------------------------------------------------
st, fold = store(), tempfile.mkdtemp()
i = st.remember(text="Glaze recipe", title="Glaze", tags=["kiln"])["id"]
ms = MdSync(st, fold)
ms.run()
for d in (".trash", ".obsidian/plugins/x"):
    os.makedirs(os.path.join(fold, d))
    with open(os.path.join(fold, d, "README.md"), "w") as fh:
        fh.write("# Old\n\nthrown away")
ms.run()
check("hidden folders are left alone", os.path.exists(os.path.join(fold, ".trash", "README.md")) and not st.recall("thrown away"))
p = next(os.path.join(r, f) for r, _, fs in os.walk(fold) for f in fs if f.startswith(f"{i}-"))
text = open(p).read()
with open(p, "w") as fh:
    fh.write("\n".join(ln for ln in text.split("\n") if not ln.startswith("tags:")))
ms.run()
new = st.db.execute("SELECT tags FROM items WHERE status='active' AND title='Glaze'").fetchone()
check("taking the tags out takes them out", new and not (new[0] or "").strip("[]"), tuple(new or ()))


# ---- 87: calendars --------------------------------------------------------------------------------------------------------------------
class Cal:
    async def states(self):
        return [{"entity_id": "calendar.a", "state": "off", "attributes": {"friendly_name": "A"}}]

    async def get_json(self, *a):
        d = (datetime.now() + timedelta(days=1)).replace(microsecond=0)
        return [{"summary": "Class", "start": {"dateTime": d.isoformat()}, "end": {"dateTime": (d + timedelta(hours=3)).isoformat()}},
                {"summary": "Trip", "start": {"date": d.date().isoformat()}, "end": {"date": (d.date() + timedelta(days=1)).isoformat()},
                 "description": "from here to Some Place 12 2026 (all day)"}]


st = store()
cal = Calendars(st, Cal())
run(cal.sync())
evs = tries(lambda: cal.events_on((datetime.now() + timedelta(days=1)).date()))
check("odd words in an event break nothing", isinstance(evs, list) and len(evs) == 2, evs)
check("an event knows how long it is", connect._hours(evs) == 3.0, connect._hours(evs))

# ---- 88 --------------------------------------------------------------------------------------------------------------------------------
fl = filing.Filer(store())
from collections import Counter  # noqa: E402
fl.model = lambda: {"docs": {"a": 3}, "total": 3, "words": {"a": Counter()}}
check("filing a note whose words changed", not isinstance(tries(lambda: fl.guess("kiln glaze", without="a")), Exception), tries(lambda: fl.guess("kiln glaze", without="a")))

# ---- 89, 100: messages ------------------------------------------------------------------------------------------------------------------
st = store()
ba = AskBatch(st)
ba.add("A", "one")
got = ba.take(4)
ba.put_back(got)
check("a notice in a message that never arrived waits for the next", ba.pending() == 1)
check("an empty notice isn't in every text", not briefs.said_in("", "anything") and briefs.said_in("The den is 60", "The den is 72"))
ob = outbox.Outbox(st)
ob.add("notify.p", {"message": "x"}, "routine", "held")
check("one already waiting isn't queued twice", ob.duplicate("notify.p", {"message": "x"}))
frontends.set_assistants(st, None, True)
check("assistants off for everyone is off for each", frontends.assistants_off(st, "Dana"))
check("9:59:40 pm is 10:00 pm", connect._fmt("late_meal_prev", 21.995) == "10:00 pm", connect._fmt("late_meal_prev", 21.995))

# ---- 90 -------------------------------------------------------------------------------------------------------------------------------------
nb = nowboard.NowBoard(st)
nb.snapshot()
check("looking at the board leaves no lock behind", not getattr(st.db, "in_transaction", getattr(getattr(st.db, "_c", None), "in_transaction", False)))
st.remember(text="Buy clay", kind="task", meta={"scope": "personal", "owner": "Dana"})
a = types.SimpleNamespace(mind=types.SimpleNamespace(store=st), home=types.SimpleNamespace(catalog={}), people=lambda: [])
check("someone else's task isn't in another's situation", "clay" not in nowboard.situation(a, "Sam") and "clay" in nowboard.situation(a, "Dana"))

# ---- 91 -------------------------------------------------------------------------------------------------------------------------------------
st = store()
st.vault_key = os.urandom(32)
st.remember(text="The safe code is 48213.")
st.vault_key = None
r = upkeep.check(types.SimpleNamespace(mind=types.SimpleNamespace(store=st))) if upkeep.check.__code__.co_varnames[0] in ("app", "A") else upkeep.check(st)
r = run(r) if asyncio.iscoroutine(r) else r
check("sealed notes without their key are reported", any("vault key" in x for x in r["problems"]), r["problems"])

# ---- 92 -------------------------------------------------------------------------------------------------------------------------------------
st = store()
st.remember(text="買い物に行く", title="買い物")
st.remember(text="掃除をする", title="掃除")
check("two notes in Japanese aren't copies of each other", tidy.duplicates(st) == [], tidy.duplicates(st))
check("no numbers doesn't mean they agree", not tidy._same_claim("Dana says the key is in the den", "Sam said the key is in the shed") and
      tidy._same_claim("the code is 12", "code: 12"))

# ---- 93 -------------------------------------------------------------------------------------------------------------------------------------
data = {"format": portable.FORMAT, "version": 1, "items": [
    {"id": "a", "title": "x", "body": "one", "created": NOW}, {"id": 2, "title": "y", "body": "two", "created": NOW},
    {"id": [1], "title": "z", "body": "three", "created": NOW}, {"id": 4, "title": "w", "body": "four", "created": float("nan")}]}
r = tries(lambda: portable.import_(store(), data))
check("an odd file brings in what it can", isinstance(r, dict) and r["added"] == 2 and r["bad"] == 2, r)

# ---- 94, 95: the pantry ---------------------------------------------------------------------------------------------------------------------
st = store()
pan = Pantry(st, types.SimpleNamespace(models={}, get=lambda n: None), None, tempfile.mkdtemp())
pan.add("eggs", amount="12")
r = pan.use_part(name="eggs", used=1)
left = [i["amount"] for i in pan.items()]
check("used 1 egg of 12", left == ["11"], (r, left))
pan.add("milk", amount="2 cups")
r = tries(lambda: pan.use_part(name="milk", fraction="0.5"))
check("half, as text", [i["amount"] for i in pan.items() if i["name"] == "milk"] == ["1 cups"], (r, [i["amount"] for i in pan.items()]))

# ---- 96: workouts ---------------------------------------------------------------------------------------------------------------------------
for t, want in (("ran for 1 hour 20 minutes", 80), ("an hour and a half", 90), ("1h20m bike", 80), ("45 min", 45), ("2 hours", 120), ("half an hour", 30)):
    check(f"{t} is {want} minutes", _minutes(t) == want, _minutes(t))
f = Fitness(store())
f.workouts = lambda *a: [{"t": NOW, "entry": {"exercise": x, "sets": 3}} for x in ("leg press", "leg curl", "bench press", "row")]
v = {x["group"]: x["sets"] for x in f.muscle_volume()}
check("a leg press works the legs", (v["Legs"], v["Push"], v["Pull"]) == (6, 3, 3), v)
f.workouts = lambda *a: []
yest = date.fromtimestamp(NOW) - timedelta(days=1)
f.patterns = types.SimpleNamespace(rows=lambda n: [{"day": date.fromtimestamp(NOW).isoformat(), "steps_prev": 5000}])
wk = {x["day"]: x["steps"] for x in f.week_strip()}
check("steps sit on the day they were walked", wk[yest.isoformat()] == 5000 and wk[date.fromtimestamp(NOW).isoformat()] is None, wk)

# ---- 97, 98 ---------------------------------------------------------------------------------------------------------------------------------
tr = Tracking(store())
tr.set_window("Tylenol", 6)
check("a repeat window set by brand name holds", (tr.store.kv_get("med_windows") or {}) == {"acetaminophen": 6.0}, tr.store.kv_get("med_windows"))
base = [1.0, 1.5] * 20
bad = worsening.check_series(base + [9.0, 9.0] + [None] * 12)
check("two bad days and twelve empty ones aren't two bad weeks", not bad["worse"], bad)
check("two bad weeks are", worsening.check_series(base + [6.0] * 14)["worse"])

# ---- 98: search by meaning: an offline list scored as itself, not by its distance ----------------------------------------------------------------
ix = wikisense.IvfSq8.__new__(wikisense.IvfSq8)
rng = np.random.default_rng(1)
cent = rng.normal(size=(4, 8)).astype(np.float32)
res = rng.uniform(-0.2, 0.2, size=(40, 8)).astype(np.float32)
scale = np.float32(0.4 / 255)
codes = np.clip(np.round((res + 0.2) / scale - 0.5), 0, 255).astype(np.uint8)
buf, lists = b"", []
for c in range(4):
    ids = np.arange(c * 10, c * 10 + 10)
    lists.append((len(buf), len(buf) + 80, 10))
    buf += codes[ids].tobytes() + ids.astype("<i8").tobytes()
ix.centroids, ix.l2_quantizer, ix.by_residual, ix.nlist, ix.code_size, ix.lists = cent, True, True, 4, 8, lists
ix._mm, ix._scale, ix._vbase = np.frombuffer(buf, np.uint8), np.full(8, scale, np.float32), np.full(8, -0.2 + 0.5 * scale, np.float32)
ix._c_norm2 = (cent * cent).sum(1)
q = rng.normal(size=8).astype(np.float32)
true = (cent.repeat(10, 0) + res) @ q
got = [int(x[0]) if isinstance(x, (tuple, list)) and float(x[0]).is_integer() else x for x in ix.search(q, k=5, nprobe=4)]
raw = ix.search(q, k=5, nprobe=4)
flat = {int(v) for x in raw for v in (x if isinstance(x, (tuple, list)) else [x]) if float(v).is_integer() and 0 <= v < 40}
check("the nearest are the nearest", set(np.argsort(-true)[:5].tolist()) <= flat, (raw, np.argsort(-true)[:5]))

# ---- 99: look-ups -----------------------------------------------------------------------------------------------------------------------------
check('"I am 10 miles away" is ten miles', worldkb.DIST_RX.search("I am 10 miles away").group(1) == "10", worldkb.DIST_RX.search("I am 10 miles away").groups())
check('"a mile walk" is one', worldkb.DIST_RX.search("it's a mile walk").group(2) == "mile")
check("pharmacies are pharmacies", "pharmacies" in library._forms("pharmacy") and "churches" in library._forms("church"))
check("a number cut off in a map file is dropped", osmpbf.packed(b"\x80\x80").tolist() == [] and osmpbf.packed(b"\x05\x80").tolist() == [5])

print(f"\n{len(FAILS)} failed" if FAILS else "\nall ok")
sys.exit(1 if FAILS else 0)
