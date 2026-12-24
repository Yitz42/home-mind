"""Passages from the Kiwix shelf (0.91.0): the shelf's pages cut into short, ranked, citable pieces for Jeeves and
for other computers' AI tools (MCP mind_databases).

The shelf (shelf.py) searches a whole page with each ZIM's own index, which suits a person reading. An assistant needs
a few hundred words that answer the question and say where they're from, so this walks every page of each shelf book
once, cuts it at headings into passages of about 250 words (code kept with the text around it), and keeps them in
one SQLite full-text index (kdir/shelf_passages.db, BM25 ranking, Porter stemming), keyed by book, page path and the
book's file date. A book's passages are rebuilt when a newer copy of the book arrives.

Walking a big book (Electrical Engineering Stack Exchange is 4 GB) takes a while on a small machine, so the walk
runs inside the download window, saves its place every 2,000 pages, and goes on from there the next night.

Jeeves gets at most two passages, and only when most of the question's words are in one: community answers are not
checked facts, so the block says where they're from and to say so.
"""
import logging
import os
import re
import sqlite3
import threading
import time

from .shelf import BOOKS, html_text

log = logging.getLogger("homemind.passages")

VERSION = 1
CHUNK = 1500            # characters a passage aims for (about 250 words)
MAX_CHUNK = 2600
SAVE_EVERY = 2000       # pages between commits (and saved places)
SKIP_PATH = re.compile(r"^(?:users?|tags?|badges|questions/tagged|search|-|_|I|M|X|W)(?:/|$)|\.(?:css|js|png|jpe?g|"
                       r"svg|gif|webp|ico|woff2?|json)$", re.I)
STOP = {"the", "a", "an", "of", "for", "and", "or", "in", "on", "to", "with", "my", "is", "are", "what", "how", "do",
        "does", "did", "i", "can", "you", "it", "this", "that", "why", "when", "where", "which", "be", "should", "if",
        "your", "me", "from", "at", "by", "as", "was", "will", "would", "there", "get", "use", "using", "best", "way",
        "jeeves", "please", "tell", "about", "any", "some"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS books (key TEXT PRIMARY KEY, file TEXT, next_id INTEGER, total INTEGER, done INTEGER,
  passages INTEGER, updated REAL);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(book UNINDEXED, path UNINDEXED, title, heading, text,
  tokenize='porter unicode61 remove_diacritics 2');
"""


def words(q):
    return [w for w in re.findall(r"[a-z0-9][a-z0-9+#.'-]*", (q or "").lower()) if w not in STOP and len(w) > 1]


def fts(q, any_word=False):
    ws = [w.strip(".'-") for w in words(q)][:10]
    ws = [w for w in ws if w]
    return (" OR " if any_word else " ").join(f'"{w}"' for w in ws)


def chunks(title, paras):
    """A page's paragraphs -> [(heading, text)] of about CHUNK characters, cut at headings first."""
    out, head, buf = [], "", []

    def flush():
        t = "\n".join(buf).strip()
        if len(t) >= 80:
            out.append((head, t[:MAX_CHUNK]))
        buf.clear()
    for p in paras:
        if p.startswith("## "):
            flush()
            head = p[3:].strip()[:120]
            continue
        if p.startswith("```") and len(p) > 1600:
            p = p[:1600] + "\n…```"
        if buf and sum(len(x) for x in buf) + len(p) > CHUNK:
            flush()
        buf.append(p)
    flush()
    return out


class Passages:
    def __init__(self, kdir, shelf, opts=None, in_window=None):
        o = opts or {}
        self.on = o.get("knowledge_shelf_passages", True) is not False
        self.path = os.path.join(kdir, "shelf_passages.db")
        self.shelf = shelf
        self.in_window = in_window or (lambda: True)
        self._lock = threading.Lock()
        self.db = None
        self._open()

    def _open(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self.db = sqlite3.connect(self.path, check_same_thread=False)
            self.db.executescript(SCHEMA)
            v = self.db.execute("SELECT v FROM meta WHERE k = 'version'").fetchone()
            if not v or v[0] != str(VERSION):
                self.db.executescript("DELETE FROM chunks; DELETE FROM books;")
                self.db.execute("INSERT OR REPLACE INTO meta VALUES ('version', ?)", (str(VERSION),))
            self.db.commit()
        except sqlite3.Error as e:
            log.warning("passages not opened: %s", e)
            self.db = None

    # ---- state ----------------------------------------------------------------------------------------------------
    def books(self):
        if self.db is None:
            return {}
        with self._lock:
            rows = self.db.execute("SELECT key, file, next_id, total, done, passages, updated FROM books").fetchall()
        return {r[0]: {"file": r[1], "next": r[2], "total": r[3], "done": bool(r[4]), "passages": r[5],
                       "updated": r[6]} for r in rows}

    def ready(self):
        return any(b["passages"] for b in self.books().values())

    def todo(self):
        """Books on the shelf whose passages are missing, unfinished or from an older file."""
        if not self.on or self.db is None:
            return []
        have = self.books()
        out = []
        for key, (arc, fname) in list(self.shelf.archives.items()):
            b = have.get(key)
            if not b or b["file"] != fname or not b["done"]:
                out.append(key)
        return out

    def due(self):
        return bool(self.todo())

    # ---- building -------------------------------------------------------------------------------------------------
    def build(self, deadline=None):
        """Walk the books that need it, in the order the shelf lists them, until done or out of the window. Returns
        True when everything is indexed. Runs in a worker thread."""
        for key in self.todo():
            if not self._walk(key, deadline):
                return False
        return True

    def _walk(self, key, deadline=None):
        arc, fname = self.shelf.archives[key]
        b = self.books().get(key)
        if not b or b["file"] != fname:              # a new copy of the book: start it over
            with self._lock:
                self.db.execute("DELETE FROM chunks WHERE book = ?", (key,))
                self.db.execute("INSERT OR REPLACE INTO books VALUES (?, ?, 0, ?, 0, 0, ?)",
                                (key, fname, arc.entry_count, time.time()))
                self.db.commit()
            start, made = 0, 0
        else:
            start, made = b["next"], b["passages"] or 0
        total = arc.entry_count
        rows = []
        i = start
        for i in range(start, total):
            if (i - start) % 500 == 0 and i > start:
                if not self.in_window() or (deadline and time.time() > deadline):
                    self._save(key, rows, i, made + len(rows), done=False)
                    return False
            try:
                e = arc.get_entry_by_id(i)
                if e.is_redirect or SKIP_PATH.search(e.path):
                    continue
                item = e.get_item()
                if not item.mimetype.startswith("text/html"):
                    continue
                title = (e.title or "").strip()
                paras = html_text(bytes(item.content), limit=40000)
            except Exception:  # noqa: BLE001 - one bad page doesn't stop the book
                continue
            if not title or sum(len(p) for p in paras) < 200:
                continue
            for head, text in chunks(title, paras):
                rows.append((key, e.path, title[:200], head, text))
            if len(rows) >= SAVE_EVERY:
                made += len(rows)
                self._save(key, rows, i + 1, made, done=False)
                rows = []
        made += len(rows)
        self._save(key, rows, total, made, done=True)
        log.info("passages: %s done, %d passages", key, made)
        return True

    def _save(self, key, rows, next_id, made, done):
        with self._lock:
            if rows:
                self.db.executemany("INSERT INTO chunks (book, path, title, heading, text) VALUES (?,?,?,?,?)", rows)
            self.db.execute("UPDATE books SET next_id = ?, passages = ?, done = ?, updated = ? WHERE key = ?",
                            (next_id, made, 1 if done else 0, time.time(), key))
            self.db.commit()

    # ---- searching ------------------------------------------------------------------------------------------------
    def search(self, q, n=5, books=None):
        """[{book, book_title, licence, path, title, heading, text, rank, cover}] best first. cover: the share of the
        question's words that are in the passage."""
        if self.db is None:
            return []
        fq = fts(q)
        if not fq:
            return []
        sql = ("SELECT book, path, title, heading, text, bm25(chunks, 0, 0, 6.0, 3.0, 1.0) AS r FROM chunks "
               "WHERE chunks MATCH ?")
        args = [fq]
        if books:
            sql += f" AND book IN ({','.join('?' * len(books))})"
            args += list(books)
        sql += " ORDER BY r LIMIT ?"
        args.append(max(1, min(int(n), 20)) * 3)
        with self._lock:
            try:
                rows = self.db.execute(sql, args).fetchall()
                if not rows and len(words(q)) >= 3:          # nothing has every word: the best of any of them
                    args[0] = fts(q, any_word=True)
                    rows = self.db.execute(sql, args).fetchall()
            except sqlite3.Error as e:
                log.info("passage search: %s", e)
                return []
        qw = set(w.strip(".'-") for w in words(q))
        out, seen = [], set()
        for book, path, title, head, text, rank in rows:
            if (book, path) in seen:                         # one passage per page
                continue
            seen.add((book, path))
            hay = set(re.findall(r"[a-z0-9][a-z0-9+#.'-]*", f"{title} {head} {text}".lower()))
            stem = {w[:5] for w in hay}
            cover = sum(1 for w in qw if w in hay or w[:5] in stem) / max(1, len(qw))
            b = BOOKS.get(book, (None, None, None, book, ""))
            out.append({"book": book, "book_title": b[3], "licence": b[4], "path": path, "title": title,
                        "heading": head, "text": text, "rank": round(rank, 3), "cover": round(cover, 2)})
            if len(out) >= n:
                break
        return out

    def lines(self, question):
        """For Jeeves: up to two passages, only when most of the question's words are in them."""
        qw = words(question)
        if len(qw) < 2:
            return []
        out = []
        for p in self.search(question, 4):
            title_words = set(re.findall(r"[a-z0-9]+", f"{p['title']} {p['heading']}".lower()))
            if p["cover"] < 0.75 or not any(w in title_words or w[:5] in {t[:5] for t in title_words} for w in qw):
                continue
            where = f"{p['book_title']}: {p['title']}" + (f" › {p['heading']}" if p["heading"] else "")
            body = " ".join(p["text"].split())[:700]
            if BOOKS.get(p["book"], ("",))[0] == "stackexchange":
                # a Q&A page: the question alone answers nothing, so give its start and the answer that follows
                with self._lock:
                    parts = self.db.execute("SELECT heading, text FROM chunks WHERE book = ? AND path = ? ORDER BY "
                                            "rowid LIMIT 4", (p["book"], p["path"])).fetchall()
                if parts and not p["heading"] and len(parts) > 1:
                    q_ = " ".join(parts[0][1].split())[:220]
                    a_ = " ".join(parts[1][1].split())[:520]
                    where = f"{p['book_title']}: {p['title']}"
                    body = f"Question: {q_} Answer: {a_}"
            out.append(f"- [{where}; {p['licence'].split(' (')[0]}]: {body}")
            if len(out) >= 2:
                break
        return out


def block(lines):
    if not lines:
        return ""
    return ("REFERENCE PASSAGES (offline copies of Stack Exchange, iFixit, LibreTexts and DevDocs; community answers "
            "and guides, not checked facts. Use them only if they answer the question, name the source, and say it's "
            "from that site):\n" + "\n".join(lines))
