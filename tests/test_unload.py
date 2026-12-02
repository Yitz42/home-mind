"""What's loaded on the Ollama computers, and unloading it (0.59.1): Models.loaded() reads each Ollama server's
/api/ps once (GPU, partly on the GPU, CPU), and Models.unload() sends keep_alive 0 for one model or for everything.

  python tests/test_unload.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from aiohttp import web  # noqa: E402
from homemind.models import ModelError, Models  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


async def main():
    loaded = {"qwen3.5:4b": (3_400_000_000, 3_400_000_000),          # all on the GPU
              "qwen3.6:35b-a3b-q4_K_M": (23_000_000_000, 6_000_000_000),   # partly
              "gemma4:e4b": (5_000_000_000, 0)}                      # CPU
    posts = []

    async def ps(_):
        return web.json_response({"models": [{"model": k, "name": k, "size": s, "size_vram": v,
                                              "expires_at": "2026-12-02T15:30:00-05:00"} for k, (s, v) in loaded.items()]})

    async def generate(q):
        b = await q.json()
        posts.append(b)
        if b.get("keep_alive") == 0:
            loaded.pop(b["model"], None)
        return web.json_response({"model": b["model"], "done": True, "done_reason": "unload"})

    app = web.Application()
    app.router.add_get("/api/ps", ps)
    app.router.add_post("/api/generate", generate)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{port}"

    ms = Models([{"name": "qwen4b", "type": "ollama", "url": url, "model": "qwen3.5:4b"},
                 {"name": "qwen9b", "type": "ollama", "url": url, "model": "qwen3.5:9b"},
                 {"name": "bonsai", "type": "openai", "url": "http://127.0.0.1:1/v1", "model": "bonsai"},
                 {"name": "far", "type": "ollama", "url": "http://127.0.0.1:1", "model": "x"}])
    await ms.start(watch=False)
    try:
        hosts = await ms.loaded()
        h = next(x for x in hosts if x["url"] == url)
        where = {m["model"]: m["where"] for m in h["models"]}
        check("one entry per Ollama server, with the Home Mind names that use it",
              len(hosts) == 2 and h["names"] == ["qwen4b", "qwen9b"], hosts)
        check("GPU / part GPU / CPU read from size_vram",
              where == {"qwen3.5:4b": "GPU", "qwen3.6:35b-a3b-q4_K_M": "26% GPU", "gemma4:e4b": "CPU"}, where)
        far = next(x for x in hosts if x["url"] != url)
        check("a computer that doesn't answer is reported, not a crash", far.get("error") and far["models"] == [], far)

        r = await ms.unload("qwen3.6:35b-a3b-q4_K_M")
        check("unload by Ollama id sends keep_alive 0 for that model only",
              posts == [{"model": "qwen3.6:35b-a3b-q4_K_M", "keep_alive": 0}] and
              [u["unloaded"] for u in r["unloaded"]] == [True], (posts, r))
        check("the answer shows what is still loaded",
              {m["model"] for x in r["loaded"] if x["url"] == url for m in x["models"]} == {"qwen3.5:4b", "gemma4:e4b"})

        posts.clear()
        await ms.unload("qwen4b")
        check("unload by Home Mind name uses its Ollama model id", posts == [{"model": "qwen3.5:4b", "keep_alive": 0}],
              posts)

        try:
            await ms.unload("bonsai")
            check("a llama.cpp (openai) model can't be unloaded from here", False)
        except ModelError as e:
            check("a llama.cpp (openai) model can't be unloaded from here", "only Ollama" in str(e), e)

        try:
            await ms.unload("qwen3.5:27b")
            check("unloading something not loaded says what is", False)
        except ModelError as e:
            check("unloading something not loaded says what is", "gemma4:e4b" in str(e), e)

        posts.clear()
        r = await ms.unload()
        check("no name: everything loaded is unloaded", posts == [{"model": "gemma4:e4b", "keep_alive": 0}] and
              not loaded, (posts, loaded))
        posts.clear()
        r = await ms.unload("all")
        check("nothing loaded: nothing sent", posts == [] and r["unloaded"] == [], r)
    finally:
        await ms.stop()
        await runner.cleanup()


asyncio.run(main())
print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
