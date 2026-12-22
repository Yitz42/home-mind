#!/usr/bin/env python3
"""A fake Ollama server with real-world scheduling behaviour, and Home Mind's real App/Mind/Models run against it.

    python latency_sim.py [--repo DIR] [--only a,b] [--pp 1000] [--gen 40] [--load 11.2] [--json OUT]

What the fake server models (ASSUMPTIONS marked *; * = from reading Ollama's source in the past, not from its docs):
  - VRAM holds VRAM_GB; a model that doesn't fit waits for the loaded ones to be idle, then pushes them out
  - a load costs --load seconds for a 4 GB model, in proportion to size for others (live log: bolt 11,243 ms)
  - a request whose runner options (num_ctx, num_gpu, ...) differ from the loaded runner's reloads it *
    A request that names no num_ctx gets the server default (4096, documented)
  - an empty /api/generate loads the model and returns (documented)
  - keep_alive per request, else 5 min (documented); expiry follows a clock the scenarios can move forward
  - one request at a time per model (OLLAMA_NUM_PARALLEL=1, documented default)
  - one prompt cache per model: only the tokens after the common prefix with the previous prompt are evaluated *
  - a client that disconnects while ITS request is loading the model aborts the load * (--no-abort turns this off)
Times are real seconds: the app's own deadlines are what is being tested. Speeds are parameters, NOT measurements of
the RTX A2000; use the comparison between two copies of the code, not the absolute numbers.
"""
import argparse
import asyncio
import json
import logging
import os
import re
import sys
import tempfile
import time

ap = argparse.ArgumentParser()
ap.add_argument("--repo", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
ap.add_argument("--only", default="")
ap.add_argument("--pp", type=float, default=1000.0, help="prompt tokens evaluated per second")
ap.add_argument("--gen", type=float, default=40.0, help="tokens written per second")
ap.add_argument("--load", type=float, default=11.2, help="seconds to load bolt")
ap.add_argument("--no-abort", action="store_true", help="a load goes on when its client disconnects")
ap.add_argument("--json", default="")
ap.add_argument("-v", action="store_true")
args = ap.parse_args() if __name__ == "__main__" else ap.parse_args([])

from aiohttp import web  # noqa: E402

VRAM_GB = 7.4
SIZES = {"bolt": 4.2, "gemma4:e4b": 5.4, "qwen3.5:4b": 3.6, "qwen3.5:9b": 6.6}
RUNNER_KEYS = ("num_ctx", "num_gpu", "num_batch", "num_thread", "main_gpu", "use_mmap")
TOK = re.compile(r"\w{1,6}|[^\w\s]")


def toks(messages):
    return TOK.findall("\n".join(f"<{m['role']}> {m['content']}" for m in messages))


class FakeOllama:
    def __init__(self, pp, gen, load, abort=True, default_ctx=4096):
        self.pp, self.gen, self.load_s, self.abort, self.default_ctx = pp, gen, load, abort, default_ctx
        self.loaded = {}                 # model -> {"key", "until", "cache", "lock", "users"}
        self.sched = asyncio.Lock()
        self.shift = 0.0
        self.log = []                    # what happened, for the report
        self.reply = lambda model, messages, body: "OK."
        self.t0 = time.monotonic()

    def now(self):
        return time.monotonic() + self.shift

    def ev(self, kind, **k):
        self.log.append(dict(t=round(self.now() - self.t0, 2), kind=kind, **k))
        if args.v:
            print("     ollama", self.log[-1])

    def expire(self):
        for m, r in list(self.loaded.items()):
            if r["until"] <= self.now() and not r["users"]:
                self.loaded.pop(m)
                self.ev("expired", model=m)

    def keep(self, body):
        ka = body.get("keep_alive")
        if ka is None:
            return 300.0
        if isinstance(ka, (int, float)):
            return 1e9 if ka < 0 else float(ka)
        m = re.fullmatch(r"(-?\d+)([smh])", ka)
        return float(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]

    async def runner(self, model, body):
        opts = body.get("options") or {}
        key = tuple(opts.get(k, self.default_ctx if k == "num_ctx" else None) for k in RUNNER_KEYS)
        async with self.sched:
            self.expire()
            r = self.loaded.get(model)
            if r and r["key"] != key:
                while r["users"]:
                    await asyncio.sleep(0.02)
                self.loaded.pop(model, None)
                self.ev("reload", model=model, was_ctx=r["key"][0], ctx=key[0])
                r = None
            if r is None:
                need = SIZES.get(model, 4.0)
                while self.loaded and sum(SIZES.get(m, 4.0) for m in self.loaded) + need > VRAM_GB:
                    idle = [m for m, x in self.loaded.items() if not x["users"]]
                    if not idle:
                        await asyncio.sleep(0.02)
                        continue
                    self.loaded.pop(idle[0])
                    self.ev("evicted", model=idle[0], by=model)
                secs = self.load_s * need / SIZES["bolt"]
                self.ev("load", model=model, ctx=key[0], s=round(secs, 1))
                job = asyncio.ensure_future(asyncio.sleep(secs))
                try:
                    await asyncio.shield(job)
                except asyncio.CancelledError:
                    if self.abort:
                        job.cancel()
                        self.ev("load aborted (client left)", model=model)
                        raise
                    await job
                    self.loaded[model] = {"key": key, "until": self.now() + 300, "cache": [], "lock": asyncio.Lock(),
                                          "users": 0}
                    raise
                r = self.loaded[model] = {"key": key, "until": 0, "cache": [], "lock": asyncio.Lock(), "users": 0}
            r["users"] += 1
            return r

    async def ps(self, _q):
        self.expire()
        return web.json_response({"models": [{"model": m, "name": m, "size": int(SIZES.get(m, 4) * 1e9),
                                              "size_vram": int(SIZES.get(m, 4) * 1e9), "context_length": r["key"][0],
                                              "expires_at": "x"} for m, r in self.loaded.items()]})

    async def generate(self, q):
        body = await q.json()
        if body.get("keep_alive") == 0:
            self.loaded.pop(body["model"], None)
            return web.json_response({"done": True})
        r = await self.runner(body["model"], body)
        r["users"] -= 1
        r["until"] = self.now() + self.keep(body)
        return web.json_response({"done": True, "done_reason": "load"})

    async def chat(self, q):
        body = await q.json()
        model, msgs = body["model"], body["messages"]
        t0 = time.monotonic()
        r = await self.runner(model, body)
        try:
            async with r["lock"]:
                t = toks(msgs)
                common = 0
                for a, b in zip(t, r["cache"]):
                    if a != b:
                        break
                    common += 1
                fresh = max(1, len(t) - common)
                r["cache"] = t
                await asyncio.sleep(fresh / self.pp)
                text = self.reply(model, msgs, body)
                out = TOK.findall(text)
                done = {"model": model, "done": True, "prompt_eval_count": len(t), "eval_count": len(out)}
                if body.get("stream"):
                    resp = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
                    await resp.prepare(q)
                    for w in re.findall(r"\S+\s*", text):
                        await asyncio.sleep(max(1, len(TOK.findall(w))) / self.gen)
                        await resp.write((json.dumps({"message": {"content": w}, "done": False}) + "\n").encode())
                    await resp.write((json.dumps(dict(done, message={"content": ""})) + "\n").encode())
                    await resp.write_eof()
                else:
                    await asyncio.sleep(len(out) / self.gen)
                    resp = web.json_response(dict(done, message={"role": "assistant", "content": text}))
                self.ev("answered", model=model, tin=len(t), cached=common, tout=len(out),
                        ms=int((time.monotonic() - t0) * 1000), sys=msgs[0]["content"][:40])
                return resp
        except asyncio.CancelledError:
            self.ev("call cancelled", model=model, ms=int((time.monotonic() - t0) * 1000))
            raise
        finally:
            r["users"] -= 1
            r["until"] = self.now() + self.keep(body)

    async def start(self):
        app = web.Application()
        app.router.add_get("/api/ps", self.ps)
        app.router.add_get("/api/tags", self.ps)
        app.router.add_post("/api/generate", self.generate)
        app.router.add_post("/api/chat", self.chat)
        self.run = web.AppRunner(app, handler_cancellation=True, access_log=None)
        await self.run.setup()
        site = web.TCPSite(self.run, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def stop(self):
        await self.run.cleanup()


NOTES = ["The drill is in the garage on the top shelf.", "The bins go out on Tuesday evening.",
         "The furnace filter size is 16x25x1.", "The spare key is under the blue planter.",
         "The dentist is Dr. Weiss on Pratt Street.", "The router is a TP-Link Archer in the hall closet.",
         "The lawn mower takes SAE 30 oil.", "Trash bags are in the pantry on the bottom shelf.",
         "The library books are due on January 4.", "The paint colour in the den is Quiet Moments.",
         "The snow shovel hangs in the shed.", "The passport is in the desk's top drawer."]
FILLER = [f"{a} {b} note {i}: the {c} was checked and is fine, next look in {i % 9 + 1} months."
          for i, (a, b, c) in enumerate((a, b, c) for a in ("Kitchen", "Hall", "Garage", "Den", "Attic")
                                        for b in ("window", "outlet", "smoke alarm", "shelf")
                                        for c in ("seal", "wiring", "battery", "bracket", "hinge"))]
QUESTIONS = ["where's the drill?", "when do the bins go out?", "what size is the furnace filter?",
             "where is the spare key?", "who is my dentist?", "what oil does the lawn mower take?",
             "when are the library books due?", "what colour is the den painted?", "where's the snow shovel?",
             "where is my passport?"]


def reply(model, msgs, body):
    """What the fake models say: the note line sharing most words with the question (as Home Mind's mock does)."""
    s, u = msgs[0]["content"], msgs[-1]["content"]
    if "article titles" in s:
        return '{"titles": ["Mount Everest"]}'
    if "smart-home actions" in s and "cedar" in u:
        return '{"entity_id": null}'
    if "smart-home actions" in s:
        return '{"entity_id": "light.den_lamp", "action": "brightness", "value": 30}'
    if "TASK:" in msgs[1]["content"] if len(msgs) > 1 else False:
        return "ANSWER: I don't know." if model == "bolt" else "ANSWER: 1,240 bricks."
    ask = u.split("QUESTION:")[-1]
    qw = set(re.findall(r"[a-z0-9]+", ask.lower())) - {"the", "is", "a", "my", "what", "in", "of"}
    best, n = "I'm not sure about that one, but I can look into it if you tell me more.", 0
    for ln in u.split("\n"):
        k = len(qw & set(re.findall(r"[a-z0-9]+", ln.lower())))
        if ln.startswith("[") and k > n:
            m = re.search(r"\]\s*(?:[^:]{0,60}:\s)?(.*)", ln)
            best, n = ((m.group(1) if m else "") or ln)[:160], k
    return best


OPTS = {"models": [], "fallback": ["bolt", "gemma4b", "qwen4b", "qwen9b"], "think_model": "bolt",
        "think_consultant": "qwen9b", "model_mode": "balanced", "voice_seconds": 8, "keep_warm_minutes": 30,
        "auto_update_packs": False, "overnight_enabled": False, "morning_enabled": False, "evening_enabled": False,
        "obsidian": False, "comfort": False, "log_level": "info" if args.v else "error", "rule_planner": True,
        "people": [{"name": "Sam", "devices": ["watch"], "notify": "notify.phone_sam"},
                   {"name": "Lee", "devices": ["desk"]}]}


class Bench:
    """One Home Mind App against one fake server."""

    async def start(self, wait_warm=True, first_listed=None):
        self.srv = FakeOllama(args.pp, args.gen, args.load, not args.no_abort)
        self.srv.reply = reply
        await self.srv.start()
        d = tempfile.mkdtemp()
        url = f"http://127.0.0.1:{self.srv.port}"
        opts = dict(OPTS, docs_folder=os.path.join(d, "docs"))
        opts["models"] = [{"name": n, "type": "ollama", "url": url, "model": m, "num_ctx": 8192, "timeout": 120}
                          for n, m in (("bolt", "bolt"), ("gemma4b", "gemma4:e4b"), ("qwen4b", "qwen3.5:4b"),
                                       ("qwen9b", "qwen3.5:9b"))]
        opts["models"].sort(key=lambda m: m["name"] != first_listed)
        with open(os.path.join(d, "options.json"), "w") as f:
            json.dump(opts, f)
        os.environ["HOME_MIND_OPTIONS"] = os.path.join(d, "options.json")
        self.M.DATA = d
        self.app = A = self.M.App()
        await A.on_start(None)
        for n in NOTES + FILLER:
            A.mind.store.remember(text=n)
        rooms = ("Kitchen", "Den", "Hall", "Bedroom", "Bathroom", "Garage", "Office", "Porch", "Attic", "Dining")
        for i, room in enumerate(rooms):
            for j, (dom, what) in enumerate((("light", "Lamp"), ("light", "Ceiling"), ("switch", "Outlet"),
                                             ("fan", "Fan"), ("light", "Strip"), ("scene", "Movie"))):
                e = f"{dom}.{room.lower()}_{what.lower()}"
                A.home.catalog[e] = {"name": f"{room} {what}", "state": "off" if (i + j) % 3 else "on", "attrs": {}, "domain": dom, "unit": "",
                                     "ctx": {}}
        A.home.controls = ["light.*", "switch.*", "fan.*", "scene.*"]
        self.acts, self.pushed = [], []

        async def act(eid, action, value=None, source="api", **k):
            self.acts.append((eid, action, value))
            return {"entity_id": eid, "service": "light.turn_on", "data": {}, "name": eid}

        async def push(target, data, **k):
            self.pushed.append((time.monotonic(), data.get("message")))
        A.home.act, A.ha.push = act, push
        if wait_warm:                       # the app's own first keep-warm (5 s after start) has finished
            t0 = time.monotonic()
            while "bolt" not in self.srv.loaded and time.monotonic() - t0 < 60:
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.2)

    async def stop(self):
        for t in list(self.app.tasks) + list(self.app._bg.values()):
            t.cancel()
        await self.app.models.stop()
        await self.srv.stop()

    def advance(self, secs):
        """Time passes for Ollama's expiry and for the app's "failed lately" and "asked Ollama lately" memories."""
        self.srv.shift += secs
        m = self.app.mind
        m._down = {k: v - secs for k, v in (getattr(m, "_down", None) or {}).items()}
        c = self.app.models.__dict__.get("_in_mem")
        for x in ([c] if isinstance(c, dict) and "t" in c else list((c or {}).values())):
            x["t"] -= secs

    async def keep_warm(self):
        t = asyncio.ensure_future(self.app.keep_warm(every=1e6))
        n = len(self.srv.log)
        t0 = time.monotonic() + 5
        await asyncio.sleep(5.2)
        while self.srv.sched.locked():
            await asyncio.sleep(0.02)
        t.cancel()
        return {"ms": max(0, int((time.monotonic() - t0) * 1000) - 200), "events": self.srv.log[n:]}

    async def say(self, text, device="kitchen_speaker", cid=None):
        """One voice turn, as the bridge does it. heard_ms: the first words that aren't "One moment.";
        done_ms: the end."""
        from homemind import voice
        n, t0, heard, acked = len(self.srv.log), time.monotonic(), None, None
        ev = {}
        async for ev in voice.converse(self.app, {"text": text, "device_id": device, "conversation_id": cid,
                                                  "front_end": "assist"}):
            ms = int((time.monotonic() - t0) * 1000)
            if ev.get("ack"):
                acked = ms
            elif heard is None:
                heard = ms
        done = int((time.monotonic() - t0) * 1000)
        if ev.get("error"):
            print("     error:", text, "->", ev["error"])
        return {"said": text, "heard_ms": heard, "done_ms": done, "acked": acked, "answer": ev.get("answer"),
                "handoff": bool(ev.get("handoff")), "events": self.srv.log[n:]}


def kinds(events):
    out = []
    for e in events:
        k = e["kind"]
        out.append(f"{k} {e['model']}" + (f" ctx {e['was_ctx']}->{e['ctx']}" if k == "reload" else
                                          f" ctx {e['ctx']} {e['s']}s" if k == "load" else
                                          f" by {e['by']}" if k == "evicted" else
                                          f" in {e['tin']} ({e['cached']} cached) out {e['tout']} {e['ms']} ms"
                                          if k == "answered" else ""))
    return out


async def until_quiet(b, secs=40):
    """Let background work (a handoff finishing, a load) end."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < secs:
        await asyncio.sleep(0.3)
        if not b.srv.sched.locked() and not any(r["users"] for r in b.srv.loaded.values()) and \
                not any(k.startswith("handoff") for k in b.app._bg):
            return


async def s_timeline(b):
    """The live log's order: keep-warm, 6 min, a question from someone with a phone, 4 min, keep-warm, 10 min, again."""
    out = {"loaded": [m for m in b.srv.loaded]}
    b.advance(360)
    q = await b.say("where's the drill?", device="watch")
    n = len(b.srv.log)
    await until_quiet(b)
    out["question"] = {k: q[k] for k in ("heard_ms", "done_ms", "answer", "handoff")}
    out["question"]["ollama"] = kinds(q["events"] + b.srv.log[n:])
    b.advance(240)
    k = await b.keep_warm()
    out["keep_warm_1"] = {"ms": k["ms"], "ollama": kinds(k["events"])}
    b.advance(600)
    k = await b.keep_warm()
    out["keep_warm_2"] = {"ms": k["ms"], "ollama": kinds(k["events"])}
    return out


async def s_no_phone(b):
    """No phone to hand off to (a kitchen speaker): three questions a minute apart, right after a keep-warm."""
    out = []
    for q in QUESTIONS[:3]:
        r = await b.say(q)
        await until_quiet(b, 15)
        out.append({"said": q, "heard_ms": r["heard_ms"], "done_ms": r["done_ms"], "answer": r["answer"],
                    "ollama": kinds(r["events"]), "loaded_after": list(b.srv.loaded)})
        b.advance(60)
    k = await b.keep_warm()
    out.append({"keep_warm": k["ms"], "ollama": kinds(k["events"]), "loaded_after": list(b.srv.loaded)})
    return out


async def s_cold(b):
    """Another program's model has taken the GPU: two questions 30 s apart."""
    b.srv.loaded.clear()
    b.srv.loaded["other:35b"] = {"key": (4096,), "until": b.srv.now() + 1e6, "cache": [], "lock": asyncio.Lock(),
                                 "users": 0}
    b.advance(40)
    out = []
    for q in QUESTIONS[:2]:
        r = await b.say(q)
        out.append({"said": q, "heard_ms": r["heard_ms"], "done_ms": r["done_ms"], "answer": r["answer"],
                    "ollama": kinds(r["events"])})
        t = len(b.srv.log)
        await asyncio.sleep(15)
        b.advance(15)
        out[-1]["after"] = kinds(b.srv.log[t:])
        out[-1]["loaded_after"] = list(b.srv.loaded)
    return out


async def s_do(b):
    """A command the rules can't read, by voice."""
    out = []
    for q in ("set a cozy mood in the den", "open up the evening feeling in the den"):
        r = await b.say(q)
        await until_quiet(b, 15)
        out.append({"said": q, "heard_ms": r["heard_ms"], "done_ms": r["done_ms"], "answer": r["answer"],
                    "ollama": kinds(r["events"]), "loaded_after": list(b.srv.loaded)})
        b.advance(60)
    return out


async def s_think(b):
    """Voice maths the small model gets wrong: is the consultant (qwen9b) loaded for it, and what does that cost the
    next question?"""
    r = await b.say("how many bricks do I need for a wall 20 feet long and 8 feet high if each brick covers 0.13 "
                    "square feet?")
    await until_quiet(b, 30)
    out = [{"said": r["said"], "heard_ms": r["heard_ms"], "done_ms": r["done_ms"], "answer": r["answer"],
            "ollama": kinds(r["events"]), "loaded_after": list(b.srv.loaded)}]
    b.advance(30)
    r = await b.say("where's the drill?")
    out.append({"said": r["said"], "heard_ms": r["heard_ms"], "done_ms": r["done_ms"], "answer": r["answer"],
                "ollama": kinds(r["events"]), "loaded_after": list(b.srv.loaded)})
    return out


async def s_warm(b):
    """Best case: bolt already loaded with the right settings; ten plain questions."""
    await b.app.models.get("bolt").chat("warm up", [{"role": "user", "content": "hi"}], max_tokens=5)
    rows = []
    for q in QUESTIONS:
        r = await b.say(q)
        a = [e for e in r["events"] if e["kind"] == "answered"]
        rows.append({"said": q, "heard_ms": r["heard_ms"], "done_ms": r["done_ms"], "tin": a[-1]["tin"] if a else None,
                     "cached": a[-1]["cached"] if a else None, "calls": len(a), "answer": (r["answer"] or "")[:60],
                     **({} if len(a) == 1 else {"ollama": kinds(r["events"])})})
    h = sorted(x["heard_ms"] for x in rows)
    return {"heard_p50": h[len(h) // 2], "heard_max": h[-1], "rows": rows}


async def s_private(b):
    """A private question (a doctor) with qwen4b listed first in the models option: which model is asked?"""
    b.app.mind.store.remember(text="The knee doctor said to rest it for two weeks and ice it.")
    await b.app.models.get("bolt").chat("warm up", [{"role": "user", "content": "hi"}], max_tokens=5)
    out = []
    for q in ("what did the knee doctor say?", "where's the drill?"):
        r = await b.say(q)
        await until_quiet(b, 30)
        out.append({"said": q, "heard_ms": r["heard_ms"], "done_ms": r["done_ms"], "answer": r["answer"],
                    "ollama": kinds(r["events"]), "loaded_after": list(b.srv.loaded)})
        b.advance(30)
    return out


async def s_deadlines(b):
    """bolt loaded but very slow (40 prompt tokens a second): how long until something is said, on every path."""
    b.app.mind.store.remember(text="Deck project: the boards are cedar, 14 of them.")
    await b.app.models.get("bolt").chat("warm up", [{"role": "user", "content": "hi"}], max_tokens=5)
    b.srv.pp = 40
    out = []
    for path, q in (("ask", "where's the drill?"), ("do", "set a cozy mood in the den"),
                    ("do, then ask", "open the discussion on what the cedar boards are for"),
                    ("think", "how many bricks do I need for a wall 20 feet long and 8 feet high if each brick covers "
                              "0.13 square feet?"),
                    ("deep", "why have I been so tired lately?"), ("meal", "what can I make for dinner tonight?"),
                    ("automation", "set up an automation to turn on the porch lamp at sunset")):
        for dev in ("desk", "watch"):
            b.app.mind._down = {}
            b.srv.pp = 250 if path == "do, then ask" else 40        # here the planner just makes it (5.5 s of 8)
            r = await b.say(q, device=dev)
            out.append({"path": path, "phone": dev == "watch", "heard_ms": r["heard_ms"], "done_ms": r["done_ms"],
                        "answer": (r["answer"] or "")[:110]})
            for k, t in list(b.app._bg.items()):        # a handoff's late answer isn't part of the next one
                t.cancel()
            await asyncio.sleep(0.5)
            b.srv.loaded.setdefault("bolt", {"key": tuple(8192 if k == "num_ctx" else None for k in RUNNER_KEYS),
                                             "until": 0, "cache": [], "lock": asyncio.Lock(), "users": 0})
            for m in list(b.srv.loaded):
                if m != "bolt":
                    b.srv.loaded.pop(m)
            b.srv.loaded["bolt"].update(until=b.srv.now() + 3600, cache=[])
            b.app.models.__dict__.pop("_in_mem", None)
    return out


SCEN = {"private": s_private, "deadlines": s_deadlines, "timeline": s_timeline, "no_phone": s_no_phone, "cold": s_cold, "do": s_do, "think": s_think, "warm": s_warm}


async def main():
    sys.path.insert(0, os.path.join(args.repo, "home_mind", "rootfs", "app"))
    for k in ("SUPERVISOR_TOKEN", "HASSIO_TOKEN"):
        os.environ.pop(k, None)
    os.environ["HOME_MIND_DATA"] = tempfile.mkdtemp()
    from homemind import main as M
    if not args.v:
        logging.disable(logging.CRITICAL)
    Bench.M = M
    res = {"repo": args.repo, "pp": args.pp, "gen": args.gen, "load": args.load, "abort": not args.no_abort}
    for name, fn in SCEN.items():
        if args.only and name not in args.only.split(","):
            continue
        b = Bench()
        await b.start(first_listed="qwen4b" if name == "private" else "bolt")
        try:
            res[name] = await fn(b)
        finally:
            await b.stop()
        print(f"== {name}: {fn.__doc__.splitlines()[0]}")
        print(json.dumps(res[name], indent=1))
        sys.stdout.flush()
    if args.json:
        with open(args.json, "w") as f:
            json.dump(res, f, indent=1)


if __name__ == "__main__":
    asyncio.run(main())
