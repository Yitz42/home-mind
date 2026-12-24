"""Passages from the Kiwix shelf (passages.py, 0.91.0) and the MCP database tools.

Pages cut at headings into passages of about 250 words; a book walked page by page, picking up where it stopped when
the window closes, and started over when a newer copy arrives; menus and user pages skipped; one passage per page in
search, with how much of the question it covers; Jeeves gets passages only when they really match; the brain's
reference block and the look-up tool carry them; over MCP a databases key sees only mind_databases and
mind_databases_read, and a read key sees those with the rest."""
import asyncio
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import passages as P  # noqa: E402
from homemind import shelf as S  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got!r}"))
    if not ok:
        FAILS.append(name)


def make_zim(path, pages):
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
        for k, v in {"Title": "t", "Language": "eng", "Creator": "c", "Publisher": "p", "Date": "2026-10-01",
                     "Description": "d", "Name": os.path.basename(path)}.items():
            c.add_metadata(k, v)


NOZZLE = ("questions/101/clogged-nozzle", "How do I fix a clogged nozzle on my 3D printer?",
          "<html><body><p>My printer's nozzle clogs with PLA every few prints and the extruder motor clicks loudly.</p>"
          "<h2>Answer</h2><p>Do a cold pull: heat the hot end to 200 C, push nylon or PLA filament through by hand, let "
          "the nozzle cool to about 90 C and pull the filament out firmly. Repeat until the tip comes out clean. A "
          "partial clog often comes from heat creep, so check the heat-sink fan too.</p>"
          "<pre><code>M104 S200\nM104 S90</code></pre></body></html>")
LONG = ("questions/102/long", "Calibrating extrusion steps on a direct drive extruder",
        "<html><body>" + "".join(f"<h2>Part {i}</h2><p>" + ("Mark the filament 120 mm above the extruder, extrude "
        "100 mm slowly and measure what is left, then correct the E-steps value with M92 and save with M500. " * 6) +
        "</p>" for i in range(3)) + "</body></html>")
USERS = ("users/55/someone", "Someone's profile page", "<html><body><p>" + "Profile text that should be skipped. " * 20 +
         "</p></body></html>")
SHORT = ("questions/103/short", "Short page", "<html><body><p>Too short.</p></body></html>")
FILLER = [(f"questions/{1000 + i}/filler-{i}", f"Filler question {i} about bed adhesion and glue sticks",
           f"<html><body><p>Filler page number {i} talks about painter's tape, glue sticks and PEI sheets for bed "
           "adhesion on glass and spring steel beds, with enough words to be kept. Clean the bed with isopropyl "
           "alcohol first and keep fingers off the surface.</p></body></html>")
          for i in range(1200)]

# ---- cutting pages ----------------------------------------------------------------------------------------------
ch = P.chunks(LONG[1], S.html_text(LONG[2]))
check("a long page is cut at its headings", [h for h, _ in ch][:3] == ["Part 0", "Part 1", "Part 2"] or
      {h for h, _ in ch} == {"Part 0", "Part 1", "Part 2"}, [h for h, _ in ch])
check("passages stay near the target size", all(len(t) <= P.MAX_CHUNK for _, t in ch), [len(t) for _, t in ch])
ch = P.chunks(NOZZLE[1], S.html_text(NOZZLE[2]))
check("code stays with the answer around it", any("M104 S200" in t and "cold pull" in t for _, t in ch), ch)

# ---- a shelf with one book --------------------------------------------------------------------------------------
kdir = tempfile.mkdtemp()
os.makedirs(os.path.join(kdir, "shelf"))
zim = os.path.join(kdir, "shelf", "3dprinting.stackexchange.com_en_all_2026-10.zim")
make_zim(zim, [NOZZLE, LONG, USERS, SHORT] + FILLER)
sh = S.Shelf(kdir, {"knowledge_shelf": ["3dprinting"]})
pa = P.Passages(kdir, sh)
check("a new book is to do", pa.todo() == ["3dprinting"], pa.todo())
done = pa.build(deadline=time.time() - 1)         # the window closes at the first check
b = pa.books()["3dprinting"]
check("a closed window stops the walk and keeps its place", not done and not b["done"] and b["next"] == 500, b)
first = b["passages"]
done = pa.build()
b = pa.books()["3dprinting"]
check("the next night picks up where it stopped and finishes", done and b["done"] and b["next"] == b["total"], b)
n = pa.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
paths = [r[0] for r in pa.db.execute("SELECT path FROM chunks")]
check("no page is indexed twice", n == b["passages"] and len([p for p in paths if p.startswith("questions/1000/")]) == 1,
      (n, b["passages"]))
check("user pages and very short pages are skipped", not any(p.startswith("users/") or p.endswith("/short")
                                                            for p in paths))
check("every filler question is there", len({p for p in paths if "/filler-" in p}) == 1200)
check("nothing is to do once finished", not pa.due())

# ---- searching ----------------------------------------------------------------------------------------------------
hits = pa.search("how do I fix a clogged nozzle", 5)
check("the best passage answers the question", hits and hits[0]["path"] == NOZZLE[0] and hits[0]["cover"] >= 0.75 and
      hits[0]["book_title"] == "3D Printing" and "CC BY-SA" in hits[0]["licence"], hits[:1])
check("one passage per page", len({h["path"] for h in hits}) == len(hits))
check("stemming: 'calibrate' finds 'Calibrating'", (pa.search("calibrate e-steps", 3) or [{}])[0].get("path") == LONG[0])
check("a book filter keeps other books out", pa.search("clogged nozzle", 3, books=["ifixit"]) == [])
check("a quote in the query can't break the search", isinstance(pa.search('nozzle" OR "x', 3), list))
check("nothing for an empty query", pa.search("the and of", 3) == [])

# Jeeves
got = pa.lines("How do I fix a clogged nozzle?")
check("Jeeves gets the question's start and its answer", got and got[0].startswith("- [3D Printing: How do I fix a "
      "clogged nozzle on my 3D printer?; CC BY-SA 4.0]: Question: My printer's nozzle clogs") and
      "Answer: Do a cold pull" in got[0], got)
check("a passage is at most 700 characters", all(len(x) < 900 for x in got))
check("one word isn't enough", pa.lines("nozzle") == [])
check("a question the passages don't really answer gets nothing", pa.lines("how do I fix a leaking kitchen faucet") == [])
check("words spread over unrelated pages aren't a match", pa.lines("glue sticks for nozzle calibration recipes") == [])

# a newer copy of the book starts it over
os.remove(zim)
zim2 = os.path.join(kdir, "shelf", "3dprinting.stackexchange.com_en_all_2027-01.zim")
make_zim(zim2, [NOZZLE])
sh.open("3dprinting")
check("a newer copy of the book is to do again", pa.todo() == ["3dprinting"], pa.todo())
pa.build()
check("…and replaces the old passages", pa.books()["3dprinting"]["passages"] ==
      pa.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] and not pa.search("glue sticks bed adhesion", 3))

# ---- the brain and the look-up tool -----------------------------------------------------------------------------
from homemind.knowledge import Knowledge  # noqa: E402
k = Knowledge(tempfile.mkdtemp(), {"knowledge_shelf": ["3dprinting"]})
k.shelf, k.shelf_passages = sh, pa
ref = k.reference_lines("How do I fix a clogged nozzle?")
check("the brain's reference block carries the passage", "REFERENCE PASSAGES" in ref and "cold pull" in ref, ref[:300])
check("…marked as community answers to cite", "not checked facts" in ref and "name the source" in ref)
check("the look-up tool gets it too", any("cold pull" in x for x in k.lookup("How do I fix a clogged nozzle?").get(
      "data", [])))
check("a code question is left alone", k.passage_lines("what's the gate code for the printer nozzle shop") == [])
check("the System card shows passages", k.summary()["passages"]["3dprinting"]["done"])


# ---- MCP: what a databases key and a read key can use -----------------------------------------------------------
async def mcp():
    data = tempfile.mkdtemp()
    os.environ["HOME_MIND_DATA"] = data
    os.environ["HOME_MIND_OPTIONS"] = os.path.join(data, "options.json")
    with open(os.environ["HOME_MIND_OPTIONS"], "w") as fh:
        fh.write("{}")
    os.environ.pop("HOME_MIND_OPEN", None)
    from aiohttp.test_utils import TestClient, TestServer
    from homemind import main as M
    M._BAD.clear()
    M._HITS.clear()
    A = M.App()
    async with TestClient(TestServer(M.build(A))) as c:
        for t in A.tasks:
            t.cancel()
        A.knowledge.shelf, A.knowledge.shelf_passages = sh, pa
        dbk = A.tokens.make("pc", "databases")["token"]
        rdk = A.tokens.make("script", "read")["token"]

        async def rpc(tok, method, params=None):
            r = await c.post("/mcp", headers={"Authorization": f"Bearer {tok}"},
                             json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
            return r.status, (await r.json() if r.status == 200 else None)
        st, j = await rpc(dbk, "tools/list")
        names = [t["name"] for t in j["result"]["tools"]] if j else []
        check("a databases key sees only the two database tools", st == 200 and sorted(names) ==
              ["mind_databases", "mind_databases_read"], (st, names))
        st, j = await rpc(dbk, "tools/call", {"name": "mind_databases", "arguments": {"query": "clogged nozzle"}})
        txt = j["result"]["content"][0]["text"] if j else ""
        check("mind_databases returns ranked passages with their source", "cold pull" in txt and "3D Printing" in txt and
              "CC BY-SA" in txt, txt[:300])
        st, j = await rpc(dbk, "tools/call", {"name": "mind_databases_read",
                                              "arguments": {"db": "stackexchange", "id": "3dprinting:" + NOZZLE[0]}})
        txt = j["result"]["content"][0]["text"] if j else ""
        check("mind_databases_read opens the page", "Answer" in txt and "M104" in txt, txt[:200])
        st, j = await rpc(dbk, "tools/call", {"name": "mind_recall", "arguments": {"query": "anything"}})
        check("a databases key can't recall notes", j and j["result"].get("isError") and "not allowed" in
              j["result"]["content"][0]["text"], j)
        st, j = await rpc(rdk, "tools/list")
        names = [t["name"] for t in j["result"]["tools"]] if j else []
        check("a read key has the database tools along with the rest", "mind_databases" in names and
              "mind_recall" in names, names)
        r = await c.get("/api/items", headers={"Authorization": f"Bearer {dbk}"})
        check("a databases key still reaches nothing else in the API", r.status == 403, r.status)

asyncio.run(mcp())

print("\n" + ("all passed" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}"))
sys.exit(1 if FAILS else 0)
