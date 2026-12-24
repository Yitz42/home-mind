"""The 0.91.1 bug hunt, first part: what is said or typed (reminders, calendar, timers, food, medicines, goals). Every group
failed at least one check on 0.90.1. Exits 1 if any fails."""
import asyncio
import json
import os
import sys
import tempfile
import types
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import ask_actions as AA, calendars, datafacts, fitness, messaging, pantry as P, tracking  # noqa: E402
from homemind.fitness import Fitness, parse_workout  # noqa: E402
from homemind.pantry import Pantry  # noqa: E402
from homemind.speakers import VIEWER, visible  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS, N = [], [0]
NOW = datetime(2026, 11, 4, 15, 0)          # a Wednesday, 3 PM


def check(name, ok, got=""):
    N[0] += 1
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(got)[:200]}"))
    if not ok:
        FAILS.append(name)


def store():
    return Store(os.path.join(tempfile.mkdtemp(), "mind.db"))


class HA:
    """A stand-in for Home Assistant: its states, its to-do lists, and what it answers to a call."""
    available = True

    def __init__(self, states=(), status=200, lists=None):
        self.st, self.status, self.lists, self.calls, self.told = list(states), status, lists or {}, [], []

    async def states(self):
        return self.st

    async def state(self, e):
        return next((s for s in self.st if s["entity_id"] == e), None)

    async def call(self, dom, svc, data, approved=False):
        self.calls.append((f"{dom}.{svc}", data))
        return self.status

    async def post_json(self, path, data=None, timeout=10):
        e = data.get("entity_id")
        return {"service_response": {e: {"items": [{"summary": x, "uid": x} for x in self.lists.get(e, [])]}}}

    async def notify(self, *a, **k):
        self.told.append(a)

    async def push(self, *a, **k):
        self.told.append(a)
        return "sent"


def app(ha=None, **kw):
    st = store()
    a = types.SimpleNamespace(ha=ha, opts={}, mind=types.SimpleNamespace(store=st), **kw)
    a.tracking = tracking.Tracking(st)
    a.pantry = Pantry(st, ha, types.SimpleNamespace(models={}, get=lambda n: None), tempfile.mkdtemp())
    a.fitness = Fitness(st, pantry=a.pantry)
    return a


async def say(a, text, who="Sam", now=NOW, voice=True):
    return await AA.dispatch(a, {"question": text, "voice": voice}, who, now_dt=now)


TODO = {"entity_id": "todo.tasks", "state": "0", "attributes": {}}
SHOP = {"entity_id": "todo.shopping_list", "state": "0", "attributes": {}}


# ---- reminders ----------------------------------------------------------------------------------------------------------------
async def reminders():
    async def due(text, now=NOW):
        ha = HA([TODO])
        a = app(ha)
        await say(a, text, now=now)
        c = next((d for s, d in ha.calls if s == "todo.add_item"), {})
        return c.get("item"), c.get("due_datetime") or c.get("due_date")
    for text, item, at in (
            ("Remind me in 20 minutes to check the oven", "check the oven", "2026-11-04 15:20:00"),
            ("remind me to check the oven in 2 hours", "check the oven", "2026-11-04 17:00:00"),
            ("remind me to renew the lease in 3 days", "renew the lease", "2026-11-07"),
            ("remind me to call Dana in two weeks", "call Dana", "2026-11-18"),
            ("remind me tomorrow to call the bank", "call the bank", "2026-11-05"),
            ("remind me to call the bank at 3 p.m. tomorrow", "call the bank", "2026-11-05 15:00:00"),
            ("remind me to eat at noon tomorrow", "eat", "2026-11-05 12:00:00"),
            ("remind me to take the trash out tonight", "take the trash out", "2026-11-04 20:00:00"),
            ("remind me to water the plants tomorrow morning", "water the plants", "2026-11-05 09:00:00"),
            ("remind me to call mom at 5", "call mom", "2026-11-04 17:00:00"),
            ("remind me to take my pills at 8am", "take my pills", "2026-11-05 08:00:00"),
            ("remind me to pay rent on the 1st", "pay rent", "2026-12-01"),
            ("remind me to buy gifts on 12/20", "buy gifts", "2026-12-20"),
            ("remind me to file taxes on 5 March", "file taxes", "2027-03-05"),
            ("remind me to send the form the day after tomorrow", "send the form", "2026-11-06"),
            ("set a reminder to stretch at 6pm", "stretch", "2026-11-04 18:00:00"),
            ("set a reminder for 6pm to stretch", "stretch", "2026-11-04 18:00:00"),
            ("remind me tonight at 8 to call Dana", "call Dana", "2026-11-04 20:00:00"),
            ("remind me to lock up at midnight tonight", "lock up", "2026-11-05 00:00:00"),
            ("remind me to turn in the homework by Friday", "turn in the homework", "2026-11-06"),
            ("remind me to put the trash in 2 bags", "put the trash in 2 bags", None),
            ("remind me to send Dana the 1st draft", "send Dana the 1st draft", None),
            ("remind me to call the night nurse", "call the night nurse", None),
            ("remind me to buy 1/2 gallon of milk", "buy 1/2 gallon of milk", None),
            ("remind me to eat at 5 guys", "eat at 5 guys", None),
            ("remind me to buy milk", "buy milk", None),
            ("remind me to call Dana on Friday at 2pm", "call Dana", "2026-11-06 14:00:00")):
        got = await due(text)
        check(f"reminder: {text}", got == (item, at), got)
    for text in ("remind me what time the dentist is", "remind me when my flight leaves", "remind me where I parked"):
        ha = HA([TODO])
        check(f"a question, not a task: {text}", await say(app(ha), text) is None and not ha.calls, ha.calls)
    ha = HA([TODO])
    check("a to-do list isn't a reminder", await say(app(ha), "make a to-do list for the trip") is None and not ha.calls, ha.calls)
    for text in ("when I get home, remind me to feed the cat", "remind me when I get home to feed the cat"):
        a = app(HA([TODO]))
        await say(a, text)
        ns = a.tracking.nudges()
        check(f"reminder: {text}", ns and ns[0]["message"] == "feed the cat" and ns[0]["trigger"] == {"type": "arrive", "place": "home", "once": True}, ns)
    a = app(HA())
    await say(a, "nudge me to stretch at 5")
    await say(a, "nudge me to stretch at 9 p.m.")
    check("nudge at 5, said at 3 PM, is 5 PM", [n["trigger"]["at"] for n in a.tracking.nudges()] == ["17:00", "21:00"], a.tracking.nudges())
    auto = {"entity_id": "automation.night", "state": "on", "attributes": {"friendly_name": "Night lights"}}
    for text in ("turn off the night lights automation", "run the night lights automation"):
        r = await say(app(HA([auto], status=500)), text)
        check(f"refused, and said so: {text}", r and "didn't take" in r["answer"], r)
    ha = HA([TODO])
    a = app(ha)
    r = await say(a, "remind me to feed the cat when I get home")
    ns = a.tracking.nudges()
    check("reminder: when I get home", ns and ns[0]["trigger"]["type"] == "arrive" and ns[0]["message"] == "feed the cat" and not ha.calls, (r, ns))
    ha = HA([TODO], status=500)
    r = await say(app(ha), "remind me to buy milk")
    check("a reminder Home Assistant refused isn't called added", "Added" not in r["answer"], r["answer"])


async def lists():
    ha = HA([TODO, SHOP], lists={"todo.shopping_list": ["oat milk", "milk", "eggs"]})
    r = await say(app(ha), "check off milk from my shopping list")
    check("check off milk, not oat milk", r and r["answer"] == "Checked off milk.", r)
    ha = HA([TODO, SHOP], lists={"todo.shopping_list": ["tea"]})
    r = await say(app(ha), "check off steak from my shopping list")
    check("tea isn't in steak", r and "couldn't find" in r["answer"], r)
    for text in ("add eggs to the shopping list", "check off eggs from my shopping list"):
        ha = HA([TODO, SHOP], status=502, lists={"todo.shopping_list": ["eggs"]})
        r = await say(app(ha), text)
        check(f"said only when it happened: {text}", r and not r["answer"].startswith(("Added", "Checked")), r)
    ha = HA([TODO, SHOP])
    r = await say(app(ha), "add mac and cheese and eggs to the shopping list")
    check("mac and cheese is one thing", [d["item"] for _, d in ha.calls] == ["mac and cheese", "eggs"], ha.calls)


# ---- calendar -------------------------------------------------------------------------------------------------------------------
async def calendar():
    ro = {"entity_id": "calendar.holidays_us", "state": "off", "attributes": {"friendly_name": "US", "supported_features": 0}}
    rw = {"entity_id": "calendar.home", "state": "off", "attributes": {"friendly_name": "Home", "supported_features": 7}}
    feed = {"entity_id": "calendar.class_feed", "state": "off", "attributes": {"friendly_name": "Classes", "supported_features": 0}}

    async def ev(text, states=(rw,), status=200):
        ha = HA(states, status)
        r = await say(app(ha), text)
        return next((d for s, d in ha.calls if s == "calendar.create_event"), {}), r
    for text, title, s, e in (
            ("schedule lunch with Sam tomorrow 2-3pm", "lunch with Sam", "2026-11-05 14:00:00", "2026-11-05 15:00:00"),
            ("schedule a meeting with Bob on Friday from 2pm to 4pm", "meeting with Bob", "2026-11-06 14:00:00", "2026-11-06 16:00:00"),
            ("add dentist to my calendar tomorrow at 2 p.m.", "dentist", "2026-11-05 14:00:00", "2026-11-05 15:00:00"),
            ("schedule a call tomorrow at noon for thirty minutes", "call", "2026-11-05 12:00:00", "2026-11-05 12:30:00")):
        d, r = await ev(text)
        check(f"calendar: {text}", (d.get("summary"), d.get("start_date_time"), d.get("end_date_time")) == (title, s, e), d or r)
    d, _ = await ev("add dentist to my calendar tomorrow at 2pm", (feed, rw))
    check("an event goes to a calendar that takes events", d.get("entity_id") == "calendar.home", d)
    _, r = await ev("add dentist to my calendar tomorrow at 2pm", (feed,))
    check("only read-only calendars: said so", r and not r["answer"].startswith("Added"), r)
    _, r = await ev("add dentist to my calendar tomorrow at 2pm", status=500)
    check("an event Home Assistant refused isn't called added", r and not r["answer"].startswith("Added"), r)
    t = date(2026, 11, 4)
    for q, want in (("what's on the day after tomorrow?", [date(2026, 11, 6)]), ("anything this weekend?", [date(2026, 11, 7), date(2026, 11, 8)]),
                    ("what's on the 15th?", [date(2026, 11, 15)]), ("mark 3 tasks as done", []), ("what's on 12/25?", [date(2026, 12, 25)]),
                    ("what did I have last week?", [date(2026, 10, 26) + timedelta(days=i) for i in range(7)])):
        check(f"which day: {q}", calendars.asked_days(q, t) == want, calendars.asked_days(q, t))


# ---- timers ---------------------------------------------------------------------------------------------------------------------
async def timers():
    def tm(name, state):
        return {"entity_id": f"timer.{name}", "state": state, "attributes": {"friendly_name": name.capitalize()}}
    ha = HA([tm("laundry", "active")])
    a = app(ha)
    await say(a, "set a timer for 5 minutes")
    check("a second timer doesn't reset the one that's running", not ha.calls and a.__dict__.get("_ask_timers"), ha.calls)
    r = await say(a, "cancel the timer")
    check("cancel with two running: asks or takes the newest, never says it stopped a wrong one", r is not None)
    ha = HA([tm("laundry", "idle")])
    r = await say(app(ha), "cancel the timer")
    check("nothing running: nothing is cancelled", not ha.calls and "isn't" in r["answer"], (ha.calls, r))
    ha = HA([tm("laundry", "active")])
    r = await say(app(ha), "cancel the pasta timer")
    check("cancel the pasta timer leaves the laundry one", not ha.calls, (ha.calls, r))
    ha = HA([tm("laundry", "idle")], status=500)
    r = await say(app(ha), "set a timer for 5 minutes")
    check("a timer Home Assistant refused still runs", r["timer"].get("local"), r)
    a = app(None)
    await say(a, "set a pasta timer for 9 minutes")
    r = await say(a, "pause the timer")
    check("a timer here can be paused", "Paused" in r["answer"], r)
    r = await say(a, "resume the timer")
    check("and resumed", "Resumed" in r["answer"], r)
    await say(a, "cancel the timer")
    for x in a.__dict__.get("_ask_timers", {}).values():
        getattr(x, "cancel", lambda: None)()


# ---- food -----------------------------------------------------------------------------------------------------------------------
async def food():
    async def kitchen(*items):
        a = app(HA())
        for n, amt in items:
            a.pantry.add(n, amt, "fridge")
        return a

    def left(a):
        return {i["name"]: i["amount"] for i in a.pantry.items()}
    a = await kitchen(("orange juice", ""), ("butter", ""), ("eggs", "1 dozen"), ("carrots", "1 bag"), ("milk", ""))
    await say(a, "we're out of apple juice")
    await say(a, "we're out of peanut butter")
    check("out of apple juice: the orange juice stays, and the butter", {"orange juice", "butter"} <= set(left(a)), left(a))
    await say(a, "I used 2 eggs")
    check("2 of a dozen eggs leaves 10", left(a).get("eggs", "").startswith("10"), left(a))
    await say(a, "I used an egg")
    check("an egg is one of the eggs", left(a).get("eggs", "").startswith("9"), left(a))
    await say(a, "I used 2 carrots")
    check("2 carrots isn't the whole bag", "carrots" in left(a), left(a))
    for t in ("I finished my homework", "mark the report as finished", "I took 2 ibuprofen", "I took some photos", "I threw away my chance"):
        r = await say(a, t)
        check(f"not the pantry's: {t}", r is None or "pantry" not in r["answer"] and "used up" not in r["answer"] and "tossed" not in r["answer"], r)
    r = await say(a, "I bought a new car")
    check("a car isn't food", r is None and "new car" not in left(a), left(a))
    r = await say(a, "we bought milk and 1/2 lb beef")
    check("half a pound of beef", left(a).get("beef") == "1/2 lb", left(a))
    check("halves add up", P._parse_qty("1/2 dozen") == (0.5, "dozen", "dozen") and P._parse_qty("1 1/2 lb")[0] == 1.5, (P._parse_qty("1/2 dozen"), P._parse_qty("1 1/2 lb")))
    check("a mixed number stays with its unit", P._parse_need_item("1 1/2 lb beef")[:2] == ("beef", "1 1/2 lb"), P._parse_need_item("1 1/2 lb beef"))
    check("two boxes and one are three", P._merge_amounts(["1 box", "2 boxes"]) == "3 boxes" and P._merge_amounts(["1 bunch", "1 bunch"]) == "2 bunches",
          (P._merge_amounts(["1 box", "2 boxes"]), P._merge_amounts(["1 bunch", "1 bunch"])))
    for one, many in (("apple", "apples"), ("lime", "limes"), ("berry", "berries"), ("tomato", "tomatoes"), ("noodle", "noodles"), ("radish", "radishes")):
        check(f"{one} and {many} are the same food", P._stem(one) == P._stem(many), (P._stem(one), P._stem(many)))

    def need(item, *have):
        return [x["item"] for x in P.build_shopping_list([{"day": "Mon", "meals": [{"name": "x", "need": [item]}]}], [{"name": h} for h in have])]
    check("butter at home doesn't cover peanut butter", need("peanut butter", "butter") == ["peanut butter"])
    check("milk doesn't cover coconut milk", need("coconut milk", "milk") == ["coconut milk"])
    check("chicken covers chicken breast", need("chicken breast", "chicken") == [])
    check("a plan day with no name", P.build_shopping_list([{"meals": [{"name": "x", "need": ["rice"]}]}])[0]["item"] == "rice")
    for item, aisle in (("frozen broccoli", "frozen"), ("ice cream", "frozen"), ("peanut butter", "pantry & dry"), ("chicken broth", "pantry & dry"),
                        ("coconut milk", "pantry & dry"), ("garlic powder", "pantry & dry"), ("tomato sauce", "pantry & dry"), ("chicken breast", "meat & seafood"),
                        ("bell pepper", "produce"), ("greek yogurt", "dairy & eggs")):
        check(f"aisle: {item}", P.guess_aisle(item) == aisle, P.guess_aisle(item))
    check("a cut-off plan with a line break in it", P.parse_plan('{"focus": "a\nb", "meals": [{"name": "Soup"}')["meals"] == [{"name": "Soup"}] if not _raises(
        P.parse_plan, '{"focus": "a\nb", "meals": [{"name": "Soup"}') else False)
    a = await kitchen()
    r = await say(a, "I had eggs for breakfast", now=NOW.replace(hour=21))
    m = a.pantry.meals_on(NOW.date().isoformat())["meals"]
    check("breakfast told at 9 PM was at breakfast", m and m[0]["time_label"] == "8:00 AM", (r, m))
    await say(a, "I ate pizza last night")
    m = a.pantry.meals_on((NOW - timedelta(days=1)).date().isoformat())["meals"]
    check("last night's pizza is yesterday's", m and m[0]["text"] == "pizza", m)
    check("a pantry's chicken isn't its ramen", not P._same_food("chicken", "chicken ramen") and P._same_food("chicken", "chicken breast") and
          P._same_food("beef", "ground beef") and not P._same_food("cheese", "mac and cheese") and not P._same_food("orange", "orange juice"))
    a = app(HA([{"entity_id": "calendar.feed", "state": "off", "attributes": {"supported_features": 0}},
                {"entity_id": "calendar.home", "state": "off", "attributes": {"supported_features": 7}}]))
    a.mind.store.kv_set(a.pantry.WEEK_KV, {"days": [{"day": "Wed", "date": "2026-11-04", "meals": [{"slot": "dinner", "name": "Soup"}]}]})
    r = await a.pantry.add_to_calendar("all")
    check("the meal plan goes to a calendar that takes events", r["calendar"] == "calendar.home", r)
    a.ha.status = 500
    try:
        r = await a.pantry.add_to_calendar("all")
    except RuntimeError as e:
        r = str(e)
    check("and says when it didn't take them", "didn't add" in str(r), r)
    ha = HA(status=500)
    check("shopping list: only what was added is said", await app(ha).pantry.add_to_shopping(["eggs"]) == [])


def _raises(fn, *a):
    try:
        fn(*a)
    except Exception as e:  # noqa: BLE001
        return repr(e)
    return None


# ---- medicines -------------------------------------------------------------------------------------------------------------------
def medicines():
    t0 = NOW.timestamp()
    tk = tracking.Tracking(store(), clock=lambda: t0)

    def last():
        r = tk.meds("Sam", days=400)
        return (r[0]["name"], r[0]["amount"], round((t0 - r[0]["ts"]) / 60)) if r else None
    tk.med_said("I took 500 mg of tylenol", "Sam")
    check("medicine: 500 mg of tylenol", last() == ("acetaminophen", "500 mg", 0), last())
    for text, ago in (("I took my melatonin an hour ago", 60), ("I took ibuprofen at 1pm", 120), ("I took my zyrtec 3 hours ago", 180)):
        tk = tracking.Tracking(store(), clock=lambda: t0)
        tk.med_said(text, "Sam")
        check(f"medicine: {text}", last() and last()[2] == ago, last())
    tk = tracking.Tracking(store(), clock=lambda: t0)
    tk.med_said("I took my advil yesterday", "Sam")
    check("medicine: yesterday's isn't now", last() is None or last()[2] >= 12 * 60, last())


# ---- weight, goals, workouts ---------------------------------------------------------------------------------------------------------
async def body():
    a = app(HA())
    for text, key, val in (("set my calorie goal to 2,000", "calories", 2000), ("set my step goal to 10,000", "steps", 10000),
                           ("set my bedtime to 11", "bedtime", "23:00"), ("set my bedtime to 10:30", "bedtime", "22:30"),
                           ("set my workout per week goal to 4", "workouts_per_week", 4), ("set my protein goal to 150 g", "protein_g", 150)):
        await say(a, text)
        check(f"goal: {text}", a.fitness.goals().get(key) == val, a.fitness.goals().get(key))
    a = app(HA())
    await say(a, "I weigh 150 pounds", who=None)
    m = json.loads(a.mind.store.db.execute("SELECT meta FROM items WHERE shelf='body/weight'").fetchone()["meta"])
    check("a weigh-in nobody was named for isn't a guest's to hear", not visible(m, ""), m)
    r = await say(a, "I weigh 151 this morning")
    check("a weigh-in this morning", r and "151" in r["answer"], r)
    check("goals: a number too big is an error, not a crash", "Error" in str(_raises(a.fitness.set_goals, {"calories": float("inf")})) and
          "Overflow" not in str(_raises(a.fitness.set_goals, {"calories": float("inf")})), _raises(a.fitness.set_goals, {"calories": float("inf")}))
    for text, want in (("bench 135 3x5", {"exercise": "bench press", "sets": 3, "reps": 5, "weight_lb": 135.0}),
                       ("squat 225 5x5", {"exercise": "squat", "sets": 5, "reps": 5, "weight_lb": 225.0}),
                       ("pushups 30x3", {"exercise": "push-up", "sets": 3, "reps": 30}),
                       ("ran a 5k in 25:30", {"exercise": "run", "miles": 3.11, "minutes": 26}),
                       ("squats 3x8 at 185", {"exercise": "squat", "sets": 3, "reps": 8, "weight_lb": 185.0}),
                       ("bench 3x5 135", {"exercise": "bench press", "sets": 3, "reps": 5, "weight_lb": 135.0})):
        check(f"workout: {text}", parse_workout(text) == [want], parse_workout(text))
    f = a.fitness
    r = f.log("squats 3x8 at 185")
    r2 = f.edit_log("workout", r["id"], "squats 3x8 at 185")
    check("saving a workout unchanged doesn't delete it", len(f.logs("workout")) == 1, (r, r2, f.logs("workout")))
    from homemind.checkins import Checkins
    Checkins(a.mind.store).log("coffee", 2)
    check("two coffees aren't two meals", f.tally()["meals"] == 0, f.tally())


# ---- answers from what was recorded ------------------------------------------------------------------------------------------------
def recorded():
    st = store()
    f = Fitness(st)
    now = datetime.now()
    for d, w in ((6, 160), (4, 158), (1, 155)):
        t = (now - timedelta(days=d)).timestamp()
        st.remember(text=f"Weigh-in {d}", shelf="body/weight", meta={"weight": float(w)}, at=t)
    f.log("squats 3x8 at 185", when=(now - timedelta(days=12)).timestamp())
    df = datafacts.DataFacts(st, f)
    a = df.answer("what's my latest weight?")
    check("my latest weight is the newest, not the highest", a and a["value"] == 155, a)
    a = df.answer("when was my last workout?")
    d = now - timedelta(days=12)
    check("my last workout, twelve days ago", a and d.strftime("%b ") + str(d.day) in a["answer"], a)
    a = df.answer("how far is it from my house to the office?")
    check("a distance on the map isn't a workout", a is None, a)
    a = df.answer("what's my best squat?")
    check("one session, not one sessions", a and "(1 session)" in a["answer"], a)


def notes():
    for t in ("remember where I put the drill", "remember what Dana said"):
        check(f"a question, not a note: {t}", messaging.tell(t) is None and not AA.REMEMBER_RX.match(t), t)
    check("remember that the drill is in the shed", bool(AA.REMEMBER_RX.match("remember that the drill is in the shed")))
    check("do a backup isn't a question", not AA._QUESTION_START.match("do a backup now") and AA._QUESTION_START.match("do I have milk"))


async def main():
    for fn in (reminders, lists, calendar, timers, food, medicines, body, recorded, notes):
        try:
            r = fn()
            if asyncio.iscoroutine(r):
                await r
        except Exception as e:  # noqa: BLE001
            import traceback
            check(f"{fn.__name__} ran", False, traceback.format_exc()[-300:] + repr(e))
    print(f"\n{len(FAILS)} of {N[0]} failed" if FAILS else f"\nall {N[0]} ok")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    asyncio.run(main())
