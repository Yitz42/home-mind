"""A test set for /api/models/try comes only from this app's repository, whole, small enough and as JSON.

  python tests/test_bench_set.py
"""
import asyncio
import os
import sys

import aiohttp
from aiohttp import web

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
import homemind.main as M  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


async def main():
    check("sets come from this app's own repository", M.BENCH == "https://raw.githubusercontent.com/Yitz42/home-mind/")

    async def serve(r):
        n = r.path.split("/")[-1]
        if n == "big.json":
            return web.Response(body=b"[" + b"1," * (4 << 20) + b"1]")
        if n == "elsewhere.json":
            raise web.HTTPFound("/ok.json")
        return web.Response(text={"ok.json": '[{"prompt": "a"}, {"prompt": "b"}]', "broken.json": "{oops", "object.json": "{}"}[n])
    app = web.Application()
    app.router.add_get("/{x:.*}", serve)
    run = web.AppRunner(app)
    await run.setup()
    site = web.TCPSite(run, "127.0.0.1", 0)
    await site.start()
    M.BENCH = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/"
    async with aiohttp.ClientSession() as s:
        async def get(name):
            try:
                return await M.bench_set(s, name)
            except ValueError as e:
                return str(e)
        c = "a" * 40 + "/bench/"
        check("a set is read whole", await get(c + "ok.json") == [{"prompt": "a"}, {"prompt": "b"}])
        for n, why in (("big", "over 6 MB"), ("elsewhere", "no such set (302)"), ("broken", "isn't JSON"), ("object", "isn't a list")):
            got = await get(c + n + ".json")
            check(f"{n}: refused, saying why", why in str(got), got)
        for bad in ("main/bench/a.json", c + "../x.json", c + "a.json?b=1", "a" * 40 + "/tests/a.json", "https://example.com/a.json"):
            check(f"{bad[-24:]}: refused", "commit" in str(await get(bad)))
    await run.cleanup()


asyncio.run(main())
print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
