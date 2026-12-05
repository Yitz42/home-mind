"""What Files' viewer shows for files a browser can't show by itself (0.72): Word, Excel and PowerPoint as their text
and tables, saved emails with their attachments, what's inside a zip, calendar invites (.ics) and contact cards (.vcf).
Standard library only; every reader caps what it reads, so a huge or hostile file gives a short answer, not a hang.
"""
import html
import io
import re
import zipfile
from datetime import date, datetime, timedelta, timezone

MAX_PART = 50 * 1024 * 1024        # one part of an Office zip, or one zip entry read into memory
MAX_ROWS, MAX_COLS = 2000, 60      # a spreadsheet's rows and columns shown per sheet
MAX_ENTRIES = 3000                 # a zip's files listed


def kind(name):
    low = (name or "").lower()
    for k, exts in (("word", (".docx",)), ("sheet", (".xlsx",)), ("slides", (".pptx",)), ("email", (".eml",)),
                    ("zip", (".zip",)), ("calendar", (".ics",)), ("contact", (".vcf",))):
        if low.endswith(exts):
            return k
    return None


def view(name, data):
    """{kind, ...} for the viewer, or ValueError with a short reason."""
    k = kind(name)
    if k in ("word", "sheet", "slides"):
        return dict(_office(k, name, data), kind=k)
    if k == "email":
        return dict(email_view(data), kind=k)
    if k == "zip":
        return dict(zip_list(data), kind=k)
    if k == "calendar":
        return {"kind": k, "events": ics_events(data)}
    if k == "contact":
        return {"kind": k, "contacts": vcards(data)}
    raise ValueError("this kind of file has no viewer here")


# --- Office ------------------------------------------------------------------------------------------------------

def _zip(name, data):
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError(f"{name} isn't a valid {name.rsplit('.', 1)[-1].upper()} file") from None


def _read(z, n):
    try:
        info = z.getinfo(n)
    except KeyError:
        return ""
    if info.file_size > MAX_PART:
        return ""
    return z.read(n).decode("utf-8", "replace")


def _runs(xml):
    """The text of a Word or PowerPoint paragraph: its runs, tabs as spaces, line breaks kept."""
    xml = re.sub(r"<(?:w:tab|a:tab)\b[^>]*/>", "\t", xml)
    xml = re.sub(r"<(?:w:br|w:cr|a:br)\b[^>]*/?>", "\n", xml)
    return html.unescape("".join(re.findall(r"(?s)<(?:w|a):t(?:\s[^>]*)?>(.*?)</(?:w|a):t>", xml)))


def _office(k, name, data):
    z = _zip(name, data)
    if k == "word":
        body = _read(z, "word/document.xml")
        blocks = []
        for m in re.finditer(r"(?s)<w:tbl>.*?</w:tbl>|<w:p\b[^>]*/>|<w:p\b.*?</w:p>", body):
            x = m.group(0)
            if x.startswith("<w:tbl>"):
                rows = [[_runs(c).strip() for c in re.findall(r"(?s)<w:tc\b.*?</w:tc>", r)]
                        for r in re.findall(r"(?s)<w:tr\b.*?</w:tr>", x)]
                if any(any(c for c in r) for r in rows):
                    blocks.append({"t": "table", "rows": rows[:MAX_ROWS]})
                continue
            text = _runs(x)
            if not text.strip():
                continue
            st = re.search(r'<w:pStyle w:val="([^"]+)"', x)
            style = st.group(1) if st else ""
            h = re.match(r"(?i)(?:heading|kop|titre|überschrift)\s*(\d)", style)
            if re.match(r"(?i)title", style):
                blocks.append({"t": "h", "level": 1, "text": text.strip()})
            elif h:
                blocks.append({"t": "h", "level": min(int(h.group(1)) + 1, 4), "text": text.strip()})
            elif "<w:numPr>" in x or re.match(r"(?i)list", style):
                blocks.append({"t": "li", "text": text.strip()})
            else:
                blocks.append({"t": "p", "text": text})
        return {"blocks": blocks}
    if k == "sheet":
        names = z.namelist()
        shared = []
        for si in re.findall(r"(?s)<si>(.*?)</si>", _read(z, "xl/sharedStrings.xml")):
            shared.append(html.unescape("".join(re.findall(r"(?s)<t[^>]*>(.*?)</t>", si))))
        sheet_names = [html.unescape(n) for n in re.findall(r'<sheet [^>]*name="([^"]+)"', _read(z, "xl/workbook.xml"))]
        files = sorted((n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                       key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        sheets = []
        for i, sn in enumerate(files):
            rows, more = [], False
            for rm in re.finditer(r"(?s)<row\b[^>]*>(.*?)</row>", _read(z, sn)):
                if len(rows) >= MAX_ROWS:
                    more = True
                    break
                row = {}
                for attrs, cbody in re.findall(r"(?s)<c\b([^>]*?)(?:/>|>(.*?)</c>)", rm.group(1)):
                    ref = re.search(r'\br="([A-Z]+)\d+"', attrs)
                    col = _col(ref.group(1)) if ref else len(row)
                    if col >= MAX_COLS:
                        continue
                    v = re.search(r"(?s)<v>(.*?)</v>", cbody or "")
                    t = re.search(r'\bt="(\w+)"', attrs)
                    if t and t.group(1) == "s" and v:
                        try:
                            row[col] = shared[int(v.group(1))]
                        except (ValueError, IndexError):
                            pass
                    elif t and t.group(1) == "inlineStr":
                        row[col] = html.unescape("".join(re.findall(r"(?s)<t[^>]*>(.*?)</t>", cbody or "")))
                    elif v:
                        row[col] = _num(html.unescape(v.group(1)))
                if row:
                    width = max(row) + 1
                    rows.append([row.get(c, "") for c in range(width)])
            sheets.append({"name": sheet_names[i] if i < len(sheet_names) else f"Sheet {i + 1}", "rows": rows, "more": more})
        return {"sheets": sheets}
    # slides
    files = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                   key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    slides = []
    for i, n in enumerate(files, 1):
        xml = _read(z, n)
        title, lines = "", []
        for sp in re.findall(r"(?s)<p:sp\b.*?</p:sp>", xml):
            paras = [_runs(p).strip() for p in re.findall(r"(?s)<a:p\b.*?</a:p>", sp)]
            paras = [p for p in paras if p]
            if not paras:
                continue
            if not title and re.search(r'<p:ph\b[^>]*type="(?:title|ctrTitle)"', sp):
                title = " ".join(paras)
            else:
                lines += paras
        notes = ""
        rel = _read(z, f"ppt/slides/_rels/slide{re.search(r'(\d+)', n.rsplit('/', 1)[-1]).group(1)}.xml.rels")
        nm = re.search(r'Target="\.\./notesSlides/(notesSlide\d+\.xml)"', rel)
        if nm:
            notes = "\n".join(p for p in (_runs(p).strip() for p in re.findall(r"(?s)<a:p\b.*?</a:p>", _read(z, "ppt/notesSlides/" + nm.group(1)))) if p and not p.isdigit())
        slides.append({"n": i, "title": title, "lines": lines, "notes": notes})
    return {"slides": slides}


def _col(letters):
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _num(v):
    """A spreadsheet number as people write it: 3 not 3.0, 0.1 not 0.10000000000000001."""
    try:
        f = float(v)
    except ValueError:
        return v
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    return f"{f:.10g}"


# --- email -------------------------------------------------------------------------------------------------------

def _email(data):
    from email import policy
    from email.parser import BytesParser
    return BytesParser(policy=policy.default).parsebytes(data)


def email_view(data):
    m = _email(data)
    body = m.get_body(preferencelist=("plain", "html"))
    text, was_html = "", False
    if body is not None:
        try:
            text = body.get_content()
        except (LookupError, ValueError):
            text = (body.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if body.get_content_type() == "text/html":
            was_html = True
            t = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", text)
            t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>|</li>", "\n", t)
            text = html.unescape(re.sub(r"<[^>]+>", "", t))
            text = re.sub(r"[ \t]+\n", "\n", re.sub(r"\n{3,}", "\n\n", text))
    atts = []
    for i, part in enumerate(m.iter_attachments()):
        payload = part.get_payload(decode=True) or b""
        atts.append({"i": i, "name": part.get_filename() or f"attachment {i + 1}", "type": part.get_content_type(),
                     "size": len(payload)})
    head = {k.lower(): str(m[k]) for k in ("Subject", "From", "To", "Cc", "Date") if m[k]}
    return {"head": head, "text": text.strip()[:400000], "was_html": was_html, "attachments": atts}


def email_part(data, i):
    """(name, content type, bytes) of a saved email's attachment number i."""
    for j, part in enumerate(_email(data).iter_attachments()):
        if j == i:
            return part.get_filename() or f"attachment {i + 1}", part.get_content_type(), part.get_payload(decode=True) or b""
    raise KeyError("no such attachment")


# --- zip ---------------------------------------------------------------------------------------------------------

def zip_list(data):
    z = _zip("the file", data)
    out, more = [], False
    for info in z.infolist():
        if len(out) >= MAX_ENTRIES:
            more = True
            break
        if info.filename.startswith("__MACOSX/") or info.filename.endswith(".DS_Store"):
            continue
        out.append({"name": info.filename, "size": info.file_size, "packed": info.compress_size, "dir": info.is_dir(),
                    "locked": bool(info.flag_bits & 0x1)})
    return {"entries": out, "more": more, "total": sum(e["size"] for e in out if not e["dir"])}


def zip_entry(data, entry):
    """(name, bytes) of one file in a zip; refuses folders, locked files and anything over MAX_PART unpacked."""
    z = _zip("the file", data)
    try:
        info = z.getinfo(entry)
    except KeyError:
        raise KeyError("that file isn't in the zip") from None
    if info.is_dir():
        raise ValueError("that's a folder; pick a file inside it")
    if info.flag_bits & 0x1:
        raise ValueError("that file is locked with a password")
    if info.file_size > MAX_PART:
        raise ValueError("that file is over 50 MB unpacked; download the zip and open it on a computer")
    with z.open(info) as fh:
        blob = fh.read(MAX_PART + 1)
    if len(blob) > MAX_PART:
        raise ValueError("that file is over 50 MB unpacked")
    return entry.rstrip("/").rsplit("/", 1)[-1], blob


# --- calendar and contacts (iCalendar and vCard share a line format) ----------------------------------------------

def _lines(data):
    """Unfolded content lines as (NAME, {PARAM: value}, value)."""
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    text = re.sub(r"\r?\n[ \t]", "", text.replace("\r\n", "\n"))
    out = []
    for line in text.split("\n"):
        if ":" not in line:
            continue
        head, value = _split_head(line)
        parts = head.split(";")
        params = {}
        for p in parts[1:]:
            if "=" in p:
                k, v = p.split("=", 1)
                params[k.upper()] = v.strip('"')
            else:
                params.setdefault("TYPE", p)
        name = parts[0].upper()
        if "." in name:                     # vCard groups: item1.TEL
            name = name.split(".", 1)[1]
        out.append((name, params, value))
    return out


def _split_head(line):
    """'NAME;PARAM="a:b":value' -> (head, value): the first colon outside quotes."""
    q = False
    for i, ch in enumerate(line):
        if ch == '"':
            q = not q
        elif ch == ":" and not q:
            return line[:i], line[i + 1:]
    return line, ""


def _unesc(v):
    return re.sub(r"\\([nN,;\\])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), v)


def _when(value, params):
    """An iCalendar date or date-time -> (iso text, all_day). UTC ('Z') and TZID times become local ISO with offset."""
    v = value.strip()
    if re.fullmatch(r"\d{8}", v) or params.get("VALUE") == "DATE":
        return date(int(v[:4]), int(v[4:6]), int(v[6:8])).isoformat(), True
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?(Z?)", v)
    if not m:
        return v, False
    dt = datetime(*[int(x or 0) for x in m.groups()[:6]])
    if m.group(7):
        return dt.replace(tzinfo=timezone.utc).isoformat(), False
    if params.get("TZID"):
        try:
            from zoneinfo import ZoneInfo
            return dt.replace(tzinfo=ZoneInfo(params["TZID"])).isoformat(), False
        except Exception:  # noqa: BLE001 - an unknown or Windows-style zone name: floating time
            pass
    return dt.isoformat(), False


def ics_events(data, limit=500):
    events, cur = [], None
    for name, params, value in _lines(data):
        if name == "BEGIN" and value.upper() == "VEVENT":
            cur = {}
        elif name == "END" and value.upper() == "VEVENT" and cur is not None:
            if cur.get("start"):
                if not cur.get("end") and cur.get("duration"):
                    cur["end"] = _plus(cur["start"], cur["duration"], cur.get("all_day"))
                cur.pop("duration", None)
                events.append(cur)
            cur = None
            if len(events) >= limit:
                break
        elif cur is not None:
            if name == "SUMMARY":
                cur["title"] = _unesc(value)
            elif name == "LOCATION":
                cur["where"] = _unesc(value)
            elif name == "DESCRIPTION":
                cur["notes"] = _unesc(value)[:4000]
            elif name == "DTSTART":
                cur["start"], cur["all_day"] = _when(value, params)
            elif name == "DTEND":
                cur["end"], _ = _when(value, params)
            elif name == "DURATION":
                cur["duration"] = value
            elif name == "RRULE":
                cur["repeats"] = value
            elif name == "ORGANIZER":
                cur["organizer"] = params.get("CN") or re.sub(r"(?i)^mailto:", "", value)
            elif name == "URL":
                cur["url"] = value
    return events


def _plus(start, dur, all_day):
    m = re.fullmatch(r"([+-]?)P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", dur.strip())
    if not m:
        return None
    w, d, h, mi, s = (int(x or 0) for x in m.groups()[1:])
    delta = timedelta(weeks=w, days=d, hours=h, minutes=mi, seconds=s)
    try:
        if all_day:
            return (date.fromisoformat(start) + delta).isoformat()
        return (datetime.fromisoformat(start) + delta).isoformat()
    except ValueError:
        return None


def vcards(data, limit=2000):
    cards, cur = [], None
    for name, params, value in _lines(data):
        if name == "BEGIN" and value.upper() == "VCARD":
            cur = {"phones": [], "emails": [], "addresses": []}
        elif name == "END" and value.upper() == "VCARD" and cur is not None:
            if not cur.get("name") and cur.get("n"):
                cur["name"] = cur["n"]
            cur.pop("n", None)
            cards.append(cur)
            cur = None
            if len(cards) >= limit:
                break
        elif cur is not None:
            label = (params.get("TYPE") or "").replace(",", " ").lower().replace("pref", "").replace("voice", "").strip()
            if name == "FN":
                cur["name"] = _unesc(value)
            elif name == "N":
                p = [_unesc(x) for x in re.split(r"(?<!\\);", value)] + [""] * 5
                cur["n"] = " ".join(x for x in (p[3], p[1], p[2], p[0], p[4]) if x).strip()
            elif name == "TEL":
                cur["phones"].append({"label": label, "value": re.sub(r"(?i)^tel:", "", value)})
            elif name == "EMAIL":
                cur["emails"].append({"label": label, "value": value})
            elif name == "ADR":
                p = [_unesc(x) for x in re.split(r"(?<!\\);", value)]
                cur["addresses"].append({"label": label, "value": ", ".join(x.strip() for x in p if x.strip())})
            elif name == "ORG":
                cur["org"] = ", ".join(x for x in (_unesc(x) for x in re.split(r"(?<!\\);", value)) if x)
            elif name == "TITLE":
                cur["title"] = _unesc(value)
            elif name == "BDAY":
                cur["birthday"] = value
            elif name == "NOTE":
                cur["note"] = _unesc(value)[:2000]
            elif name == "URL":
                cur["url"] = value
            elif name == "PHOTO" and len(value) < 400000:
                m = re.fullmatch(r"data:image/(png|jpe?g|gif|webp);base64,([A-Za-z0-9+/=\s]+)", value.strip())
                t = (params.get("TYPE") or "jpeg").lower().replace("jpg", "jpeg")
                b64 = m.group(2) if m else value.strip() if (params.get("ENCODING") or "").upper() in ("B", "BASE64") else ""
                if m:
                    t = m.group(1).replace("jpg", "jpeg")
                if b64 and t in ("png", "jpeg", "gif", "webp") and re.fullmatch(r"[A-Za-z0-9+/=\s]+", b64):
                    cur["photo"] = f"data:image/{t};base64," + re.sub(r"\s", "", b64)    # only a picture, never markup
    return cards
