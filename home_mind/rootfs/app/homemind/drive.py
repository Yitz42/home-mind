"""Files (0.56): a personal drive. Any file (PDF, Word, Excel, photos, scans, zips...) is kept as a real file in the
files folder (option docs_folder, default /share/home-mind/docs, so the Samba share and the File Explorer app show the
same files), in folders, and found again by its name, its folder, a note on it, or the words inside it.

What reads the words: PDF, text, Markdown, HTML, Word, Excel, PowerPoint, OpenDocument, CSV, RTF and saved emails
(docs.pages_of). Those files are also added to the documents (docs.py), so a question about what one says ("when does
my lease end?") is answered from it with the page named. Other files (photos, zips, videos) are found by name, folder
and note.

Ways in: the Files page (upload from a phone or computer, folders, search, open, download, rename, move, delete),
dropping files into the folder over the network (Samba), POST /api/files (multipart, or JSON with a name and base64
data or text). Ways out: the Files page, GET /api/files/{fid}/raw, and by voice or the ask bar ("find my lease",
"send my lease to my phone"): the answer names the file and its folder, and a notification opens it on the phone.

Deleting moves a file to the folder's .trash, kept TRASH_DAYS days, and it can be put back.
"""
import base64
import hashlib
import json
import mimetypes
import os
import re
import shutil
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS drive_files (id INTEGER PRIMARY KEY, rel TEXT UNIQUE, name TEXT, folder TEXT, size INTEGER,
                                        mtime REAL, sha TEXT, added REAL, note TEXT DEFAULT '', words INTEGER DEFAULT 0,
                                        opened REAL);
CREATE VIRTUAL TABLE IF NOT EXISTS drive_fts USING fts5(name, folder, note, body, tokenize='porter unicode61');
"""
TRASH = ".trash"
TEXT_EXTS = (".md", ".markdown", ".txt")   # what Files' editor opens (0.76)
TEXT_MAX = 2 * 1024 * 1024
TRASH_DAYS = 30
READ_MAX = 60 * 1024 * 1024      # files bigger than this are found by name only (their words aren't read)
BODY_MAX = 200_000               # characters of a file's words kept in the search index
SKIP = re.compile(r"^(?:\.|~\$|Thumbs\.db$|desktop\.ini$|\.DS_Store$)", re.I)
KINDS = {
    "pdf": (".pdf",), "doc": (".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".markdown", ".pages"),
    "sheet": (".xls", ".xlsx", ".ods", ".csv", ".tsv", ".numbers"), "slides": (".ppt", ".pptx", ".odp", ".key"),
    "image": (".jpg", ".jpeg", ".png", ".gif", ".heic", ".heif", ".webp", ".bmp", ".tif", ".tiff", ".svg"),
    "video": (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"), "audio": (".mp3", ".m4a", ".m4b", ".wav", ".flac", ".ogg", ".aac", ".opus"),
    "archive": (".zip", ".7z", ".rar", ".tar", ".gz", ".tgz"), "email": (".eml",), "web": (".html", ".htm"),
}
# shown in the browser rather than downloaded
INLINE = (".pdf", ".txt", ".md", ".csv", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".mp4", ".mov", ".m4v",
          ".mp3", ".m4a", ".wav", ".json")


def kind_of(name):
    low = name.lower()
    for k, exts in KINDS.items():
        if low.endswith(exts):
            return k
    return "file"


def clean_name(name):
    """A file name that is safe on disk: no folders, no control characters, not hidden, not empty."""
    n = os.path.basename(str(name or "").replace("\\", "/")).strip()
    n = re.sub(r"[\x00-\x1f<>:\"|?*]", "", n).strip(" .")
    return n[:180] or "file"


def clean_folder(folder):
    """'Taxes/2025' kept as a relative folder path: no .., no hidden parts, no leading slash."""
    parts = []
    for p in re.split(r"[\\/]+", str(folder or "")):
        p = re.sub(r"[\x00-\x1f<>:\"|?*]", "", p).strip(" .")
        if p and p != ".." and not p.startswith("."):
            parts.append(p[:80])
    return "/".join(parts[:8])


def nice_size(n):
    n = float(n or 0)
    for u in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{int(n)} {u}" if u == "bytes" else f"{n:.1f} {u}".replace(".0 ", " ")
        n /= 1024


def spoken_name(name):
    """'Lease_2026-final.pdf' said as 'Lease 2026 final, a PDF'."""
    base, ext = os.path.splitext(name)
    base = re.sub(r"[_\-]+", " ", base).strip() or name
    k = kind_of(name)
    what = {"pdf": "a PDF", "doc": "a document", "sheet": "a spreadsheet", "slides": "slides", "image": "a picture",
            "video": "a video", "audio": "a recording", "archive": "a zip file", "email": "an email",
            "web": "a web page"}.get(k)
    return f"{base}, {what}" if what else base


class Drive:
    def __init__(self, store, root, docs=None):
        self.store, self.docs = store, docs
        self.root = os.path.abspath(root) if root else ""
        self.last_scan = 0.0
        with store.lock:
            store.db.executescript(SCHEMA)
            store.db.commit()

    # ---------------------------------------------------------------- paths
    @property
    def ready(self):
        return bool(self.root)

    def _abs(self, rel):
        p = os.path.abspath(os.path.join(self.root, rel))
        top = os.path.realpath(self.root)       # where a link really leads counts, not the name it has in here
        for q, r in ((p, self.root), (os.path.realpath(p), top)):
            if not (q == r or q.startswith(os.path.join(r, ""))):
                raise ValueError("outside the files folder")
        return p

    def _rel(self, folder, name):
        return (clean_folder(folder) + "/" if clean_folder(folder) else "") + clean_name(name)

    def _free(self, rel):
        """rel, or 'name (2).ext' when a different file already has that name."""
        base, ext = os.path.splitext(rel)
        n, cand = 1, rel
        while os.path.exists(self._abs(cand)):
            n += 1
            cand = f"{base} ({n}){ext}"
        return cand

    # ---------------------------------------------------------------- adding
    def add(self, name, data, folder="", note=""):
        """Keep a file's bytes in a folder and index it. The same file already in that folder isn't kept twice."""
        if not self.ready:
            raise ValueError("no files folder is set (option docs_folder)")
        if data is None or len(data) == 0:
            raise ValueError(f"{clean_name(name)}: empty file")
        sha = hashlib.sha256(data).hexdigest()
        folder = clean_folder(folder)
        have = self.store.db.execute("SELECT id FROM drive_files WHERE sha=? AND folder=?", (sha, folder)).fetchone()
        if have and os.path.exists(self._abs(self.get(have[0])["rel"])):
            if note:
                self.set_note(have[0], note)
            return dict(self.get(have[0]), already=True)
        rel = self._free(self._rel(folder, name))
        p = self._abs(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".part"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, p)
        return self.index(rel, note=note, data=data, sha=sha)

    def replace(self, fid, data):
        """New contents for a file that's already kept (a sketch drawn on again): same name, folder and note."""
        if not data:
            raise ValueError("empty file")
        rel = self.get(fid)["rel"]
        p = self._abs(rel)
        tmp = p + ".part"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, p)
        return self.index(rel, data=data)

    def add_file(self, name, tmp_path, folder="", note=""):
        """A file already written to a temporary path (a big upload streamed to disk) moved in and indexed."""
        if not self.ready:
            raise ValueError("no files folder is set (option docs_folder)")
        if os.path.getsize(tmp_path) == 0:
            os.remove(tmp_path)
            raise ValueError(f"{clean_name(name)}: empty file")
        sha = self._sha(tmp_path)
        folder = clean_folder(folder)
        have = self.store.db.execute("SELECT id, rel FROM drive_files WHERE sha=? AND folder=?", (sha, folder)).fetchone()
        if have and os.path.exists(self._abs(have[1])):
            os.remove(tmp_path)
            if note:
                self.set_note(have[0], note)
            return dict(self.get(have[0]), already=True)
        rel = self._free(self._rel(folder, name))
        p = self._abs(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        shutil.move(tmp_path, p)
        return self.index(rel, note=note, sha=sha)

    def upload_tmp(self):
        """A temporary file inside the files folder (same disk, so the move in is instant)."""
        d = os.path.join(self.root, TRASH, ".incoming")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, f"{time.time_ns()}.part")

    def add_json(self, b):
        """POST /api/files as JSON: {name, folder?, note?, data (base64) | text}."""
        name = (b.get("name") or "").strip()
        if not name:
            raise ValueError("give a name")
        if b.get("data"):
            try:
                data = base64.b64decode(b["data"], validate=False)
            except Exception:  # noqa: BLE001
                raise ValueError("data isn't base64") from None
        else:
            data = (b.get("text") or "").encode()
        return self.add(name, data, b.get("folder") or "", b.get("note") or "")

    @staticmethod
    def _sha(path):
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()

    def _words(self, name, data):
        """[(page, heading, text)] of a file whose words can be read, else []."""
        from .docs import EXTS, pages_of
        if name.lower().endswith(".svg"):                  # a sketch: the handwriting read off it (sketch.py)
            from .sketch import is_sketch, words_of
            w = words_of(data) if is_sketch(data) else ""
            return [(1, "", w)] if w else []
        if not name.lower().endswith(EXTS):
            return []
        try:
            return pages_of(name, data)
        except Exception:  # noqa: BLE001 - a file we can't read is still kept and found by name
            return []

    def index(self, rel, note=None, data=None, sha=None):
        """(Re)index one file of the folder: its row, its words, and (with words) the documents."""
        p = self._abs(rel)
        st = os.stat(p)
        name, folder = os.path.basename(rel), clean_folder(os.path.dirname(rel))
        if data is None and st.st_size <= READ_MAX:
            with open(p, "rb") as fh:
                data = fh.read()
        if sha is None:
            sha = hashlib.sha256(data).hexdigest() if data is not None else self._sha(p)
        secs = self._words(name, data) if data is not None else []
        body = " ".join(t for _, _, t in secs)[:BODY_MAX]
        if data is not None and name.lower().endswith((".md", ".markdown")):
            from .obsidian import search_words      # an Obsidian note is found by its aliases and #tags too
            try:
                body = (search_words(data.decode("utf-8", "replace")) + " " + body)[:BODY_MAX]
            except Exception:  # noqa: BLE001
                pass
        old = self.store.db.execute("SELECT id, note, added, sha FROM drive_files WHERE rel=?", (rel,)).fetchone()
        keep_note = (old[1] if old else "") if note is None else note
        with self.store.lock:
            if old:
                fid = old[0]
                self.store.db.execute("UPDATE drive_files SET name=?, folder=?, size=?, mtime=?, sha=?, note=?, words=? "
                                      "WHERE id=?", (name, folder, st.st_size, st.st_mtime, sha, keep_note,
                                                     len(body.split()), fid))
                self.store.db.execute("DELETE FROM drive_fts WHERE rowid=?", (fid,))
            else:
                fid = self.store.db.execute(
                    "INSERT INTO drive_files(rel, name, folder, size, mtime, sha, added, note, words) "
                    "VALUES(?,?,?,?,?,?,?,?,?)", (rel, name, folder, st.st_size, st.st_mtime, sha, time.time(),
                                                  keep_note or "", len(body.split()))).lastrowid
            self.store.db.execute("INSERT INTO drive_fts(rowid, name, folder, note, body) VALUES(?,?,?,?,?)",
                                  (fid, self._name_words(name), folder.replace("/", " "), keep_note or "", body))
            self.store.db.commit()
        if secs and self.docs is not None and (not old or old[3] != sha) and not name.lower().endswith(".svg"):
            try:
                if old:
                    self._docs_drop(p)
                self.docs.add(name, data, p)        # questions about what it says get its pages (docs.py)
            except Exception:  # noqa: BLE001
                pass
        return self.get(fid)

    @staticmethod
    def _name_words(name):
        """'Lease_2026-final.pdf' indexed as 'Lease 2026 final pdf' (and the name as written)."""
        base, ext = os.path.splitext(name)
        spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", re.sub(r"[_\-.]+", " ", base))
        return f"{name} {spaced} {ext.lstrip('.')}"

    def _docs_drop(self, abs_path):
        if self.docs is None:
            return
        for (did,) in self.store.db.execute("SELECT id FROM docs WHERE path=?", (abs_path,)).fetchall():
            self.docs.remove(did)

    # ---------------------------------------------------------------- the folder on disk
    def scan(self):
        """Files added, changed or removed in the folder by hand (Samba, File Explorer) brought into the index; the
        trash emptied of files older than TRASH_DAYS."""
        if not self.ready or not os.path.isdir(self.root):
            return {"added": 0, "changed": 0, "removed": 0}
        self.last_scan = time.time()
        known = {r[0]: (r[1], r[2]) for r in self.store.db.execute("SELECT rel, size, mtime FROM drive_files")}
        seen, added, changed = set(), 0, 0
        for dirpath, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if not SKIP.match(d)]
            for f in files:
                if SKIP.match(f) or f.endswith(".part"):
                    continue
                p = os.path.join(dirpath, f)
                rel = os.path.relpath(p, self.root).replace(os.sep, "/")
                seen.add(rel)
                try:
                    st = os.stat(p)
                    k = known.get(rel)
                    if k and k[0] == st.st_size and abs((k[1] or 0) - st.st_mtime) < 1:
                        continue
                    if time.time() - st.st_mtime < 5:
                        continue                    # still being copied in: next time
                    self.index(rel)
                    added += not k
                    changed += bool(k)
                except Exception:  # noqa: BLE001 - one unreadable file doesn't stop the rest
                    continue
        gone = [rel for rel in known if rel not in seen]
        for rel in gone:
            self._forget(rel)
        self._empty_trash()
        return {"added": added, "changed": changed, "removed": len(gone)}

    def scan_if_stale(self, seconds=30):
        if time.time() - self.last_scan > seconds:
            return self.scan()
        return None

    def _forget(self, rel):
        r = self.store.db.execute("SELECT id FROM drive_files WHERE rel=?", (rel,)).fetchone()
        if not r:
            return
        with self.store.lock:
            self.store.db.execute("DELETE FROM drive_fts WHERE rowid=?", (r[0],))
            self.store.db.execute("DELETE FROM drive_files WHERE id=?", (r[0],))
            self.store.db.commit()
        self._docs_drop(os.path.join(self.root, rel))

    def _empty_trash(self):
        t = os.path.join(self.root, TRASH)
        if not os.path.isdir(t):
            return
        cut = time.time() - TRASH_DAYS * 86400
        for f in os.listdir(t):
            p = os.path.join(t, f)
            try:
                if os.path.isfile(p) and os.path.getmtime(p) < cut:
                    os.remove(p)
                elif f == ".incoming":
                    for g in os.listdir(p):          # uploads that never finished
                        q = os.path.join(p, g)
                        if os.path.getmtime(q) < time.time() - 86400:
                            os.remove(q)
            except OSError:
                continue

    # ---------------------------------------------------------------- reading
    def _row(self, r):
        d = dict(r)
        d["kind"] = kind_of(d["name"])
        d["size_text"] = nice_size(d["size"])
        return d

    def get(self, fid):
        r = self.store.db.execute("SELECT id, rel, name, folder, size, mtime, added, note, words, opened FROM drive_files "
                                  "WHERE id=?", (int(fid),)).fetchone()
        if not r:
            raise KeyError(f"no file {fid}")
        return self._row(r)

    def path_of(self, fid):
        p = self._abs(self.get(fid)["rel"])
        if not os.path.isfile(p):
            raise KeyError("the file is no longer in the folder")
        return p

    def opened(self, fid):
        with self.store.lock:
            self.store.db.execute("UPDATE drive_files SET opened=? WHERE id=?", (time.time(), int(fid)))
            self.store.db.commit()

    def list(self, folder=None, recent=False, limit=500, deep=False):
        cols = "id, rel, name, folder, size, mtime, added, note, words, opened"
        if deep and folder:
            f = clean_folder(folder)
            rows = self.store.db.execute(f"SELECT {cols} FROM drive_files WHERE folder=? OR folder LIKE ? ESCAPE '\\' "
                                         "ORDER BY folder, name COLLATE NOCASE LIMIT ?",
                                         (f, f.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%",
                                          limit))
        elif recent:
            rows = self.store.db.execute(f"SELECT {cols} FROM drive_files ORDER BY added DESC LIMIT ?", (limit,))
        elif folder is None:
            rows = self.store.db.execute(f"SELECT {cols} FROM drive_files ORDER BY folder, name COLLATE NOCASE LIMIT ?",
                                         (limit,))
        else:
            rows = self.store.db.execute(f"SELECT {cols} FROM drive_files WHERE folder=? ORDER BY name COLLATE NOCASE "
                                         "LIMIT ?", (clean_folder(folder), limit))
        return [self._row(r) for r in rows]

    def by_ext(self, exts, limit=200):
        """Files whose names end in one of exts (e.g. ["stl", "3mf"]), in every folder, newest first."""
        exts = [e.strip().lower().lstrip(".") for e in exts if e and re.fullmatch(r"\.?[A-Za-z0-9]{1,8}", e.strip())]
        if not exts:
            return []
        cols = "id, rel, name, folder, size, mtime, added, note, words, opened"
        where = " OR ".join("lower(name) LIKE ?" for _ in exts)
        rows = self.store.db.execute(f"SELECT {cols} FROM drive_files WHERE {where} ORDER BY mtime DESC LIMIT ?",
                                     (*[f"%.{e}" for e in exts], int(limit)))
        return [self._row(r) for r in rows]

    def folders(self):
        """Every folder (with files, or made empty on purpose), with how many files are directly in it."""
        counts = {}
        for f, n in self.store.db.execute("SELECT folder, COUNT(*) FROM drive_files GROUP BY folder"):
            counts[f] = n
        if self.ready and os.path.isdir(self.root):
            for dirpath, dirs, _ in os.walk(self.root):
                dirs[:] = [d for d in dirs if not SKIP.match(d)]
                rel = clean_folder(os.path.relpath(dirpath, self.root).replace(os.sep, "/"))
                if rel:
                    counts.setdefault(rel, 0)
        for f in list(counts):              # parents of nested folders show too
            parts = f.split("/")
            for i in range(1, len(parts)):
                counts.setdefault("/".join(parts[:i]), 0)
        return [{"folder": f, "files": n} for f, n in sorted(counts.items(), key=lambda x: x[0].lower())]

    def stats(self):
        n, size = self.store.db.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM drive_files").fetchone()
        free = total = None
        try:
            if self.ready and os.path.isdir(self.root):
                du = shutil.disk_usage(self.root)
                free, total = du.free, du.total
        except OSError:
            pass
        used = total - free if total is not None and free is not None else None
        return {"files": n, "size": size, "size_text": nice_size(size), "free": free,
                "free_text": nice_size(free) if free is not None else None,
                "total": total, "total_text": nice_size(total) if total is not None else None,
                "used": used, "used_text": nice_size(used) if used is not None else None,
                "used_pct": round(used / total * 100, 1) if used is not None and total else None, "root": self.root}

    def search(self, query, k=20, folder=None):
        """Files for a query, best first: a word in the name counts most, then the folder and the note, then the words
        inside. Each result says where it matched and, for a match inside, a short snippet."""
        from .store import STOP, words
        ws = [w for w in words(query or "") if w not in STOP and len(w) > 1][:12]
        if not ws:
            return []
        q = " OR ".join(f'"{w}"*' for w in ws)
        sql = ("SELECT f.id, f.rel, f.name, f.folder, f.size, f.mtime, f.added, f.note, f.words, f.opened, "
               "-bm25(drive_fts, 12.0, 5.0, 6.0, 1.0) AS score, snippet(drive_fts, 3, '[', ']', ' … ', 12) AS snip "
               "FROM drive_fts JOIN drive_files f ON f.id = drive_fts.rowid WHERE drive_fts MATCH ?")
        args = [q]
        if folder is not None:
            sql += " AND (f.folder = ? OR f.folder LIKE ?)"
            args += [clean_folder(folder), clean_folder(folder) + "/%"]
        try:
            rows = self.store.db.execute(sql + " ORDER BY bm25(drive_fts, 12.0, 5.0, 6.0, 1.0) LIMIT ?",
                                         args + [k * 3]).fetchall()
        except Exception:  # noqa: BLE001 - an odd query for FTS: nothing
            return []
        out = []
        for r in rows:
            d = self._row(r)
            label = f"{d['name']} {d['folder']} {d['note'] or ''}".lower()
            label_words = set(words(self._name_words(d["name"]) + " " + d["folder"] + " " + (d["note"] or "")))
            d["named"] = sum(1 for w in set(ws) if w in label_words or any(x.startswith(w) for x in label_words))
            d["inside"] = not d["named"] or bool(r["snip"] and "[" in r["snip"])
            d["snippet"] = r["snip"] if d["inside"] and r["snip"] and "[" in r["snip"] else ""
            d["all_words"] = all(w in label or w in (r["snip"] or "").lower() for w in set(ws))
            out.append(d)
        out.sort(key=lambda d: (-d["named"], -d["score"]))
        return out[:k]

    def find(self, phrase):
        """The file a spoken phrase means ('my lease', 'the dishwasher manual'), with how sure: (best, others).
        best is None when nothing fits well enough."""
        from .store import STOP, words
        ws = [w for w in words(phrase or "") if w not in STOP and w not in FILLER and len(w) > 1]
        if not ws:
            return None, []
        hits = self.search(" ".join(ws), k=6)
        good = [h for h in hits if h["named"] >= max(1, (len(set(ws)) + 1) // 2) or
                (h["named"] and h["all_words"]) or (not h["named"] and h["all_words"] and h["score"] > 0)]
        if not good:
            return None, []
        best = good[0]
        rest = [h for h in good[1:] if h["named"] == best["named"]]
        return best, rest

    # ---------------------------------------------------------------- changing
    def set_note(self, fid, note):
        d = self.get(fid)
        return self.index(d["rel"], note=str(note or "")[:500])

    def move(self, fid, folder=None, name=None):
        """Rename a file and/or move it to another folder (made if needed)."""
        d = self.get(fid)
        new_folder = d["folder"] if folder is None else clean_folder(folder)
        new_name = d["name"] if not name else clean_name(name)
        if os.path.splitext(new_name)[1] == "" and os.path.splitext(d["name"])[1]:
            new_name += os.path.splitext(d["name"])[1]           # "rename to Lease" keeps .pdf
        new_rel = self._rel(new_folder, new_name)
        if new_rel == d["rel"]:
            return d
        new_rel = self._free(new_rel)
        src, dst = self._abs(d["rel"]), self._abs(new_rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
        with self.store.lock:
            self.store.db.execute("UPDATE drive_files SET rel=?, name=?, folder=? WHERE id=?",
                                  (new_rel, os.path.basename(new_rel), new_folder, d["id"]))
            self.store.db.execute("DELETE FROM drive_fts WHERE rowid=?", (d["id"],))
            self.store.db.commit()
            if self.docs is not None:
                self.store.db.execute("UPDATE docs SET path=?, name=? WHERE path=?",
                                      (dst, os.path.basename(new_rel), src))
                self.store.db.commit()
        self._remove_empty(os.path.dirname(src))
        return self.index(new_rel)

    def mkdir(self, folder):
        f = clean_folder(folder)
        if not f:
            raise ValueError("give a folder name")
        os.makedirs(self._abs(f), exist_ok=True)
        return {"folder": f}

    def remove(self, fid):
        """To the trash (kept TRASH_DAYS days)."""
        d = self.get(fid)
        src = self._abs(d["rel"])
        t = os.path.join(self.root, TRASH)
        os.makedirs(t, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        name = f"{stamp}__{d['rel'].replace('/', '__')}"
        if len(name.encode()) > 240:          # a note deep in a vault: too long for one file name, so the path is kept aside
            base = os.path.basename(d["rel"])[-120:]
            name = f"{stamp}__{hashlib.sha256(d['rel'].encode()).hexdigest()[:10]}__{base}"
            self._long_names(name, d["rel"])
        dst = os.path.join(t, name)
        if os.path.exists(src):
            os.replace(src, dst)
            os.utime(dst)                    # the trash clock starts now
        self._forget(d["rel"])
        self._remove_empty(os.path.dirname(src))
        return {"removed": True, "trash": os.path.basename(dst)}

    def remove_folder(self, folder):
        """A folder and everything in it to the trash: each file goes on its own (kept TRASH_DAYS days, put back one by
        one or all together), then the folders left empty go. Anything the index doesn't know (a file being copied in
        over the network) stays, and so does its folder."""
        f = clean_folder(folder)
        if not f:
            raise ValueError("give a folder")
        base = self._abs(f)
        if not os.path.isdir(base) and not self.list(f, deep=True, limit=1):
            raise KeyError("no such folder")
        trashed = []
        for d in self.list(f, deep=True, limit=100000):
            trashed.append(self.remove(d["id"])["trash"])
        kept = 0
        if os.path.isdir(base):
            for dirpath, dirs, files in os.walk(base, topdown=False):
                kept += len(files)
                try:
                    if not os.listdir(dirpath):
                        os.rmdir(dirpath)
                except OSError:
                    continue
        return {"removed": True, "folder": f, "files": len(trashed), "trash": trashed, "kept": kept,
                "gone": not os.path.isdir(base)}

    def _long_names(self, name=None, rel=None, drop=None):
        """Trash names whose path was too long to spell out (0.76): {trash name: path}, in the trash's .names.json."""
        p = os.path.join(self.root, TRASH, ".names.json")
        try:
            with open(p) as fh:
                m = json.load(fh)
        except (OSError, ValueError):
            m = {}
        if name or drop:
            if name:
                m[name] = rel
            m.pop(drop, None)
            m = {k: v for k, v in m.items() if os.path.exists(os.path.join(self.root, TRASH, k)) or k == name}
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                json.dump(m, fh)
        return m

    def _trash_rel(self, f, names=None):
        names = self._long_names() if names is None else names
        return names.get(f) or f.split("__", 1)[1].replace("__", "/")

    def trash(self):
        t = os.path.join(self.root, TRASH)
        out = []
        if os.path.isdir(t):
            names = self._long_names()
            for f in sorted(os.listdir(t), reverse=True):
                p = os.path.join(t, f)
                if os.path.isfile(p) and "__" in f:
                    rel = self._trash_rel(f, names)
                    out.append({"trash": f, "name": os.path.basename(rel), "folder": os.path.dirname(rel),
                                "size_text": nice_size(os.path.getsize(p)),
                                "removed": os.path.getmtime(p),
                                "gone_in_days": max(0, TRASH_DAYS - int((time.time() - os.path.getmtime(p)) / 86400))})
        return out

    def restore(self, trash_name):
        f = os.path.basename(str(trash_name or ""))
        p = os.path.join(self.root, TRASH, f)
        if "__" not in f or not os.path.isfile(p):
            raise KeyError("not in the trash")
        rel = self._trash_rel(f)
        rel = self._free(self._rel(os.path.dirname(rel), os.path.basename(rel)))
        dst = self._abs(rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(p, dst)
        if f in self._long_names():
            self._long_names(drop=f)
        return self.index(rel)

    def _remove_empty(self, d):
        """A folder left empty by a move or delete is kept (folders are made on purpose); nothing to do. Kept as a
        hook so the behaviour is in one place."""
        return None

    # ---------------------------------------------------------------- notes written here (0.76)
    def read_text(self, fid):
        """{text, sha} of a text file (a note), for editing."""
        d = self.get(fid)
        if not d["name"].lower().endswith(TEXT_EXTS):
            raise ValueError("only text files and notes can be edited here")
        p = self._abs(d["rel"])
        if os.path.getsize(p) > TEXT_MAX:
            raise ValueError("this file is too big to edit here")
        with open(p, "rb") as fh:
            data = fh.read()
        return {"id": d["id"], "name": d["name"], "folder": d["folder"], "sha": hashlib.sha256(data).hexdigest(),
                "text": data.decode("utf-8", "replace")}

    def write_text(self, fid, text, sha=None):
        """Save a note's new text. With sha (the version you opened), a file changed meanwhile (in Obsidian on another
        device, say) isn't overwritten: ValueError('changed') and nothing is written."""
        d = self.get(fid)
        if not d["name"].lower().endswith(TEXT_EXTS):
            raise ValueError("only text files and notes can be edited here")
        data = str(text if text is not None else "").replace("\r\n", "\n").encode()
        if len(data) > TEXT_MAX:
            raise ValueError("that's too long to save here (over 2 MB)")
        p = self._abs(d["rel"])
        if sha and os.path.exists(p) and self._sha(p) != sha:
            raise ValueError("changed")
        self._write(p, data)
        return self.index(d["rel"], data=data)

    def new_note(self, folder, name, text=""):
        """A new Markdown note in a folder: 'Groceries' -> 'Groceries.md'. An existing name gets ' (2)'."""
        if not str(name or "").strip():
            raise ValueError("give the note a name")
        n = clean_name(name)
        if not n.lower().endswith((".md", ".markdown", ".txt")):
            n += ".md"
        rel = self._free(self._rel(folder, n))
        p = self._abs(rel)
        data = str(text or "").encode()
        if len(data) > TEXT_MAX:
            raise ValueError("that's too long to save here (over 2 MB)")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        self._write(p, data)
        return self.index(rel, data=data)

    def _write(self, p, data):
        """Written whole or not at all: a temporary file next to the trash (outside any synced vault), then moved in."""
        tmp = self.upload_tmp()
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, p)

    def resolve(self, fid, target):
        """The note an Obsidian [[link]] in file fid points to: the same name in the same vault (a top folder under
        Obsidian/), else anywhere in Files; the nearest folder first, as Obsidian does."""
        d = self.get(fid)
        t = str(target or "").split("#", 1)[0].split("|", 1)[0].strip().replace("\\", "/")
        if not t:
            raise KeyError("no such note")
        want = t.split("/")[-1].lower()
        names = (want, want + ".md") if not want.endswith(".md") else (want,)
        parts = d["folder"].split("/")
        scope = "/".join(parts[:2]) if parts[0] == "Obsidian" and len(parts) > 1 else ""
        rows = self.store.db.execute("SELECT id, rel, folder FROM drive_files WHERE lower(name) IN (%s)"
                                     % ",".join("?" * len(names)), names).fetchall()
        if "/" in t:                          # [[Folder/Note]]: that path inside the vault
            tail = (t if t.lower().endswith(".md") else t + ".md").lower()
            rows = [r for r in rows if r[1].lower().endswith("/" + tail) or r[1].lower() == tail] or rows
        if scope:
            inside = [r for r in rows if r[2] == scope or r[2].startswith(scope + "/")]
            rows = inside or rows
        if not rows:
            raise KeyError("no such note")

        def near(r):                          # folders shared with the linking note, most first
            f = r[2].split("/")
            n = 0
            while n < min(len(f), len(parts)) and f[n] == parts[n]:
                n += 1
            return (-n, len(f), r[1])
        return self.get(sorted(rows, key=near)[0][0])

    def text_of(self, fid, limit=4000):
        """The words read from a file (for a model or a Claude chat), cut to limit."""
        r = self.store.db.execute("SELECT body FROM drive_fts WHERE rowid=?", (int(fid),)).fetchone()
        return (r[0] or "")[:limit] if r else ""


# words in "find my lease file" that name no file
FILLER = {"file", "files", "document", "documents", "doc", "docs", "copy", "copies", "version", "scan", "scanned",
          "pdf", "find", "open", "show", "send", "get", "pull", "bring", "phone", "please", "saved", "stored",
          "folder", "my", "the", "our", "me", "it", "that", "this"}


# types Python's table doesn't know or gets wrong, so phones play and show them (0.72)
EXTRA_TYPES = {".m4b": "audio/mp4", ".m4a": "audio/mp4", ".opus": "audio/ogg", ".flac": "audio/flac", ".epub": "application/epub+zip",
               ".heic": "image/heic", ".heif": "image/heif", ".webp": "image/webp", ".avif": "image/avif", ".stl": "model/stl",
               ".3mf": "model/3mf", ".gcode": "text/x-gcode", ".gpx": "application/gpx+xml",
               ".kml": "application/vnd.google-earth.kml+xml", ".kmz": "application/vnd.google-earth.kmz",
               ".cbz": "application/vnd.comicbook+zip", ".step": "model/step", ".stp": "model/step", ".dxf": "image/vnd.dxf"}


def guess_type(name):
    low = (name or "").lower()
    for ext, t in EXTRA_TYPES.items():
        if low.endswith(ext):
            return t
    return mimetypes.guess_type(name)[0] or "application/octet-stream"
