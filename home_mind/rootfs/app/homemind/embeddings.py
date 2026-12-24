"""Search by meaning alongside keywords (#10): "planter" finds "flower box". A small embedding model (option
embed_model: one of your models, type ollama or openai, with an embedding model such as nomic-embed-text or
all-minilm) turns each note into a vector; a question's nearest notes are fused with the keyword results by rank,
like the model word-expansion already is. Without embed_model nothing changes.

Vectors are kept in table vectors (float32, normalised). New and changed notes are embedded in the background, a
batch at a time. numpy is used when it's there; otherwise plain Python (slower, fine for a few thousand notes).
"""
import array
import logging
import math
import time

from .store import MACHINE_SOURCES

log = logging.getLogger("homemind.embeddings")

try:
    import numpy as np
except ImportError:  # pragma: no cover - the add-on image has numpy
    np = None

SKIP_SOURCES = ("home", "automations", "calendar", "habits", "tidy", "evening")
MIN_SIM = 0.35              # nearer than this isn't "about the same thing"


def _norm(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _embed_prefixes(model):
    """Model-aware asymmetric prefixes for popular embedding models (nomic-embed-text, e5, bge, mxbai)."""
    cfg = getattr(model, "cfg", None) or {}
    m = str(cfg.get("embed_model") or cfg.get("model") or getattr(model, "name", "") or "").lower()
    if "nomic" in m:
        return "search_document: ", "search_query: "
    if "e5" in m:
        return "passage: ", "query: "
    if "bge" in m or "mxbai" in m:
        return "", "Represent this sentence for searching relevant passages: "
    return "", ""


class Embeddings:
    def __init__(self, store, model, is_up=None):
        self.store, self.model = store, model
        # is_up() is False while the embedding model's computer is known to be asleep: questions use keywords alone
        # at once (no connect timeout), and indexing waits until it's back
        self.is_up = is_up or (lambda: True)
        self._cache, self._mat, self._ids, self._stamp = {}, None, [], None
        with store.lock:
            store.db.execute("CREATE TABLE IF NOT EXISTS vectors (item_id INTEGER PRIMARY KEY, model TEXT, dim INTEGER,"
                             " vec BLOB, updated REAL)")
            store.db.commit()

    @property
    def name(self):
        """Whose vectors these are: the model's name here and the embedding model behind it, so another model under
        the same name starts afresh instead of being compared with the old one's numbers."""
        cfg = getattr(self.model, "cfg", None) or {}
        real = str(cfg.get("embed_model") or cfg.get("model") or "")
        return "|".join(x for x in (getattr(self.model, "name", "") or "", real) if x)

    @staticmethod
    def text_of(r):
        import json as _json
        keys = r.keys() if hasattr(r, "keys") else ()
        shelf = r["shelf"] if "shelf" in keys and r["shelf"] and r["shelf"] != "inbox" else ""
        raw_tags = r["tags"] if "tags" in keys else ""
        tags = ""
        if isinstance(raw_tags, list):
            tags = ", ".join(str(t) for t in raw_tags if t)
        elif isinstance(raw_tags, str) and raw_tags.strip():
            try:
                tl = _json.loads(raw_tags)
                tags = ", ".join(str(t) for t in tl if t) if isinstance(tl, list) else raw_tags.strip()
            except ValueError:
                tags = raw_tags.strip()
        meta_bits = " | ".join(x for x in (shelf, tags) if x)
        head = f"{r['title']} ({meta_bits})" if meta_bits else f"{r['title']}"
        return f"{head}\n{(r['body'] or '')[:1200]}"

    def _safe(self, text):
        """What an embedding model off this network may read: no codes, passwords or addresses."""
        from . import privacy
        return privacy.mask_all(text) if privacy.is_cloud(self.model) else text

    async def index(self, batch=32):
        """Embed notes with no vector (or an older one, or another model's). Returns how many."""
        rows = self.store.db.execute(
            f"SELECT i.id, i.title, i.body, i.shelf, i.tags FROM items i LEFT JOIN vectors v ON v.item_id = i.id "
            f"WHERE i.status IN ('active','faded') AND i.source NOT IN ({','.join('?' * len(SKIP_SOURCES))}) "
            f"AND (v.item_id IS NULL OR v.updated < i.updated OR v.model != ?) ORDER BY i.id DESC LIMIT ?",
            (*SKIP_SOURCES, self.name, batch)).fetchall()
        if not rows or not self.is_up():
            return 0
        doc_pfx, _ = _embed_prefixes(self.model)
        vecs = await self.model.embed([doc_pfx + self._safe(self.text_of(r)) for r in rows])
        now = time.time()
        with self.store.lock:
            for r, v in zip(rows, vecs):
                v = _norm(v)
                self.store.db.execute("INSERT OR REPLACE INTO vectors(item_id, model, dim, vec, updated) VALUES(?,?,?,?,?)",
                                      (r["id"], self.name, len(v), array.array("f", v).tobytes(), now))
            self.store.db.commit()
        self._stamp = None
        if getattr(self.store, "LINKS", False) and getattr(self.store, "CONCEPT_LINKS", False):
            try:
                self.link_similar(item_ids=[r["id"] for r in rows])
            except Exception as e:  # noqa: BLE001 - semantic linking never breaks indexing
                log.warning("semantic linking: %s", e)
        return len(rows)

    LINK_MIN_SIM = 0.68     # cosine similarity floor for high-precision semantic note-to-note links
    LINK_TOP_K = 3          # at most this many semantic neighbors linked per note

    def link_similar(self, item_ids=None, *, min_sim=None, top_k=None, limit=80):
        """Link notes whose embedding vectors are semantically close (kind='semantic', weight=cosine),
        even when they share zero literal keywords. Strictly skips sensitive notes and respects per-owner privacy."""
        import json as _json
        self._load()
        if not self._ids or len(self._ids) < 2:
            return {"checked": 0, "links_added": 0}
        floor = float(self.LINK_MIN_SIM if min_sim is None else min_sim)
        k = max(1, int(self.LINK_TOP_K if top_k is None else top_k))
        id_to_idx = {iid: idx for idx, iid in enumerate(self._ids)}
        if item_ids is not None:
            targets = [int(i) for i in item_ids if int(i) in id_to_idx]
        else:
            targets = list(reversed(self._ids))[:int(limit)]
        if not targets:
            return {"checked": 0, "links_added": 0}

        # Load active/faded non-sensitive metadata for vectorized notes
        meta_by, rows = {}, []
        for k in range(0, len(self._ids), 500):         # SQLite takes only so many values in one query
            part = [int(i) for i in self._ids[k:k + 500]]
            rows += self.store.db.execute(f"SELECT id, kind, status, source, meta FROM items WHERE id IN "
                                          f"({','.join('?' * len(part))})", part).fetchall()
        for r in rows:
            if r["source"] in MACHINE_SOURCES:
                continue        # logs and copies all read alike: linking them to each other is noise
            if r["status"] not in ("active", "faded") or r["kind"] in ("procedure", "thing"):
                continue
            try:
                m = _json.loads(r["meta"] or "{}")
            except ValueError:
                m = {}
            if m.get("sensitive") or m.get("secret"):
                continue
            meta_by[r["id"]] = m

        compat = getattr(self.store, "_scopes_compatible", None)
        added = 0
        with self.store.lock:
            for tid in targets:
                tmeta = meta_by.get(tid)
                if tmeta is None:
                    continue
                idx = id_to_idx[tid]
                if np is not None:
                    qvec = self._mat[idx]
                    sims = self._mat @ qvec
                    cand_n = min(len(sims), max(k * 6, 20))
                    if cand_n < len(sims):
                        part = np.argpartition(-sims, cand_n - 1)[:cand_n]
                        order = part[np.argsort(-sims[part])]
                    else:
                        order = np.argsort(-sims)
                    pairs = [(self._ids[j], float(sims[j])) for j in order]
                else:
                    qvec = self._mat[idx]
                    sims = [sum(a * b for a, b in zip(v, qvec)) for v in self._mat]
                    pairs = sorted(zip(self._ids, sims), key=lambda x: -x[1])[:max(k * 6, 20)]
                picked = 0
                for oid, sim in pairs:
                    if oid == tid or sim < floor:
                        continue
                    ometa = meta_by.get(oid)
                    if ometa is None:
                        continue
                    if compat is not None and not compat(tmeta, ometa):
                        continue
                    w = round(min(1.0, max(0.35, sim)), 3)
                    cur = self.store.db.execute(
                        "INSERT OR IGNORE INTO links(a, b, kind) VALUES(?,?,'semantic')", (tid, oid)
                    )
                    self.store.db.execute(
                        "INSERT OR IGNORE INTO links(a, b, kind) VALUES(?,?,'semantic')", (oid, tid)
                    )
                    self.store.db.execute(
                        "INSERT OR REPLACE INTO link_weights(a, b, kind, weight) VALUES(?,?,'semantic',?)", (tid, oid, w)
                    )
                    self.store.db.execute(
                        "INSERT OR REPLACE INTO link_weights(a, b, kind, weight) VALUES(?,?,'semantic',?)", (oid, tid, w)
                    )
                    if cur.rowcount:
                        added += 1
                    picked += 1
                    if picked >= k:
                        break
            if added:
                self.store.db.commit()
        return {"checked": len(targets), "links_added": added}

    def _load(self):
        stamp = self.store.db.execute("SELECT COUNT(*), MAX(updated) FROM vectors WHERE model=?", (self.name,)).fetchone()
        stamp = tuple(stamp)
        if stamp == self._stamp:
            return
        ids, vecs = [], []
        if np is not None:
            for r in self.store.db.execute("SELECT item_id, vec FROM vectors WHERE model=?", (self.name,)):
                ids.append(r[0])
                vecs.append(np.frombuffer(r[1], dtype=np.float32))
            self._mat = np.vstack(vecs) if vecs else None
        else:
            for r in self.store.db.execute("SELECT item_id, vec FROM vectors WHERE model=?", (self.name,)):
                ids.append(r[0])
                vecs.append(array.array("f", r[1]))
            self._mat = vecs
        self._ids = ids
        self._stamp = stamp

    async def nearest(self, question, k=8):
        """[(item_id, similarity)] for the notes nearest a question, nearest first."""
        q = self._cache.get(question)
        if q is None and not self.is_up():
            return []
        if q is None:
            _, q_pfx = _embed_prefixes(self.model)
            q = _norm((await self.model.embed([q_pfx + self._safe(question)]))[0])
            if np is not None:
                q = np.asarray(q, dtype=np.float32)
            if len(self._cache) > 200:
                self._cache.clear()
            self._cache[question] = q
        self._load()
        if not self._ids:
            return []
        if np is not None:
            sims = self._mat @ q
            top_n = min(k * 3, len(sims))
            if top_n < len(sims):
                part = np.argpartition(-sims, top_n - 1)[:top_n]
                top = part[np.argsort(-sims[part])]
            else:
                top = np.argsort(-sims)
            pairs = [(self._ids[i], float(sims[i])) for i in top]
        else:
            sims = [sum(a * b for a, b in zip(v, q)) for v in self._mat]
            pairs = sorted(zip(self._ids, sims), key=lambda x: -x[1])[:k * 3]
        return [(i, s) for i, s in pairs if s >= MIN_SIM]

    def forget(self, ids):
        with self.store.lock:
            self.store.db.executemany("DELETE FROM vectors WHERE item_id=?", [(int(i),) for i in ids])
            self.store.db.commit()
        self._stamp = None


def fuse(keyword_hits, vector_hits, k, rank_k=20, query=None):
    """Query-adaptive Reciprocal Rank Fusion: exact-identifier queries (proper names, codes, multi-digit numbers)
    favor lexical rank so vector neighbors don't outrank exact hits; descriptive paraphrases slightly favor dense
    semantic hits. With query=None, uses balanced 1.0 / 1.0 weights."""
    kw_w, vec_w = 1.0, 1.0
    if query:
        import re as _re
        from .store import names_in
        has_exact = bool(names_in(query)) or bool(_re.search(
            r"\b\d{3,}\b|\b(?:code|password|pin|combo|combination|serial|phone|address)\b", query, _re.I))
        if has_exact:
            kw_w, vec_w = 1.35, 0.80
        else:
            kw_w, vec_w = 1.0, 1.15
    score, byid = {}, {}
    for w, lst in ((kw_w, keyword_hits), (vec_w, vector_hits)):
        for rank, h in enumerate(lst):
            score[h["id"]] = score.get(h["id"], 0.0) + w / (rank + rank_k)
            byid.setdefault(h["id"], h)
    order = sorted(score, key=lambda i: -score[i])
    return [byid[i] for i in order[:k]]
