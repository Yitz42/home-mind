"""The Kiwix shelf (shelf.py, 0.90.0) and the Databases page for other computers (port 8099, a databases key).

Shelf: page text with code and steps kept, the newest file picked from a Kiwix folder listing (C isn't C++), a full
build against a local stand-in for download.kiwix.org with real ZIM files written here, an old copy replaced only
once the new one is whole, search taken in turns across a group's books, reading, and the Databases page.

Access: from an address that isn't Home Assistant's own, /db answers without a key; a databases key (header or the
HttpOnly cookie /api/db/key sets) reaches only the database routes; the cookie and the page need this machine's own
Host and Origin; wrong keys lock an address out; database requests are rate-limited; the main token still works."""
import asyncio
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import shelf as S  # noqa: E402
from homemind import dbsearch as D  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got!r}"))
    if not ok:
        FAILS.append(name)


def make_zim(path, pages, date="2026-10-01"):
    from libzim.writer import Creator, Hint, Item, StringProvider

    class It(Item):
        def __init__(self, p, t, h):
            super().__init__()
            self.p, self.t, self.h = p, t, h

        def get_path(self):
            return self.p

        def get_title(self):
            return self.t

        def get_mimetype(self):
            return "text/html"

        def get_contentprovider(self):
            return StringProvider(self.h)

        def get_hints(self):
            return {Hint.FRONT_ARTICLE: True}
    with Creator(path).config_indexing(True, "eng") as c:
        c.set_mainpath(pages[0][0])
        for p, t, h in pages:
            c.add_item(It(p, t, h))
        for k, v in {"Title": "t", "Language": "eng", "Creator": "c", "Publisher": "p", "Date": date,
                     "Description": "d", "Name": os.path.basename(path)}.items():
            c.add_metadata(k, v)


SE_PAGES = [
    ("questions/101/how-do-i-fix-a-clogged-nozzle", "How do I fix a clogged nozzle?",
     "<html><body><nav>Home Questions Tags</nav><div class='vote-count'>42</div>"
     "<p>My printer's nozzle clogs with PLA every few prints and the extruder clicks.</p>"
     "<h2>1 Answer</h2><p>Do a cold pull: heat the nozzle to 200 C, push filament through, cool to 90 C and pull it out "
     "firmly. Repeat until the tip comes out clean.</p><pre><code>M104 S200 ; heat\nM104 S90  ; cool</code></pre>"
     "<script>track()</script></body></html>"),
    ("questions/102/bed-leveling", "Why won't my first layer stick to the bed?",
     "<html><body><p>The first layer of every print peels up at the corners of the bed after a few minutes.</p>"
     "<ul><li>Clean the bed with isopropyl alcohol</li><li>Level the bed again with a sheet of paper</li></ul></body></html>"),
]
IFIXIT_PAGES = [
    ("Guide/iPhone+12+Battery+Replacement/137851", "iPhone 12 Battery Replacement",
     "<html><body><p>Use this guide to replace a worn-out or dead battery in your iPhone 12 safely.</p>"
     "<h2>Step 1</h2><p>Power off your iPhone before you start the disassembly, and discharge the battery below 25%.</p>"
     "<h2>Step 2</h2><p>Remove the two pentalobe screws at the bottom edge of the phone next to the port.</p></body></html>"),
]

tmp = tempfile.mkdtemp()

# ---- page text --------------------------------------------------------------------------------------------------
paras = S.html_text(SE_PAGES[0][2].encode())
check("menus, vote counts and scripts are dropped", not any("Tags" in p or "42" == p or "track" in p for p in paras), paras)
check("headings are marked", "## 1 Answer" in paras, paras)
check("code blocks are kept as they are", "```\nM104 S200 ; heat\nM104 S90  ; cool\n```" in paras, paras)
check("list items read as bullets", any(p.startswith("• Clean the bed") for p in S.html_text(SE_PAGES[1][2])))

# ---- Kiwix's listing ---------------------------------------------------------------------------------------------
LIST = ('<a href="devdocs_en_c_2026-01.zim">c</a> <a href="devdocs_en_c_2026-09.zim">c</a> '
        '<a href="devdocs_en_cpp_2026-11.zim">cpp</a> <a href="devdocs_en_python-3.12_2026-08.zim">py</a> '
        '<a href="3dprinting.stackexchange.com_en_all_2026-07.zim">a</a> '
        '<a href="3dprinting.stackexchange.com_en_all_2026-10.zim">b</a> '
        '<a href="3dprinting.stackexchange.com_en_all_2026-10.zim.torrent">t</a>')
check("the newest file for a book", S.kiwix_latest(LIST, S.BOOKS["3dprinting"][2]) ==
      ("3dprinting.stackexchange.com_en_all_2026-10.zim", "2026-10"))
check("C isn't C++", S.kiwix_latest(LIST, S.BOOKS["devdocs_c"][2])[0] == "devdocs_en_c_2026-09.zim")
check("a versioned DevDocs set is found", S.kiwix_latest(LIST, S.BOOKS["devdocs_python"][2])[0] ==
      "devdocs_en_python-3.12_2026-08.zim")
check("a book that isn't listed", S.kiwix_latest(LIST, S.BOOKS["ifixit"][2]) == (None, None))


# ---- a full build against a stand-in Kiwix server -------------------------------------------------------------------
async def build():
    from aiohttp import web
    src = tempfile.mkdtemp()
    make_zim(os.path.join(src, "3dprinting.stackexchange.com_en_all_2026-10.zim"), SE_PAGES)
    make_zim(os.path.join(src, "ifixit_en_all_2026-12.zim"), IFIXIT_PAGES, "2026-12-14")
    seen = []

    async def h(req):
        seen.append(req.path)
        if req.path == "/zim/stack_exchange/":
            return web.Response(text='<a href="3dprinting.stackexchange.com_en_all_2026-07.zim">old</a> '
                                     '<a href="3dprinting.stackexchange.com_en_all_2026-10.zim">new</a>',
                                content_type="text/html")
        if req.path == "/zim/ifixit/":
            return web.Response(text='<a href="ifixit_en_all_2026-12.zim">x</a>', content_type="text/html")
        if req.path == "/zim/devdocs/":
            return web.Response(text="nothing here", content_type="text/html")
        name = os.path.basename(req.path)
        if os.path.exists(os.path.join(src, name)):
            return web.FileResponse(os.path.join(src, name))
        return web.Response(status=404)

    app = web.Application()
    app.router.add_get("/{tail:.*}", h)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    S.KIWIX = f"http://127.0.0.1:{port}/zim/"

    async def download(url, dest, key, respect_window=False, headers=None):
        import aiohttp
        async with aiohttp.ClientSession() as s, s.get(url) as r:
            if r.status != 200:
                raise RuntimeError(f"HTTP {r.status}")
            data = await r.read()
        with open(dest + ".part", "wb") as f:
            f.write(data)
        os.replace(dest + ".part", dest)
        return True

    kdir = tempfile.mkdtemp()
    os.makedirs(os.path.join(kdir, "shelf"))
    old = os.path.join(kdir, "shelf", "3dprinting.stackexchange.com_en_all_2026-07.zim")
    make_zim(old, SE_PAGES[1:])                         # last quarter's copy, already here
    status = {}
    sh = S.Shelf(kdir, {"knowledge_shelf": ["3dprinting", "ifixit", "devdocs_c"]}, status, lambda: None,
                 lambda: True, download)
    check("an older copy opens before the build", sh.ready_books()["3dprinting"])
    check("a fresh shelf is due", sh.due())
    await sh.build(force_window=True)
    books = status["shelf"]["books"]
    check("the newest Stack Exchange file replaced the old one", books["3dprinting"]["state"] == "ready" and
          books["3dprinting"]["date"] == "2026-10" and not os.path.exists(old) and
          sh.archives["3dprinting"][1].endswith("2026-10.zim"), (books, os.listdir(os.path.join(kdir, "shelf"))))
    check("iFixit is ready", books["ifixit"]["state"] == "ready" and books["ifixit"]["size"] > 0, books["ifixit"])
    check("a book Kiwix doesn't list is an error for that book only",
          books["devdocs_c"]["state"] == "error" and "isn't in Kiwix" in books["devdocs_c"]["error"], books)
    check("a book not asked for isn't fetched", "electronics" not in books)
    check("not due right after (the missing one waits its 6 hours)", not sh.due())
    await runner.cleanup()
    return sh

sh = asyncio.run(build())


# ---- search and reading through the Databases page -------------------------------------------------------------------
class Kn:
    archive = None
    shelf = sh

    def food_ready(self):
        return False


kn = Kn()
r = D.ready(kn)
check("the groups with a ready book read as ready", r["stackexchange"] and r["ifixit"] and not r["devdocs"] and
      not r["libretexts"], r)
g = D.search(kn, "clogged nozzle", "stackexchange")["groups"][0]["results"]
check("Q&A found by its words", g and g[0]["title"] == "How do I fix a clogged nozzle?" and
      "3D Printing · CC BY-SA" in g[0]["sub"], g)
check("a Q&A result links to the question online", g and g[0]["link"] ==
      "https://3dprinting.stackexchange.com/questions/101/how-do-i-fix-a-clogged-nozzle", g and g[0]["link"])
check("the snippet is the question, not code", g and g[0]["text"].startswith("My printer's nozzle clogs"), g)
o = D.open_item(kn, "stackexchange", g[0]["id"]) if g else None
check("a question opens with its answer and code", o and "## 1 Answer" in o["paras"] and
      any(p.startswith("```") for p in o["paras"]) and "Kiwix 2026-10" in o["sub"], o)
f = D.search(kn, "iphone 12 battery", "ifixit")["groups"][0]["results"]
check("a repair guide by its words", f and f[0]["title"] == "iPhone 12 Battery Replacement" and
      "non-commercial" in f[0]["sub"], f)
o = D.open_item(kn, "ifixit", f[0]["id"]) if f else None
check("a guide opens with its steps", o and "## Step 1" in o["paras"] and "## Step 2" in o["paras"], o)
check("an id from another group doesn't open", D.open_item(kn, "devdocs", f[0]["id"]) is None if f else False)
check("a path that isn't there doesn't open", D.open_item(kn, "ifixit", "ifixit:Guide/nope") is None)
allg = [x["key"] for x in D.search(kn, "battery")["groups"]]
check("All includes the shelf's ready groups", "ifixit" in allg and "stackexchange" in allg and "devdocs" not in allg,
      allg)


# ---- access from other computers ------------------------------------------------------------------------------------
async def access():
    data = tempfile.mkdtemp()
    os.environ["HOME_MIND_DATA"] = data
    os.environ["HOME_MIND_OPTIONS"] = os.path.join(data, "options.json")
    with open(os.environ["HOME_MIND_OPTIONS"], "w") as fh:
        fh.write('{"lan_hosts": "ha.example.com"}')
    os.environ.pop("HOME_MIND_OPEN", None)        # requests from this test count as another computer
    from aiohttp.test_utils import TestClient, TestServer
    from homemind import main as M
    M._BAD.clear()
    M._HITS.clear()
    A = M.App()
    async with TestClient(TestServer(M.build(A))) as c:
        for t in A.tasks:
            t.cancel()
        A.knowledge.shelf = sh
        dbk = A.tokens.make("living room PC", "databases")["token"]
        rdk = A.tokens.make("script", "read")["token"]
        H = {"X-Home-Mind-Token": dbk}

        r = await c.get("/db")
        check("the Databases page answers without a key", r.status == 200 and "Databases-only key" in await r.text())
        check("the page can't be framed", r.headers.get("X-Frame-Options") == "DENY")
        r = await c.get("/api/db")
        check("the databases list needs a key", r.status == 401)
        r = await c.get("/api/db", headers=H)
        check("a databases key lists the databases", r.status == 200 and (await r.json())["databases"])
        r = await c.get("/api/db/search", params={"q": "clogged nozzle", "db": "stackexchange"}, headers=H)
        check("a databases key searches", r.status == 200 and (await r.json())["groups"][0]["results"])
        for path in ("/api/knowledge", "/api/items", "/", "/api/tokens", "/mcp"):
            rr = await (c.get(path, headers=H) if path != "/mcp" else c.post(path, headers=H, json={}))
            check(f"a databases key can't reach {path}", rr.status in (401, 403), rr.status)
        r = await c.post("/api/search", headers=H, json={"q": "x"})
        check("a databases key can't search notes", r.status == 403, r.status)

        r = await c.post("/api/db/key", json={"key": rdk})
        check("a read key isn't accepted for the cookie", r.status == 400 and "Databases-only" in (await r.json())["error"])
        r = await c.post("/api/db/key", json={"key": dbk})
        sc = r.headers.get("Set-Cookie", "")
        check("a databases key sets an HttpOnly, SameSite=Strict cookie", r.status == 200 and "HttpOnly" in sc and
              "SameSite=Strict" in sc and "hm_db=" in sc, sc)
        r = await c.get("/api/db")
        check("the cookie opens the databases", r.status == 200, r.status)
        r = await c.get("/api/items")
        check("the cookie reaches nothing else", r.status == 403, r.status)
        r = await c.get("/api/db", headers={"Host": "evil.example.net"})
        check("a foreign host name is refused (DNS rebinding)", r.status == 403, r.status)
        r = await c.get("/api/db", headers={"Host": "ha.example.com"})
        check("a host name in lan_hosts is allowed", r.status == 200, r.status)
        r = await c.get("/api/db", headers={"Host": "homeassistant.local:8099"})
        check("a .local name is allowed", r.status == 200, r.status)
        r = await c.get("/api/db", headers={"Origin": "http://evil.example.net"})
        check("a request from another site's page is refused", r.status == 403, r.status)
        r = await c.delete("/api/db/key")
        check("signing out clears the cookie", r.status == 200 and "hm_db=\"\"" in r.headers.get("Set-Cookie", "") or
              "Max-Age=0" in r.headers.get("Set-Cookie", ""), r.headers.get("Set-Cookie"))
        c.session.cookie_jar.clear()
        r = await c.get("/api/db")
        check("after signing out the key is needed again", r.status == 401, r.status)

        r = await c.get("/api/knowledge", headers={"X-Home-Mind-Token": str(A.token)})
        check("the main token still reaches the rest", r.status == 200, r.status)

        M._HITS.clear()
        codes = [(await c.get("/api/db", headers=H)).status for _ in range(125)]
        check("database requests are limited per address", codes[:120].count(200) == 120 and codes[-1] == 429, codes[-6:])
        M._HITS.clear()
        for _ in range(10):
            await c.post("/api/db/key", json={"key": "hm_wrong"})
        r = await c.get("/api/db", headers=H)
        check("ten wrong keys lock the address out", r.status == 429, r.status)
        M._BAD.clear()
        r = await c.get("/api/db", headers=H)
        check("…for a while", r.status == 200, r.status)

asyncio.run(access())

# ---- options and wiring ----------------------------------------------------------------------------------------------
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind")
cfg = open(os.path.join(ROOT, "config.yaml")).read()
check("every book has an option value", all(k in cfg for k in S.BOOKS) and "knowledge_shelf:" in cfg)
from homemind.knowledge import Knowledge  # noqa: E402
k = Knowledge(tempfile.mkdtemp(), {"knowledge_shelf": ["ifixit", "nonsense"]})
check("unknown books are ignored", k.shelf.want == ["ifixit"], k.shelf.want)
check("the System card gets the shelf", "shelf_ready" in k.summary() and k.summary()["shelf_on"] == ["ifixit"])
from homemind.tokens import needed  # noqa: E402
check("only the database routes need just a databases key", needed("GET", "/api/db/search") == "databases" and
      needed("GET", "/api/knowledge") == "read" and needed("POST", "/api/db/search") == "write")
shutil.rmtree(tmp, ignore_errors=True)

print("\n" + ("all passed" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}"))
sys.exit(1 if FAILS else 0)
