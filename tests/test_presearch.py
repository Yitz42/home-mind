"""Less work before the model (0.82): questions only this home can answer don't open Wikipedia, the reference databases or
the documents; the house's own log lines don't empty what was worked out from the notes; the passage reranker scores a
pair once and in groups. Exits 1 on a failure."""
import asyncio
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "home_mind", "rootfs", "app"))
from homemind import wikisense as W  # noqa: E402
from homemind.knowledge import STATE_Q, only_here, read_live  # noqa: E402
from homemind.mind import Mind  # noqa: E402
from homemind.rerank import CrossEncoder  # noqa: E402
import numpy as np  # noqa: E402
import tempfile  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(got)[:300]}"))
    if not ok:
        FAILS.append(name)


# ---- which questions ------------------------------------------------------------------------------------------------
for q in ("will it rain tomorrow?", "what tasks are due?", "when's the next day off?", "what food is expiring soon?",
          "when should I leave in the morning?", "what was the humidity yesterday?", "how was the bedroom last night?"):
    check(f"only this home answers: {q}", only_here(q))
for q in ("why is it so cold today?", "will it rain in Paris tomorrow?", "what is the average temperature of Mars?",
          "what happened today in 1969?", "how do I set an alarm clock?", "what class of drug is ibuprofen?",
          "is it safe to eat snow?", "what's the weather tomorrow and who was Edward VII?", "how tall is the Eiffel Tower?",
          "what is the hottest temperature ever recorded?", "what should be the humidity in a bedroom overnight?", "", None):
    check(f"may need a reference: {q}", not only_here(q))
check("the forecast, a reading and the alarm aren't in the documents either",
      all(map(read_live, ("will it rain tomorrow?", "what was the humidity yesterday?", "when's my alarm?"))))
check("... but tasks, classes and days off can be", not any(map(read_live, (
    "what tasks are due?", "what classes are on tomorrow?", "when's the next day off?"))))
check("a state, whole question only", STATE_Q.search("is Rover on the charger?") and STATE_Q.search("is the garage door still open?")
      and not STATE_Q.search("is the printer on, and when is its cleaning due?") and not STATE_Q.search("is Mars on fire because of dust?"))

# ---- nothing opened --------------------------------------------------------------------------------------------------
m = Mind(tempfile.mkdtemp(), types.SimpleNamespace(models={}, get=lambda n: None, list=lambda: []))
m.store.remember(text="The rain barrel is behind the shed.")
opened = []


class Kn:
    ranker = None

    def named_titles(self, q):
        opened.append("titles")
        return []

    def reference_lines(self, *a, **k):
        opened.append("reference")
        return ""


m.knowledge = Kn()
m.docs = types.SimpleNamespace(lines=lambda q: opened.append("documents") or "")
m.home = types.SimpleNamespace(catalog={"switch.kiln": {}}, now_lines=lambda q: "- Kiln: on" if "kiln" in q else "",
                               series_lines=lambda q: "")


def ask(q):
    opened.clear()
    asyncio.run(m.context_for(m.store, q))
    return sorted(set(opened))


check("the rain tomorrow: nothing opened", ask("will it rain tomorrow?") == [], opened)
check("one of the house's things: nothing opened", ask("is the kiln still on?") == [], opened)
check("not one of them: looked up as before", ask("is the reactor still running?") == ["documents", "reference", "titles"], opened)
check("tasks: the documents are still read", ask("what tasks are due?") == ["documents"], opened)
check("a general question: all of it", ask("how tall is the Eiffel Tower?") == ["documents", "reference", "titles"], opened)

# ---- what is kept when the house writes its log -----------------------------------------------------------------------
s, n = m.store, []
count = lambda: s.cached("t", lambda: n.append(1) or len(n), notes=True)
count()
s.remember(text="Kiln: on.", title="Kiln: on", shelf="home/devices", source="home")
count()
check("a log line leaves what was read from the notes", len(n) == 1, n)
r = s.remember(text="Osric is my friend.", shelf="people")
count()
s.revise(r["id"], body="Osric is my neighbor.")
count()
s.set_status(r["id"], "archived")
count()
check("a note filed, edited or archived doesn't", len(n) == 4, n)
s.db.execute("UPDATE items SET source='home' WHERE id=?", (r["id"],))
count()
check("nor a note turned into a log line", len(n) == 5, n)

# ---- the reranker ----------------------------------------------------------------------------------------------------
ce = CrossEncoder(os.path.join(HERE, "data", "rerank", "model"))
ps = [("salmon egg " * k).strip() for k in (1, 9, 3, 1, 25, 4, 2, 14)]
runs, run = [], ce._run_batch
ce._run_batch = lambda pairs: runs.append(len(pairs)) or run(pairs)
got = ce.scores("salmon", ps)
alone = [run([ce.pair("salmon", p)])[0] for p in ps]
check("in groups: the same scores as one by one, in the passages' order",
      all(abs(a - b) < 1e-4 for a, b in zip(got, alone)), (got, alone))
check("the same passage twice is scored once", sum(runs) == len(set(ps)), runs)
runs.clear()
check("asked again: the same numbers, nothing computed", ce.scores("salmon", ps) == got and not runs, runs)
x = np.linspace(-9, 9, 100001, dtype=np.float32)
z = x * W._SQRT1_2
a = np.abs(z)
t = W._ONE / (W._ONE + W._GELU_P * a)
y = W._ONE - (((((W._GELU_A5 * t + W._GELU_A4) * t + W._GELU_A3) * t + W._GELU_A2) * t + W._GELU_A1) * t) * np.exp(-a * a)
check("gelu in blocks is the same to the last bit", np.array_equal(W._gelu(x), W._HALF * x * (W._ONE + np.sign(z) * y)))
check("BLAS runs one thread unless told otherwise", os.environ.get("OPENBLAS_NUM_THREADS"))

print("FAILED: " + ", ".join(FAILS) if FAILS else "PRESEARCH OK")
sys.exit(1 if FAILS else 0)
