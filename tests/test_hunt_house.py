"""The 0.91.1 bug hunt, second part: chores and dates in notes, nudges, scenes, undo, email, levels. Every group failed at
least one check on 0.90.1. Exits 1 if any fails."""
import asyncio
import email.message
import os
import sys
import tempfile
import types
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import conversation, mailbox, planner, reach, structure as S, things, tracking  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS, N = [], [0]
WED = datetime(2026, 11, 4, 15, 0).timestamp()


def check(name, ok, got=""):
    N[0] += 1
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(got)[:200]}"))
    if not ok:
        FAILS.append(name)


def store(clock=None):
    s = Store(os.path.join(tempfile.mkdtemp(), "mind.db"))
    if clock:
        s.clock = clock
    return s


# ---- repeating things ---------------------------------------------------------------------------------------------------------------
def repeating():
    def nxt(text, on=WED):
        r = S.recurrence(text, WED)
        return S.next_time(r, on) if r else None
    day = 86400
    check("Monday and Thursday: tomorrow", nxt("Trash goes out every Monday and Thursday") == date(2026, 11, 5), nxt("Trash goes out every Monday and Thursday"))
    check("Monday and Thursday: then Monday", nxt("Trash goes out every Monday and Thursday", WED + 2 * day) == date(2026, 11, 9))
    check("Mondays, Wednesdays and Fridays", nxt("Yoga is on Mondays, Wednesdays and Fridays", WED + day) == date(2026, 11, 6))
    check("every weekday, on a Saturday", nxt("The bus comes every weekday", WED + 3 * day) == date(2026, 11, 9), nxt("The bus comes every weekday", WED + 3 * day))
    check("every two weeks on Tuesday is a Tuesday", nxt("Recycling is every two weeks on Tuesday") == date(2026, 11, 10), nxt("Recycling is every two weeks on Tuesday"))
    check("and the one after is two weeks on", nxt("Recycling is every two weeks on Tuesday", WED + 7 * day) == date(2026, 11, 24))
    check("the first Monday of every month", nxt("The book club meets the first Monday of every month") == date(2026, 12, 7),
          nxt("The book club meets the first Monday of every month"))
    check("the last Friday of each month", nxt("Rent goes out the last Friday of each month") == date(2026, 11, 27))
    check("April 15 every year", nxt("Taxes are due April 15 every year") == date(2027, 4, 15), nxt("Taxes are due April 15 every year"))
    check("every other Tuesday, as before", nxt("Bins every other Tuesday") == date(2026, 11, 10))
    check("every month, as before", nxt("Pay the gym every month") == date(2026, 11, 4))


def chores():
    st = store(lambda: WED)
    st.remember(text="Water the plants every Monday", at=WED)
    st.remember(text="Change the furnace filter every 3 months", at=WED - 100 * 86400)
    st.remember(text="I haven't changed the furnace filter yet", at=WED - 86400)
    st.remember(text="Clean the fish tank on the 1st of every month", at=WED)
    c = {x["thing"]: x for x in S.chore_states(st, WED)}
    check("plants every Monday are due Monday", c.get("plants", {}).get("due") == date(2026, 11, 9), c.get("plants"))
    check("I haven't changed it isn't done", c.get("furnace filter", {}).get("last") is None, c.get("furnace filter"))
    check("the 1st of every month is due on the 1st", c.get("fish tank", {}).get("due") == date(2026, 12, 1), c.get("fish tank"))
    st.remember(text="I changed the furnace filter", at=WED - 3600)
    check("I changed it is", {x["thing"]: x for x in S.chore_states(st, WED)}["furnace filter"]["last"] is not None)
    for t in ("I never changed the filter", "the filter needs to be changed", "I forgot and nobody changed the filter", "I didn't get the oil changed"):
        check(f"not done: {t}", S.done_of(t) is None, S.done_of(t))
    check("done: I changed the oil", S.done_of("I changed the oil") == ("changed", "oil"))


# ---- nudges ----------------------------------------------------------------------------------------------------------------------------
def nudges():
    t = [datetime(2026, 11, 4, 18, 0).timestamp()]
    tk = tracking.Tracking(store(), clock=lambda: t[0])
    n = tk.add_nudge("take vitamins", {"type": "arrive", "place": "home"}, "take vitamins", owner="Sam")
    home = {"place_changes": {"Sam": {"from": "not_home", "to": "home", "at": t[0]}}}
    t[0] += 900
    check("told a quarter of an hour after getting home", [x["id"] for x in tk.nudges_due(home)] == [n])
    tk.sent(n)
    t[0] = datetime(2026, 11, 5, 0, 5).timestamp()
    check("not again at midnight for the same arrival", tk.nudges_due(home) == [], tk.nudges_due(home))
    n2 = tk.add_nudge("lock up", {"type": "arrive", "place": "home"}, "lock up", owner="Sam")
    check("asked for while already home: waits for the next time", n2 not in [x["id"] for x in tk.nudges_due(home)])
    n3 = tk.add_nudge("feed the cat", {"type": "arrive", "place": "home"}, "feed the cat")
    t[0] += 600
    back = {"place_changes": {"Sam": {"from": "not_home", "to": "home", "at": t[0]}}}
    t[0] += 700
    check("one with no name fires for whoever comes home", n3 in [x["id"] for x in tk.nudges_due(back)])
    t[0] = datetime(2026, 11, 6, 9, 5).timestamp()
    tk = tracking.Tracking(store(), clock=lambda: t[0])
    n = tk.add_nudge("stretch", {"type": "time", "at": "09:00"}, "stretch", owner="Sam")
    for _ in range(4):                  # four mornings the phone refused it (the daily limit)
        if tk.nudges_due({}):
            tk.sent(n, "capped") if "result" in tracking.Tracking.sent.__code__.co_varnames else tk.sent(n)
        t[0] += 86400
    check("one the phone never showed isn't stopped for being ignored", len(tk.nudges()) == 1)
    check("said once, not twice in one message", tk.nudge_message({"message": "stretch", "goal": "stretch"}) == "Stretch",
          tk.nudge_message({"message": "stretch", "goal": "stretch"}))
    n = tk.add_nudge("call Dana", {"type": "leave", "place": "home", "once": True}, "call Dana", owner="Sam")
    tk.sent(n)
    check("a reminder for once is done after it", n not in [x["id"] for x in tk.nudges()])


# ---- things, scenes, undo ------------------------------------------------------------------------------------------------------------------
async def house():
    st = store()
    th = things.Things(st)
    cat = {"light.desk": {"name": "Desk Lamp"}, "switch.desk_led": {"name": "Desk Lamp Status LED"}, "switch.desk_x": {"name": "Desk Lamp"}}
    for _ in range(2):
        th.from_devices(cat, lambda e: "dev1")
    t = th.all()[0]
    check("a device keeps its own name, not its last switch's", t["name"] == "Desk Lamp", t)
    check("and knows all its parts", set(t["entity_ids"]) == set(cat), t["entity_ids"])
    cat["light.desk"]["name"] = cat["switch.desk_x"]["name"] = "Office Lamp"
    th.from_devices(cat, lambda e: "dev1")
    t = th.all()[0]
    check("a renamed device is renamed, the old name kept", t["name"] == "Office Lamp" and "Desk Lamp" in t["aliases"], t)

    now, bri, acts = [1000.0], {"light.a": 200}, []

    async def act(e, a, v=None, *_x, **_k):
        bri[e] = round(v * 2.55) if v else 0
        acts.append((e, a, v))
        return {"done": True}

    async def run_plan(s, *_a):
        return await act(s["entity_id"], s["action"], s.get("value"))
    home = types.SimpleNamespace(catalog={"light.a": {}}, state_now=lambda e: "on", attrs_now=lambda e: {"brightness": bri[e]}, act=act)
    app = types.SimpleNamespace(home=home, _run_plan=run_plan, mind=types.SimpleNamespace(store=store()))
    sc = things.Scenes(app, clock=lambda: now[0])
    one = {"name": "cozy", "steps": [{"entity_id": "light.a", "action": "brightness", "value": 30}]}
    await sc.preview(one)
    now[0] += 60
    await sc.preview(dict(one, steps=[{"entity_id": "light.a", "action": "brightness", "value": 20}]))
    now[0] += 60
    await sc.preview({"name": "movie", "steps": [{"entity_id": "light.a", "action": "brightness", "value": 10}]})
    now[0] += 3600
    await sc.undo_due()
    check("trying a scene three times still ends as it began", abs(bri["light.a"] - 200) <= 3, (bri, acts))

    check("undo a colour: said that it can't, not that it did", conversation.inverse(
        {"entity_id": "light.a", "action": "color", "prior": "on", "prior_attrs": {"brightness": 200}}) is None)
    lamps = {"light.desk": {"name": "Desk Lamp", "state": "on", "attrs": {"brightness": 100}}, "light.b": {"name": "Bedroom Lights", "state": "off", "attrs": {}}}
    for text, v in (("set the desk lamp to fifty percent", 50), ("desk lamp to half", 50), ("set the desk lamp to full brightness", 100), ("dim the desk lamp to 20 percent", 20),
                    ("set desk lamp to twenty five percent", 25), ("turn the desk lamp up to 80%", 80)):
        p = planner.plan(text, lamps, lambda e: True)
        check(f"level: {text}", p == [{"entity_id": "light.desk", "action": "brightness", "value": v}], p)
    p = planner.plan("dim the bedroom lights", lamps, lambda e: True)
    check("dimming a light that's off doesn't switch it on bright", not p or p[0].get("value") is None or p[0]["value"] <= 25, p)


# ---- email, look-ups --------------------------------------------------------------------------------------------------------------------------
def mail():
    m = email.message.EmailMessage()
    m.set_content(" \n")
    m.add_alternative("<table><tr><td>Total</td><td>$12</td></tr></table><ul><li>One</li><li>Two</li></ul>", subtype="html")
    t = mailbox.text_of(m)
    check("an email whose plain part is blank is read from its HTML", "Total" in t, t)
    check("cells and list items stay apart", "Total$12" not in t and "OneTwo" not in t and "Total" in t, t)
    asked = []

    class Box:
        def login(self, *a):
            pass

        def select(self, f):
            asked.append(f)
            return "OK", [b"0"]

        def search(self, *a):
            return "OK", [b""]

        def logout(self):
            pass
    mb = mailbox.Mailbox(types.SimpleNamespace(mind=None), {"email_host": "h", "email_user": "u", "email_password": "p", "email_folder": "Home Mind"}, lambda h: Box())
    mb._run()
    check("a mail folder with a space in its name", asked == ['"Home Mind"'], asked)
    Box.select = lambda self, f: ("NO", [b"no such folder"])
    try:
        r = mb._run()
    except Exception as e:  # noqa: BLE001
        r = str(e)
    check("a folder that isn't there is said, not read as no mail", "folder" in str(r).lower(), r)

    class Meds:
        def dashboard(self, now=None):
            return {"items": [{"name": "Vitamin D", "kind": "med", "dose": "", "schedule": "morning", "done": True, "streak": 3, "week": [True] * 7}]}
    tk = types.SimpleNamespace(meds=lambda **k: [{"name": "ibuprofen", "amount": None, "ts": WED, "owner": None}])
    ln = reach.meds_lines(Meds(), tk, "when did I last take ibuprofen?", None)
    check("asked about ibuprofen: not the vitamins", "ibuprofen" in ln and "Vitamin" not in ln, ln)


async def microphones():
    from homemind import channels

    class Ha:
        async def call(self, dom, svc, data, approved=False):
            return 200 if data["entity_id"] == "switch.den_mute" else 500
    app = types.SimpleNamespace(ha=Ha(), mind=types.SimpleNamespace(store=store()),
                                home=types.SimpleNamespace(catalog={"switch.den_mute": {}, "switch.hall_mute": {}}))
    r = await channels.set_guest(app, True)
    check("a microphone that refused isn't listed as muted", r["microphones"] == ["switch.den_mute"], r)


async def main():
    for fn in (microphones, repeating, chores, nudges, house, mail):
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
