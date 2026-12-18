"""Obsidian (0.76): your Obsidian vault inside Home Mind, kept in step with Obsidian Sync.

Home Mind runs Obsidian's own headless client (`ob`, the npm package obsidian-headless) as this house's sync device.
The vault lands in the files folder (docs_folder/Obsidian/<vault>), so everything Files does works on your notes:
search by name and by the words inside, the brain answering from them with the note named, opening them in Files,
and editing or adding notes there (both ways: what you change in Obsidian shows up here, what you change here shows
up in Obsidian on your phone and computer).

You sign in once on Settings › Obsidian, in Home Mind's own page: your Obsidian email, password and 2FA code, then
the vault's end-to-end encryption password if it has one. Home Mind keeps only what `ob` keeps (a sign-in token and
the vault's key, in /data/obsidian, left out of Home Assistant backups); passwords aren't stored, logged or shown.

`ob` asks for one secret on its input when it isn't given on the command line, so a password always goes in that
way, never as an argument another program could see.

Also here: the small parts of Obsidian's Markdown that Home Mind reads: the properties block at the top of a note,
#tags, and [[links]] to other notes (found by name in the same vault, as Obsidian does).
"""
import asyncio
import json
import logging
import os
import re
import shutil
import time
from collections import deque

log = logging.getLogger("homemind.obsidian")

FOLDER = "Obsidian"              # the vaults' folder inside the files folder
DEVICE = "Home Mind"             # how this client shows in Obsidian Sync's version history
STATE = "obsidian"
BACKOFF = (10, 30, 60, 120, 300, 600)


def vault_folder(name):
    """'My Vault' -> 'Obsidian/My Vault' (a name safe on disk)."""
    n = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "", str(name or "")).strip(" .")[:80] or "Vault"
    return f"{FOLDER}/{n}"


class Obsidian:
    def __init__(self, store, files_root, data_dir, ob=None, on_change=None):
        self.store = store
        self.files_root = os.path.abspath(files_root) if files_root else ""
        self.cfg = os.path.join(data_dir, "obsidian")
        self.ob = ob or os.environ.get("HOME_MIND_OB") or shutil.which("ob") or ""
        self.on_change = on_change          # called (on the event loop) after a sync brought changes in
        self.proc = None
        self.want = False
        self.tail = deque(maxlen=60)
        self.last = {}                      # {"synced": ts, "activity": ts, "error": str, "started": ts}
        self.changed = False
        self._task = None
        self._busy = asyncio.Lock()

    # ---------------------------------------------------------------- what's set up
    @property
    def available(self):
        return bool(self.ob and os.path.exists(self.ob))

    def env(self):
        os.makedirs(self.cfg, mode=0o700, exist_ok=True)
        e = {k: v for k, v in os.environ.items() if k != "OBSIDIAN_AUTH_TOKEN"}
        e.update(XDG_CONFIG_HOME=self.cfg, HOME=self.cfg, NO_COLOR="1")
        return e

    def signed_in(self):
        return os.path.exists(os.path.join(self.cfg, "obsidian-headless", "auth_token"))

    def vault(self):
        return self.store.kv_get(STATE) or {}

    def path(self):
        v = self.vault()
        return os.path.join(self.files_root, v["folder"]) if v.get("folder") and self.files_root else ""

    def status(self):
        v = self.vault()
        st = {"available": self.available, "signed_in": self.signed_in(), "account": v.get("account") or "",
              "vault": v.get("name") or "", "folder": v.get("folder") or "", "running": self.running,
              "synced": self.last.get("synced"), "activity": self.last.get("activity"),
              "error": self.last.get("error") or "", "files_folder": bool(self.files_root)}
        if not self.available:
            st["why"] = "Obsidian's sync client isn't in this build of Home Mind."
        elif not self.files_root:
            st["why"] = "Set the files folder (option docs_folder) first."
        return st

    @property
    def running(self):
        return bool(self.proc and self.proc.returncode is None)

    # ---------------------------------------------------------------- one `ob` command
    async def run(self, args, secret=None, timeout=60):
        """(exit code, output) of one ob command. secret goes on its input (the one prompt it answers)."""
        if not self.available:
            raise ValueError("Obsidian's sync client isn't in this build of Home Mind")
        p = await asyncio.create_subprocess_exec(
            self.ob, *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, env=self.env(), cwd=self.cfg)
        try:
            out, _ = await asyncio.wait_for(p.communicate((secret or "").encode()), timeout)
        except asyncio.TimeoutError:
            p.kill()
            await p.wait()
            return 124, "it took too long"
        text = out.decode("utf-8", "replace")
        if secret:
            text = text.replace(secret, "•••")
        return p.returncode, text.strip()

    @staticmethod
    def _said(text):
        """The useful line of what ob printed (its last error line, without stack traces)."""
        lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip() and not ln.strip().startswith("at ")]
        for ln in reversed(lines):
            if re.search(r"fail|error|incorrect|invalid|not found|denied|wrong|required|missing", ln, re.I):
                return re.sub(r"^(Error|Login failed|Setup failed)[:\s]*", "", ln)[:240] or ln[:240]
        return (lines[-1] if lines else "")[:240]

    # ---------------------------------------------------------------- signing in
    async def login(self, email, password, mfa=""):
        email, mfa = (email or "").strip(), re.sub(r"\s+", "", mfa or "")
        if not email or not password:
            raise ValueError("give your Obsidian email and password")
        if mfa and not mfa.isdigit():
            raise ValueError("the 2FA code is the digits from your authenticator app")
        args = ["login", "--email", email] + (["--mfa", mfa] if mfa else [])
        async with self._busy:
            # without a code, an account with 2FA makes ob ask for one on an input that has already ended: it stops
            # without a word (or waits); either way the page then asks for the code
            code, out = await self.run(args, secret=password, timeout=30)
        m = re.search(r"Logged in as (.+?) \(([^)]+)\)", out)
        if not m and "2FA code is incorrect" in out:
            raise ValueError("that 2FA code didn't work; try the newest one")
        if not m and not mfa and (code in (0, 124) or "2FA" in out):
            return {"ok": False, "need_mfa": True}
        if code != 0 or not m:
            raise ValueError(self._said(out) or "Obsidian didn't accept the sign-in")
        v = self.vault()
        v["account"] = m.group(1).strip() or m.group(2).strip()
        self.store.kv_set(STATE, v)
        return {"ok": True, "account": v["account"]}

    async def logout(self):
        await self.stop()
        if self.signed_in():
            await self.run(["logout"])
        v = self.vault()
        v.pop("account", None)
        self.store.kv_set(STATE, v)
        return {"ok": True, "signed_in": self.signed_in()}

    async def remotes(self):
        if not self.signed_in():
            raise ValueError("sign in to Obsidian first")
        code, out = await self.run(["sync-list-remote", "--json"])
        if code != 0:
            raise ValueError(self._said(out) or "couldn't list your vaults")
        try:
            r = json.loads(out[out.index("{"):])
        except (ValueError, json.JSONDecodeError):
            raise ValueError("Obsidian's answer couldn't be read") from None
        return ([dict(v, shared=False) for v in r.get("vaults") or []]
                + [dict(v, shared=True) for v in r.get("shared") or []])

    # ---------------------------------------------------------------- the vault
    async def connect(self, vault_id, password=""):
        """Link a remote vault to docs_folder/Obsidian/<name> and start syncing it."""
        if not self.files_root:
            raise ValueError("set the files folder (option docs_folder) first")
        vs = await self.remotes()
        v = next((x for x in vs if x.get("id") == vault_id), None)
        if not v:
            raise ValueError("that vault isn't on your Obsidian account")
        folder = vault_folder(v.get("name"))
        path = os.path.join(self.files_root, folder)
        old = self.vault()
        if os.path.isdir(path) and old.get("id") != vault_id and any(not n.startswith(".") for n in os.listdir(path)):
            raise ValueError(f"Files already has a folder {folder} with other things in it; rename or move it first")
        await self.stop()
        os.makedirs(path, exist_ok=True)
        args = ["sync-setup", "--vault", vault_id, "--path", path, "--device-name", DEVICE]
        async with self._busy:
            code, out = await self.run(args, secret=password or None, timeout=90)
        if code != 0 or "configured successfully" not in out:
            if "Password not provided" in out or (code == 124 and not password):
                return {"ok": False, "need_password": True}
            if re.search(r"validate password", out, re.I):
                raise ValueError("that isn't the vault's encryption password")
            raise ValueError(self._said(out) or "Obsidian didn't set the vault up")
        self.store.kv_set(STATE, {"account": old.get("account", ""), "id": vault_id, "name": v.get("name") or "",
                                  "folder": folder, "linked": time.time()})
        self.last = {}
        self.start()
        return {"ok": True, "vault": v.get("name"), "folder": folder}

    async def unlink(self):
        """Stop syncing the vault. Its notes stay in Files; nothing is removed from Obsidian."""
        await self.stop()
        p = self.path()
        if p and self.signed_in():
            await self.run(["sync-unlink", "--path", p])
        v = self.vault()
        self.store.kv_set(STATE, {"account": v.get("account", "")})
        return {"ok": True, "kept": v.get("folder") or ""}

    # ---------------------------------------------------------------- continuous sync
    def configured(self):
        return bool(self.available and self.signed_in() and self.path())

    def start(self):
        if not self.configured():
            return False
        self.want = True
        if not (self._task and not self._task.done()):
            self._task = asyncio.get_event_loop().create_task(self._loop())
        return True

    async def stop(self):
        self.want = False
        p = self.proc
        if p and p.returncode is None:
            p.terminate()                   # ob finishes the file it's on and lets go of the vault's lock
            try:
                await asyncio.wait_for(p.wait(), 15)
            except asyncio.TimeoutError:
                p.kill()
                await p.wait()
        t = self._task
        if t and not t.done():
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._task = None

    async def _loop(self):
        tries = 0
        while self.want and self.configured():
            started = time.time()
            self.last["started"] = started
            try:
                self.proc = await asyncio.create_subprocess_exec(
                    self.ob, "sync", "--path", self.path(), "--continuous", stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=self.env(), cwd=self.cfg)
                async for raw in self.proc.stdout:
                    self._line(raw.decode("utf-8", "replace").rstrip())
                await self.proc.wait()
                code = self.proc.returncode
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                code = -1
                self.last["error"] = str(e)[:200]
            if not self.want:
                break
            if code:
                said = self._said("\n".join(self.tail))
                self.last["error"] = said or f"sync stopped (exit {code})"
                log.warning("obsidian sync stopped (%s): %s", code, said)
                if code in (2, 3):          # not signed in, or the vault's setup is gone: waiting won't fix it
                    self.want = False
                    break
            tries = 0 if time.time() - started > 600 else tries + 1
            await asyncio.sleep(BACKOFF[min(tries, len(BACKOFF) - 1)])
        self.proc = None

    def _line(self, ln):
        if not ln.strip():
            return
        self.tail.append(ln[:300])
        now = time.time()
        if ln.startswith(FILE_LINES):
            # "<what> <path>": the path is the note's name, so a note called "Error analysis" is not an error
            if ln.startswith(CHANGE_LINES):
                self.last["activity"] = now
                self.changed = True
            return
        if re.match(r"\s*[+~-] ", ln):
            self.last["activity"] = now
            self.changed = True
        if "Fully synced" in ln:
            self.last["synced"] = now
            self.last["error"] = ""
            if self.changed and self.on_change:
                self.changed = False
                try:
                    self.on_change()
                except Exception as e:  # noqa: BLE001
                    log.warning("obsidian: after sync: %s", e)
        elif SYNC_ERROR.match(ln):
            self.last["error"] = ln[:200]


# What ob sync prints about one file: the verb, then the file's path.
CHANGE_LINES = ("Downloaded", "Downloading", "Uploading", "Upload complete", "Deleting", "Merge successful",
                "Merging conflicted file", "Conflicted copy stored", "Renaming conflicted file", "Removing local-only",
                "Restoring", "Reverting")
FILE_LINES = CHANGE_LINES + ("Accepted", "Checking", "Ignoring", "Rejected server change", "Skipped",
                             "File too large")
SYNC_ERROR = re.compile(r"(Sync error|Sync failed|Disconnected from server|Merge failed|Encryption key|"
                        r"End-to-end encryption|Another sync instance|The connected remote vault|Failed|Error)\b", re.I)


# ---------------------------------------------------------------- Obsidian's Markdown
FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.S)
WIKI = re.compile(r"(!?)\[\[([^\]|#^\n]+)(?:#([^\]|\n]*))?(?:\|([^\]\n]+))?\]\]")
TAG = re.compile(r"(?:(?<=\s)|^)#([A-Za-z_][\w/-]*)")


def front_matter(text):
    """({key: value or [values]}, the rest of the note) for a note that starts with a properties block."""
    m = FRONT.match(text or "")
    if not m:
        return {}, text or ""
    props, key = {}, None
    for ln in m.group(1).splitlines():
        if re.match(r"^\s+-\s+", ln) and key:
            props.setdefault(key, [])
            if not isinstance(props[key], list):
                props[key] = [props[key]] if props[key] else []
            props[key].append(ln.split("-", 1)[1].strip().strip("\"'"))
            continue
        if ":" in ln and not ln.startswith(" "):
            key, val = ln.split(":", 1)
            key, val = key.strip(), val.strip()
            if val.startswith("[") and val.endswith("]"):
                props[key] = [x.strip().strip("\"'") for x in val[1:-1].split(",") if x.strip()]
            else:
                props[key] = val.strip("\"'")
    return props, (text or "")[m.end():]


def tags_of(text):
    props, body = front_matter(text)
    out = []
    for k in ("tags", "tag"):
        v = props.get(k)
        out += v if isinstance(v, list) else re.split(r"[,\s]+", v or "")
    body = re.sub(r"```.*?```", " ", body, flags=re.S)
    out += TAG.findall(body)
    seen, res = set(), []
    for t in out:
        t = t.strip().lstrip("#")
        if t and t.lower() not in seen:
            seen.add(t.lower())
            res.append(t)
    return res


def links_of(text):
    """The notes a note links to: [[Name]], [[Name#Heading]], [[Name|shown text]] (not embeds of pictures)."""
    out = []
    for m in WIKI.finditer(text or ""):
        t = m.group(2).strip()
        if t and t not in out and not re.search(r"\.(png|jpe?g|gif|webp|svg|pdf|mp3|m4a|mp4|mov)$", t, re.I):
            out.append(t)
    return out


def search_words(text):
    """Extra words a vault note is found by: its aliases and tags (as written and spaced out)."""
    props, _ = front_matter(text)
    al = props.get("aliases") or props.get("alias") or []
    al = al if isinstance(al, list) else [al]
    tags = tags_of(text)
    return " ".join([*al, *tags, *(t.replace("/", " ").replace("-", " ") for t in tags)])
