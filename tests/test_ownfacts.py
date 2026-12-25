"""Answers from the asker's own schedule and logs (ownfacts.py): the alarm, leaving, the calendar, the forecast, tasks, food,
meals and how warm the room got, worked out by code. A made-up person at a fixed time; every date is checked, and so are the
questions that only share a word with one of these and must go to the brain. Exits 1 on a failure.

  python tests/test_ownfacts.py
"""
import asyncio
import os
import re
import sys
import tempfile
import time
import types
from datetime import datetime, timedelta, timezone

os.environ["TZ"] = "America/New_York"
time.tzset()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
try:
    import aiohttp  # noqa: F401
except ImportError:
    m = types.ModuleType("aiohttp")
    m.ClientTimeout, m.ClientSession, m.ClientError, m.BasicAuth = (lambda **k: None), object, Exception, (lambda *a: a)
    m.web = types.ModuleType("aiohttp.web")
    sys.modules["aiohttp"], sys.modules["aiohttp.web"] = m, m.web
from homemind import replay, wakealarm as W  # noqa: E402
from homemind.calendars import Calendars  # noqa: E402
from homemind.ownfacts import OwnFacts  # noqa: E402
from homemind.pantry import Pantry  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS = []
T0 = datetime(2027, 3, 9, 7, 30)                 # a Tuesday morning
MID = T0.replace(hour=0, minute=0)


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def ev(title, day, hour, hours, **k):
    st = MID + timedelta(days=day, hours=hour)
    return dict(summary=title, start={"dateTime": st.astimezone().isoformat()},
                end={"dateTime": (st + timedelta(hours=hours)).astimezone().isoformat()}, **k)


EVENTS = [ev("Work", d, 8.5, 8) for d in (-1, 0, 1, 3)] + [
    ev("Dentist", 2, 15, 1, location="40 Mill Lane, Easton"), ev("Dentist", -8, 15, 1), ev("Choir practise", 0, 19, 2),
    ev("GEOL 101: Rocks and Minerals", -20, 9, 1), ev("GEOL 202", 8, 9, 1), ev("Alarm company visit", 2, 10, 1), ev("BIOL 201 Genetics", 7, 11, 1.25),
    {"summary": "Rent due", "start": {"date": "2027-03-12"}, "end": {"date": "2027-03-13"}}]


class HA:
    available, token = True, "t"

    async def states(self):
        return [{"entity_id": "calendar.sam", "state": "on", "attributes": {"friendly_name": "Sam"}}]

    async def get_json(self, path, params=None):
        return EVENTS

    async def post_json(self, path, body, timeout=0):
        tz = timezone(timedelta(hours=-5))
        if body["type"] == "daily":
            rows = [("sunny", 50, 31, 0.0), ("cloudy", 55, 40, 0.6), ("snowy", 33, 20, 0.3), ("partlycloudy", 45, 28, 0.0)]
            fc = [dict(datetime=(MID + timedelta(days=i, hours=12)).replace(tzinfo=tz).isoformat(), condition=c, temperature=hi,
                       templow=lo, precipitation=p) for i, (c, hi, lo, p) in enumerate(rows)]
        else:
            fc = [dict(datetime=(MID + timedelta(hours=i)).replace(tzinfo=tz).isoformat(), condition="cloudy",
                       temperature=30 + i % 24, precipitation=0.1 if i in (38, 39) else 0) for i in range(48)]
        return {"service_response": {body["entity_id"]: {"forecast": fc}}}


def person():
    st = Store(os.path.join(tempfile.mkdtemp(), "m.db"))
    ha = HA()
    cal = Calendars(st, ha)
    asyncio.run(cal.sync())
    pan = Pantry(st, None, None, tempfile.mkdtemp())
    pan.add("spinach", use_by=(datetime.now() + timedelta(days=1)).date().isoformat())
    pan.add("old yogurt", use_by=(datetime.now() - timedelta(days=9)).date().isoformat())
    attrs = {"device_class": "temperature"}
    home = types.SimpleNamespace(areas={"sensor.t": "bedroom"}, catalog={
        "weather.home": {"name": "Home", "state": "sunny", "attrs": {"temperature_unit": "°F", "precipitation_unit": "in"}, "unit": ""},
        "sensor.t": {"name": "Room Sensor Temperature", "state": "70", "attrs": attrs, "unit": "°F"}})
    for h, v in ((-12, 69), (-9, 72.5), (-3, 66)):
        st.remember(text=f"{h} {v}", title=f"Room Sensor Temperature: {v} °F", kind="fact", shelf="home/readings", source="home",
                    meta={"series": "home:sensor.t", "entity_id": "sensor.t", "state": str(v)}, at=(T0 + timedelta(hours=h)).timestamp())
    wa = types.SimpleNamespace(enabled=True, days=W.plan(EVENTS, T0.date(), ignore=["alarm company"]), _int=lambda k, d: d)
    tt = types.SimpleNamespace(connected=False, configured=True, open_tasks=lambda: [])
    return types.SimpleNamespace(mind=types.SimpleNamespace(store=st), ha=ha, calendars=cal, pantry=pan, home=home, wake_alarm=wa,
                                 ticktick=tt)


A = person()
OWN = OwnFacts(A)


def ask(q, now=T0):
    r = asyncio.run(OWN.answer(q, None, now))
    return r["answer"] if r else None


def says(q, *want, no=(), now=T0):
    a = ask(q, now)
    check(q, a is not None and all(re.search(w, a) for w in want) and not any(re.search(n, a) for n in no), a)


early = T0.replace(hour=0, minute=20)
says("what time will my alarm go off?", "6:40 AM tomorrow", "Work at 8:30 AM")           # today's has gone off
says("what time will my alarm go off?", "6:40 AM today", now=early)
says("when's my alarm on Sunday", "only plan the alarm|No alarm")
says("do I have an alarm Saturday?", "No alarm")
says("how long until I have to leave for work?", "8:10 AM today", "40 min")
says("when do I need to leave for the dentist?", "2:40 PM", "Mar 11")
says("what's on today", "Work", "Choir", no=("Dentist",))
says("what do I have tomorrow?", "Work", no=("Choir",))
says("when do I work this week?", "Tue Mar 9, Wed Mar 10 and Fri Mar 12", "8:30 AM to 4:30 PM each day")
says("how many hours do I work this week?", "^32 hours")
says("what do my hours come to this week?", "^32 hours")
says("am I free at 7:45 this evening", "^No", "Choir")                               # evening: 7:45 PM
says("what needs eating in the next couple of days?", "Use soon|Nothing expires in the next 2 days|pantry")
says("what food has gone past its use by", "[Pp]ast")
says("will it stay dry tomorrow", "^(?:Yes, no|No, )")
says("when is my next rocks class", "The next GEOL 202 is Wednesday Mar 17 at 9:00 AM. GEOL 101: Rocks and Minerals is over; the last was Wednesday Feb 17")
says("do I work on Thursday?", "no Work on your calendar")
says("do I work Friday", "^Yes")
says("when is my next day off?", "Thursday Mar 11", "Dentist")
says("am I free Thursday at 3?", "^No", "Dentist")
says("am I free Thursday at 6pm?", "^Yes")
says("when's my next dentist appointment?", "Thursday Mar 11", "3:00 PM")
says("when did I last go to the dentist?", "Monday Mar 1", "8 days ago")
says("when is choir practice", "today")                                                   # spelled differently
says("when do I have class", "BIOL 201", "Mar 16")
says("what time do I finish work today", "4:30 PM")
says("where is my dentist appointment", "40 Mill Lane")
says("how many days until the dentist", "2 days")
says("what's on my calendar tomorrow?", "Tue Mar 9", "Wed Mar 10", now=early)             # just past midnight: both are said
says("what have I got on Friday?", "Friday Mar 12", "Work")                                # "got" isn't the past
says("what time do I start on Friday", "8:30 AM")
says("how hot did my room get last night?", "high 72.5°F", no=("low",))
says("is it going to rain tomorrow?", "^Yes", "Mar 10", "0.6 in")                         # "cloudy", but the amount says rain
says("will it rain today", "^No, no rain")
says("will it snow this week", "^Yes, snow", "Thu Mar 11")
says("how cold will it be when I leave in the morning?", "8:10 AM")
says("will it rain next Sunday", "only goes to")
says("what tasks do I have due?", "isn't connected", "Rent due", no=("Work",))
says("what did I eat yesterday?", "No meals logged", no=("nothing yesterday", "ate nothing"))
says("how warm was my room last night?", "high 72.5°F at 10:30 PM", "low 66°F at 4:30 AM")
r = asyncio.run(OWN.answer("what food is about to expire?", None, datetime.now()))
check("what food is about to expire?", r and "spinach (tomorrow)" in r["answer"] and "old yogurt" in r["answer"], r)

for q in ("how did Priya sleep last night?", "how do alarms work", "when is the alarm company coming to Dana's", "what's the best alarm clock", "set an alarm for 6",
          "when does the spring semester start?", "when does Dana work?", "does my printer work?", "when should I work out?",
          "what's the weather in Paris?", "I have a cold", "is my workout plan due for a change?", "when does the milk expire?",
          "what should I eat tomorrow?", "why do I work so much this week?", "should I take Friday off?", "how was work today?",
          "what happened yesterday?", "what day is it tomorrow?", "tell me about rain", "when did the war start?", "is the rent due?",
          "how warm is it in here", "remind me to call the dentist tomorrow", "cancel my dentist appointment", "what is a fever temperature?"):
    check(f"left to the brain: {q}", ask(q) is None, ask(q))
# printers: the one Home Mind talks to, and those in Home Assistant
def printers(own=None, **ents):
    async def states():
        return [{"entity_id": f"sensor.{k}", "state": v, "attributes": {"unit_of_measurement": "min"}} for k, v in ents.items()]

    async def status():
        if own == "asleep":
            raise TimeoutError
        return own
    p = types.SimpleNamespace(configured=own is not None, status=status, load=lambda: {"name": "Forge"})
    o = OwnFacts(types.SimpleNamespace(printing=p, ha=types.SimpleNamespace(states=states)))
    return lambda q: (asyncio.run(o.answer(q, "Sam", T0)) or {}).get("answer")


DONE = {"b2_print_status": "finish", "b2_print_progress": "100"}
RUN = {"b2_print_status": "running", "b2_print_progress": "40", "b2_task_name": "vase", "b2_remaining_time": "90"}
a = printers("asleep", **DONE)("is the printer still going?")
check("two printers: one asleep doesn't hide the other", "Forge isn't answering" in a and "B2 printer has finished" in a, a)
a = printers("asleep", **RUN)("is the printer still going?")
check("two printers: the one that is printing is the answer", a.startswith("The B2 printer is printing vase, 40% done, about 1 hour 30 min") and "Forge" not in a, a)
a = printers({"online": True, "name": "Forge", "status": "ready", "status_text": "Ready"}, **DONE)("is the B2 done?")
check("two printers: the B2 isn't asked about by 'printer', so the brain", a is None, a)
a = printers({"online": True, "name": "Forge", "status": "ready", "status_text": "Ready"}, **DONE)("is the B2 printer done?")
check("two printers: the one that is named", a == "The B2 printer has finished and is idle.", a)
check("no printer at all: the brain", printers()("is the printer still going?") is None)
check("a printer nobody has: the brain", printers("asleep", **DONE)("is the office printer done?") is None)

# just after a restart the alarm plan isn't made yet: make it, don't guess
plan0 = OWN.app.wake_alarm.days
OWN.app.wake_alarm.days = None


async def tick():
    OWN.app.wake_alarm.days = plan0
OWN.app.wake_alarm.tick = tick
says("when does my alarm go off?", "6:40 AM")
check("... and it was made", OWN.app.wake_alarm.days is plan0)

from homemind import main as M  # noqa: E402
PINNED = types.SimpleNamespace(answer=lambda q, who=None: OWN.answer(q, who, T0))
GA = types.SimpleNamespace(own=PINNED, mind=types.SimpleNamespace(), OWN_FOR_ANYONE=M.App.OWN_FOR_ANYONE)
own = lambda q, who: asyncio.run(M.App.own_answer(GA, {"question": q}, who))      # noqa: E731
for q in ("when's my alarm?", "what's on Friday?", "what tasks do I have due?", "what did I eat yesterday?", "when do I leave for work?"):
    check(f"a voice nobody knows isn't told: {q}", own(q, "Sam") and own(q, "") is None, (own(q, "Sam"), own(q, "")))
check("... but the forecast is for anyone", own("will it rain tomorrow?", "") is not None)
check("a failing source leaves it to the brain", asyncio.run(OwnFacts(types.SimpleNamespace()).answer("what's on today?")) is None)

# ---- "the thing with the ...": the name isn't known, so a longer one is the answer ------------------------------------------
EVENTS += [ev("Bellringer Harvest Supper", 2, 17.5, 3), ev("Bellringer Harvest Supper", 9, 17.5, 3), ev("Doctors and Nurses charity lunch", 3, 12, 2)]
OWN = OwnFacts(person())
for q in ("when is the thing with the bellringers", "when's the bellringer thing?", "what time is that thing with the bellringers", "when is my bellringer event"):
    says(q, "Bellringer Harvest Supper", "Thu", "5:30 PM")
for q in ("when is the doctor?", "when is the thing with the plumbers", "when is the thing I asked you about", "how does the bellringer thing work?"):
    check(f"still left to the brain: {q}", ask(q) is None, ask(q))

# ---- the house scorer, by effect ----------------------------------------------------------------------------------------
G = {"light.all": ["light.a", "light.b"]}
off = lambda *e: {"actions": [{"entity_id": x, "action": "off"} for x in e]}      # noqa: E731
case = lambda e, *also: {"entity_id": e, "action": "off", "also": [{"entity_id": x, "action": "off"} for x in also]}      # noqa: E731
check("scorer: a group switch does what was logged light by light", replay.same_request(off("light.all"), case("light.a", "light.b"), G))
check("scorer: ... and its lights one by one do what the group did", replay.same_request(off("light.a", "light.b"), case("light.all"), G))
check("scorer: a light too many is wrong", not replay.same_request(off("light.all"), case("light.a"), G))
check("scorer: a light too few is wrong", not replay.same_request(off("light.a"), case("light.all"), G))
print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
