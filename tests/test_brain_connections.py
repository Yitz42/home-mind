"""Tests for brain thinking, associative connections, and grounded idea synthesis:
  - Store conceptual/tag linking, spreading activation (associate), cross-topic bridges, privacy
  - MemGraph multi-relation & 2-hop associative traversal, find_connections paths, PROJECTS/HOBBIES/IDEAS
  - Overnight deterministic bridge discovery & grounded LLM synthesis (secret-scrubbed, owner-isolated)
  - Mind open-ended/synthesis un-strangling, associative context injection, Note->Graph bridging
  - Thinker CONNECT tool & connect-ideas skill (with viewer isolation and private-cloud protection)
  - connect.py Brief enrichment with MemGraph learned patterns

  python3 tests/test_brain_connections.py
"""
import asyncio
import json
import os
import sys
import tempfile
import types
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "home_mind", "rootfs", "app"))
try:
    import aiohttp  # noqa: F401
except ImportError:
    m = types.ModuleType("aiohttp")
    m.ClientTimeout = lambda **k: None
    m.ClientSession, m.ClientError = object, Exception
    sys.modules["aiohttp"] = m

from homemind import connect as CN, mind as M, think as T  # noqa: E402
from homemind.memgraph import EVIDENCE_DIRECT, EVIDENCE_INFERRED, Janitor, MemGraph  # noqa: E402
from homemind.persona import Persona  # noqa: E402
from homemind.speakers import VIEWER  # noqa: E402
from homemind.store import Store  # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        FAILS.append(name)


def make_store():
    return Store(os.path.join(tempfile.mkdtemp(), "mind.db"))


# ---- 1. Store conceptual linking, spreading activation, bridges, and privacy ----------------------------------------
st = make_store()
n1 = st.remember(
    text="Build a modular french cleat storage wall for woodworking hand planes and chisels.",
    title="Workshop cleat wall", shelf="projects/workshop", tags=["woodworking", "storage"],
)["id"]
n2 = st.remember(
    text="Have three leftover birch plywood panels ideal for french cleat mounts and woodworking jigs.",
    title="Leftover birch plywood", shelf="home/inventory", tags=["woodworking"],
)["id"]
n3 = st.remember(
    text="Dust cyclone separator needs a dedicated birch plywood mounting bracket near the miter station.",
    title="Dust cyclone mount", shelf="projects/workshop",
)["id"]
n_secret = st.remember(
    text="Workshop safe code is 9482 for the birch woodworking cabinet.",
    title="Workshop safe code", shelf="home/codes", tags=["woodworking"],
)["id"]
n_alice = st.remember(
    text="My private woodworking gift idea: build a walnut jewelry box with french cleat hangers.",
    title="Alice woodworking gift", shelf="personal/ideas", tags=["woodworking"],
    meta={"scope": "personal", "owner": "Alice"},
)["id"]
n_bob = st.remember(
    text="My private woodworking bench plan uses birch plywood and hand planes.",
    title="Bob woodworking plan", shelf="personal/ideas", tags=["woodworking"],
    meta={"scope": "personal", "owner": "Bob"},
)["id"]

# Shared concepts/tags link n1 <-> n2 across shelves, and n2 <-> n3 via rare concepts ("birch", "plywood")
check("store: cross-shelf notes sharing tags/rare concepts link automatically",
      n2 in st.linked(n1, kinds=("shared_concept",)) and n3 in st.linked(n2, kinds=("shared_concept",)),
      (st.linked(n1), st.linked(n2)))
check("store: sensitive note with code is never conceptually linked",
      n_secret not in st.linked(n1, kinds=("shared_concept",))
      and n_secret not in st.linked(n2, kinds=("shared_concept",)), st.linked(n_secret, kinds=("shared_concept",)))
check("store: personal notes of different owners never link to each other",
      n_bob not in st.linked(n_alice) and n_alice not in st.linked(n_bob),
      (st.linked(n_alice), st.linked(n_bob)))

# Spreading activation: starting from n1 ("Workshop cleat wall") surfaces n2 and 2-hop n3 ("Dust cyclone mount")
tok = VIEWER.set("Bob")
try:
    assoc_bob = st.associate([st.get(n1)], limit=5, hops=2)
    assoc_ids_bob = {a["id"] for a in assoc_bob}
    check("store.associate: 2-hop spreading activation finds cross-shelf & 2-hop linked notes",
          n2 in assoc_ids_bob and n3 in assoc_ids_bob, assoc_ids_bob)
    check("store.associate: respects viewer privacy (Bob never sees Alice's personal note or secret)",
          n_alice not in assoc_ids_bob and n_secret not in assoc_ids_bob, assoc_ids_bob)
finally:
    VIEWER.reset(tok)

# Bridge notes between two topics ("cleat" and "cyclone") finds n2 ("Leftover birch plywood") bridging them!
tok = VIEWER.set("Bob")
try:
    bridges = st.bridge_notes("french cleat wall", "dust cyclone separator", limit=4)
    bridge_ids = {b["id"] for b in bridges}
    check("store.bridge_notes: discovers intermediate bridge note linking two separate topics",
          n2 in bridge_ids, [(b["id"], b.get("bridge")) for b in bridges])
finally:
    VIEWER.reset(tok)

# Backfill concept links works retroactively when CONCEPT_LINKS was off during filing
st_bf = make_store()
st_bf.CONCEPT_LINKS = False
b1 = st_bf.remember(text="Sourdough starter hydration ratio works best with heritage spelt flour.", title="Sourdough hydration")["id"]
b2 = st_bf.remember(text="Cold proofing heritage spelt sourdough dough overnight improves crust blister.", title="Overnight spelt proof")["id"]
check("store.backfill_concept_links: unlinked before backfill", b2 not in st_bf.linked(b1))
st_bf.CONCEPT_LINKS = True
bf_res = st_bf.backfill_concept_links(days=30, limit=20)
check("store.backfill_concept_links: links notes retroactively with zero LLM calls",
      bf_res["links_added"] >= 1 and b2 in st_bf.linked(b1, kinds=("shared_concept",)), bf_res)


# ---- 2. MemGraph multi-relation traversal, 2-hop associative retrieve, and find_connections -------------------------
st2 = make_store()
mg = MemGraph(st2)
T0 = 1_760_000_000.0

# Structural & causal graph:
# espresso machine --[REQUIRES]--> descaler --[AT]--> garage shelf
# late coffee --[AFFECTS(-1)]--> sleep <--[AFFECTS(+1)]-- cool bedroom
# solar battery --[PART_OF]--> workshop upgrade <--[PART_OF]-- french cleat wall
# solar battery --[AT]--> garage ; french cleat wall --[AT]--> garage
mg.observe("espresso machine", "REQUIRES", "descaler", evidence=EVIDENCE_DIRECT, category="HOME", ts=T0)
mg.observe("descaler", "AT", "garage shelf", evidence=EVIDENCE_DIRECT, category="HOME", ts=T0)

mg.observe("late coffee", "AFFECTS", "sleep", sign=-1, evidence=EVIDENCE_DIRECT, category="SLEEP", ts=T0)
mg.observe("late coffee", "AFFECTS", "sleep", sign=-1, evidence=EVIDENCE_DIRECT, category="SLEEP", ts=T0 + 86400)
mg.observe("cool bedroom", "AFFECTS", "sleep", sign=1, evidence=EVIDENCE_DIRECT, category="SLEEP", ts=T0)
mg.observe("cool bedroom", "AFFECTS", "sleep", sign=1, evidence=EVIDENCE_DIRECT, category="SLEEP", ts=T0 + 86400)

mg.observe("solar battery", "PART_OF", "workshop upgrade", evidence=EVIDENCE_DIRECT, category="PROJECTS", ts=T0)
mg.observe("french cleat wall", "PART_OF", "workshop upgrade", evidence=EVIDENCE_DIRECT, category="PROJECTS", ts=T0)
mg.observe("solar battery", "AT", "garage", evidence=EVIDENCE_DIRECT, category="PROJECTS", ts=T0)
mg.observe("french cleat wall", "AT", "garage", evidence=EVIDENCE_DIRECT, category="PROJECTS", ts=T0)

# Personal graph link for Alice only
mg.observe("alice diary", "RELATED_TO", "sleep", evidence=EVIDENCE_DIRECT, category="SLEEP",
           owner="Alice", scope="personal", ts=T0)

# 1-hop structural expansion now traverses REQUIRES -> AT!
esp_res = mg.retrieve("Where do I keep supplies for the espresso machine?", now=T0 + 100)
esp_rels = {(x["source_name"], x["relation"], x["target_name"]) for x in esp_res["links"]}
check("memgraph: multi-relation 1-hop traverses REQUIRES to surface AT garage shelf",
      ("espresso machine", "REQUIRES", "descaler") in esp_rels and ("descaler", "AT", "garage shelf") in esp_rels,
      esp_rels)

# PROJECTS/HOBBIES/IDEAS routing works without false-triggering on garage door code
r_proj = mg.route_deterministic("ideas for my workshop upgrade project")
r_code = mg.route_deterministic("What is the garage door code?")
check("memgraph: PROJECTS and IDEAS categories route cleanly without false-matching garage door code",
      "PROJECTS" in r_proj["target_categories"] and "IDEAS" in r_proj["target_categories"]
      and "PROJECTS" not in r_code["target_categories"], (r_proj, r_code))

# Multi-hop find_connections bridges late coffee <-> cool bedroom via sleep!
fc_sleep = mg.find_connections("late coffee", "cool bedroom", viewer="Bob", now=T0 + 2 * 86400)
check("memgraph.find_connections: finds causal bridge path connecting late coffee and cool bedroom via sleep",
      bool(fc_sleep["paths"]) and any("sleep" in p for p in fc_sleep["paths"]), fc_sleep["paths"])
check("memgraph.find_connections: respects personal privacy (Bob never sees Alice's diary link)",
      all("alice diary" not in str(x) for x in fc_sleep["links"]) and "alice diary" not in fc_sleep["context"])

# Tentative RELATED_TO link surfaces under associative=True (even as THOUGHT)
rel_obs = mg.observe("sourdough", "INSPIRES", "weekend brunch", evidence=EVIDENCE_INFERRED, category="IDEAS", ts=T0)
check("memgraph: INSPIRES alias normalizes to canonical RELATED_TO", rel_obs["link"]["relation"] == "RELATED_TO")
r_strict = mg.retrieve("tell me about sourdough", associative=False, now=T0 + 10)
r_assoc = mg.retrieve("tell me about sourdough", associative=True, now=T0 + 10)
check("memgraph: tentative RELATED_TO THOUGHT surfaces in associative mode but not strict factual mode",
      not any(x["relation"] == "RELATED_TO" for x in r_strict["links"])
      and any(x["relation"] == "RELATED_TO" for x in r_assoc["links"]),
      (r_strict["links"], r_assoc["links"]))


# ---- 3. Overnight connection discovery (deterministic structural bridges + grounded LLM synthesis) ------------------
async def test_overnight_discovery():
    jan = Janitor(mg)
    # Deterministic structural bridge: solar battery & french cleat wall share >=2 structural neighbors
    # (workshop upgrade + garage) -> discovers tentative RELATED_TO bridge with zero LLM calls!
    d1 = await jan.discover_connections(model=None, now=T0 + 3 * 86400, synthesize=False)
    bridged = mg.query(entities=["solar battery"], relations=["RELATED_TO"],
                       include_dormant=True, min_idea_stability=0.0, now=T0 + 3 * 86400)
    check("janitor: deterministic bridge discovery links nodes sharing >=2 structural neighbors",
          d1["graph_bridges"] >= 1 and any(x["target_name"] == "french cleat wall" or x["source_name"] == "french cleat wall"
                                           for x in bridged), (d1, bridged))

    # LLM synthesis: grounds connections in actual notes, rejects hallucinated concepts, masks secrets
    st2.remember(text="Installed a rainwater barrel next to the raised tomato beds.", title="Rainwater barrel", shelf="home/garden")
    st2.remember(text="Tomato drip irrigation timer saves water during dry July weeks.", title="Tomato drip timer", shelf="home/garden")
    st2.remember(text="Spare 12V solar pump sits unused in the garden shed.", title="Solar pump", shelf="home/garden")
    st2.remember(text="Garden shed padlock code is 7741.", title="Shed padlock", shelf="home/codes")

    seen_prompts = []

    class SynthModel:
        type = "ollama"

        async def chat(self, sysmsg, msgs, **kw):
            seen_prompts.append(msgs[-1]["content"])
            return {"text": json.dumps({"connections": [
                {"source": "rainwater barrel", "target": "solar pump", "relation": "RELATED_TO",
                 "category": "PROJECTS", "insight": "Power tomato drip irrigation directly from the rainwater barrel using the spare 12V solar pump."},
                {"source": "unicorn spaceship", "target": "mars colony", "relation": "RELATED_TO",
                 "category": "IDEAS", "insight": "Hallucinated connection not in notes."},
            ]})}

    d2 = await jan.discover_connections(model=SynthModel(), now=T0 + 4 * 86400, synthesize=True)
    check("janitor: LLM synthesis masks/skips secret notes (7741 never sent)",
          seen_prompts and all("7741" not in p for p in seen_prompts), seen_prompts)
    check("janitor: LLM synthesis stores grounded connection and rejects hallucinated concepts",
          d2["synthesized"] == 1
          and mg.find_node("rainwater barrel") is not None
          and mg.find_node("solar pump") is not None
          and mg.find_node("unicorn spaceship") is None, d2)


asyncio.run(test_overnight_discovery())


# ---- 4. Mind open-ended/synthesis un-strangling, associative context & Note->Graph bridging -------------------------
async def test_mind_synthesis():
    class CapModel:
        type = "ollama"
        cfg = {"type": "ollama", "url": "http://localhost:11434"}

        def __init__(self):
            self.calls = []

        async def chat(self, system, messages, max_tokens=800, temperature=0.2, **kw):
            self.calls.append({"system": system, "messages": messages, "temperature": temperature})
            return {"text": "Your birch plywood connects the cleat wall and dust cyclone mount.", "ms": 10}

    class CapModels:
        def __init__(self, m):
            self.models = {"local": m}

        def get(self, n):
            return self.models[n]

    mdl = CapModel()
    mind = M.Mind(tempfile.mkdtemp(), CapModels(mdl))
    mind.PERSONA = Persona(mind.store)
    mind.memgraph = MemGraph(mind.store, clock=lambda: T0 + 100)

    # Seed notes + linked concept + graph link tied to note entity ("birch plywood" -> "garage workshop")
    a_id = mind.store.remember(
        text="Build a french cleat tool wall using birch plywood sheets.",
        title="French cleat wall", shelf="projects/workshop", tags=["woodworking"],
    )["id"]
    b_id = mind.store.remember(
        text="Add a cyclone dust separator mounted on birch plywood brackets.",
        title="Cyclone dust mount", shelf="home/inventory", tags=["woodworking"],
    )["id"]
    mind.memgraph.observe("birch plywood", "PART_OF", "garage workshop", evidence=EVIDENCE_DIRECT, category="PROJECTS", ts=T0)
    mind.memgraph.observe("garage workshop", "REQUIRES", "overhead led lighting", evidence=EVIDENCE_DIRECT, category="PROJECTS", ts=T0)

    # Factual butler prompt still keeps 1-sentence pacing; open-ended/synthesis prompt releases it!
    await mind.ask("Where is the french cleat wall?", "local", fallback=False)
    sys_fact = mdl.calls[-1]["system"]
    await mind.ask("How do my french cleat wall and dust separator connect? Any ideas?", "local", fallback=False)
    sys_syn = mdl.calls[-1]["system"]
    usr_syn = mdl.calls[-1]["messages"][-1]["content"]

    check("mind: factual lookup keeps concise 1-sentence butler rule",
          "Add at most ONE short sentence" in sys_fact and M.SYNTHESIS_SYSTEM not in sys_fact)
    check("mind: synthesis/ideation query releases 1-sentence butler straitjacket and adds SYNTHESIS_SYSTEM",
          "Add at most ONE short sentence" not in sys_syn and M.SYNTHESIS_SYSTEM in sys_syn
          and "If the notes do not hold the answer, say you don't know." not in sys_syn)
    check("mind: synthesis context injects ASSOCIATED NOTES & CONNECTIONS and Note->Graph bridged links",
          ("ASSOCIATED NOTES & CONNECTIONS" in usr_syn or "Cyclone dust mount" in usr_syn)
          and "MEMORY GRAPH" in usr_syn and "overhead led lighting" in usr_syn, usr_syn[:800])

    # General question drops personal associative blocks cleanly
    await mind.ask("How does a solar panel work?", "local", fallback=False)
    usr_gen = mdl.calls[-1]["messages"][-1]["content"]
    check("mind: general question keeps ASSOCIATED NOTES & MEMORY GRAPH out of prompt",
          "ASSOCIATED NOTES" not in usr_gen and "overhead led lighting" not in usr_gen, usr_gen[:400])


asyncio.run(test_mind_synthesis())


# ---- 5. Thinker CONNECT tool, connect-ideas skill, and privacy enforcement ------------------------------------------
async def test_thinker_connect():
    class FakeLLM:
        def __init__(self, name, cloud, fn):
            self.name, self.fn, self.calls = name, fn, []
            self.type = "anthropic" if cloud else "ollama"
            self.cfg = {} if cloud else {"url": "http://localhost:11434"}

        def endpoint(self):
            return ("localhost", 11434) if self.type == "ollama" else None

        async def chat(self, system, messages, max_tokens=800, temperature=0.2, **kw):
            self.calls.append({"system": system, "messages": [dict(x) for x in messages]})
            return {"text": self.fn(system, messages), "ms": 1}

    class FakeModels:
        def __init__(self, *ms):
            self.models = {m.name: m for m in ms}

        def get(self, n):
            return self.models[n]

        def up(self, n):
            return None

    def small_connect(sysmsg, msgs):
        res = [x["content"] for x in msgs if x["role"] == "user" and x["content"].startswith("RESULT: ")]
        if not res:
            return "CONNECT: rainwater barrel | solar pump"
        return "ANSWER: Combine the rainwater barrel with the spare 12V solar pump to power the tomato drip timer."

    small = FakeLLM("small", False, small_connect)
    big = FakeLLM("big", True, lambda s, m: "ANSWER: fallback")
    mind = M.Mind(tempfile.mkdtemp(), FakeModels(small, big))
    mind.ROUTE_LOCAL, mind.ROUTE_CLOUD, mind.FALLBACK = ["small"], ["big"], ["big"]
    mind.memgraph = MemGraph(mind.store, clock=lambda: T0 + 100)

    mind.store.remember(text="Rainwater barrel sits beside the raised tomato beds.", title="Rainwater barrel",
                        shelf="home/garden", tags=["garden", "irrigation"])
    mind.store.remember(text="Tomato drip irrigation needs low-pressure gravity or pump feed.", title="Tomato drip",
                        shelf="home/garden", tags=["garden", "irrigation"])
    mind.store.remember(text="Spare 12V solar pump is stored in the shed.", title="Solar pump",
                        shelf="home/garden", tags=["garden", "irrigation"])
    mind.store.remember(text="Alice private garden journal note.", title="Alice private garden",
                        shelf="personal/garden", tags=["garden", "irrigation"],
                        meta={"scope": "personal", "owner": "Alice"})
    mind.memgraph.observe("rainwater barrel", "RELATED_TO", "tomato drip", evidence=EVIDENCE_DIRECT, category="PROJECTS", ts=T0)
    mind.memgraph.observe("solar pump", "REQUIRES", "tomato drip", evidence=EVIDENCE_DIRECT, category="PROJECTS", ts=T0)

    th = T.Thinker(mind, {}, today=date(2026, 11, 26))
    q = "Connect my rainwater barrel and solar pump notes and suggest ideas"
    check("think.wants: connection synthesis request routes to task", T.wants(q) == "task", T.wants(q))
    matched = th.skills.match(q)
    check("think.skills: matches built-in connect-ideas skill",
          matched and matched[0]["id"] == "connect-ideas", matched)

    r = await th.solve(q, who="Bob")
    tool_out = small.calls[1]["messages"][-1]["content"] if len(small.calls) > 1 else ""
    check("think.CONNECT: executes tool, surfaces bridges & graph paths, and produces grounded answer",
          r and r["think"]["trace"][0]["tool"] == "CONNECT"
          and "BRIDGE NOTES" in tool_out and "GRAPH CONNECTION PATHS" in tool_out
          and "solar pump" in r["answer"].lower(), (r, tool_out[:400]))
    check("think.CONNECT: respects viewer privacy (Bob never sees Alice's personal note)",
          "Alice private garden" not in tool_out, tool_out[:400])


asyncio.run(test_thinker_connect())


# ---- 6. connect.py Brief enriched with MemGraph learned patterns ----------------------------------------------------
st_c = make_store()
mg_c = MemGraph(st_c)
mg_c.observe("late meal", "AFFECTS", "gas", sign=-1, evidence=EVIDENCE_DIRECT, category="HEALTH",
             owner="Dana", scope="personal", ts=T0)
mg_c.observe("late meal", "AFFECTS", "gas", sign=-1, evidence=EVIDENCE_DIRECT, category="HEALTH",
             owner="Dana", scope="personal", ts=T0 + 86400)
mg_c.observe("dairy", "ALLERGIC_TO", "Bob_only_item", evidence=EVIDENCE_DIRECT, category="HEALTH",
             owner="Bob", scope="personal", ts=T0)

fake_app = types.SimpleNamespace(
    mind=types.SimpleNamespace(store=st_c, memgraph=mg_c),
    patterns=None, known_issues=None, symptoms=None, day=None, tracking=None, calendars=None,
)
brief = CN.Brief(fake_app, clock=lambda: T0 + 2 * 86400).build("Why am I feeling so gassy lately?", person="Dana")
check("connect.Brief: includes viewer's MemGraph patterns and excludes other owner's links",
      "MEMORY GRAPH PATTERNS" in brief["text"] and "late meal" in brief["text"]
      and "Bob_only_item" not in brief["text"], brief["text"])


# ---- 7. Phase 2 Link Upgrades: synonyms, semantic vectors, things reverse, revise, snapshot dedupe, co-occurrence ---
from homemind.embeddings import Embeddings  # noqa: E402
from homemind.things import Things  # noqa: E402

# 7a. Synonym / lexicon-key conceptual linking across different vocabularies
st_syn = make_store()
s_a = st_syn.remember(text="Take the beagle to the vet on Friday.")["id"]
s_b = st_syn.remember(text="Buy new leash and kibble for the puppy.")["id"]
s_c = st_syn.remember(text="Check the Civic tire pressure before the road trip.")["id"]
s_d = st_syn.remember(text="Book oil change for the family car.")["id"]
check("links v2: lexicon/synonym keys link cross-vocabulary notes (beagle<->puppy, Civic<->car)",
      s_b in st_syn.linked(s_a, kinds=("shared_concept",)) and s_d in st_syn.linked(s_c, kinds=("shared_concept",))
      and s_c not in st_syn.linked(s_a), (st_syn.linked(s_a), st_syn.linked(s_c)))

# 7b. Physical things: no false boilerplate links, and bidirectional associate() traverses reverse 'in' edges
st_th = make_store()
th_mgr = Things(st_th)
t_box = th_mgr.create("red toolbox")
t_drill = th_mgr.create("cordless drill")
t_hose = th_mgr.create("garden hose")
check("links v2: kind='thing' items never falsely auto-link via boilerplate text",
      t_hose not in st_th.linked(t_box) and t_drill not in st_th.linked(t_box))
th_mgr.link(t_drill, t_box, "in")
rev_assoc = st_th.associate([st_th.get(t_box)], limit=5)
check("links v2: bidirectional associate() discovers items stored inside a container (reverse 'in')",
      any(x["id"] == t_drill for x in rev_assoc), rev_assoc)

# 7c. Store.revise() preserves exact link kinds, directions, and weights
st_rev = make_store()
r_a = st_rev.remember(text="Sourdough hydration with heritage spelt flour.", tags=["baking"])["id"]
r_b = st_rev.remember(text="Overnight cold proof for heritage spelt loaves.", tags=["baking"])["id"]
r_new = st_rev.revise(r_a, body="Sourdough hydration 78% with heritage spelt flour.")["id"]
rev_kinds = [row[0] for row in st_rev.db.execute("SELECT kind FROM links WHERE a=? AND b=?", (r_new, r_b))]
check("links v2: revise() preserves shared_concept link kind instead of flattening to same_thing",
      rev_kinds == ["shared_concept"], rev_kinds)

# 7d. Brain Graph snapshot deduplicates symmetric note links and reports real weights
st_sn = make_store()
mg_sn = MemGraph(st_sn)
sn_1 = st_sn.remember(text="Woodworking french cleat wall with birch plywood.", tags=["woodworking"])["id"]
sn_2 = st_sn.remember(text="Birch plywood dust cyclone bracket.", tags=["woodworking"])["id"]
snap = mg_sn.snapshot(include_notes=True)
note_edges = [ln for ln in snap["links"] if ln["kind"] == "note"]
check("links v2: snapshot(include_notes=True) deduplicates symmetric note edges and exposes real weights",
      len(note_edges) == 1 and note_edges[0]["relation"] == "SHARED_CONCEPT" and 0.35 <= note_edges[0]["stability_score"] <= 1.0,
      note_edges)

# 7e. Zero-LLM real-time MemGraph co-occurrence linking on remember()
st_co = make_store()
mg_co = MemGraph(st_co, clock=lambda: T0 + 100)
mg_co.upsert_node("rainwater barrel", category="PROJECTS")
mg_co.upsert_node("heirloom tomatoes", category="HOBBIES")
st_co.remember(text="Used the rainwater barrel to water the heirloom tomatoes this morning.")
co_hits = mg_co.query(entities=["rainwater barrel"], relations=["RELATED_TO"],
                      include_dormant=True, min_idea_stability=0.0, now=T0 + 120)
check("links v2: remember() triggers zero-LLM MemGraph co-occurrence RELATED_TO link",
      len(co_hits) == 1 and {co_hits[0]["source_name"], co_hits[0]["target_name"]} == {"rainwater barrel", "heirloom tomatoes"},
      co_hits)

# 7f. Semantic embedding-driven note linking (zero shared keywords + strict privacy + skips secrets)
async def test_semantic_links():
    st_em = make_store()
    e1 = st_em.remember(text="Squeaky front porch hinge needs fixing before winter.")["id"]
    e2 = st_em.remember(text="Pick up silicone spray lubricant at the hardware shop.")["id"]
    e3 = st_em.remember(text="Renew passport before autumn flight to Lisbon.")["id"]
    e_sec = st_em.remember(text="Porch door keypad code is 5519 for hinge access.")["id"]
    e_alice = st_em.remember(text="My private porch hinge budget note.", meta={"scope": "personal", "owner": "Alice"})["id"]
    e_bob = st_em.remember(text="My private hinge grease plan.", meta={"scope": "personal", "owner": "Bob"})["id"]

    class FakeEmb:
        name = "test-embed"

        async def embed(self, texts):
            out = []
            for t in texts:
                tl = t.lower()
                if any(w in tl for w in ("hinge", "lubricant", "grease")):
                    out.append([0.94, 0.34, 0.0, 0.0])
                else:
                    out.append([0.0, 0.0, 0.99, 0.14])
            return out

    emb = Embeddings(st_em, FakeEmb())
    await emb.index()
    check("links v2: Embeddings.index() builds semantic links across zero-keyword-overlap notes",
          e2 in st_em.linked(e1, kinds=("semantic",)) and e3 not in st_em.linked(e1, kinds=("semantic",)),
          st_em.linked(e1, kinds=("semantic",)))
    check("links v2: semantic linking skips sensitive notes and isolates different personal owners",
          e_sec not in st_em.linked(e1, kinds=("semantic",))
          and e_bob not in st_em.linked(e_alice, kinds=("semantic",)),
          (st_em.linked(e_sec, kinds=("semantic",)), st_em.linked(e_alice, kinds=("semantic",))))

asyncio.run(test_semantic_links())


print()
print("all brain connection & ideation checks passed" if not FAILS else f"{len(FAILS)} failed: {', '.join(FAILS)}")
sys.exit(1 if FAILS else 0)
