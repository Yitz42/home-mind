"""Sketches (0.72): drawings made with the Apple Pencil (or a finger) in Files › New sketch.

A sketch is kept as an ordinary SVG picture, so it opens anywhere, with its strokes inside it (<metadata
id="hm-sketch">, JSON) so Home Mind can open it again to keep drawing. After a save, the handwriting on it is read by
Claude through Home Assistant's AI Task and written into the picture (<desc id="hm-words">), so Files search finds a
sketch by what's written on it."""
import html
import os
import re
import uuid
from datetime import datetime

MAX_SVG = 12 * 1024 * 1024
MAX_PNG = 8 * 1024 * 1024
MAX_PDF = 200 * 1024 * 1024
NOTES_MARK = b"home-mind-sketch.json"      # the strokes attachment in a notes PDF (saved without object streams)
WORDS_MAX = 4000
MEDIA = "/media/home_mind"                 # Home Assistant reads the picture from its media folder
_DESC = re.compile(r'<desc id="hm-words">(.*?)</desc>', re.S)
_BAD = re.compile(r"<\s*(script|foreignObject|iframe|object|embed)\b|\son[a-z]+\s*=|javascript:|<\s*image\b", re.I)

READ_INSTRUCTIONS = (
    "This is a hand-drawn sketch or handwritten note. Write out every word of handwriting you can read on it, in reading "
    "order, as plain text, one line per line of writing. Leave out drawings, arrows and scribbles. If there is no "
    'writing, give an empty string. Reply with only JSON: {"text": "..."}')


def is_sketch(data):
    """Whether these SVG bytes are one of Home Mind's sketches."""
    head = data[:65536] if isinstance(data, (bytes, bytearray)) else (data or "")[:65536].encode()
    return head.lstrip().startswith(b"<svg") and b'id="hm-sketch"' in head


def is_notes_pdf(data):
    """Whether these bytes are a PDF the sketch page made: notes on a PDF or a picture, or a sketch saved as a PDF."""
    return bool(data) and data[:5] == b"%PDF-" and NOTES_MARK in data


def check(svg):
    """The SVG text the sketch page sent, or ValueError: a drawing, ours, and nothing that could run."""
    if not isinstance(svg, str) or not svg.lstrip().startswith("<svg"):
        raise ValueError("send the sketch as SVG")
    if len(svg.encode()) > MAX_SVG:
        raise ValueError("the sketch is too big to save (over 12 MB)")
    if 'id="hm-sketch"' not in svg:
        raise ValueError("that isn't a Home Mind sketch")
    if _BAD.search(svg) or not _only_drawing(svg):
        raise ValueError("the sketch has something in it that isn't drawing")
    return svg


_TAGS = {"svg", "metadata", "desc", "title", "defs", "pattern", "g", "path", "rect", "circle", "ellipse", "line", "polyline",
         "polygon", "text", "tspan"}


def _only_drawing(svg):
    """Read as XML the way a browser does: only shapes and text, and no attribute that runs or fetches anything (an
    event handler, a link, a picture from elsewhere), however it is spelled."""
    from xml.etree import ElementTree as ET
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)|<\?xml-stylesheet", svg, re.I):
        return False
    try:
        root = ET.fromstring(svg)
    except (ET.ParseError, ValueError):
        return False
    for el in root.iter():
        if not isinstance(el.tag, str) or re.sub(r"^\{http://www\.w3\.org/2000/svg\}", "", el.tag) not in _TAGS:
            return False
        for k, v in el.attrib.items():
            v = re.sub(r"[\s\x00-\x1f]+", "", v).lower()
            if k.lower().startswith("on") or "href" in k.lower() or "{" in k and not k.endswith("}space") or \
                    "javascript:" in v or "@import" in v or re.search(r"url\((?![\"']?#)", v):
                return False
    return True


def words_of(data):
    """The handwriting read off a sketch ('' when none yet)."""
    text = data.decode("utf-8", "replace") if isinstance(data, (bytes, bytearray)) else (data or "")
    m = _DESC.search(text)
    return html.unescape(m.group(1)).strip() if m else ""


def with_words(svg, words):
    """The SVG with its words (what's written on it) set."""
    tag = f'<desc id="hm-words">{html.escape((words or "").strip()[:WORDS_MAX], quote=False)}</desc>'
    if _DESC.search(svg):
        return _DESC.sub(lambda _m: tag, svg, count=1)
    return re.sub(r"(<svg\b[^>]*>)", lambda m: m.group(1) + tag, svg, count=1)


async def read_writing(ha, png, entity="ai_task.claude_ai_task"):
    """What's written on the sketch (a PNG of it), read by Claude through Home Assistant's AI Task; '' if nothing."""
    import json
    media = MEDIA
    name = f"sketch_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}.png"
    os.makedirs(media, exist_ok=True)
    with open(os.path.join(media, name), "wb") as f:
        f.write(png)
    try:
        r = await ha.post_json("services/ai_task/generate_data?return_response", {
            "task_name": "home_mind_sketch_words", "entity_id": entity, "instructions": READ_INSTRUCTIONS,
            "attachments": [{"media_content_id": f"media-source://media_source/local/home_mind/{name}",
                             "media_content_type": "image/png"}]}, timeout=120)
    finally:
        try:
            os.remove(os.path.join(media, name))
        except OSError:
            pass
    raw = ((r or {}).get("service_response") or {}).get("data")
    if isinstance(raw, dict):
        return str(raw.get("text") or "").strip()
    text = raw if isinstance(raw, str) else ""
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            return str(json.loads(m.group(0)).get("text") or "").strip()
        except ValueError:
            pass
    return text.strip()
