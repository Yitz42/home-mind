"""What the brain sees of the House and Body pages it didn't see before (0.75.0): medicines and habits (MedsHabits),
upkeep and warranties (Maintenance), and personal trackers and the medicines log (Tracking).

Each gives '- ...' lines only for questions about it: its words ("meds", "maintenance", "tracker") or the name of one
of its own items ("did I take my vitamin D?", "when is the furnace filter due?", "how have my headaches been?").
Medicines, habits and trackers are personal: a person sees their own and the household's, an unknown voice only the
household's (the same rule as the Body pages).
"""
import re
from datetime import date, datetime

MEDS_Q = re.compile(r"\b(?:meds?|medicines?|medications?|pills?|vitamins?|supplements?|doses?|habits?|streaks?|"
                    r"prescriptions?|did (?:i|we) take|have (?:i|we) taken)\b", re.I)
MAINT_Q = re.compile(r"\b(?:maintenance|upkeep|chores?|overdue|warrant(?:y|ies)|service|serviced|filters?|due|"
                     r"replace|replaced|last (?:done|changed|cleaned|replaced|serviced))\b", re.I)
TRACK_Q = re.compile(r"\b(?:trackers?|tracking|tracked|logged|how often|how many times)\b", re.I)
_WEAK = set("the and for with from that this what when where which how much many have has had did does my our your "
            "his her their item items thing things time times day days week weeks month last next done take took "
            "taken change clean check".split())


def _words(text):
    return {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", (text or "").lower()) if w not in _WEAK}


def named(question, names):
    """The names whose own words are in the question ("the furnace filter" -> "Furnace filter")."""
    qw = _words(question)
    if not qw:
        return []

    def near(nw):            # "head" finds the headache tracker, "filters" the furnace filter
        return bool(qw & nw) or any(len(a) >= 4 and len(b) >= 4 and (a.startswith(b) or b.startswith(a))
                                    for a in qw for b in nw)
    return [n for n in names if near(_words(n))]


def _mine(owner, viewer):
    return owner in (None, "") or (viewer and owner == viewer)


def meds_lines(meds, tracking, question, viewer, now=None):
    if meds is None and tracking is None:
        return ""
    items = []
    if meds is not None:
        try:
            items = meds.dashboard(now=now)["items"]          # already only what this viewer may see
        except Exception:  # noqa: BLE001
            items = []
    log = []
    if tracking is not None:
        try:
            log = [m for m in tracking.meds(viewer or None, days=14)]
        except Exception:  # noqa: BLE001
            log = []
    hit = named(question, [x["name"] for x in items] + [m["name"] for m in log])
    if not (MEDS_Q.search(question or "") or hit):
        return ""
    if hit:
        items = [x for x in items if x["name"] in hit] or items
        log = [m for m in log if m["name"] in hit] or log
    out = []
    for x in items[:12]:
        week = sum(1 for d in x["week"] if d)
        out.append(f"- {x['name']} ({x['kind']}{', ' + x['dose'] if x['dose'] else ''}, {x['schedule']}): "
                   f"{'done' if x['done'] else 'not yet'} today; {x['streak']}-day streak; {week} of the last 7 days")
    for m in log[:8]:
        when = datetime.fromtimestamp(m["ts"]).strftime("%a %b %-d %-I:%M %p")
        out.append(f"- took {m['name']}{' ' + m['amount'] if m.get('amount') else ''}: {when}")
    if not out:
        return ""
    return ("MEDICINES AND HABITS (Body page; what the person checked off or said they took; not medical advice):\n"
            + "\n".join(out))


def maintenance_lines(maint, question, now=None):
    if maint is None:
        return ""
    try:
        items = maint.list(now=now)["items"]
    except Exception:  # noqa: BLE001
        return ""
    hit = named(question, [x["name"] for x in items])
    if not hit and not re.search(r"\b(?:maintenance|upkeep|warrant(?:y|ies)|overdue|what(?:'s| is) due|chores?)\b",
                                 question or "", re.I):
        return ""
    if hit:
        items = [x for x in items if x["name"] in hit]
    out = []
    for x in items[:12]:
        bits = []
        if x["next_due"]:
            dl = x["days_left"]
            bits.append(f"next due {x['next_due']}" + (f" ({-dl} days overdue)" if dl is not None and dl < 0 else
                                                        f" (in {dl} days)" if dl is not None else ""))
        if x["every_days"]:
            bits.append(f"every {x['every_days']} days")
        bits.append(f"last done {x['last_done']}" if x["last_done"] else "never marked done")
        if x["warranty_until"]:
            bits.append(f"warranty until {x['warranty_until']}")
        if x["doc_name"]:
            bits.append(f"manual or receipt: {x['doc_name']}")
        if x["notes"]:
            bits.append(f"notes: {x['notes'][:200]}")
        out.append(f"- {x['name']} [{x['category']}]: " + "; ".join(bits))
    if not out:
        return ""
    return f"HOME UPKEEP (House › Upkeep, today {date.fromtimestamp(now) if now else date.today()}):\n" + "\n".join(out)


def tracker_lines(tracking, question, viewer):
    if tracking is None:
        return ""
    try:
        trs = [t for t in tracking.trackers() if _mine(t.get("owner"), viewer)]
    except Exception:  # noqa: BLE001
        return ""
    hit = named(question, [t["name"] for t in trs])
    if not hit and not re.search(r"\btrackers?\b", question or "", re.I):
        return ""
    if hit:
        trs = [t for t in trs if t["name"] in hit]
    out = []
    for t in trs[:3]:
        es = tracking.entries(t["id"], days=60)
        vals = [e["value"] for e in es if e.get("value") is not None]
        line = f"- {t['name']} ({t['kind']}, asked {t['cadence']}): {len(es)} entries in the last 60 days"
        if vals:
            line += f", average {sum(vals) / len(vals):.1f}, range {min(vals):g}-{max(vals):g}"
        if es:
            recent = ", ".join(datetime.fromtimestamp(e["ts"]).strftime("%a %b %-d") +
                               (f" {e['value']:g}" if e.get("value") is not None else "") for e in es[-6:])
            line += f"; latest: {recent}"
        out.append(line)
    if not out:
        return ""
    return "TRACKERS (what the person logged; counts are only what was logged):\n" + "\n".join(out)


def lines(app_parts, question, viewer, now=None):
    """All three blocks for one question, joined; '' when none applies."""
    meds, maint, tracking = app_parts
    parts = [meds_lines(meds, tracking, question, viewer, now), maintenance_lines(maint, question, now),
             tracker_lines(tracking, question, viewer)]
    return "\n\n".join(p for p in parts if p)
