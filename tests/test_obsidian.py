"""Obsidian (0.76, obsidian.py): the Obsidian vault kept in step by Obsidian Sync, inside Files. A fake `ob` (Obsidian's
headless client) stands in for the real one: signing in (with and without 2FA), listing vaults, setting one up (with
its encryption password), continuous sync bringing a note in (found by its words and #tags at once), editing a note
(and not overwriting one that changed meanwhile), a new note, [[links]], the HTTP routes and that passwords never
show. No network needed.

  python tests/test_obsidian.py
"""
import asyncio
import json
import os
import stat
import sys
import tempfile
import time

os.environ["HOME_MIND_DATA"] = tempfile.mkdtemp()
os.environ["HOME_MIND_OPTIONS"] = os.path.join(os.environ["HOME_MIND_DATA"], "options.json")
DOCS = os.path.join(os.environ["HOME_MIND_DATA"], "docs")
with open(os.environ["HOME_MIND_OPTIONS"], "w") as _fh:     # never the real /share folder
    json.dump({"docs_folder": DOCS}, _fh)
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "home_mind", "rootfs", "app"))

# ---------------------------------------------------------------- a fake `ob`
FAKE = os.path.join(tempfile.mkdtemp(), "ob")
with open(FAKE, "w") as fh:
    fh.write(r'''#!/usr/bin/env python3
import json, os, sys, time
a = sys.argv[1:]
cfg = os.path.join(os.environ["XDG_CONFIG_HOME"], "obsidian-headless")
tok = os.path.join(cfg, "auth_token")
os.makedirs(cfg, exist_ok=True)
def opt(k):
    return a[a.index(k) + 1] if k in a else None
def need_login():
    if not os.path.exists(tok):
        print('No account logged in. Run "ob login" first.'); sys.exit(2)
cmd = a[0]
if cmd == "--help":
    print("Usage: ob"); sys.exit(0)
if cmd == "login":
    pw = sys.stdin.read().strip()
    if pw != "hunter2":
        print("Login failed: Invalid email or password."); sys.exit(1)
    if opt("--email") == "two@x.com" and not opt("--mfa"):
        sys.exit(0)                     # the real ob stops without a word when it needs the code and can't ask
    if opt("--email") == "two@x.com" and opt("--mfa") != "123456":
        print("2FA code is incorrect."); sys.exit(1)
    open(tok, "w").write("t0k")
    print(f"Logged in as Yitz ({opt('--email')})"); sys.exit(0)
if cmd == "logout":
    if os.path.exists(tok): os.remove(tok)
    print("Logged out."); sys.exit(0)
if cmd == "sync-list-remote":
    need_login()
    print(json.dumps({"vaults": [{"id": "v1", "name": "Second Brain", "region": "us"}],
                      "shared": [{"id": "v2", "name": "Family", "region": "us"}]})); sys.exit(0)
if cmd == "sync-setup":
    need_login()
    pw = sys.stdin.read().strip()
    if opt("--vault") == "v1" and not pw:
        print("Password not provided."); sys.exit(2)
    if opt("--vault") == "v1" and pw != "e2e-pass":
        print("Failed to validate password."); sys.exit(1)
    os.makedirs(os.path.join(cfg, "sync", opt("--vault")), exist_ok=True)
    open(os.path.join(cfg, "sync", opt("--vault"), "config.json"), "w").write(json.dumps({"path": opt("--path")}))
    open(os.path.join(cfg, "vaultpath"), "w").write(opt("--path"))
    print("Vault configured successfully!"); sys.exit(0)
if cmd == "sync":
    need_login()
    p = opt("--path")
    print("Connecting...", flush=True)
    with open(os.path.join(p, "From the phone.md"), "w") as f:
        f.write("---\ntags: [garden]\naliases: [Tomato plan]\n---\nPlant the zucchini after the frost. #seeds\n")
    t = time.time() - 3600                  # as Obsidian Sync does: the note keeps the time it was last changed
    os.utime(os.path.join(p, "From the phone.md"), (t, t))
    print("Downloaded From the phone.md", flush=True)
    print("  + From the phone.md", flush=True)
    print("Fully synced", flush=True)
    time.sleep(3600)
if cmd == "sync-unlink":
    print("Vault unlinked."); sys.exit(0)
print("unknown command"); sys.exit(1)
''')
os.chmod(FAKE, os.stat(FAKE).st_mode | stat.S_IEXEC)
os.environ["HOME_MIND_OB"] = FAKE

from homemind.store import Store  # noqa: E402
from homemind.docs import Docs  # noqa: E402
from homemind.drive import Drive  # noqa: E402
from homemind import obsidian as O  # noqa: E402
from homemind.tokens import needed  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


# ---------------------------------------------------------------- Obsidian's Markdown
note = "---\ntitle: Seeds\ntags:\n  - garden\n  - todo/spring\naliases: Seed list\n---\n# Seeds\nBuy #heirloom ones.\n" \
       "```\n#notatag\n```\nSee [[Garden plan]] and [[Beds#North|the north bed]], ![[photo.jpg]].\n"
props, body = O.front_matter(note)
check("the properties block is read", props.get("title") == "Seeds" and props.get("tags") == ["garden", "todo/spring"],
      props)
check("the rest of the note is what's left", body.startswith("# Seeds"), body[:20])
check("tags from the properties and the text, not from code", O.tags_of(note) == ["garden", "todo/spring", "heirloom"],
      O.tags_of(note))
check("links to notes, not to pictures", O.links_of(note) == ["Garden plan", "Beds"], O.links_of(note))
check("a note is found by its aliases and tags", "Seed list" in O.search_words(note) and
      "todo spring" in O.search_words(note), O.search_words(note))
check("a vault's folder is safe on disk", O.vault_folder('My: "Vault"/x') == "Obsidian/My Vaultx" and
      O.vault_folder("..") == "Obsidian/Vault", O.vault_folder('My: "Vault"/x'))
_o = O.Obsidian(None, "", tempfile.mkdtemp(), ob="/bin/true")
_o.last, _o.tail, _o.changed = {}, [], False
_o._line("Accepted Notes/Probability of Error Type 2.md")
_o._line("Downloaded Notes/Failed experiments.md")
check("a note named Error or Failed isn't a sync error", not _o.last.get("error") and _o.changed, _o.last)
_o._line("Sync error: Disconnected")
check("a real sync error is shown", _o.last.get("error") == "Sync error: Disconnected", _o.last)
_o._line("Fully synced")
check("and cleared once fully synced", not _o.last.get("error"), _o.last)
check("only an admin reaches the Obsidian account", needed("POST", "/api/obsidian/login") == "admin" and
      needed("GET", "/api/obsidian") == "admin")

# ---------------------------------------------------------------- notes edited in Files
store = Store(os.path.join(os.environ["HOME_MIND_DATA"], "t.db"))
root = os.path.realpath(tempfile.mkdtemp())
docs = Docs(store, root)
drive = Drive(store, root, docs)
os.makedirs(os.path.join(root, "Obsidian", "Second Brain", "Garden"))
os.makedirs(os.path.join(root, "Obsidian", "Second Brain", ".obsidian"))
with open(os.path.join(root, "Obsidian", "Second Brain", "Garden", "Garden plan.md"), "w") as fh:
    fh.write("Beds go along the fence. #garden\n")
with open(os.path.join(root, "Obsidian", "Second Brain", "Home.md"), "w") as fh:
    fh.write("Start here: [[Garden plan]] and [[Nowhere]].\n")
with open(os.path.join(root, "Obsidian", "Second Brain", ".obsidian", "app.json"), "w") as fh:
    fh.write("{}")
with open(os.path.join(root, "Garden plan.md"), "w") as fh:
    fh.write("an older one outside the vault")
for dp, _, fs in os.walk(root):            # Files waits for a file to sit still for 5 seconds before reading it
    for f in fs:
        os.utime(os.path.join(dp, f), (time.time() - 60, time.time() - 60))
drive.scan()
found = drive.search("fence")
check("vault notes are searched by the words inside", found and found[0]["name"] == "Garden plan.md", found)
check("Obsidian's own settings folder stays out of Files",
      not any(".obsidian" in f["folder"] for f in drive.list()))
home = next(f for f in drive.list() if f["name"] == "Home.md")
plan = drive.resolve(home["id"], "Garden plan")
check("a [[link]] goes to the note in the same vault", plan["folder"] == "Obsidian/Second Brain/Garden", plan)
try:
    drive.resolve(home["id"], "Nowhere")
    check("a link to a missing note says so", False)
except KeyError:
    check("a link to a missing note says so", True)
t = drive.read_text(plan["id"])
check("a note opens for editing with its version", t["text"].startswith("Beds go") and len(t["sha"]) == 64, t)
r = drive.write_text(plan["id"], "Beds go along the fence.\r\nAdd a trellis. #garden\n", t["sha"])
with open(os.path.join(root, "Obsidian", "Second Brain", "Garden", "Garden plan.md")) as fh:
    on_disk = fh.read()
check("saving writes the note (with plain line ends)", on_disk == "Beds go along the fence.\nAdd a trellis. #garden\n",
      on_disk)
check("and it's found by its new words", drive.search("trellis") and drive.search("trellis")[0]["id"] == plan["id"])
check("nothing half-written is left in the vault", not any(n.endswith(".part") for _, _, fs in
                                                             os.walk(os.path.join(root, "Obsidian")) for n in fs))
try:
    drive.write_text(plan["id"], "mine", t["sha"])     # the old version: changed since
    check("a note changed meanwhile isn't overwritten", False)
except ValueError as e:
    check("a note changed meanwhile isn't overwritten", str(e) == "changed")
with open(os.path.join(root, "Obsidian", "Second Brain", "Garden", "Garden plan.md")) as fh:
    check("and it still holds the other version", "trellis" in fh.read())
n = drive.new_note("Obsidian/Second Brain/Garden", "Watering", "Every other day. #garden")
check("a new note is Markdown in its folder", n["name"] == "Watering.md" and
      os.path.exists(os.path.join(root, "Obsidian", "Second Brain", "Garden", "Watering.md")), n)
n2 = drive.new_note("Obsidian/Second Brain/Garden", "Watering")
check("a second one with the name doesn't replace it", n2["name"] != "Watering.md", n2)
check("a tag finds notes", any(f["name"] == "Watering.md" for f in drive.search("garden")), drive.search("garden"))
deep = "Obsidian/Second Brain/" + "/".join(["A long folder name for projects and areas " + str(i) for i in range(5)])
dn = drive.new_note(deep, "A note with a long name about the garden beds and the watering plan")
gone = drive.remove(dn["id"])
check("a note deep in a vault goes to the trash", len(gone["trash"].encode()) <= 255 and
      any(t["trash"] == gone["trash"] and t["folder"] == deep for t in drive.trash()), gone)
back = drive.restore(gone["trash"])
check("and comes back to its own folder", back["folder"] == deep and back["name"] == dn["name"], back)
try:
    drive.new_note("Misc", "  ")
    check("a new note needs a name", False)
except ValueError:
    check("a new note needs a name", True)
try:
    pdf = drive.add("x.pdf", b"%PDF-1.4", "Misc")
    drive.read_text(pdf["id"])
    check("only text files open in the editor", False)
except ValueError:
    check("only text files open in the editor", True)


# ---------------------------------------------------------------- signing in and syncing
os.rename(os.path.join(root, "Obsidian", "Second Brain"), os.path.join(root, "Obsidian", "Earlier"))
drive.scan()


async def sync_checks():
    data = tempfile.mkdtemp()
    seen = []
    ob = O.Obsidian(store, root, data, on_change=lambda: seen.append(drive.scan()))
    st = ob.status()
    check("before signing in: not signed in, nothing syncing", st["available"] and not st["signed_in"] and
          not st["running"], st)
    try:
        await ob.login("me@x.com", "wrong")
        check("a wrong password is refused", False)
    except ValueError as e:
        check("a wrong password is refused, without the password", "Invalid" in str(e) and "wrong" not in str(e), e)
    r = await ob.login("two@x.com", "hunter2")
    check("an account with 2FA asks for the code", r.get("need_mfa") and not ob.signed_in(), r)
    try:
        await ob.login("two@x.com", "hunter2", "000000")
        check("a wrong code says so", False)
    except ValueError as e:
        check("a wrong code says so", "2FA" in str(e), e)
    r = await ob.login("two@x.com", "hunter2", "123 456")
    check("with the code it signs in", r.get("ok") and ob.signed_in() and r["account"] == "Yitz", r)
    vs = await ob.remotes()
    check("the account's vaults are listed (shared ones too)", [v["id"] for v in vs] == ["v1", "v2"] and
          vs[1]["shared"], vs)
    r = await ob.connect("v1")
    check("a vault with end-to-end encryption asks for its password", r.get("need_password"), r)
    try:
        await ob.connect("v1", "nope")
        check("a wrong vault password is refused", False)
    except ValueError as e:
        check("a wrong vault password is refused", "encryption password" in str(e), e)
    os.makedirs(os.path.join(root, "Obsidian", "Family"))
    with open(os.path.join(root, "Obsidian", "Family", "mine.txt"), "w") as fh:
        fh.write("not from Obsidian")
    try:
        await ob.connect("v2")
        check("a folder already full of other things isn't synced over", False)
    except ValueError as e:
        check("a folder already full of other things isn't synced over", "already has a folder" in str(e), e)
    r = await ob.connect("v1", "e2e-pass")
    check("the vault is set up in Files' Obsidian folder", r.get("ok") and r["folder"] == "Obsidian/Second Brain", r)
    with open(os.path.join(data, "obsidian", "obsidian-headless", "vaultpath")) as fh:
        check("ob syncs into that folder", fh.read() == os.path.join(root, "Obsidian", "Second Brain"))
    for _ in range(50):
        if ob.last.get("synced"):
            break
        await asyncio.sleep(0.1)
    st = ob.status()
    check("it syncs on: running, fully synced", st["running"] and st["synced"] and st["vault"] == "Second Brain", st)
    check("what it brought in is in Files at once", seen and seen[0]["added"] >= 1, seen)
    hits = drive.search("zucchini")
    check("a note from the phone is found by its words", hits and hits[0]["name"] == "From the phone.md", hits)
    check("and by its alias", drive.search("tomato") and drive.search("tomato")[0]["name"] == "From the phone.md",
          drive.search("tomato"))
    await ob.stop()
    check("stopping stops ob", not ob.running)
    check("start picks it up again", ob.start() and ob.want)
    await asyncio.sleep(0.3)
    r = await ob.unlink()
    check("unlinking stops syncing and keeps the notes", not ob.running and r["kept"] == "Obsidian/Second Brain" and
          os.path.exists(os.path.join(root, "Obsidian", "Second Brain", "From the phone.md")), r)
    check("after unlinking nothing is set to sync", not ob.configured() and not ob.start())
    await ob.logout()
    check("signing out forgets the sign-in", not ob.signed_in())


asyncio.run(sync_checks())


# ---------------------------------------------------------------- the HTTP routes
def http_checks():
    try:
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
        A.drive.root = A.docs.folder = A.obsidian.files_root = os.path.realpath(tempfile.mkdtemp())
        client = TestClient(TestServer(M.build(A)))
        await client.start_server()
        h = {"X-Home-Mind-Token": "main-token"}
        logs = []
        import logging

        class Keep(logging.Handler):
            def emit(self, rec):
                logs.append(rec.getMessage())
        logging.getLogger().addHandler(Keep())
        try:
            r = await client.get("/api/obsidian", headers=h)
            d = await r.json()
            check("GET /api/obsidian shows it isn't signed in", r.status == 200 and not d["signed_in"], d)
            r = await client.post("/api/obsidian/login", json={"email": "me@x.com", "password": "hunter2"}, headers=h)
            d = await r.json()
            check("POST /api/obsidian/login signs in", d.get("ok"), d)
            r = await client.get("/api/obsidian/vaults", headers=h)
            d = await r.json()
            check("GET /api/obsidian/vaults lists them", len(d["vaults"]) == 2, d)
            r = await client.post("/api/obsidian/connect", json={"vault": "v1"}, headers=h)
            d = await r.json()
            check("connect asks for the vault password", d.get("need_password"), d)
            r = await client.post("/api/obsidian/connect", json={"vault": "v1", "password": "e2e-pass"}, headers=h)
            d = await r.json()
            check("connect with it starts syncing", d.get("ok"), d)
            for _ in range(50):
                if A.obsidian.last.get("synced"):
                    break
                await asyncio.sleep(0.1)
            await asyncio.sleep(0.3)
            r = await client.get("/api/files?q=zucchini", headers=h)
            d = await r.json()
            check("the synced note is in Files' search", d["files"] and d["files"][0]["name"] == "From the phone.md", d)
            fid = d["files"][0]["id"]
            r = await client.get(f"/api/files/{fid}/text", headers=h)
            t = await r.json()
            check("GET /api/files/<id>/text gives the note and its version", "zucchini" in t["text"] and t["sha"], t)
            r = await client.post(f"/api/files/{fid}/text", json={"text": t["text"] + "Also beans.\n", "sha": t["sha"]},
                                  headers=h)
            check("POST saves it", r.status == 200, await r.text())
            r = await client.post(f"/api/files/{fid}/text", json={"text": "x", "sha": t["sha"]}, headers=h)
            d = await r.json()
            check("saving over a newer version is a 409", r.status == 409 and d.get("changed"), (r.status, d))
            r = await client.post("/api/files/note", json={"folder": "Obsidian/Second Brain", "name": "Ideas",
                                                            "text": "Link: [[From the phone]]"}, headers=h)
            n = await r.json()
            check("POST /api/files/note makes a note", r.status == 200 and n["name"] == "Ideas.md", n)
            r = await client.get(f"/api/files/{n['id']}/link?to=From the phone", headers=h)
            d = await r.json()
            check("GET /api/files/<id>/link follows a [[link]]", d.get("id") == fid, d)
            r = await client.get(f"/api/files/{n['id']}/link?to=Nope", headers=h)
            check("a link to no note is a 404 that says so", r.status == 404 and "no note" in (await r.json())["error"])
            r = await client.post("/api/obsidian/login", json={"email": "me@x.com", "password": "hunter2"})
            check("no token, no Obsidian", r.status == 401, r.status)
            r = await client.post("/api/obsidian/unlink", headers=h)
            check("unlink over HTTP", (await r.json()).get("ok"))
            check("passwords never reach the log", not any("hunter2" in m or "e2e-pass" in m for m in logs),
                  [m for m in logs if "hunter2" in m or "e2e-pass" in m])
        finally:
            await A.obsidian.stop()
            await client.close()
    asyncio.run(run())


http_checks()

print()
print("ALL OBSIDIAN CHECKS PASSED" if not FAILS else f"{len(FAILS)} failed")
sys.exit(1 if FAILS else 0)
