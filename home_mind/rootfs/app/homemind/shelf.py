"""The Kiwix shelf (0.90.0): more offline libraries in Kiwix's ZIM format, on the Databases page (dbsearch.py).

Home Mind already reads Wikipedia's ZIM with python-libzim; the shelf does the same for any ZIM in Kiwix's catalog.
Each book is found by name in its Kiwix folder (the newest dated file wins), downloaded inside the knowledge download
window into kdir/shelf, and replaces its older copy only once the new one is whole. Search uses each ZIM's own
full-text index (Xapian) and title suggestions; pages are read as plain text with code blocks and steps kept.

The books (option knowledge_shelf, a list of these keys):

    Stack Exchange (CC BY-SA)   3dprinting electronics engineering cooking diy mechanics arduino raspberrypi robotics ham
    iFixit (CC BY-NC-SA)        ifixit
    LibreTexts (mostly CC)      libretexts_eng
    DevDocs (each set's own)    devdocs_python devdocs_javascript devdocs_c devdocs_cpp devdocs_bash devdocs_git

Every result names its book and licence. Nothing here is personal data.
"""
import html
import logging
import os
import re
import threading
import time
from collections import OrderedDict

log = logging.getLogger("homemind.shelf")

KIWIX = "https://download.kiwix.org/zim/"
REFRESH_DAYS = 30
TRIED_HOURS = 6

SE = "CC BY-SA 4.0 (Stack Exchange contributors)"
# key: (group, Kiwix folder, file-name pattern before _YYYY-MM.zim, title, licence)
BOOKS = {
    "3dprinting": ("stackexchange", "stack_exchange", r"3dprinting\.stackexchange\.com_en_all", "3D Printing", SE),
    "electronics": ("stackexchange", "stack_exchange", r"electronics\.stackexchange\.com_en_all", "Electrical Engineering", SE),
    "engineering": ("stackexchange", "stack_exchange", r"engineering\.stackexchange\.com_en_all", "Engineering", SE),
    "cooking": ("stackexchange", "stack_exchange", r"cooking\.stackexchange\.com_en_all", "Cooking", SE),
    "diy": ("stackexchange", "stack_exchange", r"diy\.stackexchange\.com_en_all", "Home Improvement", SE),
    "mechanics": ("stackexchange", "stack_exchange", r"mechanics\.stackexchange\.com_en_all", "Motor Vehicle Maintenance", SE),
    "arduino": ("stackexchange", "stack_exchange", r"arduino\.stackexchange\.com_en_all", "Arduino", SE),
    "raspberrypi": ("stackexchange", "stack_exchange", r"raspberrypi\.stackexchange\.com_en_all", "Raspberry Pi", SE),
    "robotics": ("stackexchange", "stack_exchange", r"robotics\.stackexchange\.com_en_all", "Robotics", SE),
    "ham": ("stackexchange", "stack_exchange", r"ham\.stackexchange\.com_en_all", "Amateur Radio", SE),
    "ifixit": ("ifixit", "ifixit", r"ifixit_en_all", "iFixit repair guides",
               "CC BY-NC-SA 3.0 (iFixit); personal, non-commercial use"),
    "libretexts_eng": ("libretexts", "libretexts", r"libretexts\.org_en_eng", "LibreTexts Engineering",
                       "mostly CC BY / CC BY-NC-SA; each book says its own"),
    "devdocs_python": ("devdocs", "devdocs", r"devdocs_en_python(?:[-~.]?[\d.]+)?", "Python", "Python docs (PSF licence), via DevDocs"),
    "devdocs_javascript": ("devdocs", "devdocs", r"devdocs_en_javascript", "JavaScript", "MDN (CC BY-SA 2.5), via DevDocs"),
    "devdocs_c": ("devdocs", "devdocs", r"devdocs_en_c", "C", "cppreference (CC BY-SA 3.0), via DevDocs"),
    "devdocs_cpp": ("devdocs", "devdocs", r"devdocs_en_cpp", "C++", "cppreference (CC BY-SA 3.0), via DevDocs"),
    "devdocs_bash": ("devdocs", "devdocs", r"devdocs_en_bash", "Bash", "GNU Bash manual (GFDL), via DevDocs"),
    "devdocs_git": ("devdocs", "devdocs", r"devdocs_en_git", "Git", "Git docs (GPL-2.0), via DevDocs"),
}
DEFAULT = list(BOOKS)
GROUPS = {
    "stackexchange": ("Q&A", "Stack Exchange: 3D printing, electronics, engineering, cooking, home improvement, cars, "
                             "Arduino, Raspberry Pi, robotics, ham radio"),
    "ifixit": ("Repair guides", "iFixit: step-by-step repair guides for devices, appliances, cars and tools"),
    "libretexts": ("Textbooks", "LibreTexts: open engineering textbooks"),
    "devdocs": ("Programming docs", "DevDocs: Python, JavaScript, C, C++, Bash and Git reference"),
}

_DROP = re.compile(r"(?is)<(script|style|nav|header|footer|noscript|svg|form|button)\b.*?</\1\s*>")
_HIDE = re.compile(r'(?is)<(\w+)[^>]*\b(?:class|id)=["\'][^"\']*(?:sidebar|related|footer|navbar|toc|vote|'
                   r'post-menu|comments-link|share|breadcrumb)[^"\']*["\'][^>]*>.*?</\1\s*>')
_PRE = re.compile(r"(?is)<pre\b[^>]*>(.*?)</pre\s*>")
_BLOCK = re.compile(r"(?i)</?(?:p|div|br|li|ul|ol|h[1-6]|tr|table|section|article|blockquote|dd|dt|figure|hr)\b[^>]*>")
_LI = re.compile(r"(?i)<li\b[^>]*>")
_HEAD = re.compile(r"(?is)<h([1-4])\b[^>]*>(.*?)</h\1\s*>")
_TAG = re.compile(r"<[^>]+>")


def html_text(raw, limit=60000):
    """A ZIM page as paragraphs of plain text: headings marked "## ", list items "• ", code blocks kept as they are
    (between ``` lines), scripts, menus and sidebars dropped."""
    h = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
    h = _DROP.sub(" ", h)
    for _ in range(2):                         # nested hidden blocks
        h = _HIDE.sub(" ", h)
    codes = []

    def keep(m):
        codes.append(html.unescape(_TAG.sub("", m.group(1))).strip("\n"))
        return f"\n\x00{len(codes) - 1}\x00\n"
    h = _PRE.sub(keep, h)
    h = _HEAD.sub(lambda m: "\n## " + _TAG.sub("", m.group(2)).strip() + "\n", h)
    h = _LI.sub("\n• ", h)
    h = _BLOCK.sub("\n", h)
    h = html.unescape(_TAG.sub("", h))
    out, size = [], 0
    for ln in h.split("\n"):
        m = re.fullmatch(r"\s*\x00(\d+)\x00\s*", ln)
        t = ("```\n" + codes[int(m.group(1))] + "\n```") if m else " ".join(ln.split())
        if not t or t in ("•", "## ") or re.fullmatch(r"[-+]?\d+", t):   # vote counts and stray numbers
            continue
        out.append(t)
        size += len(t)
        if size > limit:
            break
    return out


def kiwix_latest(listing, pattern):
    """The newest file in a Kiwix folder listing matching the book's pattern: (file name, YYYY-MM) or (None, None)."""
    found = sorted(set(re.findall(rf'href="((?:{pattern})_(\d{{4}}-\d{{2}})\.zim)"', listing)), key=lambda x: (x[1], x[0]))
    return found[-1] if found else (None, None)


class Shelf:
    def __init__(self, kdir, opts=None, status=None, save=None, in_window=None, download=None):
        o = opts or {}
        want = o.get("knowledge_shelf", DEFAULT)
        if isinstance(want, str):
            want = [w.strip() for w in want.split(",")]
        self.want = [k for k in (want or []) if k in BOOKS]
        self.dir = os.path.join(kdir, "shelf")
        self.status = status if status is not None else {}
        self._save = save or (lambda: None)
        self.in_window = in_window or (lambda: True)
        self.download = download
        self.archives = {}
        self._lock = threading.Lock()
        self._cache = OrderedDict()
        self.open_all()

    @property
    def st(self):
        return self.status.setdefault("shelf", {"state": "not started"})

    def _book(self, key, **kw):
        self.st.setdefault("books", {}).setdefault(key, {}).update(kw)
        self._save()

    # ---- files ----------------------------------------------------------------------------------------------------
    def files(self, key):
        pat = re.compile(rf"(?:{BOOKS[key][2]})_(\d{{4}}-\d{{2}})\.zim$")
        try:
            names = os.listdir(self.dir)
        except OSError:
            return []
        return sorted((n for n in names if pat.fullmatch(n)), key=lambda n: pat.fullmatch(n).group(1))

    def open_all(self):
        for key in BOOKS:
            self.open(key)

    def open(self, key):
        fs = self.files(key)
        if not fs:
            self.archives.pop(key, None)
            return
        try:
            from libzim.reader import Archive
            self.archives[key] = (Archive(os.path.join(self.dir, fs[-1])), fs[-1])
        except Exception as e:  # noqa: BLE001
            log.warning("shelf %s not opened: %s", key, e)
            self.archives.pop(key, None)

    def ready_books(self):
        return {k: k in self.archives for k in BOOKS}

    def groups_ready(self):
        return {g: any(k in self.archives for k, b in BOOKS.items() if b[0] == g) for g in GROUPS}

    def ready(self):
        return bool(self.archives)

    def _stale(self, key, now=None):
        if key not in self.archives:
            return True
        b = self.st.get("books", {}).get(key, {})
        return (now or time.time()) - (b.get("checked") or 0) > REFRESH_DAYS * 86400

    def due(self, now=None):
        now = now or time.time()
        return any(self._stale(k, now) and now - (self.st.get("books", {}).get(k, {}).get("tried") or 0) >
                   TRIED_HOURS * 3600 for k in self.want)

    async def _listing(self, folder):
        import aiohttp
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
            async with s.get(KIWIX + folder + "/") as r:
                if r.status != 200:
                    raise RuntimeError(f"Kiwix {folder}: HTTP {r.status}")
                return await r.text()

    async def build(self, force_window=False):
        """Fetch every wanted book that's missing or a month old (newest file in its Kiwix folder), smallest folders'
        books first. A book that fails is an error for that book only."""
        os.makedirs(self.dir, exist_ok=True)
        rw = not force_window
        self.st.update(state="downloading", error="", tried=time.time())
        self._save()
        listings, finished = {}, True
        for key in self.want:
            if not self._stale(key):
                continue
            if rw and not self.in_window():
                finished = False
                break
            group, folder, pat, title, _ = BOOKS[key]
            self._book(key, tried=time.time(), error="")
            try:
                if folder not in listings:
                    listings[folder] = await self._listing(folder)
                name, date = kiwix_latest(listings[folder], pat)
                if not name:
                    raise RuntimeError(f"{title} isn't in Kiwix's {folder} folder right now")
                have = self.files(key)
                if have and have[-1] == name:
                    self._book(key, state="ready", file=name, date=date, checked=time.time())
                    continue
                self._book(key, state="downloading", file=name, date=date)
                ok = await self.download(KIWIX + folder + "/" + name, os.path.join(self.dir, name), "shelf_dl",
                                         respect_window=rw)
                if not ok:
                    self._book(key, state="download paused")
                    finished = False
                    continue
                with self._lock:
                    self.archives.pop(key, None)
                    for old in have:                 # the new file is whole: the old one goes
                        if old != name:
                            try:
                                os.remove(os.path.join(self.dir, old))
                            except OSError:
                                pass
                    self.open(key)
                    self._cache.clear()
                self._book(key, state="ready" if key in self.archives else "error", file=name, date=date,
                           checked=time.time(), size=os.path.getsize(os.path.join(self.dir, name)),
                           error="" if key in self.archives else "downloaded but couldn't be opened")
            except Exception as e:  # noqa: BLE001
                log.warning("shelf %s: %s", key, e)
                self._book(key, state="error", error=str(e)[:200])
        self.st.update(state="ready" if finished else "paused until the download window")
        self._save()
        return finished

    # ---- reading --------------------------------------------------------------------------------------------------
    def _read(self, key, entry):
        ck = (key, entry.path)
        with self._lock:
            if ck in self._cache:
                self._cache.move_to_end(ck)
                return self._cache[ck]
        paras = html_text(bytes(entry.get_item().content))
        with self._lock:
            self._cache[ck] = paras
            while len(self._cache) > 48:
                self._cache.popitem(last=False)
        return paras

    def _hits(self, key, q, n):
        from libzim.search import Query, Searcher
        from libzim.suggestion import SuggestionSearcher
        arc = self.archives[key][0]
        paths = []
        try:
            if arc.has_fulltext_index:
                res = Searcher(arc).search(Query().set_query(q))
                paths += [r if isinstance(r, str) else getattr(r, "path", None) for r in res.get_results(0, n + 3)]
        except Exception as e:  # noqa: BLE001
            log.info("shelf %s full text: %s", key, e)
        try:
            paths += list(SuggestionSearcher(arc).suggest(q).get_results(0, 3))
        except Exception:  # noqa: BLE001
            pass
        out, seen = [], set()
        for p in paths:
            if not p:
                continue
            try:
                e = arc.get_entry_by_path(p)
                if e.is_redirect:
                    e = e.get_redirect_entry()
            except Exception:  # noqa: BLE001
                continue
            if e.path in seen or not (e.title or "").strip():
                continue
            seen.add(e.path)
            out.append(e)
            if len(out) >= n:
                break
        return out

    def search(self, group, q, n=5):
        """[{book, title, path, text, licence}] from every ready book in the group, taken in turns so one big book
        doesn't crowd out the rest."""
        keys = [k for k, b in BOOKS.items() if b[0] == group and k in self.archives]
        per = {}
        for k in keys:
            try:
                per[k] = self._hits(k, q, n)
            except Exception as e:  # noqa: BLE001
                log.warning("shelf search %s: %s", k, e)
        out, i = [], 0
        while len(out) < n and any(i < len(v) for v in per.values()):
            for k in keys:
                v = per.get(k) or []
                if i < len(v) and len(out) < n:
                    e = v[i]
                    paras = self._read(k, e)
                    body = [p for p in paras if not p.startswith("## ") and not p.startswith("```")]
                    out.append({"book": k, "title": e.title, "path": e.path, "text": " ".join(body[:3])[:600],
                                "licence": BOOKS[k][4], "book_title": BOOKS[k][3]})
            i += 1
        return out

    def read(self, key, path):
        if key not in self.archives:
            return None
        arc, fname = self.archives[key]
        try:
            e = arc.get_entry_by_path(path)
            if e.is_redirect:
                e = e.get_redirect_entry()
        except Exception:  # noqa: BLE001
            return None
        return {"book": key, "title": e.title, "path": e.path, "paras": self._read(key, e)[:400],
                "book_title": BOOKS[key][3], "licence": BOOKS[key][4],
                "date": (re.search(r"(\d{4}-\d{2})\.zim$", fname) or [None, ""])[1]}
