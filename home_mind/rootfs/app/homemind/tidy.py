"""Overnight tidying (#14). Flag-only for facts: pairs of notes that say the same thing, and notes that contradict each
other (two people disagreeing, a guess against what was said), for you to settle. Nothing is merged or forgotten
automatically: a wrong merge would lose a fact silently. Logs of what happened (comfort and house actions, automation
runs) older than ROLL_DAYS are rolled into one note per month; the originals are archived, so they can be restored.

Two notes are duplicates when they are the same kind, both current, and either say the same words (case, articles and
punctuation aside), or share almost all their words (DUP_SHARE) with exactly the same numbers and names, so "the code
is 4417" and "the code is 4471" are never paired.
"""
import json
import re
import time
from datetime import datetime

from .store import HEDGE, MACHINE_SOURCES, SPEAKER, names_in, words

DUP_SHARE = 0.85
SKIP = (*MACHINE_SOURCES, "journal", "nutrition", "pantry")


def _norm(s):
    return " ".join(w for w in re.findall(r"[^\W_]+", (s or "").lower()) if w not in ("the", "a", "an", "my", "our"))


def duplicates(store, limit=20):
    rows = store.db.execute(
        # things that happened (episodes, meals, medicines, workouts) say the same words again when they happen again
        f"SELECT id, kind, title, body, source FROM items WHERE status='active' AND kind NOT IN ('procedure','episode') "
        "AND shelf NOT LIKE 'body/%' AND shelf NOT LIKE 'journal%' AND source NOT IN "
        f"({','.join('?' * len(SKIP))}) AND source NOT LIKE 'pack:%' ORDER BY id", SKIP).fetchall()
    seen, pairs = {}, []
    info = []
    for r in rows:
        text = r["body"] or r["title"]
        n = _norm(text)
        if not n:
            continue            # no words in it at all ("???"): nothing to compare
        if n in seen:
            pairs.append((seen[n], r["id"]))
            continue
        seen[n] = r["id"]
        info.append((r["id"], r["kind"], set(words(text)), set(re.findall(r"\d+", text)), names_in(text)))
    # Only notes of the same kind with the same numbers and names can pair, and two word sets that share DUP_SHARE of
    # the larger must share one of each set's rarest len - int(DUP_SHARE * len) + 1 words (prefix filtering): so each
    # note is looked up by those words only, within its group. (Looking up every note sharing any word was quadratic:
    # ~20 s at 30,000 notes, on the event loop.)
    df = {}
    for _, _, ws, _, _ in info:
        for w in ws:
            df[w] = df.get(w, 0) + 1
    prefix = [sorted(ws, key=lambda w: (df[w], w))[:len(ws) - int(DUP_SHARE * len(ws)) + 1] for _, _, ws, _, _ in info]
    by_word = {}
    for i, (rid, kind, ws, nums, nms) in enumerate(info):
        g = (kind, frozenset(nums), frozenset(nms))
        for w in prefix[i]:
            by_word.setdefault((g, w), []).append(i)
    done = {frozenset(p) for p in pairs}
    for i, (rid, kind, ws, nums, nms) in enumerate(info):
        if not ws:
            continue
        g = (kind, frozenset(nums), frozenset(nms))
        cand = {j for w in prefix[i] for j in by_word.get((g, w), ()) if j > i}
        for j in sorted(cand):
            rj, kj, wj, nj, mj = info[j]
            share = len(ws & wj) / max(len(ws), len(wj))
            if share >= DUP_SHARE and frozenset((rid, rj)) not in done:
                pairs.append((rid, rj))
                done.add(frozenset((rid, rj)))
    # Also surface high-similarity paraphrased duplicates (same kind, numbers, names) linked by semantic embeddings
    if len(pairs) < limit:
        info_by = {rid: (kind, ws, nums, nms) for rid, kind, ws, nums, nms in info}
        for r in store.db.execute(
            "SELECT l.a, l.b, COALESCE(w.weight, 0.0) AS wt FROM links l "
            "LEFT JOIN link_weights w ON w.a = l.a AND w.b = l.b AND w.kind = l.kind "
            "WHERE l.kind='semantic' AND l.a < l.b AND COALESCE(w.weight, 0.0) >= 0.90 "
            "ORDER BY wt DESC LIMIT ?", (limit * 2,)
        ):
            ia, ib = info_by.get(r["a"]), info_by.get(r["b"])
            if not ia or not ib:
                continue
            if ia[0] == ib[0] and ia[2] == ib[2] and ia[3] == ib[3] and frozenset((r["a"], r["b"])) not in done:
                pairs.append((r["a"], r["b"]))
                done.add(frozenset((r["a"], r["b"])))
                if len(pairs) >= limit:
                    break
    return pairs[:limit]


def _nums(text):
    return set(re.findall(r"\d[\d:.-]*\d|\d", text or ""))


def _same_claim(a, b):
    """The same numbers; or, with none in either, the same words once who said it is left out."""
    na, nb = _nums(a), _nums(b)
    if na or nb:
        return na == nb
    wa, wb = (set(words(SPEAKER.sub(" ", t or ""))) for t in (a, b))
    return wa == wb


def contradictions(store, limit=20):
    """Pairs (a, b, why) of current notes that disagree: what two people said differently ("Dana says ... 4417" /
    "Sam said ... 9002"), a guess differing from what was stated, and two plain active notes about the same named
    thing/subject that state conflicting numbers or codes."""
    rows = store.db.execute(
        f"SELECT id, key, title, body, created FROM items WHERE status='active' AND kind != 'procedure' AND source NOT IN "
        f"({','.join('?' * len(SKIP))}) AND source NOT LIKE 'pack:%' ORDER BY id DESC LIMIT 3000", SKIP).fetchall()
    out, seen = [], set()
    by_subj = {}
    _upd_rx = re.compile(r"\b(?:now|changed|new|updated?|moved|switched|replaced|as of|instead)\b", re.I)
    for r in rows:
        text = (r["title"] or "") + " " + (r["body"] or "")
        said, guess = SPEAKER.search(text), HEDGE.search(r["body"] or "")
        if said or guess:
            hits = store.recall(r["title"] or r["body"], limit=6, touch=False, quiet=True)
            me = next((h for h in hits if h["id"] == r["id"]), None)
            if me:
                if me.get("disagrees"):
                    other = store.get(me["disagrees"])
                    pair = frozenset((r["id"], me["disagrees"]))
                    if other and _same_claim(other["body"], r["body"]):
                        continue            # two people saying the same thing agree
                    if pair not in seen:
                        seen.add(pair)
                        out.append((min(pair), max(pair), "two people said different things"))
                    continue
                if me.get("guess"):
                    mine = _nums(r["body"])
                    for h in hits:
                        if h["id"] == r["id"] or h.get("guess") or not mine:
                            continue
                        theirs = _nums(h["body"])
                        shared = names_in(text) & names_in(h["title"] + " " + h["body"])
                        if theirs and shared and theirs != mine:
                            pair = frozenset((r["id"], h["id"]))
                            if pair not in seen:
                                seen.add(pair)
                                out.append((h["id"], r["id"], "a guess differs from what was said"))
                            break
        else:
            # Index plain active notes with numbers/codes by subject signature for simultaneous self-contradictions
            nums = _nums(r["body"] or "")
            if nums and not _upd_rx.search(text):
                from .store import STOP as _STOP
                ws = [w for w in words(r["body"] or r["title"] or "") if len(w) >= 3 and w not in _STOP and not w.isdigit()]
                key_sig = (r["key"] or "").strip().lower()
                if key_sig:
                    by_subj.setdefault(("key", key_sig), []).append((r["id"], nums, set(ws), float(r["created"] or 0)))
                elif len(ws) >= 2:
                    attrs = set(ws) & {"code", "password", "pin", "combo", "combination", "wifi", "router",
                                       "locker", "safe", "gate", "garage", "alarm", "phone", "number", "port"}
                    nms = frozenset(names_in(text))
                    if attrs and (nms or len(ws) <= 6):
                        sig = (nms, frozenset(attrs), frozenset(ws[:3]) if not nms else frozenset())
                        by_subj.setdefault(("sig", sig), []).append((r["id"], nums, set(ws), float(r["created"] or 0)))
        if len(out) >= limit:
            break
    if len(out) < limit:
        for _, grp in by_subj.items():
            if len(grp) < 2:
                continue
            for i in range(len(grp)):
                id_a, nums_a, ws_a, ts_a = grp[i]
                for j in range(i + 1, len(grp)):
                    id_b, nums_b, ws_b, ts_b = grp[j]
                    pair = frozenset((id_a, id_b))
                    # Notes filed hours/days apart are temporal updates, not simultaneous contradictions
                    if pair in seen or nums_a == nums_b or abs(ts_a - ts_b) >= 3600:
                        continue
                    overlap = len(ws_a & ws_b) / max(1, min(len(ws_a), len(ws_b)))
                    if overlap >= 0.65:
                        seen.add(pair)
                        out.append((min(pair), max(pair), "two notes give different values"))
                        if len(out) >= limit:
                            return out
    return out


ROLL_DAYS = 90
ROLL = (("comfort/actions", None, "Comfort actions"), ("home/actions", None, "House actions"),
        ("home/automations", "Ran %", "Automation runs"))


def roll_up(store, days=ROLL_DAYS, now=None):
    """One note per shelf per month for logs older than `days`; the originals are archived (meta rolled_into)."""
    now = now or store.clock()
    cut, made = now - days * 86400, []
    for shelf, title_like, label in ROLL:
        q = "SELECT id, title, body, created FROM items WHERE shelf=? AND status IN ('active','faded') AND created < ?"
        args = [shelf, cut]
        if title_like:
            q += " AND title LIKE ?"
            args.append(title_like)
        by_month = {}
        for r in store.db.execute(q + " ORDER BY created", args).fetchall():
            by_month.setdefault(datetime.fromtimestamp(r["created"]).strftime("%Y-%m"), []).append(r)
        for month, rs in by_month.items():
            if len(rs) < 2:
                continue
            name = datetime.strptime(month, "%Y-%m").strftime("%B %Y")
            lines = [f"{datetime.fromtimestamp(r['created']):%a %b %d %H:%M}: {r['title']}" for r in rs]
            res = store.remember(text="\n".join(lines), title=f"{label}, {name} ({len(rs)})", kind="note",
                                 shelf=shelf + "/monthly", tags=["rolled up"], source="tidy",
                                 at=rs[-1]["created"], meta={"rolled_up": [r["id"] for r in rs], "month": month})
            with store.lock:
                for r in rs:
                    m = json.loads(store.db.execute("SELECT meta FROM items WHERE id=?", (r["id"],)).fetchone()[0] or "{}")
                    m["rolled_into"] = res["id"]
                    store.db.execute("UPDATE items SET status='archived', updated=?, meta=? WHERE id=?",
                                     (time.time(), json.dumps(m), r["id"]))
                store.db.commit()
            store._vocab_n = None
            made.append({"id": res["id"], "shelf": shelf, "month": month, "notes": len(rs)})
    return made


def run(store):
    """Find duplicate pairs (for the Worked out tab) and contradictions (also asked about in the morning summary), and
    roll up old logs."""
    pairs = duplicates(store)
    store.kv_set("tidy_pairs", pairs)
    conf = contradictions(store)
    store.kv_set("tidy_conflicts", conf)
    rolled = roll_up(store)
    store.log("tidy", None, pairs=len(pairs), conflicts=len(conf), rolled=sum(x["notes"] for x in rolled))
    return pairs


def _shown(d):
    from .speakers import visible
    return visible(d.get("meta"))      # the morning summary is built for anyone: no one's personal notes


def conflict_line(store, short=lambda d: d["title"][:40], pick=None):
    """pick(a, b): only these pairs (the morning summary leaves out the ones it already asked about)."""
    live = []
    for a, b, why in store.kv_get("tidy_conflicts") or []:
        da, db = store.get(a), store.get(b)
        if da and db and da["status"] == "active" and db["status"] == "active" and _shown(da) and _shown(db) \
                and (pick is None or pick(a, b)):
            live.append((da, db, why))
    if not live:
        return None
    shown = "; ".join(f"#{a['id']} \"{short(a)}\" vs #{b['id']} \"{short(b)}\"" for a, b, _ in live[:3])
    return f"Disagreeing notes {len(live)}: {shown}. Forget the wrong one in Memory."


def summary_line(store, short=lambda d: d["title"][:40]):
    pairs = store.kv_get("tidy_pairs") or []
    live = []
    for a, b in pairs:
        da, db = store.get(a), store.get(b)
        if da and db and da["status"] == "active" and db["status"] == "active" and _shown(da) and _shown(db):
            live.append((da, db))
    if not live:
        return None
    shown = "; ".join(f"#{a['id']} and #{b['id']} (\"{short(a)}\")" for a, b in live[:3])
    return f"Possible duplicates {len(live)}: {shown}. Forget one in Memory if they are the same."
