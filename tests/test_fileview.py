"""The file viewers' server side (0.72): Word, Excel and PowerPoint read into text and tables, saved emails and their
attachments, zips and one file out of them, calendar invites and contact cards. Builds its own small files; no network.

  python tests/test_fileview.py
"""
import io
import os
import sys
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import fileview as V  # noqa: E402

fails = 0


def check(name, ok, got=None):
    global fails
    if not ok:
        fails += 1
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  (got {got!r})"))


def office(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in files.items():
            z.writestr(n, t)
    return b.getvalue()


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
docx = office({"word/document.xml": f"""<w:document {W}><w:body>
<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Magni-Stick</w:t></w:r></w:p>
<w:p><w:pPr><w:spacing w:after="0"/></w:pPr><w:r><w:t xml:space="preserve">Four </w:t></w:r><w:r><w:t>magnets &amp; glue</w:t></w:r></w:p>
<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/></w:numPr></w:pPr><w:r><w:t>Snap fit</w:t></w:r></w:p>
<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Part</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Qty</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
</w:body></w:document>"""})
d = V.view("r.docx", docx)
bl = d.get("blocks", [])
check("word: kind", d.get("kind") == "word", d.get("kind"))
check("word: heading (a Title is level 1, Heading 1 is 2)", bl and bl[0] == {"t": "h", "level": 2, "text": "Magni-Stick"}, bl[:1])
check("word: runs joined, entities read", any(b.get("text") == "Four magnets & glue" for b in bl), bl)
check("word: list item", any(b.get("t") == "li" and b.get("text") == "Snap fit" for b in bl), bl)
check("word: table", any(b.get("t") == "table" and b["rows"] == [["Part", "Qty"]] for b in bl), bl)

S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
xlsx = office({
    "xl/workbook.xml": f'<workbook {S}><sheets><sheet name="Budget" sheetId="1" r:id="rId1"/></sheets></workbook>',
    "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="x" Target="worksheets/sheet1.xml"/></Relationships>',
    "xl/sharedStrings.xml": f'<sst {S}><si><t>Rent</t></si></sst>',
    "xl/worksheets/sheet1.xml": f'<worksheet {S}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1"><v>1200</v></c></row></sheetData></worksheet>'})
s = V.view("b.xlsx", xlsx)
sh = (s.get("sheets") or [{}])[0]
check("sheet: name", sh.get("name") == "Budget", sh.get("name"))
check("sheet: cells line up by column letter", sh.get("rows") and sh["rows"][0][0] == "Rent" and sh["rows"][0][2] in ("1200", 1200, 1200.0) and sh["rows"][0][1] in ("", None), sh.get("rows"))

eml = (b"From: Store <orders@example.com>\r\nTo: yitz@example.com\r\nSubject: Your order\r\nDate: Thu, 03 Dec 2026 10:15:00 -0500\r\n"
       b"MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=XX\r\n\r\n--XX\r\nContent-Type: text/plain\r\n\r\nThanks!\r\n"
       b"--XX\r\nContent-Type: application/pdf\r\nContent-Disposition: attachment; filename=\"receipt.pdf\"\r\nContent-Transfer-Encoding: base64\r\n\r\nJVBERi0xLjQ=\r\n--XX--\r\n")
e = V.view("o.eml", eml)
check("email: head", e.get("head", {}).get("subject") == "Your order", e.get("head"))
check("email: body", "Thanks!" in (e.get("text") or ""), e.get("text"))
check("email: attachment listed", [a["name"] for a in e.get("attachments", [])] == ["receipt.pdf"], e.get("attachments"))
n, t, blob = V.email_part(eml, e["attachments"][0]["i"])
check("email: attachment read", n == "receipt.pdf" and blob.startswith(b"%PDF"), (n, blob[:8]))

zb = io.BytesIO()
with zipfile.ZipFile(zb, "w") as z:
    z.writestr("docs/", "")
    z.writestr("docs/README.txt", "hello")
zdata = zb.getvalue()
zl = V.view("p.zip", zdata)
names = [x["name"] for x in zl.get("entries", []) if not x["dir"]]
check("zip: lists files", names == ["docs/README.txt"], zl)
check("zip: one file out", V.zip_entry(zdata, "docs/README.txt") == ("README.txt", b"hello"), V.zip_entry(zdata, "docs/README.txt"))
for bad in ("docs/", "../etc/passwd", "missing.txt"):
    try:
        V.zip_entry(zdata, bad)
        check(f"zip: refuses {bad}", False, "returned")
    except Exception:
        check(f"zip: refuses {bad}", True)

ics = (b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Shabbat dinner\\, with friends\r\nDTSTART;TZID=America/New_York:20261204T173000\r\n"
       b"DTEND;TZID=America/New_York:20261204T210000\r\nLOCATION:Baltimore\r\nRRULE:FREQ=WEEKLY\r\nEND:VEVENT\r\n"
       b"BEGIN:VEVENT\r\nSUMMARY:Holiday\r\nDTSTART;VALUE=DATE:20261225\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
ev = V.view("i.ics", ics).get("events", [])
check("ics: two events", len(ev) == 2, ev)
check("ics: title unescaped", ev and ev[0]["title"] == "Shabbat dinner, with friends", ev[:1])
check("ics: time zone kept as an offset", ev and ev[0]["start"].startswith("2026-12-04T17:30") and ev[0]["start"].endswith("-05:00"), ev[:1])
check("ics: all-day", len(ev) > 1 and ev[1]["all_day"] and ev[1]["start"] == "2026-12-25", ev[1:])

vcf = (b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Pat Example\r\nTEL;TYPE=CELL:+1 410 555 0100\r\nEMAIL;TYPE=WORK:pat@example.edu\r\n"
       b"PHOTO;ENCODING=b;TYPE=JPEG:/9j/4AAQ\r\nEND:VCARD\r\nBEGIN:VCARD\r\nFN:Bad Photo\r\nPHOTO;VALUE=URI:javascript:alert(1)\r\nEND:VCARD\r\n")
cs = V.view("c.vcf", vcf).get("contacts", [])
check("vcf: two contacts", len(cs) == 2, cs)
check("vcf: phone and email", cs and cs[0]["phones"][0]["value"] == "+1 410 555 0100" and cs[0]["emails"][0]["value"] == "pat@example.edu", cs[:1])
check("vcf: picture kept only as an image", cs and (cs[0].get("photo") or "").startswith("data:image/jpeg;base64,") and not (len(cs) > 1 and cs[1].get("photo")), [c.get("photo") for c in cs])

check("kinds", [V.kind(x) for x in ("a.DOCX", "b.xlsx", "c.pptx", "d.eml", "e.zip", "f.ics", "g.vcf", "h.pdf")]
      == ["word", "sheet", "slides", "email", "zip", "calendar", "contact", None], [V.kind(x) for x in ("a.DOCX", "h.pdf")])
try:
    V.view("x.docx", b"not a zip")
    check("a broken file says so", False, "returned")
except Exception:
    check("a broken file says so", True)

print("all passed" if not fails else f"{fails} failed")
sys.exit(1 if fails else 0)
