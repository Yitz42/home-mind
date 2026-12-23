"""A note asked about in other words stays on the page the model reads, and a short follow-up brings the note the last
answer came from (0.87.0).

"How much did the dishwasher cost?" with the note "Paid $640 for the dishwasher at Harlow Home." shares one word with it, so
the match was low, the question was taken for general knowledge and the model never saw the note."""
import asyncio
import os
import sys
import tempfile
import time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import mind as M  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(got)[:500]}"))
    if not ok:
        FAILS.append(name)


class Fake:
    type, cfg = "fake", {}

    def __init__(self):
        self.sent, self.reply = [], "ok"

    async def chat(self, system, messages, max_tokens=800, temperature=0.2, **k):
        self.sent.append((system, messages))
        return {"text": self.reply, "ms": 1, "tokens": 0}


class Models:
    def __init__(self, **ms):
        self.models = ms

    def get(self, n):
        return self.models[n]


NOTES = ["Paid $640 for the dishwasher at Harlow Home.", "Clean the downspouts every three months.", "Odell always orders a cortado.",
         "To reset the smoke alarm, hold the reset pin for 12 seconds.", "Our electrician is Ilka from Tidewell.",
         "We switched, our electrician is now Rufus from Marlow.", "For the ski weekend: thermals, goggles and snacks.",
         "The nursery window is 33 by 57 inches.", "Lunch with a friend downtown.", "It rained most of the afternoon."]


async def main():
    f = Fake()
    m = M.Mind(tempfile.mkdtemp(), Models(f=f))
    base = time.time() - 20 * 86400
    clock = m.store.clock
    for i, t in enumerate(NOTES):
        m.store.clock = lambda i=i: base + i * 86400
        m.store.remember(text=t, kind="fact")
    m.store.clock = clock

    async def page(q, reply="ok", cid=None):
        f.sent.clear()
        f.reply = reply
        await m.ask(q, "f", fallback=False, conversation_id=cid)
        s, ms = f.sent[0] if f.sent else ("", [])
        return s, "\n".join(x["content"] for x in ms)

    for q, want in (("how much did the dishwasher cost", "$640"), ("how often do the downspouts need doing", "three months"),
                    ("what should i get for Odell at the coffee place", "cortado"),
                    ("who do we call when we need the electrician", "Rufus"),
                    ("read me what goes with the ski weekend", "goggles")):
        s, p = await page(q)
        check(f"{q!r}: the note is on the page", want in p, p)
        check("... and not called general knowledge", "GENERAL QUESTION" not in p and "GENERAL QUESTION" not in s, p)
    s, p = await page("who was our electrician before Rufus")
    check("an earlier value: the note that doesn't name the new one", "Ilka" in p, p)

    s, p = await page("how big is the hallway window")
    check("a look-alike is pointed out", 'No note here says "hallway window"' in p, p)
    for q in ("how big is the nursery window", "how much did the dishwasher cost", "how do i reset the smoke alarm"):
        s, p = await page(q)
        check(f"... and not for {q!r}", "No note here says" not in p, p)

    for q in ("how tall is the Eiffel Tower", "why does bread go stale", "what is the capital of Australia",
              "Is the world perfectly round?"):
        s, p = await page(q)
        check(f"{q!r}: nothing to look up, so nothing about passages", "REFERENCE" not in p and "REFERENCE" not in s, s + p)
        check(f"{q!r}: still general, no notes", "GENERAL QUESTION" in s and "dishwasher" not in p and "Odell" not in p, p)      # (Eiffel isn't Odell)

    await page("how do i reset the smoke alarm", "Hold the reset pin for 12 seconds.", "c1")
    s, p = await page("and which one do i hold", "The reset pin.", "c1")
    check("a follow-up with its own question word isn't put into the last question", "the which one" not in p, p)
    check("... it says what it was asked after", 'asked right after: "how do i reset the smoke alarm"' in p, p)
    check("... with no other note beside it", "cortado" not in p and "downspouts" not in p, p)
    check("... and the note the last answer came from is on the page", "hold the reset pin for 12 seconds" in p.split(M.FOLLOW_NOTE)[-1], p)
    await page("how big is the nursery window", "It's 33 by 57 inches.", "c2")
    s, p = await page("which number is the width", "33 inches.", "c2")
    check("'which number is the width': the note and the last turn are there", "33 by 57" in p and "how big is the nursery" in p, p)
    s, p = await page("how tall is the Eiffel Tower", "330 m.", "c2")
    check("a new question after it brings no old note", M.FOLLOW_NOTE not in p, p)
    s, p = await page("which number is the width", cid=None)
    check("without a conversation, nothing is brought", M.FOLLOW_NOTE not in p, p)

    fu = M.followup
    check("'and the shed?' still swaps the thing", "shed" in fu("and the shed?", "what is the code for the garage?", m.store))
    check("'and which one?' is left as it is", fu("and which one do i hold", "how do i reset the smoke alarm", m.store)
          .endswith("which one do i hold"), fu("and which one do i hold", "how do i reset the smoke alarm", m.store))

    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
