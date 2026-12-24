"""Documents and manuals (#50): appliance manuals, warranties, recipes, any PDF, text, Markdown or HTML file.

Each document is split into sections (a PDF page each; text by headings, about 1,500 characters at most) and kept
in its own tables with its own search index, apart from the notes, so a 200-page manual never crowds out what you
told Home Mind. For a question, the best two sections are added to what the model reads, after the notes, labelled
with the document's name and page, and the model is asked to say which page it used.

Add documents by dropping files into the docs folder (option docs_folder, default /share/home-mind/docs; checked every
hour), or POST /api/docs (a file upload, or JSON with name and text). GET /api/docs lists them; DELETE removes one.
"""
import hashlib
import html
import io
import os
import re
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (id INTEGER PRIMARY KEY, name TEXT, path TEXT, sha TEXT UNIQUE, pages INTEGER,
                                 added REAL);
CREATE TABLE IF NOT EXISTS doc_sections (id INTEGER PRIMARY KEY, doc INTEGER, page INTEGER, heading TEXT, text TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS doc_fts USING fts5(heading, text, content='doc_sections', content_rowid='id',
                                                      tokenize='porter unicode61');
CREATE TRIGGER IF NOT EXISTS doc_ai AFTER INSERT ON doc_sections BEGIN
  INSERT INTO doc_fts(rowid, heading, text) VALUES (new.id, new.heading, new.text);
END;
CREATE TRIGGER IF NOT EXISTS doc_ad AFTER DELETE ON doc_sections BEGIN
  INSERT INTO doc_fts(doc_fts, rowid, heading, text) VALUES('delete', old.id, old.heading, old.text);
END;
CREATE TABLE IF NOT EXISTS doc_vec (section INTEGER PRIMARY KEY, vec BLOB);
CREATE TABLE IF NOT EXISTS doc_bg (idx INTEGER PRIMARY KEY, vec BLOB);
CREATE TRIGGER IF NOT EXISTS doc_vec_ad AFTER DELETE ON doc_sections BEGIN
  DELETE FROM doc_vec WHERE section = old.id;
END;
"""
# meaning search (0.75.0): each section is embedded with the e5-base model the offline Wikipedia meaning search already
# loads ("passage: ..."), in the background; a question ("query: ...") finds sections near it even with none of their
# words: "my internet box is acting up, how do I restart it from scratch?" finds the router manual's reset steps.
SENSE_MIN = 0.80          # e5 cosine: unrelated text sits around 0.70-0.77
SENSE_NEAR = 0.025        # and within this of the best section
# e5's cosines bunch up (0.7-0.9) and a vague question scores high against everything, so an absolute floor let
# "what house upkeep is coming up?" find pages of a personal letter (live test, 0.75.1). A section now has to beat
# the question's similarity to these off-topic passages by SENSE_MARGIN, and, with enough sections, stand out from
# the rest of the Files (z-score). The passages are embedded once in the background, before any section.
SENSE_MARGIN = 0.03
SENSE_Z = 3.0
BACKGROUND = [
    "The recipe calls for two cups of flour, a pinch of salt and butter, baked for twenty minutes.",
    "The team scored in the final minute to win the championship game in overtime.",
    "Quarterly tax payments are due in April, June, September and January for self-employed people.",
    "The Roman Empire expanded across the Mediterranean before its western half fell in the fifth century.",
    "Change the oil every five thousand miles and rotate the tires at the same time.",
    "The hotel has a pool, free breakfast and a shuttle to the airport every half hour.",
    "Photosynthesis turns sunlight, water and carbon dioxide into sugar and oxygen.",
    "The meeting was moved to Thursday afternoon because the manager is traveling.",
    "Water the tomato plants in the morning and add mulch to keep the soil moist.",
    "The novel follows a young detective solving a murder in a small coastal town.",
    "Press and hold the power button for ten seconds to restart the device.",
    "The lease requires sixty days of notice before moving out and a security deposit.",
    "A balanced diet includes vegetables, whole grains, lean protein and fruit.",
    "The concert tickets go on sale Friday at ten in the morning online.",
    "Use a level and a stud finder before mounting the shelf on the wall.",
    "The flight was delayed by two hours because of a storm over Chicago.",
    "Dogs need daily walks, regular vet visits and their vaccines kept up to date.",
    "The warranty covers parts and labor for one year from the date of purchase.",
    "Students must submit the final project and presentation by the end of the semester.",
    "The museum is open Tuesday through Sunday and closed on public holidays.",
    "Our family dinner on Sunday will have grandparents, cousins and a big roast.",
    "The bank charges a fee for wire transfers and overdrafts on checking accounts.",
    "Stretch for ten minutes before running to avoid pulling a muscle.",
    "The software update fixes bugs, improves battery life and adds new emoji.",
    "Recycling goes out on Tuesdays and the trash is collected on Fridays.",
    "The insurance claim needs photos of the damage and the police report number.",
    "Plant bulbs in the fall about six inches deep for flowers in the spring.",
    "The doctor said to rest, drink fluids and come back if the fever lasts.",
    "We wrote this letter to explain our decision and answer questions from family and friends.",
    "Clean the filter monthly and replace it once a year for best performance.",
    "The election results will be announced after all the ballots are counted.",
    "Set the oven to 350 degrees and grease the pan before pouring the batter.",
]
SENSE_CHARS = 1200
EXTS = (".pdf", ".txt", ".md", ".markdown", ".html", ".htm",
        ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".csv", ".tsv", ".json", ".rtf", ".eml")   # 0.56: office files too
OFFICE = (".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp")
MAX_TEXT = 2_000_000      # characters read from one file (a huge spreadsheet is cut, not a crash)
MAX_SECTION = 1500
MIN_SCORE = 2.0          # bm25 (negated): weaker matches than this aren't shown


def decode(data):
    """Text from a file's bytes: UTF-8 (a BOM dropped), UTF-16 with a BOM (Windows Notepad), else Windows-1252 /
    Latin-1, as older manuals and recipes are saved; never the replacement character for every accented letter."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp1252")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _stem(w):
    """A rough stem, to tell whether a section has a question's word in some form (FTS matches 'filters' to 'filter'
    and 'cleaning' to 'clean'; the check after it must too)."""
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[:-len(suf)]
    return w


def _xml_text(xml, para_tags):
    """Text of an Office XML part: a new line at each paragraph / row / cell end, every tag dropped."""
    xml = re.sub(r"(?i)</(?:" + "|".join(para_tags) + r")>", "\n", xml)
    xml = re.sub(r"(?i)<(?:w:tab|text:tab|w:br|text:line-break)\b[^>]*/?>", " ", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


PART_MAX, ZIP_MAX = 50 * 1024 * 1024, 200 * 1024 * 1024      # one part, and all of a file's parts, unpacked
FILE_MAX = 300 * 1024 * 1024                                 # a bigger file isn't text worth reading


def zip_text(z, n, most, left=None):
    """A zip part as text, never unpacking more than `most` bytes whatever size the file claims it is ('' when it's
    bigger: a zip bomb, or too big to be text worth reading). left: [bytes still allowed for the whole file]."""
    if z.getinfo(n).file_size > most:
        return ""
    most = most if left is None else min(most, left[0])
    with z.open(n) as fh:
        raw = fh.read(most + 1)
    if left is not None:
        left[0] = max(0, left[0] - len(raw))
    return "" if len(raw) > most else raw.decode("utf-8", "replace")


def office_text(name, data):
    """Plain text of a Word, Excel or PowerPoint file (or the OpenDocument kinds), read from its zip: no extra
    library. Word: paragraphs, headings marked '# ' so they become sections. Excel: each sheet's rows, cells joined by
    ' | '. PowerPoint: one section per slide."""
    import zipfile
    low = name.lower()
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError(f"{name}: not a valid {low.rsplit('.', 1)[-1]} file") from None
    names = z.namelist()
    left = [ZIP_MAX]

    def rd(n):
        return zip_text(z, n, PART_MAX, left)
    if low.endswith(".docx"):
        xml = rd("word/document.xml") if "word/document.xml" in names else ""
        xml = re.sub(r'(?s)<w:p\b(?:(?!</w:p>).)*?<w:pStyle w:val="(?:Heading|Title)[^"]*"/>', lambda m: m.group(0) + "# ",
                     xml)
        return _xml_text(xml, ["w:p", "w:tr"])
    if low.endswith(".xlsx"):
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in re.findall(r"(?s)<si>(.*?)</si>", rd("xl/sharedStrings.xml")):
                shared.append(html.unescape("".join(re.findall(r"(?s)<t[^>]*>(.*?)</t>", si))))
        sheet_names = re.findall(r'<sheet [^>]*name="([^"]+)"', rd("xl/workbook.xml")) if "xl/workbook.xml" in names else []
        sheets = sorted((n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                        key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[-1]).group(1)))
        out = []
        for i, sn in enumerate(sheets):
            out.append("# " + (html.unescape(sheet_names[i]) if i < len(sheet_names) else f"Sheet {i + 1}"))
            for row in re.findall(r"(?s)<row\b[^>]*>(.*?)</row>", rd(sn)):
                cells = []
                for attrs, body in re.findall(r"(?s)<c\b([^>]*)>(.*?)</c>", row):
                    v = re.search(r"(?s)<v>(.*?)</v>", body)
                    t = re.search(r'\bt="(\w+)"', attrs)
                    if t and t.group(1) == "s" and v:
                        try:
                            cells.append(shared[int(v.group(1))])
                        except (ValueError, IndexError):
                            pass
                    elif t and t.group(1) == "inlineStr":
                        cells.append(html.unescape("".join(re.findall(r"(?s)<t[^>]*>(.*?)</t>", body))))
                    elif v:
                        cells.append(html.unescape(v.group(1)))
                if any(c.strip() for c in cells):
                    out.append(" | ".join(c.strip() for c in cells))
        return "\n".join(out)
    if low.endswith(".pptx"):
        slides = sorted((n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                        key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        return "\n".join(f"# Slide {i}\n" + _xml_text(rd(n), ["a:p"]) for i, n in enumerate(slides, 1))
    # OpenDocument (.odt, .ods, .odp)
    xml = rd("content.xml") if "content.xml" in names else ""
    xml = re.sub(r"(?i)<text:h\b[^>]*>", "\n# ", xml)
    xml = re.sub(r"(?i)<draw:page\b[^>]*draw:name=\"([^\"]*)\"[^>]*>", lambda m: "\n# " + m.group(1) + "\n", xml)
    xml = re.sub(r"(?i)<table:table\b[^>]*table:name=\"([^\"]*)\"[^>]*>", lambda m: "\n# " + m.group(1) + "\n", xml)
    xml = re.sub(r"(?i)</table:table-cell>", " | ", xml)
    return _xml_text(xml, ["text:p", "text:h", "table:table-row"])


def _rtf_text(text):
    """Rough plain text from RTF: control words and groups like the font table dropped."""
    text = re.sub(r"(?s)\{\\\*[^{}]*\}|\{\\(?:fonttbl|colortbl|stylesheet|info)(?:[^{}]|\{[^{}]*\})*\}", "", text)
    text = re.sub(r"\\(?:par|line)\b ?", "\n", text)
    text = re.sub(r"\\'([0-9a-f]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("cp1252", "replace"), text)
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?|[{}]", "", text)
    return text


def _eml_text(data):
    """Subject, sender, date and the plain-text body of a saved email (.eml)."""
    from email import policy
    from email.parser import BytesParser
    m = BytesParser(policy=policy.default).parsebytes(data)
    head = "\n".join(f"{k}: {m[k]}" for k in ("Subject", "From", "To", "Date") if m[k])
    body = m.get_body(preferencelist=("plain", "html"))
    txt = body.get_content() if body is not None else ""
    if body is not None and body.get_content_type() == "text/html":
        txt = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", txt)))
    return f"# {m['Subject'] or 'Email'}\n{head}\n\n{txt}"


def pages_of(name, data):
    """[(page, heading, text)] from a file's bytes."""
    low = name.lower()
    if low.endswith(".pdf"):
        try:
            from pypdf import PdfReader
        except ImportError as e:  # pragma: no cover - pypdf is in the image
            raise RuntimeError("reading PDFs needs pypdf") from e
        rd = PdfReader(io.BytesIO(data))
        if rd.is_encrypted:
            try:
                ok = rd.decrypt("")                 # many manuals are "encrypted" only against editing
            except Exception:  # noqa: BLE001
                ok = 0
            if not ok:
                raise ValueError(f"{name}: the PDF is password-protected (save an unlocked copy)")
        out = []
        for i, pg in enumerate(rd.pages, 1):
            try:
                t = pg.extract_text() or ""
            except Exception:  # noqa: BLE001 - one broken page doesn't lose the rest (page numbers stay right)
                continue
            t = re.sub(r"[ \t]+", " ", t).strip()
            if t:
                first = next((x.strip() for x in t.splitlines() if len(x.strip()) > 3), "")[:80]
                out.append((i, first, t))
        # Preserve sentences/steps split across PDF page breaks only when a page is long/continuing
        # (never pull page N+1's topic onto a short standalone page N)
        if len(out) > 1:
            overlapped = []
            for idx, (pg_no, hd, txt) in enumerate(out):
                mid_sentence = bool(txt) and txt[-1] not in ".!?:;"
                if idx + 1 < len(out) and len(txt) < MAX_SECTION and (len(txt) >= 600 or mid_sentence):
                    nxt = out[idx + 1][2][:220]
                    if len(out[idx + 1][2]) > 220 and " " in nxt:
                        nxt = nxt.rsplit(" ", 1)[0]
                    if nxt:
                        txt = f"{txt} {nxt}"
                overlapped.append((pg_no, hd, txt))
            out = overlapped
        return out
    if low.endswith(OFFICE):
        text = office_text(name, data)
    elif low.endswith(".eml"):
        text = _eml_text(data)
    else:
        text = decode(data)
    if low.endswith(".rtf"):
        text = _rtf_text(text)
    elif low.endswith((".csv", ".tsv")):
        import csv
        rows = csv.reader(io.StringIO(text[:MAX_TEXT]), delimiter="\t" if low.endswith(".tsv") else ",")
        try:
            text = "\n".join(" | ".join(c.strip() for c in r) for r in rows if any(c.strip() for c in r))
        except csv.Error:
            pass                            # not really a CSV: read as plain text
    text = text[:MAX_TEXT]
    if low.endswith((".html", ".htm")):
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
        text = re.sub(r"(?i)<(h[1-4])[^>]*>", "\n# ", text)
        text = re.sub(r"(?i)</h[1-4]\s*>|<br\s*/?>|</p\s*>|</li\s*>", "\n", text)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    sections, head, buf = [], "", []
    overlap = 200

    def flush():
        body = re.sub(r"\s+", " ", " ".join(buf)).strip()
        while body:
            cut = body[:MAX_SECTION]
            if len(body) > MAX_SECTION and ". " in cut[MAX_SECTION // 2:]:
                cut = cut[:cut.rindex(". ") + 1]
            sections.append((len(sections) + 1, head, cut.strip()))
            if len(cut) >= len(body):
                break
            rest = body[len(cut):].strip()
            if not rest:
                break
            tail = cut[-overlap:].lstrip()
            if " " in tail and len(cut) > overlap:
                tail = tail.split(" ", 1)[1]
            body = f"{tail} {rest}".strip() if tail and len(rest) > overlap // 2 else rest
    for line in text.splitlines():
        m = re.match(r"\s*#{1,4}\s+(.+)", line)
        if m:
            flush()
            head, buf = m.group(1).strip()[:80], []
        else:
            buf.append(line)
    flush()
    return sections


class Docs:
    def __init__(self, store, folder=None):
        self.store, self.folder = store, folder
        self.encoder = None            # a callable giving the e5 encoder (wikisense) or None; set by main
        self.ranker = None             # optional local CrossEncoder (or callable returning one) for section reranking
        self._mat = None               # (generation, section ids, matrix) of the vectors
        self._gen = 0                  # bumped by every change to sections or vectors: ids are reused after a delete
        self._bg, self.last_sense = None, None
        with store.lock:
            store.db.executescript(SCHEMA)
            store.db.commit()

    def _enc(self):
        try:
            return self.encoder() if callable(self.encoder) else self.encoder
        except Exception:  # noqa: BLE001
            return None

    def _background(self, enc=None, build=False):
        """The off-topic passages' vectors (matrix), from the table; built once when build=True."""
        import numpy as np
        if self._bg is not None:
            return self._bg
        rows = self.store.db.execute("SELECT idx, vec FROM doc_bg ORDER BY idx").fetchall()
        if len(rows) == len(BACKGROUND):
            self._bg = np.stack([np.frombuffer(r[1], dtype=np.float16).astype(np.float32) for r in rows])
            return self._bg
        if not build or enc is None:
            return None
        vecs = [np.asarray(enc.embed("passage: " + t), dtype=np.float16) for t in BACKGROUND]
        with self.store.lock:
            self.store.db.execute("DELETE FROM doc_bg")
            self.store.db.executemany("INSERT INTO doc_bg(idx, vec) VALUES(?,?)",
                                      [(i, v.tobytes()) for i, v in enumerate(vecs)])
            self.store.db.commit()
        self._bg = np.stack([v.astype(np.float32) for v in vecs])
        return self._bg

    def index_meaning(self, limit=24):
        """Embed up to limit sections that have no vector yet; returns how many. Nothing without the encoder.
        The off-topic background passages come first, once."""
        enc = self._enc()
        if enc is None:
            return 0
        import numpy as np
        if self._background() is None:
            self._background(enc, build=True)
            return 0
        rows = self.store.db.execute(
            "SELECT s.id, s.heading, s.text, d.name FROM doc_sections s JOIN docs d ON d.id = s.doc "
            "LEFT JOIN doc_vec v ON v.section = s.id WHERE v.section IS NULL ORDER BY s.id LIMIT ?",
            (int(limit),)).fetchall()
        done = []
        for r in rows:
            text = f"{os.path.splitext(r['name'])[0]}. {r['heading'] or ''}. {r['text'] or ''}"[:SENSE_CHARS]
            try:
                v = np.asarray(enc.embed("passage: " + text), dtype=np.float16)
            except Exception:  # noqa: BLE001
                continue
            done.append((r["id"], v.tobytes()))
        if done:
            with self.store.lock:
                self.store.db.executemany("INSERT OR REPLACE INTO doc_vec(section, vec) VALUES(?,?)", done)
                self.store.db.commit()
            self._gen += 1
        return len(done)

    def _matrix(self):
        import numpy as np
        gen = self._gen
        if self._mat is None or self._mat[0] != gen:
            with self.store.lock:
                rows = self.store.db.execute("SELECT section, vec FROM doc_vec ORDER BY section").fetchall()
            vecs = [(r[0], np.frombuffer(r[1], dtype=np.float16)) for r in rows]
            if vecs:              # the most common length wins: a vector from another model is skipped, not a crash
                from collections import Counter
                dim = Counter(len(v) for _, v in vecs).most_common(1)[0][0]
                vecs = [(i, v) for i, v in vecs if len(v) == dim]
            ids = [i for i, _ in vecs]
            m = np.stack([v.astype(np.float32) for _, v in vecs]) if vecs else None
            self._mat = (gen, ids, m)
        return self._mat[1], self._mat[2]

    def by_meaning(self, question, k=2):
        """Sections near the question in meaning; [] on any trouble, so the keyword results always stand."""
        try:
            return self._by_meaning(question, k)
        except Exception as e:  # noqa: BLE001
            import logging
            logging.getLogger("homemind.docs").warning("documents by meaning: %s", e)
            return []

    def _by_meaning(self, question, k=2):
        enc = self._enc()
        if enc is None or not (question or "").strip():
            return []
        import numpy as np
        ids, m = self._matrix()
        if m is None:
            return []
        try:
            q = np.asarray(enc.embed("query: " + question), dtype=np.float32)
        except Exception:  # noqa: BLE001
            return []
        bg = self._background()
        if bg is None:
            return []                    # not calibrated yet: no meaning hits rather than loose ones
        sims = m @ q
        floor = float(np.mean(np.sort(bg @ q)[-3:])) + SENSE_MARGIN
        order = np.argsort(-sims)[: k * 2]
        best = float(sims[order[0]])
        self.last_sense = {"best": round(best, 3), "floor": round(floor, 3)}     # for tuning on the device
        if best < max(SENSE_MIN, floor):
            return []
        if len(sims) >= 50 and float(np.std(sims)) > 0:
            z = (sims - float(np.mean(sims))) / float(np.std(sims))
        else:
            z = None
        keep = [(ids[i], float(sims[i])) for i in order
                if sims[i] >= max(best - SENSE_NEAR, floor, SENSE_MIN) and (z is None or z[i] >= SENSE_Z)][:k]
        out = []
        for sid, sim in keep:
            r = self.store.db.execute("SELECT s.id, s.page, s.heading, s.text, d.name FROM doc_sections s "
                                      "JOIN docs d ON d.id = s.doc WHERE s.id=?", (sid,)).fetchone()
            if r:
                out.append(dict(r, score=round(sim, 3), meaning=True))
        return out

    def add(self, name, data, path=None):
        name = os.path.basename(str(name or "").replace("\\", "/")).strip() or "document"   # never a path (bug-hunt set)
        if not data:
            raise ValueError(f"{name}: empty file")
        sha = hashlib.sha256(data).hexdigest()
        have = self.store.db.execute("SELECT id, path FROM docs WHERE sha=?", (sha,)).fetchone()
        if have:
            if path and have[1] and have[1] != path and not os.path.exists(have[1]):
                with self.store.lock:           # the file was renamed or moved (or a copy is all that is left)
                    self.store.db.execute("UPDATE docs SET name=?, path=? WHERE id=?", (name, path, have[0]))
                    self.store.db.commit()
            return {"id": have[0], "name": name, "already": True}
        try:
            secs = pages_of(name, data)
        except ValueError:
            raise
        except Exception as e:  # noqa: BLE001 - a broken PDF is the file's problem, not a crash
            raise ValueError(f"{name}: can't read it ({type(e).__name__})") from None
        if not secs:
            raise ValueError(f"{name}: no text found" + (" (a scanned PDF needs OCR first)" if name.lower().endswith(".pdf")
                                                         else ""))
        with self.store.lock:
            cur = self.store.db.execute("INSERT INTO docs(name, path, sha, pages, added) VALUES(?,?,?,?,?)",
                                        (name, path, sha, len(secs), time.time()))
            did = cur.lastrowid
            self.store.db.executemany("INSERT INTO doc_sections(doc, page, heading, text) VALUES(?,?,?,?)",
                                      [(did, p, h, t) for p, h, t in secs])
            self.store.db.commit()
        self._gen += 1
        self.store.log("doc", None, name=name, sections=len(secs))
        return {"id": did, "name": name, "sections": len(secs)}

    def remove(self, did):
        with self.store.lock:
            self.store.db.execute("DELETE FROM doc_sections WHERE doc=?", (int(did),))
            n = self.store.db.execute("DELETE FROM docs WHERE id=?", (int(did),)).rowcount
            self.store.db.commit()
        self._gen += 1
        return bool(n)

    def list(self):
        return [dict(r) for r in self.store.db.execute("SELECT id, name, pages, added, path FROM docs ORDER BY name")]

    def scan(self):
        """Add new files from the docs folder; drop documents whose file is gone."""
        if not self.folder or not os.path.isdir(self.folder):
            return {"added": 0}
        added, changed, seen = 0, 0, set()
        top = os.path.join(self.folder, "")
        for root, dirs, files in os.walk(self.folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]      # the files' .trash (drive.py) isn't read
            for f in files:
                if f.startswith((".", "~$")) or not f.lower().endswith(EXTS):
                    continue
                p = os.path.join(root, f)
                seen.add(p)
                old = self.store.db.execute("SELECT id, sha, added FROM docs WHERE path=?", (p,)).fetchone()
                try:
                    if old and os.path.getmtime(p) <= old[2]:
                        continue
                    if os.path.getsize(p) > FILE_MAX:
                        continue
                    with open(p, "rb") as fh:
                        data = fh.read()
                    if old and hashlib.sha256(data).hexdigest() == old[1]:
                        continue
                    r = self.add(f, data, p)
                    if old:                     # the file was edited: its new text replaces the old
                        self.remove(old[0])
                        changed += 1
                    else:
                        added += not r.get("already")
                except Exception:  # noqa: BLE001 - one bad file doesn't stop the rest
                    continue
        gone = [r[0] for r in self.store.db.execute("SELECT id, path FROM docs WHERE path IS NOT NULL")
                if r[1].startswith(top) and r[1] not in seen]
        for g in gone:
            self.remove(g)
        return {"added": added, "removed": len(gone), "changed": changed}

    def search(self, question, k=2):
        from .store import STOP, words
        ws = [w for w in words(question) if w not in STOP and len(w) > 2]
        if not ws:
            return []
        q = " OR ".join(f'"{w}"' for w in ws[:12])
        try:
            rows = self.store.db.execute(
                "SELECT s.id, s.page, s.heading, s.text, d.name, -bm25(doc_fts, 2.0, 1.0) AS score FROM doc_fts "
                "JOIN doc_sections s ON s.id = doc_fts.rowid JOIN docs d ON d.id = s.doc WHERE doc_fts MATCH ? "
                "ORDER BY bm25(doc_fts, 2.0, 1.0) LIMIT ?", (q, k * 3)).fetchall()
        except Exception:  # noqa: BLE001 - an odd question for FTS: no documents
            return []
        # bm25 scores words by how rare they are among all sections: with only a few short documents every word is
        # "common" and scores near 0, so the floor applies once there are enough sections for scores to mean something
        n = self.store.db.execute("SELECT COUNT(*) FROM doc_sections").fetchone()[0]
        floor = MIN_SCORE if n >= 20 else 0.0
        out = []
        for r in rows:
            body = (r["text"] + " " + (r["heading"] or "")).lower()
            hit = sum(1 for w in set(ws) if _stem(w) in body)
            if r["score"] >= floor and hit >= min(2, len(set(ws))):
                out.append(dict(r))
        return out[:k]

    def _ranker(self):
        try:
            return self.ranker() if callable(self.ranker) else self.ranker
        except Exception:  # noqa: BLE001
            return None

    def find(self, question, k=2):
        """Keyword sections first, then sections near in meaning that the keywords missed.
        When a local CrossEncoder ranker is available, rerank the candidate pool for higher precision."""
        rk = self._ranker()
        pool_k = max(k * 3, 6) if rk is not None else k
        hs = self.search(question, pool_k)
        if len(hs) < pool_k:
            have = {h["id"] for h in hs}
            hs += [h for h in self.by_meaning(question, pool_k) if h["id"] not in have][: pool_k - len(hs)]
        if rk is not None and len(hs) > 1:
            try:
                passages = [f"{h.get('heading') or h.get('name') or ''}: {(h.get('text') or '')[:900]}" for h in hs]
                ce = rk.scores(question, passages)
                order = sorted(range(len(hs)), key=lambda i: ce[i], reverse=True)
                hs = [dict(hs[i], ce_score=round(float(ce[i]), 3)) for i in order]
            except Exception:  # noqa: BLE001 - cross-encoder failure keeps original order
                pass
        return hs[:k]

    def lines(self, question):
        hs = self.find(question)
        if not hs:
            return ""
        from .mind import snippet_window
        return ("FROM YOUR DOCUMENTS (say which document and page you used):\n" +
                "\n".join(f"- {h['name']}, {'page' if h['name'].lower().endswith('.pdf') else 'section'} {h['page']}: "
                          f"{snippet_window(h['text'], question, 700)}" for h in hs))
