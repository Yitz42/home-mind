"""Setting the heater in words (heat.py, option voice_heater): what is read as a heating request and what isn't, the owner's
limits, the yes it always needs, the phone when it is off, undo. Invented house only. Exits 1 on a failure.

  python tests/test_heat.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_real_exit, sys.exit = sys.exit, lambda *_a: None        # test_planner's fakes (and its checks) without its exit
import test_planner as T  # noqa: E402
sys.exit = _real_exit
from homemind import approval, conversation, heat, main as M, voice as V  # noqa: E402

FAILS = []
EID = "climate.den_heater"


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def app(state="heat", on=True, lo="64", hi="76", target=70, reply=None):
    A, ha, big = T.app(big=T.Big(reply))
    for n in ("_before_model", "_settled", "_offer", "_offer_reply", "_thing", "plan_only"):
        setattr(A, n, getattr(M.App, n).__get__(A))
    A.home.voice_heater = on
    A.home.catalog[EID] = {"name": "Den Heater", "domain": "climate", "state": state, "unit": "", "kind": "device",
                           "attrs": {"temperature": target, "current_temperature": 69, "temperature_unit": "°F"}}
    A.home.areas = dict(getattr(A.home, "areas", None) or {}, **{EID: "den"})
    base = ha.state

    async def st(eid):
        v = {"input_number.mind_temp_min": lo, "input_number.mind_temp_max": hi}.get(eid)
        return {"state": v, "attributes": {"unit_of_measurement": "°F"}} if v is not None else await base(eid)
    ha.state = st
    return A, ha, big


def do(A, text, cid="c", **k):
    return asyncio.run(A.do(text, conversation_id=cid, **k))


H = app()[0].home
for t, v in (("set the heater to 70", 70), ("set the heat to 68 degrees", 68), ("Set the den to 72 degrees.", 72), ("heat to 71", 71),
             ("hey can you turn the heat up to 74 please", 74), ("turn the thermostat down to 65", 65), ("make it 72 degrees in here", 72),
             ("set the temperature to seventy two degrees", 72), ("turn up the heat", 72), ("turn the heat down a bit", 68),
             ("raise the temperature by 3 degrees", 73), ("lower the thermostat", 68), ("den heater 66", 66), ("set the den heater to 69.5", 69.5)):
    r = heat.read(t, H)
    check(f"read: {t!r}", r and r.get("entity_id") == EID and r["action"] == "temperature" and r["value"] == v, r)
check("read: off", heat.read("turn off the heater", H)["action"] == "off" and heat.read("switch the heat off", H)["action"] == "off")
for t in ("what's the temperature in the den", "is the heater on", "set the den lamp to 70", "set the den to 70", "set the oven to 350 degrees",
          "set the bed to 60 degrees", "set the nozzle temperature to 210", "set humidity to 45%", "set a timer for 70 minutes", "turn the fan up",
          "don't set the heat to 70", "I set the heater to 70 yesterday", "the heater is at 70 degrees", "set the volume to 70", "turn everything off",
          "heat up the soup", "it was 70 degrees outside", "remind me to turn the heater off", "set the garage to 72 degrees", "add 70 degrees to my notes"):
    check(f"not a heating request: {t!r}", heat.read(t, H) is None, heat.read(t, H))
check("later is said to be not possible", "right now" in heat.read("set the heater to 70 at 10pm", H)["answer"])

A, ha, big = app()
r = do(A, "set the heater to 72")
check("on: asks first, naming the heater and the temperature", r.get("confirm_needed") and "set the Den Heater to 72 degrees" in r["answer"] and not ha.calls and not big.asked, r)
r = do(A, "yes")
check("... a yes sets it", ha.calls == [("climate", "set_temperature", {"entity_id": EID, "temperature": 72.0})], (r, ha.calls))
A, ha, big = app()
do(A, "set the heater to 72")
do(A, "no")
check("a no sets nothing", not ha.calls)
for t in ("set the heater to 90", "set the heater to 50", "set the heater to 77", "set the heater to 720"):
    A, ha, big = app()
    r = do(A, t)
    check(f"{t!r}: outside the limits is refused before any question", "between 64 and 76" in r["answer"] and not ha.calls and not A.phone_requests and
          not A.__dict__.get("_pending"), r)
A, ha, big = app(target=75)
check("a bit more past the limit is refused too", "between 64 and 76" in do(A, "turn the heat up")["answer"] and not ha.calls)
A, ha, big = app(hi="70")
check("the owner's own limit counts", "between 64 and 70" in do(A, "set the heater to 72")["answer"])
A, ha, big = app(lo=None, hi="unavailable")
check("no limits set: 64 to 76", "between 64 and 76" in do(A, "set the heater to 78")["answer"])
A, ha, big = app(state="off")
r = do(A, "set the heater to 72")
check("off: setting it would start it, so the phone is asked", r.get("approval_sent") and not ha.calls and A.phone_requests[0]["value"] == 72, r)
check("... a spoken yes isn't enough", not do(A, "yes").get("done") and not ha.calls)
asyncio.run(A.home.act(EID, "temperature", 72, "test", approved=True))
check("... approved: heating at that temperature", ha.calls == [("climate", "set_temperature", {"entity_id": EID, "temperature": 72.0, "hvac_mode": "heat"})], ha.calls)

A, ha, big = app(on=False)
r = do(A, "set the heater to 72")
check("the option off: it can't", not ha.calls and "can't set temperatures" in r["answer"], r)
for action, value in (("temperature", 90), ("on", None), ("temperature", None), ("temperature", float("nan"))):
    A, ha, big = app()
    try:
        asyncio.run(A.home.act(EID, action, value, "test", confirm=True, approved=True))
        check(f"act() refuses {action} {value}", False)
    except (ValueError, PermissionError):
        check(f"act() refuses {action} {value}, whatever was approved", not ha.calls)
A, ha, big = app()
try:
    asyncio.run(A.home.act(EID, "temperature", 70, "test"))
    check("act() needs the yes", False)
except approval.ApprovalNeeded as e:
    check("act() needs the yes", e.level == "confirm")
A, ha, big = app()
A.home.access.set(EID, "read")
try:
    asyncio.run(A.home.act(EID, "temperature", 70, "test", confirm=True))
    check("a heater set to read-only stays put", False)
except PermissionError:
    check("a heater set to read-only stays put", not ha.calls)
check("the models that plan never see it", EID not in [c["entity_id"] for c in A.home.controllable()])
A, ha, big = app()
do(A, "turn off everything")
do(A, "yes")
check("'turn off everything' leaves it alone", not any(c[2].get("entity_id") == EID for c in ha.calls), ha.calls)
A, ha, big = app()
r = do(A, "set the heater to 72", source="other:alexa")
check("another assistant's speaker can't", not ha.calls and not r.get("confirm_needed"), r)
check("undo puts the old temperature back", conversation.inverse({"entity_id": EID, "prior": "heat", "action": "temperature", "prior_attrs": {"temperature": 68}}) == ("temperature", 68)
      and conversation.inverse({"entity_id": EID, "prior": "off", "action": "temperature", "prior_attrs": {"temperature": 68}}) == ("off", None))
A, ha, big = app()
for t, want in (("heat to 70", True), ("make it 72 degrees in here", True), ("the heater is on", False), ("is it 70 degrees in here", False)):
    check(f"voice: {t!r} is {'' if want else 'not '}a command", V.names_a_command(A, t) == want)
print(f"{len(FAILS)} failed" if FAILS else "all passed")
sys.exit(1 if FAILS else 0)
