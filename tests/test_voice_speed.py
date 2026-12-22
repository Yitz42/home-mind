"""Voice answers in time (0.81): every Ollama call loads a model the same way, a load outlives the question that
started it, models that aren't loaded aren't tried with seconds to go, one time limit for the whole answer, the fallback
rate counted right, and the answer inspector kept through a restart. Exits 1 on a failure."""
import asyncio
import json
import os
import sys
import tempfile
import time
import types
os.environ.setdefault("HOME_MIND_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import main as A  # noqa: E402
from homemind import mind as M  # noqa: E402
from homemind.models import Models, Model, default_model  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(got)[:300]}"))
    if not ok:
        FAILS.append(name)


CFG = [{"name": n, "type": "ollama", "model": n + ":x", "url": "http://dell:11434", "num_ctx": 8192, "num_gpu": 99}
       for n in ("qwen4b", "bolt", "gemma4b")]


class Fake:
    """Models over a pretend Ollama: loading takes `load` s, an answer `answer` s, one model fits."""

    def __init__(self, loaded=(), load=0.3, answer=0.02):
        self.ms = Models(CFG)
        self.ms.models = {c["name"]: Model(c, None) for c in CFG}
        self.ms.preferred = ["bolt", "gemma4b", "qwen4b"]
        self.mem, self.load, self.answer, self.sent, self.fail = set(loaded), load, answer, [], set()
        for m in self.ms.models.values():
            m.owner = self.ms
            m._post = self.post
        self.ms._ollama = self.ollama

    async def ollama(self, method, url, body=None, timeout=10):
        if url.endswith("/api/ps"):
            return {"models": [{"model": x, "size": 1, "size_vram": 1} for x in self.mem]}
        self.sent.append(("load", body))
        if body["model"] not in self.mem:
            await asyncio.sleep(self.load)
            self.mem.clear()
            self.mem.add(body["model"])
        return {}

    async def post(self, url, body, headers=None):
        self.sent.append(("chat", body))
        await asyncio.sleep(self.answer)
        if body["model"] in self.fail:
            return {"message": {"content": ""}}
        return {"message": {"content": "The drill is in the garage."}, "prompt_eval_count": 5, "eval_count": 5}


def mind(f):
    m = M.Mind(tempfile.mkdtemp(), f.ms)
    m.FALLBACK, m.CODE_FROM_NOTES = ["bolt", "gemma4b", "qwen4b"], False
    m.store.remember(text="The drill is in the garage on the top shelf.")
    return m


async def main():
    # ---- one set of runner options -----------------------------------------------------------------------------------
    f = Fake(loaded=["bolt:x"])
    await f.ms.keep_loaded("bolt", "30m")
    await f.ms.get("bolt").chat("s", [{"role": "user", "content": "q"}])
    await f.ms.get("bolt").call_tool([{"role": "user", "content": "q"}], [])
    runs = [{k: v for k, v in b["options"].items() if k.startswith("num_") and k != "num_predict"} for _, b in f.sent]
    check("keep-warm, chat and tool calls load a model with the same options",
          len(runs) == 3 and all(r == {"num_ctx": 8192, "num_gpu": 99} for r in runs), runs)
    check("... and all keep it as long", [b.get("keep_alive") for _, b in f.sent] == ["30m"] * 3, f.sent)

    # ---- a load outlives the question that started it ------------------------------------------------------------------
    f = Fake(load=0.4)
    try:
        await asyncio.wait_for(f.ms.get("bolt").chat("s", [{"role": "user", "content": "q"}]), 0.1)
        check("a cold call past its limit times out", False)
    except asyncio.TimeoutError:
        check("a cold call past its limit times out", True)
    r = await asyncio.gather(*(f.ms.get("bolt").chat("s", [{"role": "user", "content": "q"}]) for _ in range(2)))
    check("the load went on, once, and the next calls used it", [k for k, _ in f.sent].count("load") == 1 and
          len(r) == 2 and f.mem == {"bolt:x"}, f.sent)
    check("a model loaded for one call gets no long keep_alive", "keep_alive" not in f.sent[0][1], f.sent[0])

    # ---- by voice, no model that isn't loaded is tried with seconds to go ------------------------------------------------
    f = Fake(loaded=["bolt:x"], load=5)
    f.fail = {"bolt:x"}
    m = mind(f)
    t0 = time.monotonic()
    r = await m.ask("where's the drill?", voice=True, deadline=1.5)
    check("bolt's empty reply doesn't load gemma over it by voice", f.mem == {"bolt:x"} and
          not any(k == "load" for k, _ in f.sent) and time.monotonic() - t0 < 1, (f.sent, r["errors"]))
    f = Fake(loaded=["gemma4b:x"], load=5)
    r = await mind(f).ask("where's the drill?", voice=True, deadline=1.5)
    check("another of the models is loaded: it answers", r["model"] == "gemma4b", r)
    f = Fake(load=1.2)
    m = mind(f)
    r = await m.ask("where's the drill?", voice=True, deadline=0.9)
    check("none loaded: the first is loaded, the note is said", r["model"] is None and "garage" in r["answer"] and
          "waking up" in r["answer"], r["answer"])
    check("... and running out of our own time doesn't mark it as down", not m._down, m._down)
    await asyncio.sleep(0.6)
    r = await m.ask("where's the drill?", voice=True, deadline=0.9)
    check("... so the next question is answered by it", r["model"] == "bolt", r.get("errors"))
    f.mem.clear()
    f.ms.__dict__.pop("_in_mem", None)
    t0 = time.monotonic()
    r = await m.ask("where's the drill?", voice=True, deadline=0.55)
    check("a load known to take longer than there is: the note is said at once", time.monotonic() - t0 < 0.3 and
          "garage" in r["answer"] and r["model"] is None, (time.monotonic() - t0, r["answer"]))
    await asyncio.sleep(1.4)
    check("... while the model loads", f.mem == {"bolt:x"}, f.mem)

    # ---- which model is "the" model --------------------------------------------------------------------------------------
    m._down = {"bolt": time.time()}
    check("the first choice stays the first choice after a failure (keep-warm)", m.first_choice() == "bolt" and
          m._chain(None)[0] == "gemma4b")
    check("private questions go to the same first model, not the first listed", m.private_locals()[0] == "bolt",
          m.private_locals())
    check("jobs that name no model use it too", default_model(f.ms, list(f.ms.models)) == "bolt" and
          default_model(None, ["a", "haiku"]) == "haiku" and default_model(None, ["a"]) == "a" and
          default_model(None, []) is None)
    f.ms.get("gemma4b").last_used = time.monotonic() - 70
    f.ms.get("bolt").last_used = f.ms.get("bolt")._kept_at = time.monotonic() - 100
    check("another model was used and is done: bring the first one back", f.ms.displaced("bolt"))
    f.ms.get("gemma4b").busy = 1
    check("... not while it's working", not f.ms.displaced("bolt"))

    # ---- the fallback rate -------------------------------------------------------------------------------------------------
    got = []
    dec = types.SimpleNamespace(count=lambda *a: None, timing=lambda k, ms, fe, model, fell: got.append(fell))
    app = types.SimpleNamespace(decisions=dec, mind=m)
    for res in ({"answer": "x", "model": "bolt"}, {"answer": "x", "model": "gemma4b"},
                {"answer": "x", "model": "bolt", "fallback": "bolt"}, {"answer": "x", "model": None}):
        A.time_ask(app, {"voice": True}, res, time.monotonic())
    A.time_ask(app, {"model": "gemma4b"}, {"answer": "x", "model": "gemma4b"}, time.monotonic())
    check("the first model answering isn't a fallback; another one is; one picked by hand isn't",
          got == [False, True, True, False, False], got)

    # ---- the answer inspector after a restart, and after "forget this" -------------------------------------------------------
    n = m.inspect_answers(limit=50)["count"]
    m2 = M.Mind(m.data_dir, f.ms)
    check("recent asks are kept through a restart", n >= 3 and m2.inspect_answers(limit=50)["count"] == n, n)
    check("... the ones no model answered as well", any(x["model"] is None and x["checks"] is not None
                                                        for x in m2.inspect_answers(limit=50)["items"]))
    from homemind.upkeep import scrub
    scrub(m2.store, [], ["garage on the top shelf"])
    m2._ask_traces = None
    check("... and go with a forgotten note", "garage on the top shelf" not in json.dumps(m2.inspect_answers(limit=50)))


asyncio.run(main())
print("FAILED" if FAILS else "all ok")
sys.exit(1 if FAILS else 0)
