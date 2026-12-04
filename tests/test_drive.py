"""Files (0.56, drive.py): a personal drive kept in the documents folder. Keeping any file, folders, finding by name,
note and the words inside (Word, Excel, PowerPoint, CSV too), files dropped in over the network, rename / move, the
trash, the HTTP routes (a real multipart upload, download, send to phone), and asking for a file by voice ("find my
lease", "send it to my phone"). No network needed.

  python tests/test_drive.py
"""
import asyncio
import base64
import io
import json
import os
import sys
import tempfile
import time
import zipfile

os.environ["HOME_MIND_DATA"] = tempfile.mkdtemp()
os.environ["HOME_MIND_OPTIONS"] = os.path.join(os.environ["HOME_MIND_DATA"], "options.json")
with open(os.environ["HOME_MIND_OPTIONS"], "w") as _fh:     # never the real /share folder
    _fh.write('{"docs_folder": "%s"}' % os.path.join(os.environ["HOME_MIND_DATA"], "docs").replace("\\", "/"))
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "home_mind", "rootfs", "app"))
from homemind.store import Store  # noqa: E402
from homemind.docs import Docs, pages_of  # noqa: E402
from homemind.drive import Drive, clean_folder, clean_name, spoken_name  # noqa: E402
from homemind import ask_actions as AA  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def docx(paras, heading=None):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        body = ""
        if heading:
            body += f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{heading}</w:t></w:r></w:p>'
        body += "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras)
        z.writestr("word/document.xml", f"<w:document><w:body>{body}</w:body></w:document>")
    return b.getvalue()


def xlsx(rows, sheet="Budget"):
    shared, xml_rows = [], []
    for i, r in enumerate(rows, 1):
        cells = []
        for v in r:
            if isinstance(v, str):
                shared.append(v)
                cells.append(f'<c t="s"><v>{len(shared) - 1}</v></c>')
            else:
                cells.append(f"<c><v>{v}</v></c>")
        xml_rows.append(f'<row r="{i}">{"".join(cells)}</row>')
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook><sheets><sheet name="{sheet}" sheetId="1"/></sheets></workbook>')
        z.writestr("xl/sharedStrings.xml", "<sst>" + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet><sheetData>{''.join(xml_rows)}</sheetData></worksheet>")
    return b.getvalue()


def pptx(slides):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for i, t in enumerate(slides, 1):
            z.writestr(f"ppt/slides/slide{i}.xml", f"<p:sld><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>")
    return b.getvalue()


def fresh():
    d = tempfile.mkdtemp()
    st = Store(os.path.join(d, "m.db"))
    root = os.path.join(d, "files")
    dc = Docs(st, root)
    return st, dc, Drive(st, root, dc), root


# ---------- reading the words in office files ----------
secs = pages_of("lease.docx", docx(["Rent is 1450 dollars, due on the 1st &amp; late after the 5th."], "Lease terms"))
check("Word: the heading becomes the section and the text is read", secs and secs[0][1] == "Lease terms" and
      "1450" in secs[0][2] and "&" in secs[0][2], secs)
secs = pages_of("b.xlsx", xlsx([["Rent", 1450], ["Groceries", 300]]))
check("Excel: the sheet's name and its rows, cells joined", secs and secs[0][1] == "Budget" and
      "Rent | 1450" in secs[0][2] and "Groceries | 300" in secs[0][2], secs)
secs = pages_of("talk.pptx", pptx(["Fluid lab results", "Reynolds number 2300"]))
check("PowerPoint: one section per slide", len(secs) == 2 and "Reynolds" in secs[1][2], secs)
secs = pages_of("a.csv", b'name,qty\n"Smith, J",3\n')
check("CSV: a quoted comma stays in its cell", secs and "Smith, J | 3" in secs[0][2], secs)
secs = pages_of("m.eml", b"Subject: Dishwasher warranty\r\nFrom: shop@example.com\r\n\r\nCovered until 2028.\r\n")
check("a saved email: subject as heading, body read", secs and secs[0][1] == "Dishwasher warranty" and
      "2028" in secs[0][2], secs)
try:
    pages_of("bad.docx", b"not a zip")
    check("a broken Word file says so", False)
except ValueError as e:
    check("a broken Word file says so", "not a valid" in str(e), e)

# ---------- names and folders kept safe ----------
check("a name can't climb out of the folder", clean_name("../../etc/passwd") == "passwd")
check("a hidden name isn't kept hidden", not clean_name(".bashrc").startswith("."))
check("a folder can't climb out either", clean_folder("../Taxes/../../2025") == "Taxes/2025")
check("folders keep their nesting", clean_folder("/Taxes\\2025/") == "Taxes/2025")
check("a name is said plainly", spoken_name("Lease_2026-final.pdf") == "Lease 2026 final, a PDF")

# ---------- keeping and finding ----------
st, dc, dv, root = fresh()
lease = dv.add("Lease_2026-final.docx", docx(["Residential lease for 12 Elm St.", "The lease ends on July 31, 2027."]),
               "Housing")
check("a file is kept as a real file in its folder", os.path.isfile(os.path.join(root, "Housing", "Lease_2026-final.docx")))
check("its words were read", lease["words"] > 5, lease)
again = dv.add("Lease copy.docx", docx(["Residential lease for 12 Elm St.", "The lease ends on July 31, 2027."]),
               "Housing")
check("the same file in the same folder isn't kept twice", again.get("already") and again["id"] == lease["id"], again)
card = dv.add("IMG_2041.jpg", b"\xff\xd8\xff\xe0fakejpeg", "Car", note="insurance card front")
w2 = dv.add("W2 2025.pdf", b"%PDF-1.4 broken", "Taxes/2025")
budget = dv.add("budget.xlsx", xlsx([["Rent", 1450], ["Groceries", 300]]), "")
other = dv.add("IMG_2041.jpg", b"\xff\xd8\xff\xe0another", "Car")
check("a different file with the same name gets (2)", other["name"] == "IMG_2041 (2).jpg", other)
check("a picture is kept even though no words are read", card["kind"] == "image" and card["words"] == 0, card)
best, rest = dv.find("my lease")
check("'my lease' finds the lease by its name", best and best["id"] == lease["id"], best)
best, _ = dv.find("insurance card")
check("a photo is found by its note", best and best["id"] == card["id"], best)
best, _ = dv.find("w2")
check("a file whose words can't be read is still found by name", best and best["id"] == w2["id"], best)
best, _ = dv.find("my keys")
check("nothing that isn't there is found", best is None, best)
hits = dv.search("July 31")
check("search finds words inside, with a snippet", hits and hits[0]["id"] == lease["id"] and "[" in hits[0]["snippet"],
      hits)
hits = dv.search("groceries")
check("the words in a spreadsheet are found", hits and hits[0]["id"] == budget["id"], hits)
check("Taxes/2025 shows under Taxes", {"folder": "Taxes", "files": 0} in dv.folders() and
      {"folder": "Taxes/2025", "files": 1} in dv.folders(), dv.folders())
names = [d["name"] for d in dc.list()]
check("files with words are documents too (questions about them get their pages)", "Lease_2026-final.docx" in names and
      "budget.xlsx" in names and "IMG_2041.jpg" not in names, names)
check("a question about the lease gets the lease's page", "July 31, 2027" in dc.lines("when does the lease end"),
      dc.lines("when does the lease end"))

# ---------- moving, notes, trash ----------
m = dv.move(lease["id"], folder="Housing/Old", name="Lease 2026")
check("rename keeps the extension and moves the file", m["rel"] == "Housing/Old/Lease 2026.docx" and
      os.path.isfile(os.path.join(root, m["rel"])) and not os.path.exists(os.path.join(root, lease["rel"])), m)
check("the document follows the move", any(d["path"].endswith("Housing/Old/Lease 2026.docx") for d in dc.list()),
      dc.list())
dv.set_note(m["id"], "apartment contract")
best, _ = dv.find("apartment contract")
check("a note added later finds it", best and best["id"] == m["id"], best)
r = dv.remove(m["id"])
check("delete moves it to the trash", r["removed"] and os.path.isfile(os.path.join(root, ".trash", r["trash"])), r)
check("a deleted file is no longer found or a document", dv.find("lease")[0] is None and
      not any("Lease" in d["name"] for d in dc.list()))
check("the trash lists it with its old folder", dv.trash() and dv.trash()[0]["folder"] == "Housing/Old", dv.trash())
back = dv.restore(r["trash"])
check("put back where it was", back["rel"] == "Housing/Old/Lease 2026.docx" and dv.find("lease")[0], back)
old = os.path.join(root, ".trash", "20200101-000000__x.txt")
open(old, "w").write("old")
os.utime(old, (time.time() - 40 * 86400, time.time() - 40 * 86400))
dv.scan()
check("the trash is emptied after 30 days", not os.path.exists(old))

# ---------- a whole folder to the trash (0.71: drag a folder to the Trash) ----------
a1 = dv.add("a.txt", b"alpha", "Proj")
a2 = dv.add("b.txt", b"beta", "Proj/Sub")
os.makedirs(os.path.join(root, "Proj", "Empty"), exist_ok=True)
rf = dv.remove_folder("Proj")
check("a folder and its folders go to the trash, file by file", rf["files"] == 2 and len(rf["trash"]) == 2 and
      all(os.path.isfile(os.path.join(root, ".trash", t)) for t in rf["trash"]), rf)
check("the emptied folders are gone", rf["gone"] and not os.path.exists(os.path.join(root, "Proj")) and
      not any(f["folder"].startswith("Proj") for f in dv.folders()), dv.folders())
for t in rf["trash"]:
    dv.restore(t)
check("putting them all back rebuilds the folders", os.path.isfile(os.path.join(root, "Proj", "a.txt")) and
      os.path.isfile(os.path.join(root, "Proj", "Sub", "b.txt")))
try:
    dv.remove_folder("")
    check("no folder named, nothing removed", False)
except ValueError:
    check("no folder named, nothing removed", True)
try:
    dv.remove_folder("../etc")
    check("a path outside the files folder is refused", False)
except (ValueError, KeyError):
    check("a path outside the files folder is refused", os.path.isdir("/etc"))
st_ = dv.stats()
check("stats give the drive's total and how much is used", st_["total"] and st_["used"] is not None and
      0 <= st_["used_pct"] <= 100 and st_["total_text"], st_)

# ---------- the folder changed by hand (Samba) ----------
p = os.path.join(root, "Manuals", "Dishwasher manual.txt")
os.makedirs(os.path.dirname(p))
open(p, "w").write("To clean the filter, twist it counter-clockwise.")
os.utime(p, (time.time() - 60, time.time() - 60))
r = dv.scan()
check("a file copied in over the network is found", r["added"] == 1 and dv.find("dishwasher manual")[0], r)
open(os.path.join(root, "Manuals", "._Dishwasher manual.txt"), "w").write("mac junk")
open(os.path.join(root, "Manuals", "~$draft.docx"), "w").write("office lock")
r = dv.scan()
check("hidden and lock files are left out", r["added"] == 0, r)
os.remove(p)
r = dv.scan()
check("a file removed by hand is forgotten", r["removed"] == 1 and dv.find("dishwasher manual")[0] is None, r)
dc.scan()
check("the documents scan doesn't read the trash", not any(".trash" in (d["path"] or "") for d in dc.list()))


# ---------- by voice / the ask bar ----------
class FakeHA:
    def __init__(self):
        self.pushed = []
        self.token = "t"
        self.session = None

    async def push(self, target, data, tier="routine", now=False, batch=False):
        self.pushed.append((target, data, tier, now))
        return "sent"

    async def get_json(self, path, params=None):
        return [{"domain": "notify", "services": {"mobile_app_yitz_iphone": {}, "persistent_notification": {}}}]


class FakeApp:
    def __init__(self, st, dv):
        self.mind = type("M", (), {"store": st})()
        self.drive = dv
        self.ha = FakeHA()
        self._own_slug = "220ab8a9_home_mind"

    def phone_of(self, who):
        return None


app = FakeApp(st, dv)


def say(text, voice=True, who="Yitz", conv="c1", scope="admin"):
    return asyncio.run(AA.dispatch(app, {"question": text, "voice": voice, "conversation_id": conv}, who, None, scope))


r = say("Find my lease")
check("'find my lease' names the file and its folder", r and "Lease 2026" in r["answer"] and "Housing" in r["answer"],
      r)
check("by voice it offers to send it, and keeps listening", r and "phone" in r["answer"] and r.get("continue"), r)
r = say("yes")
check("'yes' sends it to the phone", r and r.get("sent") and app.ha.pushed, r)
tgt, data, tier, now = app.ha.pushed[-1]
check("to the phone app, at once", tgt == "notify.mobile_app_yitz_iphone" and tier == "important" and now, app.ha.pushed)
check("the notification opens the file in the panel",
      data["data"]["url"] == f"/hassio/ingress/220ab8a9_home_mind/files/{back['id']}", data)
r = say("yes")
check("a second 'yes' isn't taken as another send", r is None or not r.get("sent"), r)
r = say("Where's my insurance card?")
check("'where's my insurance card?' finds the photo by its note", r and "IMG 2041" in r["answer"] and r.get("file", {}).get("name") == "IMG_2041.jpg", r)
r = say("send my budget spreadsheet to my phone", voice=False)
check("'send my budget spreadsheet to my phone' sends it", r and r.get("sent") and "budget" in
      app.ha.pushed[-1][1]["message"], r)
r = say("send it to my phone")
check("'send it to my phone' sends the last file found", r and r.get("sent"), r)
r = say("what's in my Taxes folder", voice=False)
check("a folder's files are listed", r and "W2 2025.pdf" in r["answer"], r)
r = say("find my passport scan")
check("asked for a file that isn't there: says so", r and "don't see a file" in r["answer"], r)
check("'find my keys' isn't taken for a file", say("find my keys") is None)
check("'open the garage door' isn't taken for a file", say("open the garage door") is None)
check("'where is my phone' isn't taken for a file", say("where is my phone") is None)
check("'send mom a text' isn't taken for a file", say("send mom a text") is None)
r = say("find my lease", scope="read")
check("a read-only token can find a file but isn't offered a send", r and "phone" not in r["answer"], r)
check("a read-only token can't send one", say("send my lease to my phone", scope="read") is None or
      not say("send my lease to my phone", scope="read").get("sent"))
check("a guest gets nothing from the files", say("find my lease", who="") is None)
r = say("the lease", voice=False)
check("plain words aren't a file request", r is None or r.get("via") != "files", r)


# ---------- the HTTP routes (a real server: multipart upload, download) ----------
def http_checks():
    try:
        from aiohttp import FormData
        from aiohttp.test_utils import TestClient, TestServer
        from homemind import main as M
    except ImportError:
        print("ok   (aiohttp not installed: skipped the HTTP checks)")
        return
    A = M.App()
    A.token = "main-token"

    async def run():
        await A.on_start(None)
        for t in A.tasks:
            t.cancel()
        A.drive.root = A.docs.folder = os.path.realpath(tempfile.mkdtemp())
        client = TestClient(TestServer(M.build(A)))
        await client.start_server()
        h = {"X-Home-Mind-Token": "main-token"}
        try:
            fd = FormData()
            fd.add_field("folder", "Receipts")
            fd.add_field("note", "new couch")
            fd.add_field("file", b"%PDF-1.4 receipt", filename="couch receipt.pdf", content_type="application/pdf")
            fd.add_field("file", docx(["Warranty for the couch: 5 years."]), filename="warranty.docx")
            r = await client.post("/api/files", data=fd, headers=h)
            up = await r.json()
            check("multipart upload keeps both files in the folder", r.status == 200 and len(up) == 2 and
                  all(x.get("folder") == "Receipts" for x in up), up)
            check("the note goes on each", all(x.get("note") == "new couch" for x in up), up)
            r = await client.get(f"/api/files/{up[0]['id']}/raw", headers=h)
            body = await r.read()
            check("the file comes back byte for byte, shown inline", body == b"%PDF-1.4 receipt" and
                  r.headers.get("Content-Disposition", "").startswith("inline") and
                  r.headers.get("Content-Type") == "application/pdf", (r.status, dict(r.headers)))
            r = await client.get(f"/api/files/{up[1]['id']}/raw?download=1", headers=h)
            check("?download=1 downloads it", r.headers.get("Content-Disposition", "").startswith("attachment"),
                  dict(r.headers))
            r = await client.get("/api/files?q=warranty", headers=h)
            d = await r.json()
            check("search over HTTP finds the words inside", d["files"] and d["files"][0]["name"] == "warranty.docx", d)
            r = await client.get("/api/files", headers=h)
            d = await r.json()
            check("the list has the folder and the stats", {"folder": "Receipts", "files": 2} in d["folders"] and
                  d["stats"]["files"] == 2, d)
            r = await client.post("/api/files", json={"name": "note.txt", "folder": "Misc",
                                                       "data": base64.b64encode(b"gate code is on the fridge").decode()},
                                  headers=h)
            d = await r.json()
            check("JSON upload with base64", r.status == 200 and d[0]["name"] == "note.txt", d)
            r = await client.post(f"/api/files/{d[0]['id']}", json={"name": "gate.txt", "folder": "House"}, headers=h)
            d2 = await r.json()
            check("rename and move over HTTP", d2.get("rel") == "House/gate.txt", d2)
            r = await client.delete(f"/api/files/{d2['id']}", headers=h)
            check("delete over HTTP", (await r.json()).get("removed"))
            made = []
            for nm, fo in (("bracket.STL", "Prints/Parts"), ("vase.3mf", "Prints"), ("cube.obj", "")):
                r = await client.post("/api/files", json={"name": nm, "folder": fo,
                                                           "data": base64.b64encode(b"solid x\nendsolid x\n").decode()},
                                      headers=h)
                made.append((await r.json())[0])
            r = await client.get("/api/files?ext=stl,3mf,obj", headers=h)
            d = await r.json()
            names = sorted(f["name"] for f in d.get("files", []))
            check("?ext= lists the 3D models from every folder and nothing else (the plate page)",
                  names == ["bracket.STL", "cube.obj", "vase.3mf"], d)
            check("each model has its folder and id for the plate page",
                  all("id" in f and "folder" in f for f in d["files"]), d)
            r = await client.get("/api/files?ext=stl;drop table", headers=h)
            check("?ext= ignores anything that isn't an extension", (await r.json()).get("files") == [])
            for x in made:
                await client.delete(f"/api/files/{x['id']}", headers=h)
            r = await client.get("/api/files/999999/raw", headers=h)
            check("a missing file is a 404", r.status == 404, r.status)
            r = await client.get("/api/files/1/raw")
            check("no token, no file", r.status == 401, r.status)
            r = await client.get(f"/files/{up[0]['id']}", headers=h)
            t = await r.text()
            check("the phone link opens the panel with the file", f"?file={up[0]['id']}" in t, t)
            html_up = FormData()
            html_up.add_field("file", b"<script>alert(1)</script>", filename="x.html", content_type="text/html")
            r = await client.post("/api/files", data=html_up, headers=h)
            x = (await r.json())[0]
            r = await client.get(f"/api/files/{x['id']}/raw", headers=h)
            check("an uploaded web page is downloaded, sandboxed, never run in the panel",
                  r.headers.get("Content-Disposition", "").startswith("attachment") and
                  "sandbox" in r.headers.get("Content-Security-Policy", ""), dict(r.headers))
        finally:
            await client.close()
    asyncio.run(run())


http_checks()

print()
print("ALL FILES (DRIVE) CHECKS PASSED" if not FAILS else f"{len(FAILS)} failed")
sys.exit(1 if FAILS else 0)
