"""Sketches (0.72): what a saved sketch may hold, the words read off it kept inside the picture, and Files search
finding a sketch by what's written on it. No network (the handwriting reader is replaced).

  python tests/test_sketch.py
"""
import asyncio
import os
import sys
import tempfile

os.environ["HOME_MIND_DATA"] = tempfile.mkdtemp()
os.environ["HOME_MIND_OPTIONS"] = os.path.join(os.environ["HOME_MIND_DATA"], "options.json")
with open(os.environ["HOME_MIND_OPTIONS"], "w") as _fh:
    _fh.write("{}")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import sketch as SK  # noqa: E402
from homemind.store import Store  # noqa: E402
from homemind.docs import Docs  # noqa: E402
from homemind.drive import Drive  # noqa: E402

fails = 0


def check(name, ok, got=None):
    global fails
    if not ok:
        fails += 1
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  (got {got!r})"))


SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50" width="100" height="50"><metadata id="hm-sketch">'
       '{"v":1,"bg":"plain","strokes":[{"t":"pen","c":"#1b1f27","s":4,"pr":true,"p":[[0,0,0.5],[10,10,0.6]]}]}</metadata>'
       '<rect x="0" y="0" width="100" height="50" fill="#fff"/><g><path d="M0 0Q1 1 2 2Z" fill="#1b1f27"/></g></svg>')

check("a sketch passes", SK.check(SVG) == SVG)
for label, bad in [("not SVG", "<html></html>"), ("not ours", SVG.replace('id="hm-sketch"', 'id="x"')),
                   ("a script", SVG.replace("<g>", "<g><script>alert(1)</script>")),
                   ("an onload", SVG.replace("<g>", '<g onload="alert(1)">')),
                   ("a javascript: link", SVG.replace("<g>", '<g><a href="javascript:alert(1)">x</a>')),
                   ("a foreignObject", SVG.replace("<g>", "<g><foreignObject></foreignObject>")),
                   ("an image", SVG.replace("<g>", '<g><image href="http://x/y.png"/>'))]:
    try:
        SK.check(bad)
        check(f"refused: {label}", False, "accepted")
    except ValueError:
        check(f"refused: {label}", True)
check("is_sketch", SK.is_sketch(SVG.encode()) and not SK.is_sketch(b"<svg><rect/></svg>"))
check("no words yet", SK.words_of(SVG) == "")
w = SK.with_words(SVG, "buy PLA <today> & PETG")
check("words kept, escaped", SK.words_of(w) == "buy PLA <today> & PETG" and "<today>" not in w, w[:200])
check("still a safe sketch with words", SK.check(w) == w)
w2 = SK.with_words(w, "second reading")
check("words replaced, not added twice", SK.words_of(w2) == "second reading" and w2.count('id="hm-words"') == 1)


class FakeHA:
    def __init__(self, reply):
        self.reply, self.sent = reply, None

    async def post_json(self, path, payload, timeout=30):
        self.sent = (path, payload)
        return {"service_response": {"data": self.reply}}


media = tempfile.mkdtemp()
SK.MEDIA = media                                            # no /media here
ha = FakeHA({"text": "buy PLA\nfix the Cozmo"})
got = asyncio.run(SK.read_writing(ha, b"\x89PNG fake", "ai_task.test"))
check("reads the writing (JSON reply)", got == "buy PLA\nfix the Cozmo", got)
check("asks the AI Task with the picture", ha.sent and ha.sent[1]["entity_id"] == "ai_task.test"
      and ha.sent[1]["attachments"][0]["media_content_type"] == "image/png", ha.sent)
check("the picture is cleaned up after", not os.listdir(media), os.listdir(media))
check("a text reply works too", asyncio.run(SK.read_writing(FakeHA('{"text": "hello"}'), b"x")) == "hello")
check("nothing written", asyncio.run(SK.read_writing(FakeHA({"text": ""}), b"x")) == "")

d = tempfile.mkdtemp()
root = os.path.join(d, "docs")
os.makedirs(root)
st = Store(os.path.join(d, "m.db"))
dv = Drive(st, root, Docs(st, root))
row = dv.add("Shopping.svg", SVG.encode(), folder="Sketches", note="sketch")
check("saved", row["name"] == "Shopping.svg" and row["folder"] == "Sketches", row)
check("not found by writing before it's read", not any(r["id"] == row["id"] for r in dv.search("filament")))
again = dv.replace(row["id"], SK.with_words(SVG, "order more filament for the Flashforge").encode())
check("replaced in place (same file)", again["id"] == row["id"] and again["name"] == "Shopping.svg" and again["note"] == "sketch", again)
hits = dv.search("filament")
check("found by what's written on it", any(r["id"] == row["id"] for r in hits), hits)
plain = dv.add("Logo.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><desc id="hm-words">filament</desc></svg>', folder="Art")
check("an ordinary SVG isn't read as a sketch", not any(r["id"] == plain["id"] for r in dv.search("filament")))

# notes PDFs (Write on it): only a PDF the sketch page made may replace one
notes = b"%PDF-1.7\n1 0 obj << /Names [ (home-mind-sketch.json) 2 0 R ] >> endobj\n%%EOF"
check("a notes PDF is recognised", SK.is_notes_pdf(notes))
check("an ordinary PDF isn't", not SK.is_notes_pdf(b"%PDF-1.7\n%%EOF"))
check("the name alone in another file isn't", not SK.is_notes_pdf(b"hello home-mind-sketch.json"))
nrow = dv.add("Lease (with notes).pdf", notes, folder="Docs", note="notes on Lease.pdf")
again = dv.replace(nrow["id"], notes + b"\n% more ink")
check("notes replaced in place keep their name and note", again["id"] == nrow["id"] and again["name"] == "Lease (with notes).pdf"
      and again["note"] == "notes on Lease.pdf" and again["size"] == len(notes) + 11, again)

print("all passed" if not fails else f"{fails} failed")
sys.exit(1 if fails else 0)
