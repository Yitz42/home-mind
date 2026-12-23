"""The day sheet (daysheet.py): one page of someone's days for a small model to answer from. A made-up person at a fixed time.
Checked: what's on the page and its sums, what a question brings to the end of it, which questions get one, what counts as an
answer, and the whole path with a stand-in model. Exits 1 on a failure.

  python tests/test_daysheet.py
"""
import asyncio
import logging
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
from homemind import daysheet as D, replay, wakealarm as W  # noqa: E402
from homemind.calendars import Calendars  # noqa: E402
from homemind.ownfacts import OwnFacts  # noqa: E402
from homemind.pantry import Pantry  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS = []


class Crashes(logging.Handler):              # the page alone does when its short end fails, so a crash there is only logged
    def emit(self, r):
        FAILS.append(f"logged: {r.getMessage()}")
        print("FAIL a crash was logged:", r.getMessage(), r.exc_info and r.exc_info[1])


logging.getLogger("home_mind.daysheet").addHandler(Crashes(level=logging.ERROR))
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
    ev("Pottery taster", -4, 18, 1), ev("Alarm company visit", 2, 10, 1), ev("BIOL 201 Genetics", 7, 11, 1.25),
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
OWN.app = A
S = D.DaySheet(A, OWN)
A.ticktick.open_tasks = lambda: [{"title": "Return library books", "meta": {"due": "2027-03-08"}}, {"title": "Physics problem set", "meta": {"due": "2027-03-09"}}]
A.ticktick._due = lambda d: datetime.fromisoformat(d["meta"]["due"]) if d["meta"].get("due") else None


def page(q, now=T0):
    return asyncio.run(S.text(q, "Sam", now))


def has(name, text, *want, no=()):
    check(name, all(w in text for w in want) and not any(n in text for n in no), text[-900:])


def focus(q, *want, no=(), now=T0):
    t = page(q, now)[0]
    has("focus: " + q, t[t.index("MOST LIKELY"):] if "MOST LIKELY" in t else "no focus", *want, no=no)


p, body = page("whats going on")
has("the page: now, days and distances", p, "\nNOW: Tuesday March 9 2027, 7:30 AM.", "Tue Mar 9, today: 8:30 AM to 4:30 PM Work (8 hours)", "Wed Mar 10, tomorrow:",
    "Sat Mar 13, in 4 days: nothing, the whole day is free")
has("the page: time between and free days", p, "TIME BETWEEN: Work ends Tue 4:30 PM, Choir practise starts Tue 7:00 PM: 2 hours 30 min", "DAYS WITH NOTHING ON", "CLASHES in the next 7 days: none")
has("the page: snow is called snow, and the change is named", p, "snow", "5 degrees warmer than Tuesday", "22 degrees colder than Wednesday")
has("the page: late tasks", p, "Return library books (due Mon Mar 8, yesterday, OVERDUE)")
check("the page: meals and body data only when asked about", not body and "MEALS" not in p and "WEIGH" not in p and page("did i eat yesterday")[1])
check("the page fits a small model", len(p) < 7000, len(p))

A.calendars.quiet = {"calendar.sam"}
check("a background calendar is off the page", "Dentist" not in page("whats on this week")[0] and "nothing, the whole day is free" in page("whats on this week")[0].split("Tue Mar 9, today:")[1][:40])
check("... unless it's asked about", "Dentist" in page("when does shabbat start")[0])
A.calendars.quiet = set()
EVENTS.append(ev("Phone call with the bank", 1, 16, 0.5))
asyncio.run(A.calendars.sync())
has("a clash is found, on its day and in the list", page("hm")[0], "CLASH: Phone call with the bank starts before Work ends.", "CLASHES in the next 7 days: Work (8:30 AM to 4:30 PM) and Phone call with the bank")
t = page("how hot has it got in here today")[0]
has("indoors is never answered with the forecast", t, "BEDROOM", no=("WEATHER OUTSIDE",))
focus("whens my guitar lesson", 'Nothing on the PAGE is called "guitar"')
focus("so whens that dentist thing again", "Dentist: next is Thu Mar 11, in 2 days, 3:00 PM to 4:00 PM, at 40 Mill Lane", "last was Mon Mar 1")
focus("whats on the day after the dentist", "the day after it is Fri Mar 12, in 3 days", "Work")
focus("how long from the alarm people leaving to the dentist", "Start to start 5 hours; from the end of one to the start of the other 4 hours")
focus("which is first the dentist or choir", "The first of these coming up: Choir practise, Tue Mar 9, today at 7:00 PM; then Dentist", no=("EARLIEST",))
check("what changes with the question comes last", page("whens the dentist")[0].split("NOW:")[0] == page("is thursday colder than wednesday", T0 + timedelta(minutes=9))[0].split("NOW:")[0])
focus("is thursday colder than wednesday", "is WARMER than", "Thursday is COLDER than Wednesday")
focus("have i got singing tonight", "Choir practise: next is Tue Mar 9, today")
focus("how many shifts are left this week", "still to come")
focus("how late can i leave the problem set", 'Task "Physics problem set": due Tue Mar 9, today, the latest it can be left')
focus("is the spinach still ok", "spinach at home: use by")
focus("will i get wet at the dentist", "weather that day: high", now=T0)
focus("will i have time to change before the dentist", "before it that day:")
focus("whats the first day this week with no work", "DAYS WITH NO WORK this week: Thu Mar 11", "The first is Thu Mar 11", no=("EARLIEST",))
focus("how did i sleep last night and am i free", "Last night's sleep (woke Tue Mar 9, today):")
check("which room a class is in isn't about a person", not D.theirs("which room is stats in again") and D.theirs("what's dana got on friday") and not D.theirs("what have i got on friday") and D.theirs("is dorothy in this morning"))
focus("how hot did my room get yesterday", "BEDROOM YESTERDAY")
focus("how long after work finishes is choir", "From the END of Work (4:30 PM) to the start of Choir practise (7:00 PM): 2 hours 30 min")
focus("is it gonna be chucking it down later", "Tue Mar 9, today: high")
check("sunrise somewhere isn't about Sunday", not D.wants("what time does the sun rise in reykjavik") and D.wants("anything on sun"))
focus("when is the pottery taster", "Pottery taster: none coming up; last was Fri Mar 5")
focus("whens my dermatologist appointment", 'Nothing on the PAGE is called "dermatologist"')
focus("how many hours till choir", "it starts in 11 hours 30 min")
focus("what's gone off and what needs using by thursday", "FOOD PAST ITS DATE (all of it):", "FOOD TO USE BY Thu Mar 11", no=("DAYS WITH NOTHING",))
focus("which day this week is the warmest", "WARMEST in the forecast for this week: Wed Mar 10")
EVENTS.append(ev("Vet school open day", 5, 10, 2))
EVENTS.append(ev("Lunch with Odette", 2, 12, 1))
asyncio.run(A.calendars.sync())
focus("when am i taking the cat to the vet", 'Nothing on the PAGE is called "', no=("open day: next",))
check("nor by the code that answers plain questions", "open day" not in str(asyncio.run(OWN.answer("when is my vet appointment", "Sam", T0))) and
      "open day" in str(asyncio.run(OWN.answer("when is the vet school open day", "Sam", T0))))
focus("when's the vet school open day", "Vet school open day: next is Sun Mar 14")
EVENTS.append(ev("Priya's birthday", 6, 9, 1))
asyncio.run(A.calendars.sync())
focus("when am i having lunch with priya", 'No entry of that kind is with "priya"')
focus("when am i having lunch with odette", "Lunch with Odette: next is", no=("No entry",))
focus("when's lunch with odette's mum", 'is with "mum"')
focus("how long from the alarm people to the dentist", "From the start of", ": 5 hours.")
check("one line that code already put in words is said as it is", D.plain("x\n" + D.FOCUS + "\nPRINTER: The A1 printer is PAUSED (not printing now) on a cup, 40% done.") ==
      "The A1 printer is paused on a cup, 40% done." and D.plain("x\n" + D.FOCUS + "\nPRINTER: a\nDentist: b") is None and D.plain("x") is None)
focus("which evening next week have i got nothing on after six", "EVENINGS WITH NOTHING AFTER 6 PM next week, first to last: Mon Mar 15")
check("where is that: read with the question before it", "Dentist: next is" in asyncio.run(S.text("where is that", "Sam", T0, about="whens the dentist"))[0])
check("the same page twice for the same question", page("whens the bank call or the dentist") == page("whens the bank call or the dentist"))

for q in ("uh whens that alarm guy coming", "have i got anything on thursday", "is it gonna rain", "dentist when", "whens my shift finish", "is the spinach ok"):
    check("gets a sheet: " + q, D.wants(q, OWN))
for q in ("what time does priya finish work", "are the grandkids free on thursday", "whats my housemate got on today", "is doctor abara around on friday", "who wrote the magic flute", "hm"):
    check("no sheet: " + q, not D.wants(q, OWN))

for q in ("is priya free on sunday", "what's priya doing for the holidays"):
    check("no sheet, it's about someone else: " + q, not D.wants(q, OWN))
for q in ("is friday free", "is anything free on sunday", "am i free sunday"):
    check("gets a sheet: " + q, D.wants(q, OWN))
from homemind.mind import followup  # noqa: E402
for q, prev, want in (("and saturday?", "what have i got on tomorrow", "what have i got on saturday"), ("what about tomorrow", "do I work on friday?", "do I work tomorrow?"),
                      ("and next week?", "how many shifts this week", "how many shifts next week"), ("and on monday", "is it raining", "is it raining on monday?")):
    check(f"follow-up: {prev!r} then {q!r}", followup(q, prev, A.mind.store) == want, followup(q, prev, A.mind.store))

P = "Thu Mar 11: 3:00 PM to 4:00 PM Dentist (1 hour). Weight 171.4 lb."
check("read: an answer", D.read("The dentist is Thursday at 3:00 PM.", P) == "The dentist is Thursday at 3:00 PM.")
check("read: 3 pm is 3:00 PM", D.read("It's at 3 pm.", P))
check("read: a comma after yes and no", D.read("No Thursday is warmer.", P) == "No, Thursday is warmer." and D.read("No shifts on Friday.", P, "on Friday") == "No shifts on Friday.")
check("read: a weekday that isn't on the page, and a sentence cut short, are no answers", D.read("Nothing is planned on Monday.", P) is None and D.read("You last had", P) is None)
check("read: not on the page", D.read("NOT ON THE PAGE", P) is None and D.read("", P) is None)
check("read: a time that isn't on the page is no answer", D.read("The dentist is at 5:00 PM.", P) is None)
check("read: a number that isn't on the page is no answer", D.read("You weigh 168.2 lb.", P) is None)
check("read: facts first", D.read("FACTS: Dentist 3:00 PM\nANSWER: At 3:00 PM.", P, how="look") == "At 3:00 PM." and D.read("FACTS: Dentist", P, how="look") is None)


# ---- the whole path, with a stand-in model ----
from homemind.main import App  # noqa: E402


class Model:
    type = "ollama"

    def __init__(self, *says):
        self.says, self.asked = list(says), []

    async def chat(self, system, messages, **k):
        self.asked.append((system, messages[-1]["content"], k))
        x = self.says.pop(0)
        if isinstance(x, Exception):
            raise x
        return {"text": x, "ms": 5}


def path(q, *says, type_="ollama", data=None, talk=None):
    m = Model(*says)
    m.type = type_
    app = types.SimpleNamespace(own=OWN, models=types.SimpleNamespace(models={"m": m}, get=lambda n: m), mind=types.SimpleNamespace(
        store=A.mind.store, first_choice=lambda: "m", datafacts=types.SimpleNamespace(answer=lambda q: data, series=lambda *a: [])), **{k: getattr(A, k) for k in ("ha", "calendars", "pantry", "home", "wake_alarm", "ticktick")})

    for n in ("_just_before", "_day_said", "_noted"):
        setattr(app, n, getattr(App, n).__get__(app))

    async def usual():
        return {"answer": "usual", "hits": []}
    if talk:
        app._day_talk = {"c": (__import__("time").monotonic(), *talk)}
    return asyncio.run(App.sheet_answer(app, {"question": q, "conversation_id": "c"} if talk else {"question": q}, "Sam", usual())), m


r, m = path("whens the dentist", "Thursday at 3:00 PM.")
check("path: answered from the sheet", r["via"] == "sheet" and r["answer"] == "Thursday at 3:00 PM." and not r["personal"], r)
check("path: temperature 0, the question last", m.asked[0][2]["temperature"] == 0.0 and m.asked[0][1].endswith("QUESTION: whens the dentist"))
r, m = path("whens the dentist", "NOT ON THE PAGE", "Thursday at 3:00 PM.")
check("path: asked the other way when nothing came", r["via"] == "sheet" and len(m.asked) == 2, r)
check("path: the usual path when neither knows", path("whens the dentist", "NOT ON THE PAGE", "NOT ON THE PAGE")[0]["answer"] == "usual")
check("path: the usual path when the model fails", path("whens the dentist", RuntimeError("x"))[0]["answer"] == "usual")
r, m = path("where is it", "At 40 Mill Lane.", talk=("whens the dentist", "Thursday at 3:00 PM."))
check("path: a question that leans on the last one gets both", r["via"] == "sheet" and "JUST BEFORE, Sam asked: whens the dentist" in m.asked[0][1] and "Dentist: next is" in m.asked[0][1], (r, m.asked))
check("path: 'where are we meeting?' leans on the last one too", "JUST BEFORE" in path("where are we meeting", "At 40 Mill Lane.", talk=("whens the dentist", "Thursday."))[1].asked[0][1])
check("path: ... but a new question doesn't", "JUST BEFORE" not in path("whens the bank call", "Today at 4:00 PM.", talk=("whens the dentist", "x"))[1].asked[0][1])
r, m = path("when is my orthodontist", "0", "NOT ON THE PAGE", "NOT ON THE PAGE")
check("path: a name that is nowhere is said to be nowhere", 'anything called "orthodontist"' in r["answer"], r)
n_ = [t for t, _ in S.entries(datetime.now())].index("Dentist") + 1
r, m = path("when's the tooth man", str(n_), "Thursday at 3:00 PM.")
check("pick: a question in other words asks which entry is meant", r["via"] == "sheet" and f"{n_}. Dentist" in m.asked[0][1] and "Dentist: next is" in m.asked[1][1], (r, m.asked))
r, m = path("when's the next eclipse", "0")
check("pick: none of theirs is meant, so the usual path answers", r["answer"] == "usual" and len(m.asked) == 1, r)
r, m = path("when's dinner with the dentist", "0", "NOT ON THE PAGE", "NOT ON THE PAGE")
check("pick: an entry that only shares a word is dropped", "Dentist: next is" not in m.asked[1][1], m.asked[1][1][-300:])
check("pick: not asked when the words are the entry's own", S.picking("whens the dentist", T0) is None and S.picking("what am i doing tomorrow", T0) is None)
for x in ("what time does priya get home", "will mr lindgren be home friday", "is dorothea going to be in this morning"):
    check("no sheet, somebody else's day: " + x, not D.wants(x, OWN))
for x in ("what time do i get home", "is dinner at 7", "when's choir back on"):
    check("a sheet: " + x, D.wants(x, OWN))
r, m = path("whens the dentist", "Thursday at 3:00 PM.")
check("path: the short page first", "MOST LIKELY" in m.asked[0][1] and "CALENDAR, day by day" not in m.asked[0][1])
check("path: food and body answers are private", path("what did i eat yesterday", "Nothing logged.")[0]["personal"])
r, m = path("whens the dentist", "x", type_="anthropic")
check("path: the page never goes to a model outside the house", r["answer"] == "usual" and not m.asked)
r, m = path("how did i sleep last night", "x", data={"answer": "7 h"})
check("path: what code can answer isn't asked of a model", r["answer"] == "usual" and not m.asked)


# ---- a question read twice on its way to an answer isn't its own follow-up ----
from homemind.mind import Mind  # noqa: E402
from homemind.models import Model as Real  # noqa: E402
convs = {}
mind = types.SimpleNamespace(_conversations=lambda s: convs, store=A.mind.store, FOLLOW_SECONDS=300, _save_conversations=lambda s: None)
Q = "how many days is it since my last physio"
check("resolve: the same question twice stays as it was said", [Mind.resolve(mind, Q, "c") for _ in range(3)] == [Q] * 3)

# ---- a reply held to a schema is asked for as JSON ----
sent = []
real = Real({"name": "m", "type": "ollama", "model": "x"}, None)


async def post(url, body, *a, **k):
    sent.append(body)
    return {"message": {"content": "{}"}}
real._post = post
for system in ("Say hello.", "Reply with JSON only."):
    asyncio.run(real._chat_ollama(system, [{"role": "user", "content": "x"}], 50, 0.0, {"type": "object"}))
asyncio.run(real._chat_ollama("Say hello.", [{"role": "user", "content": "x"}], 50, 0.0))
check("schema: the prompt says JSON once, and only with a schema", [b["messages"][0]["content"].count("JSON") for b in sent] == [1, 1, 0], sent)
print(f"{len(FAILS)} failed" if FAILS else "all passed")
sys.stdout.flush()
os._exit(1 if FAILS else 0)
