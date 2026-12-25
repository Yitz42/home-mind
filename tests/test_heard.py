"""What reaches Home Mind when speech-to-text loses part of a command: the device's name ("Turn off."), the verb ("then on
desk"), or everything (the watch's own record of a try, heardlog.py). Invented house only.

  python tests/test_heard.py
"""
import asyncio
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_real_exit, sys.exit = sys.exit, lambda *_a: None
import test_house_words as H  # noqa: E402
sys.exit = _real_exit
from homemind import hearing, main as M, voice as V  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


class Log:
    """The decision log, as far as "what was probably meant" reads it."""
    def __init__(self, rows=()):
        self.rows = [dict({"ts": time.time() - 86400 * i, "source": "assist", "status": "done"}, **r) for i, r in enumerate(rows, 1)]

    def recent(self, limit=50, entity_id=None, since=None, status=None):
        return [r for r in self.rows if (not since or r["ts"] >= since) and (not entity_id or r["entity_id"] == entity_id)][:limit]

    def __getattr__(self, n):
        raise AttributeError(n)


def app(rows=(), kettle="on"):
    A, ha, big = H.app()
    if hasattr(M.App, "_meant_on"):
        A._meant_on = M.App._meant_on.__get__(A)
    A.home.catalog["switch.kettle"]["state"] = kettle
    A.decisions = None
    A._log = Log(rows)
    return A, ha, big


def do(A, text, cid="c"):
    """A turn as do() has it, with the log only where _before_model reads it (the fakes don't write one)."""
    real = A._before_model
    f = M.App._before_model

    def with_log(t, conversation_id=None):
        A.decisions = A._log
        try:
            return f(A, t, conversation_id)
        finally:
            A.decisions = None
    A._before_model = with_log
    try:
        return asyncio.run(A.do(text, conversation_id=cid))
    finally:
        A._before_model = real


# ---- "Turn off." ---------------------------------------------------------------------------------------------------
for t, want in (("Turn off.", "turn off"), ("turn on", "turn on"), ("Turn off this.", "turn off"), ("turn off, please", "turn off"),
                ("Turn off the", "turn off"), ("turn it off", "turn off"), ("turn off the kettle", None), ("turn", None), ("off", None),
                ("turn off notifications", None), ("turn on this lamp", None)):
    check(f"cut: {t!r} -> {want}", hearing.cut(t) == want, hearing.cut(t))
A, ha, big = app()
r = do(A, "Turn off.")
check("a command that lost its device is asked about at once, without a model", r.get("answer") == "Turn off what?" and not big.asked and
      not ha.calls and r.get("open_question"), r)
r = do(A, "the kettle")
check("... and the name alone finishes it", ha.calls == [("switch", "turn_off", {"entity_id": "switch.kettle"})], (r, ha.calls))
A, ha, big = app()
do(A, "Turn off.")
r = do(A, "yes")
check("... a yes to that does nothing", not ha.calls and "name" in r["answer"], r)
A, ha, big = app()
do(A, "Turn off.")
r = do(A, "no")
check("... nor does a no", not ha.calls and "didn't" in r["answer"], r)
A, ha, big = app()
do(A, "Turn off.")
do(A, "turn on the kettle")
check("... and a whole new command is that command", ha.calls == [("switch", "turn_on", {"entity_id": "switch.kettle"})], ha.calls)
A, ha, big = app()
do(A, "Turn off.")
A._pending["c"]["t"] -= 120
asyncio.run(A.pending_reply("c", "the kettle"))
check("... two minutes later a name on its own does nothing", not ha.calls, ha.calls)

KETTLE = {"entity_id": "switch.kettle", "action": "off"}
A, ha, big = app([KETTLE] * 4 + [{"entity_id": "light.porch", "action": "off"}])
r = do(A, "Turn off.")
check("what is nearly always meant is offered, not done", "Kettle" in r["answer"] and r.get("confirm_needed") and not ha.calls, r)
do(A, "yes")
check("... a yes does it", ha.calls == [("switch", "turn_off", {"entity_id": "switch.kettle"})], ha.calls)
A, ha, big = app([KETTLE] * 4)
do(A, "Turn off.")
do(A, "the porch light")
check("... another name does that one", ha.calls == [("light", "turn_off", {"entity_id": "light.porch"})], ha.calls)
A, ha, big = app([KETTLE] * 4, kettle="off")
check("a device that is off already isn't offered", do(A, "Turn off.")["answer"] == "Turn off what?")
A, ha, big = app([KETTLE] * 2 + [{"entity_id": "light.porch", "action": "off"}] * 2)
check("no clear favourite: no guess", do(A, "Turn off.")["answer"] == "Turn off what?")
A, ha, big = app([dict(KETTLE, source="panel")] * 6)
check("taps in the panel aren't what is usually said", do(A, "Turn off.")["answer"] == "Turn off what?")
A, ha, big = app([{"entity_id": "lock.front_door", "action": "on"}] * 6)
check("a lock is never offered", do(A, "Turn on.")["answer"] == "Turn on what?")
A, ha, big = app([{"entity_id": "switch.kettle", "action": "on", "conversation_id": "c", "ts": time.time() - 40},
                  {"entity_id": "light.porch", "action": "off"}, {"entity_id": "light.porch", "action": "off"}, {"entity_id": "light.porch", "action": "off"}])
check('"turn it off" right after turning something on means that', "Kettle" in do(A, "turn it off")["answer"])

# ---- "on" heard as "off" -------------------------------------------------------------------------------------------
def say(A, text, cid="c"):
    return asyncio.run(A.do(text, conversation_id=cid, source="assist"))


A, ha, big = app(kettle="off")
r = say(A, "Turn off kettle.")
check('"off" to something off already: was it "on"?', "already off" in r["answer"] and "mean on" in r["answer"] and r.get("confirm_needed"), r)
check("... the off is still sent, in case the house is wrong about it", ha.calls == [("switch", "turn_off", {"entity_id": "switch.kettle"})], ha.calls)
say(A, "yes")
check("... a yes turns it on", ha.calls[-1] == ("switch", "turn_on", {"entity_id": "switch.kettle"}) and len(ha.calls) == 2, ha.calls)
A, ha, big = app(kettle="off")
say(A, "Turn off kettle.")
say(A, "no")
check("... a no doesn't", len(ha.calls) == 1, ha.calls)
A, ha, big = app(kettle="on")
r = say(A, "Turn off kettle.")
check("something that was on just goes off", "already" not in str(r.get("answer")) and not r.get("confirm_needed"), r)
A, ha, big = app(kettle="off")
check("not asked of a tap or an automation", not asyncio.run(A.do("turn off kettle", conversation_id="c", source="panel_talk")).get("confirm_needed"))
A, ha, big = app(kettle="off")
r = asyncio.run(A.do("turn off all the kettles", conversation_id="c", source="assist"))
check('"all" means just that', not r.get("confirm_needed"), r)
A, ha, big = app([{"entity_id": "switch.kettle", "action": "off"}] * 4 + [{"entity_id": "switch.kettle", "action": "on"}] * 4, kettle="off")
r = do(A, "Turn off.")
check('a bare "Turn off." with the usual one off already: "did you mean on?"', "already off" in r["answer"] and r.get("confirm_needed") and not ha.calls, r)
do(A, "the porch light")
check("... and another name still turns that one off", ha.calls == [("light", "turn_off", {"entity_id": "light.porch"})], ha.calls)

# ---- the verb misheard ---------------------------------------------------------------------------------------------
for t in ("then on kettle", "curn on the kettle.", "and on the kettle", "to torn on kettle"):
    A, ha, big = app(kettle="off")
    check(f"{t!r} is a command", V.names_a_command(A, t))
    r = do(A, t)
    check("... that is asked about", "turn on the Kettle" in r.get("answer", "") and not ha.calls and not big.asked, r)
    do(A, "yes")
    check("... and done on a yes", ha.calls == [("switch", "turn_on", {"entity_id": "switch.kettle"})], ha.calls)
for t in ("my keys are on the kettle", "I left it on the kettle", "keys on the kettle", "the lid goes on the kettle", "what's on the kettle",
          "remember the receipt is on the kettle", "then on Tuesday", "how do I turn on the kettle", "leave on the kettle",
          "I turned on the kettle", "turned on the kettle", "I turn on the kettle"):
    A, ha, big = app()
    check(f"{t!r} isn't", not hearing.garbled(t, A.home.catalog, A.home.allowed))
A, ha, big = app()
do(A, "Turn off, kettle.")
check("a breath after the verb doesn't lose the device", ha.calls == [("switch", "turn_off", {"entity_id": "switch.kettle"})] or
      "Kettle" in str(A.__dict__.get("_pending")), ha.calls)

# ---- the record of each try ----------------------------------------------------------------------------------------
from homemind import heardlog  # noqa: E402
st = Store(os.path.join(tempfile.mkdtemp(), "m.db"))
ok = heardlog.add(st, {"result": "ok", "secs": 1.9, "loud": -31.2, "ms": 900, "text": "turn off the kettle"})
check("a try is kept, without what was said", ok and "kettle" not in str(st.kv_get(heardlog.KV)), st.kv_get(heardlog.KV))
for bad in (None, "ok", {}, {"result": "drop table"}, {"result": ["ok"]}):
    try:
        check(f"{bad!r} isn't a try", not heardlog.add(st, bad))
    except TypeError as e:
        check(f"{bad!r} isn't a try", False, e)
heardlog.add(st, {"result": "ok", "first": "blank", "second": True, "loud": -52, "secs": "nan", "ms": 1e99})
heardlog.add(st, {"result": "blank", "loud": -55})
s = heardlog.summary(st)
check("counted: tries, what the second engine saved, how loud", (s["tries"], s["first_engine_failed"], s["saved_by_second"]) == (3, 2, 1) and
      s["loudness_when_ok"] == -31.2 and s["loudness_when_not"] < -50, s)
check("nonsense numbers are left out or capped", "secs" not in s["recent"][1] and s["recent"][1]["ms"] == 120000, s["recent"])
for i in range(heardlog.KEEP + 20):
    heardlog.add(st, {"result": "ok"})
check("it doesn't grow forever", len(st.kv_get(heardlog.KV)) == heardlog.KEEP)

# ---- the voice test
W, C = "stt.whisper", "stt.cloud"
def row(n, **k):
    return {"n": n, "say": "Turn on desk", "got": {W: {"asis": "Turn on desk.", "louder": "Turn on desk."}, C: {"asis": "", "louder": None}}, "ms": {W: 900}, "loud": -33, **k}
check("a sentence of a test is kept, blank and failed told apart", heardlog.add_test(st, {"test": "a", "row": row(1)}) and
      st.kv_get(heardlog.TEST_KV)[0]["rows"][0]["got"][C] == {"asis": "", "louder": None}, st.kv_get(heardlog.TEST_KV))
heardlog.add_test(st, {"test": "a", "row": row(1, loud=-20)})
check("the same sentence twice is one", [r["loud"] for r in st.kv_get(heardlog.TEST_KV)[0]["rows"]] == [-20])
for bad in (None, {}, {"test": "a"}, {"test": "a", "row": "x"}, {"row": row(1)}, {"test": "a", "row": {"n": 1, "say": 3, "got": {}}}, {"test": "a", "row": {"say": "x", "got": []}}):
    check(f"not a test: {str(bad)[:50]}", not heardlog.add_test(st, bad))
heardlog.add_test(st, {"test": "b", "row": row(1, say="x" * 9000, got={f"e{i}": {"asis": "y" * 9000} for i in range(50)}, ms="no")})
check("an oversized one is cut down", len(str(st.kv_get(heardlog.TEST_KV)[1])) < 1500, len(str(st.kv_get(heardlog.TEST_KV)[1])))
for i in range(9):
    heardlog.add_test(st, {"test": f"t{i}", "row": row(1)})
check("the last five are kept", [t["id"] for t in st.kv_get(heardlog.TEST_KV)] == ["t4", "t5", "t6", "t7", "t8"])

print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
