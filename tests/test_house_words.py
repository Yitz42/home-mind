"""House requests understood without a model: misheard names (hearing.py), state questions (housestate.py), a
temperature asked of a device that has none, several-step plans in the scorer. Invented house only.

  python tests/test_house_words.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_real_exit, sys.exit = sys.exit, lambda *_a: None        # test_planner's fakes (and its checks) without its exit
import test_planner as T  # noqa: E402
sys.exit = _real_exit
from homemind import hearing, housestate, main as M, planner, replay, voice as V  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def app(reply=None):
    A, ha, big = T.app(big=T.Big(reply))
    for n in ("_before_model", "_settled", "_offer", "_offer_reply", "house_state", "plan_only"):
        setattr(A, n, getattr(M.App, n).__get__(A))
    A.home.catalog["sensor.nursery_temperature"] = {"name": "Nursery Temperature", "domain": "sensor", "state": "21.4",
                                                    "unit": "°C", "kind": "reading", "attrs": {"device_class": "temperature"}}
    A.home.catalog["sensor.sam_weight"] = {"name": "Sam Weight", "domain": "sensor", "state": "80.5", "unit": "kg",
                                           "kind": "reading", "attrs": {"device_class": "weight"}}
    A.home.catalog["sensor.rover_activity"] = {"name": "Rover activity", "domain": "sensor", "unit": "", "kind": "reading",
                                               "state": "on the dock, battery about 80%, sees no ball", "attrs": {}}
    A.home.catalog["script.rover_say_hi"] = {"name": "Rover: say hi", "domain": "script", "state": "off", "unit": "",
                                             "kind": "run", "attrs": {}}
    return A, ha, big


def do(A, text, cid="c", **k):
    return asyncio.run(A.do(text, conversation_id=cid, **k))


# ---- misheard ------------------------------------------------------------------------------------------------------
A, ha, big = app()
r = do(A, "turn off the pouch light")
check("a clear sound-alike with the rest heard right is done", ha.calls == [("light", "turn_off", {"entity_id": "light.porch"})]
      and not big.asked, (r, ha.calls))
A, ha, big = app()
r = do(A, "turn on the cattle")
check("one word, nothing else to go on: it asks, and does nothing yet", r.get("confirm_needed") and "Kettle" in r["answer"] and
      not ha.calls and not big.asked, r)
do(A, "yes")
check("... a yes does it", ha.calls == [("switch", "turn_on", {"entity_id": "switch.kettle"})], ha.calls)
do(A, "turn off the cattle")
check("... and it isn't asked again", ha.calls[-1] == ("switch", "turn_off", {"entity_id": "switch.kettle"}), ha.calls)
A, ha, big = app()
do(A, "turn on the cattle")
do(A, "no")
check("a no does nothing and is not remembered", not ha.calls and not hearing.aliases(A.home.store))
for t in ("unlock the frond door", "open the garbage door", "unlock the pack door"):
    A, ha, big = app()
    r = do(A, t)
    check(f"{t!r}: a sound-alike never moves a lock or garage door, nor sends an approval request",
          not ha.calls and not A.phone_requests and r.get("which") and not A.__dict__.get("_pending"), (r, A.phone_requests))
A, ha, big = app()
r = do(A, "turn off the basement lights")
check("an ordinary room this house doesn't have is asked about, not taken for the bathroom",
      not ha.calls and "basement" in r["answer"] and not big.asked, r)
r = do(A, "the den one")
check("... and the next words pick one of those offered", ha.calls == [("light", "turn_off", {"entity_id": "light.den_lamp"})],
      (r, ha.calls))
A, ha, big = app()
A.home.catalog = {e: c for e, c in A.home.catalog.items() if "bed" not in e or e == "light.bedroom"}
r = do(A, "turn off the bed room light")
check("'bed room' is the bedroom", [c[2]["entity_id"] for c in ha.calls] == ["light.bedroom"], (r, ha.calls))

# ---- what can't be done is said at once ----------------------------------------------------------------------------
A, ha, big = app({"entity_id": "humidifier.nursery", "action": "humidity", "value": 75})
r = do(A, "set nursery to 75 degrees")
check("a temperature is never a humidity: said, not done, and no model asked", not ha.calls and "temperature" in r["answer"] and
      not big.asked, r)
r = asyncio.run(A._run_plan({"entity_id": "humidifier.nursery", "action": "humidity", "value": 75, "by": "qwen"},
                            "set nursery to 75 degrees", "test", None))
check("... and refused whichever model planned it", r.get("error") and not ha.calls, r)
check("45% humidity is fine", planner.clash("set the nursery humidifier to 45%", "humidity") is None)
A, ha, big = app()
r = do(A, "turn off movie night")
check("'turn off' never starts a scene", not ha.calls and "start" in r["answer"], (r, ha.calls))
try:
    asyncio.run(A.home.act("scene.movie_night", "off"))
    check("act() refuses it too", False)
except ValueError:
    check("act() refuses it too", True)
for t in ("turn off the den lamp in ten minutes", "turn on the porch light at sunset", "kettle on at seven"):
    A, ha, big = app({"entity_id": "light.den_lamp", "action": "off"})
    r = do(A, t)
    check(f"{t!r} is for later, not now", not ha.calls and r.get("scheduled") is False, r)
check("'at 35 percent' is a level, 'every light' is all of them", planner.plan("den lamp at 35 percent", T.B.CATALOG, T.B.ALLOWED)
      and planner.plan("turn off every light", T.B.CATALOG, T.B.ALLOWED))
A, ha, big = app({"entity_id": "light.den_lamp", "action": "on"})
r = do(A, "open the skylight shades")
check("a model's plan that doesn't fit the words is asked about", not ha.calls and r.get("confirm_needed"), r)

# ---- voice routing ---------------------------------------------------------------------------------------------------
for t, want in (("bedroom fan off", True), ("den lamp to 40%", True), ("make Rover say hi", True), ("Rover, say hi", True),
                ("tell Rover to say hi", True), ("dinner", False), ("the kettle is on", False), ("have a good night", False),
                ("is the kettle on", False), ("make it cozy", False), ("I turned off the kettle", False)):
    A, ha, big = app()
    check(f"voice: {t!r} is {'' if want else 'not '}a command", V.names_a_command(A, t) == want)

# ---- state questions ------------------------------------------------------------------------------------------------------
A, ha, big = app()
S = lambda q, who="Sam", area=None: (A.house_state(q, who, area) or {}).get("answer")      # noqa: E731
for q, want in (("is the den lamp on?", "Yes, Den Lamp is on at 50%."), ("Is my porch light on right now?", "No, Porch Light is off."),
                ("is the front door locked", "Yes, Front Door is locked."), ("did I leave the garage door open?", "No, Garage Door is closed."),
                ("are the bedroom blinds closed?", "No, Bedroom Blinds are open."),
                ("what's the temperature in the nursery?", "Nursery Temperature: 21.4°C."),
                ("Is Rover on the dock?", "Yes. Rover activity: on the dock, battery about 80%, sees no ball.")):
    check(f"state: {q}", S(q) == want, S(q))
a = S("which lights are on?")
check("state: which lights are on", a and all(n in a for n in ("Kitchen Light", "Den Lamp", "Office Desk Lamp")) and "Porch" not in a, a)
for q in ("was the den lamp on last night?", "why is the kettle on?", "when did the garage door open?", "is the light bill paid?",
          "should I turn the kettle on?", "what's the weight of a whale?", "what's the temperature on Mars?", "is the kettle on the stove?",
          "is Rover asleep?", "what's the temperature outside?", "how do I turn on the kettle?", "the kettle is on"):
    check(f"state: left to the brain: {q}", S(q) is None, S(q))
check("state: a weight is left to the weigh-ins (a scale's sensor keeps an old value)",
      S("what's my weight?") is None and S("what's my weight?", who=None) is None)
check("state: a kettle isn't personal", not A.house_state("is the kettle on?", "Sam")["personal"])
A.home.live = lambda e: {"state": "on", "attributes": {}} if e == "switch.kettle" else None
check("state: the live state wins over the five-minute catalog", S("is the kettle on?") == "Yes, Kettle is on.")
A.home.live = lambda e: {"state": "unavailable", "attributes": {}} if e == "switch.kettle" else None
check("state: a device that isn't reporting isn't called off", "can't tell" in S("is the kettle on?"))

# ---- App.answer: the live state before the brain ----------------------------------------------------------------------------
A, ha, big = app()
for n in ("answer", "_style"):
    setattr(A, n, getattr(M.App, n).__get__(A))
A.speaker_for = lambda b: (b.get("speaker"), "said")
asked = []


async def ask(q, *_a, **_k):
    asked.append(q)
    return {"answer": "from the brain", "hits": [], "model": "haiku"}
A.mind = T.types.SimpleNamespace(store=A.home.store, ask=ask)
ans = lambda **b: asyncio.run(A.answer(b))      # noqa: E731
r = ans(question="is the den lamp on?", speaker="Sam", voice=True)
check("answer: a state question never reaches the brain", r["answer"].startswith("Yes, Den Lamp") and r["via"] == "house" and
      not asked, (r, asked))
r = ans(question="why is the den lamp on?", speaker="Sam")
check("answer: a reason does", asked == ["why is the den lamp on?"], (r, asked))
asked.clear()
ans(question="is the den lamp on?", speaker="Sam", model="haiku")
ans(question="is the den lamp on?", speaker="Sam", use_brain=False)
check("answer: a model picked by hand, or the brain turned off, is respected", len(asked) == 2, asked)
A.private_by_voice = M.App.private_by_voice.__get__(A)
A.alone, A.phone_of = (lambda p: False), (lambda p: None)


async def weighed(q, *_a, **_k):
    return {"answer": "154.2 lb on Friday.", "hits": [], "model": None, "personal": True}
A.mind.ask = weighed
r = ans(question="what's my weight?", speaker="Sam", voice=True)
check("answer: a weight isn't said aloud when someone else is around", "154.2" not in r["answer"] and r.get("private"), r)

# ---- the scorer ------------------------------------------------------------------------------------------------------------
A, ha, big = app()
A.home.catalog["light.all"] = {"name": "All Lights", "domain": "light", "state": "on", "kind": "device", "unit": "",
                               "attrs": {"entity_id": list(T.B.LIGHTS)}}
p = asyncio.run(A.plan_only("turn off all the lights"))
check("plan_only: a group's step covers its members, as when it acts", p.get("entity_id") == "light.all", p)
two = {"actions": [{"entity_id": "light.a", "action": "off"}, {"entity_id": "light.b", "action": "off"}]}
case = {"entity_id": "light.a", "action": "off", "also": [{"entity_id": "light.b", "action": "off"}]}
check("scorer: a several-step plan is right for each of its logged steps", replay.same_request(two, case))
check("scorer: ... and wrong when it does something nobody logged", not replay.same_request(two, dict(case, also=[])))
check("scorer: any step that was undone counts as repeating it", replay.repeats(two, {"entity_id": "light.b", "action": "off"}))
from homemind.decisions import DecisionLog  # noqa: E402
D = DecisionLog(":memory:")
check("scorer: '75 degrees' done as 75% humidity is not a right answer to score against",
      D.misread({"request": "Set bedroom to 75 degrees.", "action": "humidity"}) and
      not D.misread({"request": "set the humidifier to 45%", "action": "humidity"}))

# ---- found while checking the live house ----------------------------------------------------------------------------------
from homemind import hearing  # noqa: E402
A, ha, big = app()
b = A._before_model("turn off their light")
check("a very common word (their, other) is asked about, never taken for a sound-alike", not (b or {}).get("steps"), b)
hearing.remember(A.home.store, [("better", "bedroom")])
check("a learned mishearing can be taken back", hearing.aliases(A.home.store) == {"better": "bedroom"} and
      hearing.forget(A.home.store, "Better") and not hearing.aliases(A.home.store) and not hearing.forget(A.home.store, "better"))
A.home.catalog["scene.film"] = {"name": "Film Time", "domain": "scene", "state": "unknown", "kind": "run", "unit": "", "attrs": {}}
r = asyncio.run(A.do("start film time"))
check("a scene that was never used (state unknown) still starts", r.get("done") and ha.calls[-1][:2] == ("scene", "turn_on"), r)


print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
