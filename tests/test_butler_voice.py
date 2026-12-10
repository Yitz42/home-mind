"""The butler speaks in the answer itself: the answering model is told to answer first in Jeeves's manner and add
at most one sentence that saves a step; with the persona off, the plain one-sentence instruction stays. Exits 1 on
a failure."""
import asyncio
import os
import sys
import tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import mind as M  # noqa: E402
from homemind.persona import Persona  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(got)[:300]}"))
    if not ok:
        FAILS.append(name)


class Fake:
    type, cfg = "fake", {}

    def __init__(self):
        self.sent = []

    async def chat(self, system, messages, max_tokens=800, temperature=0.2, **k):
        self.sent.append(system)
        return {"text": "The drill is in the garage, on the top shelf.", "ms": 1, "tokens": 0}


class Models:
    def __init__(self, **ms):
        self.models = ms

    def get(self, n):
        return self.models[n]


async def main():
    check("the one-sentence rule is in the answer prompt (it's what gets replaced)", M.ONE_SENTENCE in M.ANSWER_SYSTEM)
    f = Fake()
    m = M.Mind(tempfile.mkdtemp(), Models(f=f))
    m.store.remember(text="The drill is in the garage on the top shelf.", kind="fact")

    await m.ask("where's the drill?", "f", fallback=False)
    plain = f.sent[-1]
    check("no persona: the plain instruction", M.ONE_SENTENCE in plain and "butler" not in plain, plain)

    p = Persona(m.store)
    m.PERSONA = p
    await m.ask("where's the drill?", "f", fallback=False)
    s = f.sent[-1]
    check("persona on: speaks as Jeeves", "Speak as Jeeves" in s, s)
    check("... answer first, one useful extra at most", "Give the answer first" in s and "ONE short sentence" in s, s)
    check("... no padding or offers of help", "let me know" in s and "offer further help" in s, s)
    check("... a full sentence, not a bare value, still exact", M.BUTLER_SENTENCE in s and M.ONE_SENTENCE not in s, s)
    check("... never jokes on health or safety", "never on health, safety or bad news" in s, s)

    p.set({"name": "Alfred", "wit": "off"})
    await m.ask("where's the drill?", "f", fallback=False)
    s = f.sent[-1]
    check("a renamed butler, wit off: no remark allowed", "Speak as Alfred" in s and "remark" not in s, s)

    r = await m.ask("where's the drill?", "f", fallback=False)
    check("a voiced answer is marked so", r.get("voiced") is True, r)
    p.set({"wit": "normal"})
    c, _ = p.style("Logged: 8 hours of sleep last night.", "pleased", key="x")
    check("(unvoiced, the rules still add the closer)", c != "Logged: 8 hours of sleep last night.", c)
    a, _ = p.style("Logged: 8 hours of sleep last night.", "pleased", key="x", voiced=True)
    check("no rule closer on top of the model's own remark", a.endswith("last night."), a)
    b, _ = p.style("Logged: squat 3x5 at 225 lb, a new best.", "proud", key="x", voiced=True)
    check("... but congratulations on a new best still come", "congratulations" in b.lower(), b)

    p.set({"name": "Jeeves", "wit": "normal"})
    await m.ask("where's the drill?", "f", fallback=False)
    s = f.sent[-1]
    check("the answering model sees hand-written examples", "Q: where's the drill?" in s and "bits are in the drawer" in s, s)
    check("... told their facts are invented", "facts are invented" in s, s)

    from homemind.persona import check as fact_check

    class Styler:
        type, cfg = "fake", {}

        def __init__(self, reply):
            self.reply, self.temp, self.system = reply, None, ""

        async def chat(self, system, messages, max_tokens=800, temperature=0.2, **k):
            self.temp, self.system = temperature, system
            return {"text": self.reply, "ms": 1}
    st = Styler("In the garage, on the top shelf, where it always is.")
    out = await p.style_model(st, "The drill is in the garage on the top shelf.", "neutral")
    check("the style step rewords at a looser temperature", st.temp == p.STYLE_TEMP and st.temp >= 0.6, st.temp)
    check("... from hand-written rewrites, not the rules", "A new best, and well earned." in st.system, st.system[-400:])
    check("... and its rewrite is used", out == "In the garage, on the top shelf, where it always is.", out)
    bad = Styler("In the garage, top shelf, since 3 PM.")
    check("a rewrite that adds a number is refused",
          await p.style_model(bad, "The drill is in the garage on the top shelf.", "neutral") is None)
    check("(the check names it)", "added" in fact_check("Out at 9.", "Out at 9, back by 5.", strict=True)[1])
    check("(rules still may: not strict)", fact_check("Out at 9.", "Out at 9, back by 5.")[0])

    # live tests, 0.75.6: the style model padded and guessed feelings
    from homemind.persona import strip_filler
    check("a pleasantry closer is dropped", strip_filler("The capital is Canberra. I trust this information is useful.")
          == "The capital is Canberra.")
    check("... but not a sentence with a fact in it", strip_filler("It's at 1 PM. Hope this helps, it moved to 3 PM.")
          .endswith("3 PM."))
    pad = Styler("Your final is tomorrow at 1:00 PM. I trust you are prepared for this occasion.")
    check("a rewrite with 'I trust' is refused",
          await p.style_model(pad, "Your final is tomorrow at 1:00 PM.", "neutral") is None)
    guess = Styler("No class today. I am sorry to hear of the scheduling oversight.")
    check("a rewrite guessing at feelings is refused", await p.style_model(guess, "No class today.", "neutral") is None)
    mood = Styler("No class today.")
    await p.style_model(mood, "You don't have a class today.", "sympathetic")
    check("a rough day isn't passed to the style model as the answer's emotion",
          mood.system and "[sympathetic]" not in mood.system.split("Examples:")[0] and
          "[sympathetic]" not in str(mood.temp), mood.system[:200])
    r = await m.ask("where's the drill?", "f", fallback=False)
    s2 = f.sent[-1]
    check("the answer prompt asks for contractions, names not addresses, nothing twice",
          "contractions" in s2 and "street address" in s2 and "twice" in s2, s2)

    from homemind.pantry import format_plan
    plan = {"meals": [{"name": "Chicken Skillet", "uses": ["chicken"], "missing": ["missing"], "why": "Uses up the chicken first",
                       "steps": "Brown it."}, {"name": "Tuna Bowl", "missing": ["None"]}]}
    t = format_plan(plan)
    check("dinner ideas: no 'Need: missing'", "Need:" not in t, t)
    check("... and the butler's pick first", t.startswith("I'd suggest the Chicken Skillet: uses up the chicken first."), t)

    from homemind.persona import pick_emotion
    check("a rough day: no sympathy on trivia",
          pick_emotion({"answer": "The capital of Australia is Canberra."}, "what's the capital of Australia?", tired=True) != "sympathetic")
    check("... but on their own day", pick_emotion({"answer": "Your final is at 1 PM."}, "when's my final?", tired=True)
          == "sympathetic")

    # the watch, 0.75.9: the model said its instruction out loud
    for said, want in [
        ("The Empire State Building is 1,454 feet tall, according to Wikipedia. The next relevant fact you might need "
         "is that it was the world's tallest building until 1970.",
         "The Empire State Building is 1,454 feet tall, according to Wikipedia. It was the world's tallest building until 1970."),
        ("Thursday night. It's worth noting that recycling goes too.", "Thursday night. Recycling goes too."),
        ("A useful detail: the bits are in the drawer.", "The bits are in the drawer."),
        ("Next step is printing.", "Next step is printing."),
        ("The fact is that I don't know.", "The fact is that I don't know.")]:
        check(f"no announcing: {said[:40]!r}", strip_filler(said) == want, strip_filler(said))
    from homemind.persona import clean_sentence
    check("streamed: an announced sentence is just said",
          clean_sentence("The next relevant fact you might need is that it opened in 1931.") == "It opened in 1931.")
    check("streamed: a bare pleasantry is dropped", clean_sentence("I trust this is useful.") == "")
    # live, 0.75.10: the rewrite led with the extra and dropped the source
    from homemind.persona import check as fc
    plain = ("The Empire State Building is 1,453 feet tall including its pinnacle, according to Wikipedia. It is a "
             "102-story skyscraper in Manhattan.")
    check("a rewrite that drops 'according to Wikipedia' is refused", not fc(plain,
          "1,453 feet to the pinnacle. A 102-story skyscraper in Manhattan.", strict=True)[0])
    check("a rewrite that puts the extra first is refused", not fc(plain,
          "A 102-story skyscraper in Manhattan, according to Wikipedia. It stands 1,453 feet.", strict=True)[0])
    check("... the answer first, source kept: fine", fc(plain,
          "1,453 feet to the pinnacle, according to Wikipedia. A 102-story skyscraper in Manhattan.", strict=True)[0])
    check("the prompt rounds measurements, never codes, times or money", "Round a measurement" in s2 and
          "never round a code" in s2, s2)
    check("the prompt forbids announcing the extra", "never announcing it" in s2, s2)

    p.set({"enabled": False})
    await m.ask("where's the drill?", "f", fallback=False)
    s = f.sent[-1]
    check("persona off: plain again", "Speak as" not in s and M.ONE_SENTENCE in s, s)


asyncio.run(main())
if FAILS:
    print(f"\n{len(FAILS)} failed")
    sys.exit(1)
print("\nall butler voice checks passed")
