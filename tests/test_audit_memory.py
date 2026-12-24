"""The 0.89.0 audit, second part: files and pages that could do harm, and the memory, learning and model code that quietly
gave wrong results. Most of these checks failed on 0.88.1. Exits 1 if any fails."""
import asyncio
import io
import json
import os
import random
import re
import sys
import tempfile
import threading
import types
import zipfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
os.environ["TZ"] = "America/New_York"
import time  # noqa: E402
time.tzset()
from homemind import ask_actions, docs, fileview, mind as M, models as MD, persona, privacy, sketch, thinktools as TT  # noqa: E402
from homemind.drive import Drive  # noqa: E402
from homemind.embeddings import Embeddings  # noqa: E402
from homemind.learned import Learned  # noqa: E402
from homemind.learned_answers import LearnedAnswers  # noqa: E402
from homemind.memgraph import Archivist, MemGraph  # noqa: E402
from homemind.speakers import VIEWER  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got}"))
    if not ok:
        FAILS.append(name)


def store(clock=None):
    st = Store(os.path.join(tempfile.mkdtemp(), "mind.db"))
    if clock:
        st.clock = clock
    return st


def tries(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - the kind of error is what's checked
        return e


# ---- 27: sums ------------------------------------------------------------------------------------------------------
for e in ("[0] * 100000", "(1,2) * 9999", "[1] + [2]", "(-1) ** 0.5", "comb(100000000, 50000000)"):
    v = tries(lambda e=e: TT.calc_value(e))
    check(f"{e} is refused", isinstance(v, ValueError), str(v)[:60])
for e, want in (("2+3*4", "14"), ("mean([1,2,3])", "2"), ("comb(10,3)", "120"), ("-(4)**2", "-16"), ("sort(3,1,2)", "1, 2, 3")):
    check(f"{e} = {want}", TT.calc(e) == want, TT.calc(e))

# ---- 31: a drawing is only a drawing --------------------------------------------------------------------------------
SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"%s><metadata id="hm-sketch">{"v": 1, "t": "a on=b"}</metadata><defs><pattern id="r">'
       '<circle cx="0" cy="0" r="1"/></pattern></defs><rect fill="url(#r)" width="9" height="9"/><g><path d="M0 0" style="mix-blend-mode:multiply"/>'
       '<text font-family="\'A\', sans-serif"><tspan x="1">one on = two</tspan></text>%s</g></svg>')
check("a sketch as the page writes it is kept", tries(lambda: sketch.check(SVG % ("", ""))) == SVG % ("", ""), tries(lambda: sketch.check(SVG % ("", ""))))
check("and with its words in it", isinstance(tries(lambda: sketch.check(sketch.with_words(SVG % ("", ""), "milk & <eggs>"))), str))
for a, b in ((' x="1"/onload="alert(1)"', ""), ("", '<animate/onbegin="alert(1)" attributeName="x"/>'), ("", '<use href="data:image/svg+xml;base64,AAAA"/>'),
             ("", '<a href="&#x6a;avascript:alert(1)"><text>x</text></a>'), ("", '<rect style="fill:url(http://x.test/a)"/>'),
             ("", "<style>@import 'http://x.test/a'</style>"), ("", '<set attributeName="href" to="x"/>')):
    check(f"refused: {(a + b)[:50]}", isinstance(tries(lambda: sketch.check(SVG % (a, b))), ValueError))
check("a DOCTYPE is refused", isinstance(tries(lambda: sketch.check(SVG % ("", "") + "<!DOCTYPE x>")), ValueError))

# ---- 32 to 34: files -------------------------------------------------------------------------------------------------
root, out = tempfile.mkdtemp(), tempfile.mkdtemp()
with open(os.path.join(out, "vault.key"), "w") as fh:
    fh.write("secret")
os.symlink(os.path.join(out, "vault.key"), os.path.join(root, "link.txt"))
os.symlink(root, os.path.join(out, "door"))
drv = Drive(store(), root)
check("a link out of the files folder leads nowhere", isinstance(tries(lambda: drv._abs("link.txt")), ValueError))
check("a folder that is itself a link still works", tries(lambda: Drive(store(), os.path.join(out, "door"))._abs("a/b.txt")).endswith("a/b.txt"))


def bomb(name, claims):
    """A zip whose part unpacks to far more than its listing says."""
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, b"<w:p>" + b"a" * 3_000_000)
    raw, real = bytearray(b.getvalue()), (3_000_005).to_bytes(4, "little")
    raw[raw.rindex(real):raw.rindex(real) + 4] = claims.to_bytes(4, "little")
    return bytes(raw)


read = []
real_read = zipfile.ZipExtFile.read
zipfile.ZipExtFile.read = lambda self, n=-1: read.append(n) or real_read(self, n)
docs.PART_MAX, fileview.MAX_PART, was = 100_000, 100_000, fileview.MAX_PART
z = zipfile.ZipFile(io.BytesIO(bomb("word/document.xml", 10)))
for label, fn in (("Word text", lambda: docs.office_text("a.docx", bomb("word/document.xml", 10))), ("the viewer", lambda: fileview._read(z, "word/document.xml"))):
    read.clear()
    tries(fn)
    check(f"{label}: never unpacks more than its limit", read and all(0 <= n <= 100_001 for n in read), read)
zipfile.ZipExtFile.read, fileview.MAX_PART = real_read, was

# ---- 39: values in quotes and after "=" ------------------------------------------------------------------------------
for t in ("wifi password = sunflower", "wifi password=sunflower", 'The wifi password: "sunflower"', "wifi password is 'sunflower'", 'Password: “sunflower”'):
    check(f"hidden: {t}", "sunflower" not in privacy.mask_all(t) and privacy.is_sensitive(t), privacy.mask_all(t))
check("an ordinary note isn't", not privacy.is_sensitive("The code review went well, see https://example.com/a"))

# ---- 40 to 44: notes ---------------------------------------------------------------------------------------------------
st = store()
i = st.remember(text="Dana's plan is zebracorn")["id"]
st.db.execute("UPDATE items SET meta=? WHERE id=?", ('{"scope":"personal","owner":"Dana"}', i))
tok = VIEWER.set("")
check("personal, however its spacing", not st.recall("zebracorn"))
VIEWER.reset(tok)
check("its words aren't offered to others", "zebracorn" in st.private_words("Sam"))
st = store()
a = st.remember(text="Glazed the blue pot", tags=["alpha", "kiln-notes"])["id"]
b = st.remember(text="Bought cones at the shop", tags=["beta", "kiln-notes"])["id"]
check("two notes with a tag in common are linked", a in set(st.linked(b)) or a in {r[0] for r in st.db.execute("SELECT b FROM links WHERE a=?", (b,))},
      [tuple(r) for r in st.db.execute("SELECT * FROM links")])
from homemind.cases import Cases  # noqa: E402
Cases(st).add("what is the weather", "sunny")
c = st.remember(text="The tag is ____")["id"]
st.purge([c], values=["____"])
check("purging underscores leaves the other test cases", len(Cases(st).all()) == 1, Cases(st).all())
st = store()
st.vault_key = os.urandom(32)
st.remember(text="The safe code is Zanzibar99 now.")
check("a sealed note's own words", "Zanzibar99" not in str(tuple(st.db.execute("SELECT title, body FROM items").fetchone())))
check("count when forgetting", st.forget_about("Zanzibar99")["archived"] == 1)
check("and when deleting for good", st.purge_about("Zanzibar99")["deleted"] >= 1)

NOW = datetime(2026, 6, 1, 12).timestamp()
st = store(lambda: NOW)
for day in (datetime(2026, 3, 8), datetime(2026, 3, 9)):          # the clocks go forward on the 8th: 23 hours
    for hr in (6, 12, 18):
        t = (day + timedelta(hours=hr)).timestamp()
        st.remember(text="x", title=f"Den temperature: {60 + hr} F", shelf="home/readings", source="home", at=t,
                    meta={"entity_id": "sensor.den", "state": str(60 + hr)})
st.roll_up_house_log(30)
days = [datetime.fromtimestamp(r[0]).day for r in st.db.execute("SELECT created FROM items WHERE shelf='home/daily' ORDER BY created")]
check("each day keeps its own summary over the clock change", days == [8, 9], days)

# ---- 45: two searches at once ------------------------------------------------------------------------------------------
st = store()
st._query = "mine"
other = []
th = threading.Thread(target=lambda: (setattr(st, "_query", "theirs"), other.append(st._query)))
th.start()
th.join()
check("one search doesn't change another's", st._query == "mine" and other == ["theirs"], (st._query, other))

# ---- 46, 47 --------------------------------------------------------------------------------------------------------------
st = store()
for k in range(30):
    st.remember(text=f"Filler number {k} about something plain")
i = st.remember(text="My ride was taken from the rack")["id"]
st.db.execute("UPDATE items SET keys='bicycle stolen' WHERE id=?", (i,))
check("a note's search keys count", not M.weak_match(st, "bicycle stolen", [st.get(i)]))
long = "SITUATION: x\n\n" + "\n\n".join(f"{h}\n" + "\n".join(f"- line {k} " + "y" * 60 for k in range(40)) for h in (M._BUDGET_TIER3[0], M._BUDGET_TIER2[0]))
cut = M.budget_context(long, len(long) - 100)
check("a context a little too long loses a little", len(long) - 260 <= len(cut) <= len(long) - 100, (len(long), len(cut)))

# ---- 50 to 53: the memory graph -------------------------------------------------------------------------------------------
clock = [1.8e9]
st = store(lambda: clock[0])
g = MemGraph(st)
g.clock = lambda: clock[0]
l1 = g.add_link("dana", "LIKES", "pottery")
lid = l1["id"] if "id" in l1 else l1["link"]["id"]
st.db.execute("UPDATE mg_links SET decay_type='LINEAR', status='IDEA', stability_score=0.4 WHERE id=?", (lid,))
g.confirm_link(lid)
check("a confirmed fact doesn't fade", st.db.execute("SELECT decay_type FROM mg_links WHERE id=?", (lid,)).fetchone()[0] == "ZERO")
for d in (0, 0, 0, 1):           # three times one day, once the next
    clock[0] = 1.8e9 + d * 86400
    g.observe("kiln", "AFFECTS", "den heat", source_ref=f"s{clock[0]}{len(st.db.execute('SELECT 1 FROM mg_links').fetchall())}{os.urandom(2).hex()}", ts=clock[0])
m = json.loads(st.db.execute("SELECT * FROM mg_links WHERE relation='AFFECTS'").fetchone()["meta"])
check("the count for a day starts again the next day", m.get("day_reinforce_count") == 1, m)
said = []


class Arch:
    type, name, cfg = "mock", "m", {}

    async def chat(self, system, messages, *a, **k):
        said.append(messages[-1]["content"])
        return {"text": json.dumps({"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "LIKES", "target": "clay",
                                                 "confidence": None, "certainty": None}]}), "ms": 1}


r = tries(lambda: asyncio.run(Archivist(g).process_turn("I like clay", ts=clock[0], model=Arch())))
check("a null confidence isn't a crash", isinstance(r, dict) and r.get("applied") == 1, r)

# ---- 54, 55: vectors --------------------------------------------------------------------------------------------------------
emb = lambda m: Embeddings(st, types.SimpleNamespace(name="e", type="mock", cfg={"model": m}))
check("another model under the same name starts afresh", emb("small").name != emb("large").name)


# ---- 56 to 59: learned commands and answers -----------------------------------------------------------------------------------
class NoAudit(random.Random):
    def random(self):
        return 0.99


async def vec(texts):
    return [[1.0, 0.0] for _ in texts]
st = store()
one = st.remember(text="The drill is in the shed.", key="drill")["id"]
two = st.remember(text="The spare drill is in the loft.", meta={"scope": "personal", "owner": "Dana"})["id"]
la = LearnedAnswers(st, embed=vec, rng=NoAudit())
ids = [la._new_answer(st.get(n), ans, "where is the drill", "t") for n, ans in ((one, "The drill is in the shed."), (two, "The spare drill is in the loft."))]
asyncio.run(la.embed_missing())
check("a learned answer gets its vector", all(r.get("vector") for r in la.all()), [r.get("vector") for r in la.all()])
for n in ids:
    la.set_status(n, "trusted", "t")
shown = []


async def tie(text, answers):
    shown.extend(answers)
    return 0
asyncio.run(la.reflex("where is the drill", viewer="Sam", tiebreak=tie))
check("a tie never shows a model someone else's answer", not any("loft" in x for x in shown), shown)
home = types.SimpleNamespace(catalog={"light.den": {"name": "den lamp"}, "light.attic": {"name": "attic lamp"}})
ln = Learned(st, home, rng=NoAudit())
for e in ("light.den", "light.attic"):
    ln.set_status(ln._new(e, "on", None, "turn on the den lamp", "t"), "trusted", "t")
picked = asyncio.run(ln.reflex("turn on the den lamp", tiebreak=lambda t, s: asyncio.sleep(0, 1)))
check("a tie never moves a device that wasn't named", not picked or picked["plan"]["entity_id"] == "light.den", picked)

# ---- 60, 61: "remember privately", timers --------------------------------------------------------------------------------------
st = store()
app = types.SimpleNamespace(mind=types.SimpleNamespace(store=st), ha=None)
r = asyncio.run(ask_actions._handle_remember(app, "remember privately that the gift is a kiln", None, False))
check("a private note is private though nobody was named", r and st.get(r["remembered"]["id"])["meta"].get("scope") == "personal", r)
s = open(ask_actions.__file__).read()
check("an old timer doesn't clear away the new one", "timers.get(label) is asyncio.current_task()" in s)


# ---- 62, 63: a model that fails after saying 200 ----------------------------------------------------------------------------------
class Reply:
    def __init__(self, body):
        self.body, self.status, self.headers = body, 200, {}
        self.content = self

    async def __aenter__(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self

    async def __aexit__(self, *_):
        return False

    async def text(self):
        return self.body

    async def iter_any(self):
        yield self.body.encode()


def model(kind, body):
    return MD.Model({"name": "m", "type": kind, "model": "x", "url": "http://10.0.0.7", "api_key": "sk-abcdef"},
                    types.SimpleNamespace(post=lambda *a, **k: Reply(body)))


MSG = [{"role": "user", "content": "hi"}]
for kind, body in (("anthropic", 'data: {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}\n'),
                   ("openai", 'data: {"error": {"message": "bad key sk-abcdef"}}\n'), ("ollama", '{"error": "out of memory"}\n')):
    e = tries(lambda: asyncio.run(model(kind, body).chat_stream("", MSG, lambda t: None)))
    check(f"{kind}: an error in the stream is an error", isinstance(e, MD.ModelError) and "sk-abcdef" not in str(e), repr(e))
for body in ('{"choices": []}', '{"error": {"message": "no"}}'):
    e = tries(lambda: asyncio.run(model("openai", body).chat("", MSG)))
    check(f"openai: {body} is a ModelError", isinstance(e, MD.ModelError), repr(e))
for label, fn in (("vectors", lambda m: m.embed(["a"])), ("tools", lambda m: m.call_tool(MSG, []))):
    e = tries(lambda: asyncio.run(fn(model("openai", asyncio.TimeoutError()))))
    check(f"{label}: a timeout is a ModelError", isinstance(e, MD.ModelError), repr(e))

# ---- 64, 65: the voice --------------------------------------------------------------------------------------------------------------
st = store()
p = persona.Persona(st)
check("the house's form of address can't be nothing", isinstance(tries(lambda: p.set({"address": None})), ValueError))
st.kv_set(persona.KV, {"address": None, "wit": None})
check("and a stored nothing doesn't break it", isinstance(tries(lambda: p.prompt()), str), tries(lambda: p.prompt()))
pairs = p.starter_pairs(40)
check("every starter pair keeps its facts", pairs and all(persona.check(x["plain"], x["styled"])[0] for x in pairs),
      [x for x in pairs if not persona.check(x["plain"], x["styled"])[0]][:2])

# ---- 28 to 30: the panel ------------------------------------------------------------------------------------------------------------------
page = open(os.path.join(os.path.dirname(M.__file__), "web", "index.html")).read()
for bad in ("base64,${th[3]", "${h.kind}", "background:${pr.color}", "'on' : ''}\" onclick=\"homeAct(${jsq(d.entity)},'set_preset_mode',{preset_mode:${jsq(m)}})\">${m[0]"):
    check(f"the panel no longer writes {bad[:40]} as it comes", bad not in page)
check("a colour is only a colour", re.search(r"const safeCol = ", page) is not None)

print(f"\n{len(FAILS)} failed" if FAILS else "\nall ok")
sys.exit(1 if FAILS else 0)
