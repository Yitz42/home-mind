"""The 0.89.0 audit, first part: what may open the house, who may read what, and what leaves the network. Most of
these checks failed on 0.88.1. Exits 1 if any fails."""
import asyncio
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import types
from email.message import EmailMessage

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
from homemind import approval, autodraft, channels, dbguard, ha, mcp, privacy, redflags, rooms, router, sleeplog, speakers  # noqa: E402
from homemind import mind as M, tokens, upkeep  # noqa: E402
from homemind.embeddings import Embeddings  # noqa: E402
from homemind.home import Home  # noqa: E402
from homemind.memgraph import MemGraph  # noqa: E402
from homemind.modes import Modes  # noqa: E402
from homemind.overnight import ConvLog  # noqa: E402
from homemind.pantry import Pantry  # noqa: E402
from homemind.speakers import VIEWER  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS = []


def check(name, ok, got=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {got}"))
    if not ok:
        FAILS.append(name)


def store():
    return Store(os.path.join(tempfile.mkdtemp(), "mind.db"))


def mind_on(st, models=None, get=None):
    m = M.Mind(tempfile.mkdtemp(), types.SimpleNamespace(models=models or {}, get=get or (lambda n: None), up=None))
    m.store = st
    return m


def raises(kind, fn):
    try:
        fn()
    except kind:
        return True
    return False


class seen_as:
    """Run as a viewer: None the owner, "" a guest, a name that person."""
    def __init__(self, who):
        self.who = who

    def __enter__(self):
        self.tok = VIEWER.set(self.who)

    def __exit__(self, *_):
        VIEWER.reset(self.tok)


# ---- 1: the last check before a service call ----------------------------------------------------------------------
def stopped(dom, svc, data):
    return raises(PermissionError, lambda: ha.guard(dom, svc, data, False))


for dom, svc, data in (
        ("script", "open_garage", {}), ("homeassistant", "turn_on", {"entity_id": "cover.garage_door"}),
        ("homeassistant", "toggle", {"entity_id": ["light.den", "script.open_garage"]}),
        ("homeassistant", "turn_on", {"entity_id": "switch.gate_opener"}), ("switch", "turn_on", {"entity_id": "switch.gate_opener"}),
        ("button", "press", {"entity_id": "button.garage"}), ("scene", "apply", {"entities": {"lock.front": "unlocked"}}),
        ("switch", "turn_on", {"entity_id": "all"}), ("homeassistant", "turn_on", {"area_id": "garage"}),
        ("cover", "open_cover", {"area_id": "garage"}), ("cover", "open_cover", {"target": {"entity_id": "cover.garage_door"}}),
        ("scene", "turn_on", {"device_id": "x"})):
    check(f"guard stops {dom}.{svc} {data}", stopped(dom, svc, data))
for dom, svc, data in (("light", "turn_on", {"area_id": "den"}), ("switch", "turn_on", {"entity_id": "switch.kettle"}),
                       ("switch", "turn_off", {"entity_id": "all"}), ("script", "movie_time", {}),
                       ("cover", "open_cover", {"entity_id": "cover.den_blind"}), ("todo", "add_item", {"entity_id": "todo.x", "item": "milk"}),
                       ("automation", "turn_on", {"entity_id": "automation.door_light"}), ("timer", "start", {"entity_id": "timer.tea"})):
    check(f"guard lets {dom}.{svc} {data} by", not stopped(dom, svc, data))

# ---- 2: the PIN on automations ------------------------------------------------------------------------------------
ENTS = {"script.open_garage", "switch.garage_opener", "valve.main", "switch.fan", "light.den"}
SVCS = {"homeassistant": {"turn_on", "toggle"}, "switch": {"turn_on"}, "input_button": {"press"}, "scene": {"turn_on"}, "light": {"turn_on"}}


def drafted(act):
    return autodraft.check({"alias": "x", "triggers": [{"trigger": "time", "at": "07:00:00"}], "actions": [act]}, ENTS, SVCS,
                           pin="1234", given_pin="")


for act in ({"action": "homeassistant.turn_on", "target": {"entity_id": "script.open_garage"}},
            {"action": "homeassistant.turn_on", "target": {"entity_id": "switch.garage_opener"}},
            {"action": "homeassistant.toggle", "target": {"entity_id": "valve.main"}},
            {"action": "switch.turn_on", "target": {"area_id": "garage"}}, {"action": "input_button.press", "target": {"entity_id": "all"}},
            {"action": "scene.turn_on", "target": {"device_id": "abc"}}):
    check(f"needs the PIN: {act}", any("opens the house" in p for p in drafted(act)), drafted(act))
check("a plain switch doesn't", not drafted({"action": "homeassistant.turn_on", "target": {"entity_id": "switch.fan"}}))

# ---- 3: who is in the room ----------------------------------------------------------------------------------------
T = [1000.0]
rm = rooms.RoomModel(types.SimpleNamespace(catalog={}, areas={}), clock=lambda: T[0])
rm.heard_in("Den", "Dana")
rm.heard_in("Den", "Sam")
check("two people heard in a room are both there", rm.in_room("den") == ["Dana", "Sam"], rm.in_room("den"))
check("so neither is alone", not rm.alone("Dana") and not rm.alone("sam"))
T[0] += 601
rm.heard_in("Den", "Dana")
check("ten minutes later she is, and the other is forgotten", rm.alone("Dana") and list(rm.heard["den"]) == ["dana"], rm.heard)

# ---- 4, 68: opening up a device -----------------------------------------------------------------------------------
acc = approval.Access(store(), clock=lambda: T[0])
r = acc.set("lock.back", "act", current="none")
check("a new lock opens up in 24 hours, not now", r["when"] == "in 24 hours" and acc.setting("lock.back") == "none", r)
acc.set_space("office", "Dana")
check("and in someone's space only by them", raises(PermissionError, lambda: acc.set("lock.office", "act", by="Sam", room="office", current="none")))
check("a light nobody set changes now", acc.set("light.den", "act", current="act")["when"] == "now")
acc.set("camera.den", "none")
acc.set("camera.den", "read")
T[0] += approval.LOOSEN_SECONDS + 1
acc.set("camera.den", "act")
check("a second loosening keeps what the first one gave", acc.setting("camera.den") == "read", acc.setting("camera.den"))


# ---- 5: a scene that moves a hidden garage door -------------------------------------------------------------------
class FakeHA:
    available = True

    async def states(self):
        return [{"entity_id": "cover.big", "state": "closed", "attributes": {"friendly_name": "Big one", "device_class": "garage"}},
                {"entity_id": "scene.leaving", "state": "x", "attributes": {"friendly_name": "Leaving", "entity_id": ["cover.big", "light.den"]}},
                {"entity_id": "light.den", "state": "on", "attributes": {"friendly_name": "Den"}}]


h = Home(store(), FakeHA(), {"home_controls": ["scene.*", "cover.*", "light.*"]})
h.access.set("cover.big", "none")
asyncio.run(h.refresh())
check("the garage door is hidden", "cover.big" not in h.catalog and "cover.big" in h.hidden, list(h.catalog))
check("a scene that moves it still needs the phone", h.sensitive("scene.leaving"))

# ---- 6, 35, 36, 38: what a guest's token gets (the routes themselves: tests/test_review_api.py style) ----------------
src = open(os.path.join(os.path.dirname(M.__file__), "main.py")).read()
check("comfort cycle, model tests and unloads need admin", {tokens.needed("POST", p) for p in (
    "/api/tests", "/api/comfort/cycle", "/api/models/unload", "/api/models/try", "/api/knowledge/update")} == {"admin"})
check("reading the same pages doesn't", {tokens.needed("GET", p) for p in ("/api/models/try", "/api/knowledge/search")} == {"read"})
check("a comfort vote is still a write", tokens.needed("POST", "/api/comfort/vote") == "write")
check("over MCP too", [tokens.tool_needs("mind_comfort", {"action": a}) for a in (None, "status", "vote", "cycle")] == ["read", "read", "write", "admin"])

# ---- 7: a guest files nothing in someone's name -------------------------------------------------------------------
with seen_as(""):
    check("no personal note", raises(ValueError, lambda: speakers.own_meta({"scope": "personal", "owner": "Dana"})))
    check("no name on it", speakers.own_meta({"said_by": "Dana", "x": 1}) == {"x": 1}, speakers.own_meta({"said_by": "Dana", "x": 1}))
    st = store()
    srv = mcp.MCP(types.SimpleNamespace(mind=types.SimpleNamespace(store=st)))
    check("nor over MCP", raises(ValueError, lambda: asyncio.run(srv.call("mind_remember", {"text": "hi", "scope": "personal", "owner": "Dana"}, scope="write"))))
    asyncio.run(srv.call("mind_remember", {"text": "The bin goes out", "meta": {"said_by": "Dana"}}, scope="write"))
    got = st.get(1)["meta"]
    check("nor a name over MCP", "said_by" not in got, got)
with seen_as(None):
    check("the owner's own client is unchanged", speakers.own_meta({"owner": "Dana", "scope": "personal"})["owner"] == "Dana")

# ---- 8 to 11: what stays in the house -----------------------------------------------------------------------------
check("a personal note makes the question private", router.classify("what did I say about it", [{"meta": {"scope": "personal"}}])[1])
st = store()
mo = Modes(types.SimpleNamespace(opts={"model_mode": "balanced"}), st)
mo.set_mode("private")
check("private for the whole house is private", mo.mode() == "private" and mo.mode("Dana") == "private", mo.mode())
mo.set_mode("balanced", "Dana")
check("a person's own choice still wins", mo.mode("Dana") == "balanced")


def model(kind, url, name="m"):
    return types.SimpleNamespace(type=kind, cfg={"url": url}, name=name, endpoint=lambda: (privacy._host(url), 80) if url else None)


for url, cloud in (("api.example.com/v1", True), ("", True), ("https://llm.example.xyz/v1", True), ("http://8.8.8.8/v1", True),
                   ("http://10.0.0.7:8080/v1", False), ("den-pc:8080", False), ("http://pc.local/v1", False), ("http://100.70.1.2/v1", False)):
    check(f"{url or 'no address'} is {'cloud' if cloud else 'local'}", privacy.is_cloud(model("openai", url)) is cloud)
mind = mind_on(store(), get=lambda n: model("openai", n))
check("a hosted model on any domain isn't local", not mind._is_local("https://llm.example.dev/v1") and mind._is_local("http://10.0.0.7/v1"))

# ---- 12, 14, 17: secrets kept sealed are sealed everywhere --------------------------------------------------------
st = store()
st.vault_key = os.urandom(32)
mind = mind_on(st)
mind._record_turn("c1", "what is the locker code", "The locker code is 48213.")
check("a conversation on disk has no code", "48213" not in json.dumps(st.kv_get("conversations")), st.kv_get("conversations"))
check("but this run still knows it", "48213" in mind._convs["c1"]["a"])
cl = ConvLog(st)
cl.add(1.0, "my locker code is 48213", "Saved.")
check("nor the conversation log", "48213" not in str([tuple(r) for r in st.db.execute("SELECT user_text, reply FROM conversations")]))
st.log("ask", None, question="is the locker code 48213", answer="Yes, the code is 48213")
check("nor the activity log", "48213" not in str([r[0] for r in st.db.execute("SELECT data FROM events")]))
st.remember(text="The gate code is 5512.", key="gate|code")
st.remember(text="The gate code is 7731.", key="gate|code", meta={"valid_from": 1000.0})
check("a value from before is sealed too", "7731" not in str([tuple(r)[:6] for r in st.db.execute("SELECT id, title, body, secret IS NULL FROM items")]))

# ---- 13, 18, 19: what a cloud model is sent -----------------------------------------------------------------------
sent = []


class Cloud:
    type, name, cfg = "openai", "cloudy", {"url": "https://api.example.com/v1", "model": "x"}

    async def chat(self, system, messages, *a, **k):
        sent.append(messages[-1]["content"])
        return {"text": '{"title": "Locker", "shelf": "home", "tags": [], "kind": "fact"}', "ms": 1}

    async def embed(self, texts):
        sent.extend(texts)
        return [[1.0, 0.0] for _ in texts]


st = store()
mind = mind_on(st, {"cloudy": Cloud()}, lambda n: Cloud())
asyncio.run(mind.organize("The locker code is 48213.", "cloudy"))
check("filing by a cloud model: it never sees the code", sent and not any("48213" in x for x in sent), sent)
check("and the note keeps it", "48213" in st.get(1)["body"])
sent.clear()
asyncio.run(MemGraph(st).route_with_model("is the locker code 48213?", Cloud(), store=st))
check("nor the librarian", sent and "48213" not in sent[0], sent)
sent.clear()
em = Embeddings(st, Cloud())
asyncio.run(em.index())
asyncio.run(em.nearest("is the locker code 48213?"))
check("nor an embedding service", len(sent) >= 2 and not any("48213" in x for x in sent), sent)

# ---- 14, 15, 16: other people's notes ------------------------------------------------------------------------------
st = store()
st.remember(text="My locker is number 12.", key="locker", meta={"scope": "personal", "owner": "Dana"})
with seen_as("Sam"):
    check("the past of someone's note is theirs", st.as_of("locker", 4e9) is None)
    r = st.remember(text="Changed its code to something else")
    check("a note never quotes another's title", "locker" not in st.get(r["id"])["title"], st.get(r["id"])["title"])
with seen_as("Dana"):
    check("she still sees it", st.as_of("locker", 4e9)["body"] == "My locker is number 12.")
mind = mind_on(st)
mind._conversations(st)["c"] = {"q": "what number is my locker", "a": "12", "t": __import__("time").time(),
                               "awaiting": {"src": {"id": 1}, "q": "what number is my locker", "wrong": "12"}}
with seen_as("Dana"):
    r = asyncio.run(mind.ask("My locker is number 14", conversation_id="c"))
    m = (st.get((r.get("filed") or {}).get("id") or 1) or {}).get("meta") or {}
check("a corrected personal note stays personal", r.get("filed") and m.get("scope") == "personal" and m.get("owner") == "Dana", (r, m))

# ---- 20: a healthy database that wasn't closed ----------------------------------------------------------------------
d = tempfile.mkdtemp()
c = sqlite3.connect(os.path.join(d, "a.db"))
c.execute("PRAGMA journal_mode=wal")
c.execute("CREATE TABLE t(x)")
c.commit()
odd = os.path.join(tempfile.mkdtemp(), "50% #1?.db")
for x in ("", "-wal"):
    shutil.copy(os.path.join(d, "a.db" + x), odd + x)
check("not called damaged, whatever its folder is named", dbguard.check(odd) is None, dbguard.check(odd))
broken = os.path.join(tempfile.mkdtemp(), "b.db")
with open(broken, "wb") as fh:
    fh.write(b"garbage" * 2000)
check("a damaged one still is", dbguard.check(broken) is not None)

# ---- 21: a purge deletes what matches, not everything ----------------------------------------------------------------
st = store()
st.db.execute("CREATE TABLE IF NOT EXISTS meds_log (id INTEGER PRIMARY KEY, name TEXT)")
st.db.execute("DELETE FROM meds_log")
cols = [r[1] for r in st.db.execute("PRAGMA table_info(meds_log)")]
st.db.executemany("INSERT INTO meds_log(name) VALUES(?)", [("aspirin",), ("code ____ here",)])
upkeep.scrub(st, [], ["____"])
left = [r[0] for r in st.db.execute("SELECT name FROM meds_log")]
check("underscores in a value are underscores", left == ["aspirin"], left)


# ---- 22: who an email is from ---------------------------------------------------------------------------------------
def mail(*heads):
    m = EmailMessage()
    for x in heads:
        m["Authentication-Results"] = x
    return m


me = "dana@example.com"
good = "mx.host.net; dkim=pass header.i=@example.com header.s=a; dmarc=pass header.from=example.com"
bad = "mx.host.net; dkim=fail header.i=@evil.test; spf=pass smtp.mailfrom=evil.test header.from=example.com"
check("a real one passes", channels.email_verified(mail(good), me, "mx.host.net"))
check("another domain's pass isn't hers", not channels.email_verified(mail(bad), me, "mx.host.net"))
check("nor a header the sender wrote below it", not channels.email_verified(mail(bad, good), me, "mx.host.net"))

# ---- 23, 24: red flags ----------------------------------------------------------------------------------------------
for text, kind in (("end my workout", None), ("end my timer", None), ("end my fast", None), ("I want to end my life", "crisis"),
                   ("I'm thinking of ending my life", "crisis"), ("I want to end it all", "crisis"), ("I want to end my own life", "crisis"),
                   ("I didn't mean to overdose", "double_dose"), ("I didn't realize I took my pills twice", "double_dose"),
                   ("no I have chest pain", "emergency"), ("no my chest hurts", "emergency"), ("no chest pain", None),
                   ("I don't have chest pain", None), ("no I don't have chest pain", None), ("I haven't fainted", None),
                   ("no, he isn't short of breath", None), ("not short of breath", None)):
    f = redflags.check(text)
    check(f"{text!r} -> {kind}", (f.kind if f else None) == kind, f)

# ---- 25, 26: sleep is someone's, and only a meal is a meal --------------------------------------------------------------
st = store()
sleeplog.log_sleep(st, "I slept 7 hours", meta={"said_by": "Dana"})
with seen_as(""):
    check("a guest can't hear about anyone's sleep", not st.recall("slept hours"))
with seen_as("Dana"):
    check("she can", bool(st.recall("slept hours")))
jid = st.remember(text="A private thing", shelf="journal", meta={"scope": "personal", "owner": "Dana"})["id"]
sent.clear()
pan = Pantry(st, types.SimpleNamespace(models={"cloudy": Cloud()}, get=lambda n: Cloud()), None, tempfile.mkdtemp())
with seen_as("Sam"):
    check("a journal note isn't a meal", raises(ValueError, lambda: asyncio.run(pan.estimate(jid))) and not sent, sent)

print(f"\n{len(FAILS)} failed" if FAILS else "\nall ok")
sys.exit(1 if FAILS else 0)
