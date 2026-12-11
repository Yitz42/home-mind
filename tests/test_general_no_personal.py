"""A general-knowledge question gets none of the person's own context, and banter isn't looked up (0.75.15).

From the watch: "Is the world perfectly round?" -> "The Earth has a rounded shape, according to Wikipedia. You have an
ENME 412 Final tomorrow at 1:00 PM." Told to leave the calendar out, the small model used it as its "one extra".
And "how much wood could a woodchuck chuck..." got a Wikipedia figure for marmots. Exits 1 on a failure."""
import asyncio
import os
import sys
import tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import mind as M  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(got)[:400]}"))
    if not ok:
        FAILS.append(name)


class Fake:
    type, cfg = "fake", {}

    def __init__(self):
        self.sent = []

    async def chat(self, system, messages, max_tokens=800, temperature=0.2, **k):
        self.sent.append((system, messages))
        return {"text": "Not quite: it bulges at the equator.", "ms": 1, "tokens": 0}


class Models:
    def __init__(self, **ms):
        self.models = ms

    def get(self, n):
        return self.models[n]


def page(sent):
    system, messages = sent
    return system + "\n" + "\n".join(str(x.get("content", "")) for x in messages)


async def main():
    ctx = ("SITUATION (right now):\n- It's 11:10 PM\n- Next: ENME 412 Final tomorrow at 1:00 PM\n\n"
           "NOW (current, expires on its own):\n- Yitz is home\n\n"
           "ABOUT YOU AND THE HOUSE (always shown):\n- Studies mechanical engineering\n\n"
           "CALENDAR (from your calendars, synced hourly):\nTomorrow:\n- ENME 412 Final 1:00 PM\n\n"
           "TASKS (from TickTick, synced every 15 minutes; open tasks only, overdue first):\n- Study\n\n"
           "GENERAL QUESTION: the notes below are about other things; leave them out of the answer.\n\n"
           "REFERENCE (offline Wikipedia):\n- Earth is an oblate spheroid.")
    out = M.drop_personal(ctx)
    for tag in ("SITUATION", "NOW (", "ABOUT YOU", "CALENDAR", "TASKS", "ENME"):
        check(f"drop_personal removes {tag}", tag not in out, out)
    check("... and keeps the reference and the notes' caution", "oblate spheroid" in out and "GENERAL QUESTION" in out, out)
    check("... empty stays empty", M.drop_personal("") == "" and M.drop_personal(None) is None)

    for q in ("How much wood could a woodchuck chuck if a woodchuck could chuck wood?", "tell me a joke",
              "Knock knock", "Why did the chicken cross the road?", "What is the airspeed velocity of an unladen swallow?",
              "haha you're funny"):
        check(f"banter: {q!r}", M.banter(q))
    for q in ("Is the world perfectly round?", "how tall is the Empire State Building?", "when is my final?",
              "where's the drill?", "what's on my calendar tomorrow?"):
        check(f"not banter: {q!r}", not M.banter(q))

    # end to end: the situation block an answer normally gets doesn't reach the model on a general question
    f = Fake()
    m = M.Mind(tempfile.mkdtemp(), Models(f=f))
    m.store.remember(text="Check-in: fog 3/5, energy OK", kind="fact")
    m.situation = lambda viewer=None: "SITUATION (right now):\n- Next: ENME 412 Final tomorrow at 1:00 PM"
    await m.ask("Is the world perfectly round?", "f", fallback=False)
    pg = page(f.sent[-1])
    check("general question: no situation or exam in what the model reads", "ENME" not in pg and "SITUATION" not in pg,
          pg[-800:])
    await m.ask("what's next on my schedule?", "f", fallback=False)
    pg = page(f.sent[-1])
    check("a question about their own day still gets the situation", "ENME 412 Final" in pg, pg[-800:])
    await m.ask("How much wood could a woodchuck chuck if a woodchuck could chuck wood?", "f", fallback=False)
    s, _ = f.sent[-1]
    check("banter: told to reply in kind", "PLAYFUL" in s and "witty" in s, s[-600:])
    check("... without the person's plans", "ENME" not in page(f.sent[-1]), page(f.sent[-1])[-600:])

    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
