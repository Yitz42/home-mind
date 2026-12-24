"""Research papers (papers.py): arXiv's OAI-PMH pages read into papers.db a month at a time, the pace arXiv asks for
(one request every three seconds, Retry-After on a 503), a harvest cut off by the window carrying on from the month
it stopped in, weekly updates and deleted records, which questions get paper lines and what the lines say, and the
Library part that runs it."""
import asyncio
import datetime as dt
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import papers as P  # noqa: E402
from homemind import library as L  # noqa: E402

FAILS = []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got!r}"))
    if not ok:
        FAILS.append(name)


HEAD = ('<?xml version="1.0" encoding="UTF-8"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
        '<responseDate>2026-12-02T00:00:00Z</responseDate><request verb="ListRecords">http://oaipmh.arxiv.org/oai'
        '</request>')


def rec(aid, title, abstract, authors=(("Ada", "Lovelace"),), created="2023-07-22", cats="cond-mat.supr-con"):
    au = "".join(f"<author><keyname>{k}</keyname><forenames>{f}</forenames></author>" for f, k in authors)
    return (f'<record><header><identifier>oai:arXiv.org:{aid}</identifier><datestamp>2023-08-01</datestamp>'
            f'<setSpec>physics:cond-mat</setSpec></header><metadata><arXiv xmlns="http://arxiv.org/OAI/arXiv/" '
            f'xsi:schemaLocation="x" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><id>{aid}</id>'
            f'<created>{created}</created><authors>{au}</authors><title>{title}</title><categories>{cats}'
            f'</categories><license>http://creativecommons.org/licenses/by/4.0/</license><abstract>  {abstract}\n'
            f'  </abstract></arXiv></metadata></record>')


def gone(aid):
    return (f'<record><header status="deleted"><identifier>oai:arXiv.org:{aid}</identifier>'
            f'<datestamp>2024-01-02</datestamp></header></record>')


def page(records, token=None, size=None):
    t = ""
    if token is not None:
        t = f'<resumptionToken cursor="0" completeListSize="{size or 3}">{token}</resumptionToken>'
    return (HEAD + "<ListRecords>" + "".join(records) + t + "</ListRecords></OAI-PMH>").encode()


def error(code):
    return (HEAD + f'<error code="{code}">no</error></OAI-PMH>').encode()


LK99 = rec("2307.12008", "The First Room-Temperature Ambient-Pressure Superconductor",
           "For the first time in the world, we succeeded in synthesizing the room-temperature superconductor "
           "working at ambient pressure with a modified lead-apatite structure.",
           (("Sukbae", "Lee"), ("Ji-Hoon", "Kim"), ("Young-Wan", "Kwon")))
GRAPHENE = rec("0410550", "Electric Field Effect in Atomically Thin Carbon Films",
               "We describe monocrystalline graphitic films, which are a few atoms thick but are nonetheless stable "
               "under ambient conditions.", (("K. S.", "Novoselov"), ("A. K.", "Geim")), "2004-10-22",
               "cond-mat.mtrl-sci")
DARK = rec("1807.06209", "Planck 2018 results. VI. Cosmological parameters",
           "We present cosmological parameter results from the final full-mission Planck measurements of the CMB "
           "anisotropies, and dark matter density.", (("N.", "Aghanim"),), "2018-07-17", "astro-ph.CO")


class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    async def sleep(self, s):
        self.slept.append(s)
        self.t += s


def main():
    check("the months start at arXiv's earliest datestamp and stop at today",
          P.months(dt.date(2005, 11, 3)) == [("2005-09-16", "2005-09-30"), ("2005-10-01", "2005-10-31"),
                                              ("2005-11-01", "2005-11-03")], P.months(dt.date(2005, 11, 3)))
    check("a leap February", ("2024-02-01", "2024-02-29") in P.months(dt.date(2024, 3, 1)))

    recs, dels, tok, err = P.parse_page(page([LK99, gone("1111.0001")], token="abc"))
    r = recs[0]
    check("parse: id, title, year, first category, authors in order",
          (r["id"], r["year"], r["cats"], r["authors"]) == ("2307.12008", 2023, "cond-mat.supr-con",
                                                            "Sukbae Lee, Ji-Hoon Kim, Young-Wan Kwon"), r)
    check("parse: the abstract's spaces tidied", r["abstract"].startswith("For the first time") and
          r["abstract"].endswith("structure."), r["abstract"])
    check("parse: deleted records and the token", dels == ["1111.0001"] and tok == "abc" and err is None,
          (dels, tok, err))
    check("parse: noRecordsMatch is an error code", P.parse_page(error("noRecordsMatch"))[3] == "noRecordsMatch")
    check("parse: the last page has no token", P.parse_page(page([DARK], token=""))[2] is None)

    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "papers.db")
    today = dt.date(2005, 11, 20)
    base = P.OAI + "?verb=ListRecords&metadataPrefix=arXiv"
    pages = {
        base + "&from=2005-09-16&until=2005-09-30": [(200, {}, page([LK99], token="t1"))],
        P.OAI + "?verb=ListRecords&resumptionToken=t1": [(503, {"Retry-After": "20"}, b""),
                                                         (200, {}, page([GRAPHENE], token=""))],
        base + "&from=2005-10-01&until=2005-10-31": [(200, {}, error("noRecordsMatch"))],
        base + "&from=2005-11-01&until=2005-11-20": [(200, {}, page([DARK]))],
    }
    asked = []
    clock = Clock()
    window = {"open": True, "close_after": None}

    async def get(url):
        asked.append(url)
        if window["close_after"] is not None and len(asked) >= window["close_after"]:
            window["open"] = False
        clock.t += 0.5
        return pages[url].pop(0)

    states = []
    h = P.Harvester(path, get, lambda: window["open"], lambda **kw: states.append(kw), clock.sleep, clock.now,
                    lambda: today)
    # the window closes after the first request: the September month isn't finished and isn't marked done
    window["close_after"] = 1
    ok = asyncio.run(h.run())
    check("window closed: paused, nothing marked done", ok is False and P.state(path)["full"] is None and
          P.state(path)["papers"] == 1, P.state(path))
    pages[base + "&from=2005-09-16&until=2005-09-30"] = [(200, {}, page([LK99], token="t1"))]
    window.update(open=True, close_after=None)
    asked.clear()
    clock.slept.clear()
    h = P.Harvester(path, get, lambda: window["open"], lambda **kw: states.append(kw), clock.sleep, clock.now,
                    lambda: today)
    ok = asyncio.run(h.run())
    st = P.state(path)
    check("the next night starts the unfinished month over and finishes", ok and st["papers"] == 3 and
          st["full"] == "2005-11-20", st)
    check("one request every three seconds, and Retry-After waited out",
          20 in clock.slept and all(s <= 3.0 or s == 20 for s in clock.slept) and
          sum(1 for s in clock.slept if 2.4 < s <= 3.0) >= 3, clock.slept)
    check("the months in order, each through its resumption token", asked == [
        base + "&from=2005-09-16&until=2005-09-30", P.OAI + "?verb=ListRecords&resumptionToken=t1",
        P.OAI + "?verb=ListRecords&resumptionToken=t1", base + "&from=2005-10-01&until=2005-10-31",
        base + "&from=2005-11-01&until=2005-11-20"], asked)
    check("progress names the month and how many are left",
          any(s.get("month") == "2005-11" and s.get("months_left") == 1 for s in states), states)
    check("not due right after", not P.due(path))
    check("due again after a week", P.due(path, now=__import__("time").time() + 8 * 86400))

    # the weekly update: what changed since the day before the last run, a changed title and a deleted paper
    today = dt.date(2005, 11, 28)
    changed = LK99.replace("The First Room-Temperature Ambient-Pressure Superconductor",
                           "The First Room-Temperature Ambient-Pressure Superconductor (withdrawn claims)")
    pages[base + "&from=2005-11-19"] = [(200, {}, page([changed, gone("1807.06209")]))]
    asked.clear()
    h = P.Harvester(path, get, lambda: True, lambda **kw: None, clock.sleep, clock.now, lambda: today)
    ok = asyncio.run(h.run())
    check("the update asks only from the day before the last run", ok and asked == [base + "&from=2005-11-19"],
          asked)
    pp = P.Papers(path)
    check("a deleted paper goes, a changed one is replaced", pp.count() == 2 and
          "withdrawn claims" in pp.search("superconductor")[0]["title"], pp.search("superconductor"))
    check("the index follows the change: no hit for the deleted one", pp.search("cosmological parameters") == [])

    lines = pp.lines("Are there any papers on room-temperature superconductors?")
    check("lines: title, first author et al., year, arXiv id, category and the abstract",
          lines and lines[0].startswith("- The First Room-Temperature") and "(Sukbae Lee et al., 2023)" in lines[0]
          and "[arXiv 2307.12008, cond-mat.supr-con]" in lines[0] and "lead-apatite" in lines[0], lines)
    lines = pp.lines("Find arXiv papers about graphene films")
    check("lines: two authors named, old-style id", lines and "(K. S. Novoselov and A. K. Geim, 2004)" in lines[0]
          and "[arXiv 0410550" in lines[0], lines)
    check("lines: by author", pp.search("Geim graphitic")[0]["id"] == "0410550")
    check("lines: most of the words when no paper has them all",
          pp.search("graphene carbon films unicorns")[0]["id"] == "0410550")
    check("lines: nothing without a question about papers", pp.lines("Tell me about graphene") == [])
    check("lines: not for a paper of your own", pp.lines("Help me write a paper on graphene") == [])
    check("lines: odd punctuation doesn't break the search", isinstance(pp.search('what "about" (AND) * graphene?'),
                                                                        list))

    for q in ("What does the research say about dark matter?", "Any recent research on large language models?",
              "Is there research into fusion reactors?", "What papers has Hinton written about capsules?",
              "Any studies on intermittent fasting?"):
        check(f"wanted: {q}", P.wanted(q))
    for q in ("Turn on the study lights", "Add paper towels to the list", "What is the capital of France?",
              "Write a paper on World War II", "Help me finish my paper on climate"):
        check(f"not wanted: {q}", not P.wanted(q))

    # the Library part: on by default, due until the harvest is complete, opened once papers are in
    kd = os.path.join(tmp, "k")
    os.makedirs(kd)
    lib = L.Library(kd, {"knowledge_travel": False, "knowledge_local": False, "knowledge_books": False})
    check("library: papers wanted by default and due", lib.want["papers"] and lib.due())
    off = L.Library(os.path.join(tmp, "k2"), {"knowledge_travel": False, "knowledge_local": False,
                                              "knowledge_books": False, "knowledge_papers": False, "knowledge_foodfacts": False, "knowledge_exercises": False, "knowledge_recalls": False, "knowledge_medlineplus": False, "knowledge_shelf": []})
    check("library: switched off, nothing due", not off.due())
    pp.db.close()
    os.replace(path, os.path.join(kd, "papers.db"))
    for ext in ("-wal", "-shm"):
        if os.path.exists(path + ext):
            os.replace(path + ext, os.path.join(kd, "papers.db" + ext))
    lib.open()
    check("library: the papers part opens", lib.parts_ready()["papers"] is True, lib.parts_ready())
    lines = lib.lines("Are there any papers on room-temperature superconductors?")
    check("library: paper lines in the library's lines", lines and "arXiv 2307.12008" in lines[0], lines)
    check("library: travel questions don't get papers", not any("arXiv" in x for x in lib.lines("What to see in Rome")))
    check("library: the block names arXiv", "arXiv abstracts" in L.block(lines) and
          L.block(lines).startswith(L.BLOCK_TAG))
    check("library: wanted covers papers", L.wanted("Any papers on graphene?"))

    class FakeLocal:
        def lines(self, q, home=None, town=None):
            return ["- nearest energy [OpenStreetMap, straight-line from home]: Lumina, 27 mi northeast"]
    lib.local = FakeLocal()
    lines = lib.lines("Are there any papers on room-temperature superconductors?")
    check("library: 'are there any papers' gets papers, not a nearby place", lines and "arXiv" in lines[0], lines)
    lines = lib.lines("Are there any papers on unicorn sightings near me?")
    check("library: no paper matches, so the place lines stand", lines and "OpenStreetMap" in lines[0], lines)

    if FAILS:
        print("FAILED:", FAILS)
        sys.exit(1)
    print("PAPERS OK")


if __name__ == "__main__":
    main()
