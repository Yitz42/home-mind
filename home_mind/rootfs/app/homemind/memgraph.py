"""Neuro-symbolic memory graph alongside Home Mind's notes/shelves (mind.db).

Additive associative & belief layer: existing notes/items remain the full-fidelity source of truth,
while MemGraph tracks canonical concept nodes, signed bi-temporal links, running numerical stats,
and stability/decay across domains (food, lighting, sleep, steps, routines, preferences, work).

Key design invariants:
- Signed stability S in [-1.0, +1.0] for bipolar relations (e.g. LIKES: + likes / - dislikes,
  CORRELATES_WITH: + helps / - worsens), and unsigned [0.0, 1.0] for safety/baselines
  (ALLERGIC_TO, BASELINE, LIVES_IN, WORKS_AT).
- Three evidence tiers with different significance and promotion thresholds:
    direct       explicit user statements (high significance, fast promotion, highest protection)
    inferred     hypotheses fanned out from statements (needs distinct sources to promote)
    sensor_fact  device/health/telemetry data (expects many data points, compacts episodes first,
                 never silently overwrites a direct FACT)
- Declarative canonical relation rules (mg_rules + built-ins): any field can be left blank (None)
  to inherit sensible tier defaults; synonym & negative aliases normalize automatically.
- No time-based auto-deletion: unreinforced links drift to dormant (|S| <= 0.10, excluded from hot
  context, wakeable later). Storage cleanup triggers only near a cap: compacts old raw episodes
  into aggregate rollups first, then prunes lowest-value dormant speculative links while protecting
  confirmed FACTs and frequently used/shown links.
- Multi-person privacy: every node/link/episode/staging row respects owner/scope visibility
  (speakers.visible) and purge_owner().
"""
import asyncio
from datetime import datetime, timezone
import json
import math
import re
import time

from .speakers import visible


# ---- operational tiers, thresholds, and decay constants ---------------------------------------------------------
STATUS_THOUGHT = "THOUGHT"
STATUS_IDEA = "IDEA"
STATUS_FACT = "FACT"
STATUS_CONTESTED = "CONTESTED"
STATUSES = (STATUS_THOUGHT, STATUS_IDEA, STATUS_FACT, STATUS_CONTESTED)

EXCLUSIVITY_EXCLUSIVE = "EXCLUSIVE"
EXCLUSIVITY_SOFT = "SOFT_EXCLUSIVE"
EXCLUSIVITY_ADDITIVE = "ADDITIVE"
EXCLUSIVITIES = (EXCLUSIVITY_EXCLUSIVE, EXCLUSIVITY_SOFT, EXCLUSIVITY_ADDITIVE)

DECAY_LINEAR = "LINEAR"
DECAY_LOGISTIC = "LOGISTIC"
DECAY_ZERO = "ZERO"
DECAY_TYPES = (DECAY_LINEAR, DECAY_LOGISTIC, DECAY_ZERO)

EVIDENCE_DIRECT = "direct"
EVIDENCE_INFERRED = "inferred"
EVIDENCE_SENSOR = "sensor_fact"
EVIDENCE_TIERS = {
    EVIDENCE_DIRECT: {
        "min_points": 2,
        "init_stability": 0.65,
        "bolster_step": 0.30,
        "evict_weight": 3.0,
    },
    EVIDENCE_INFERRED: {
        "min_points": 4,
        "init_stability": 0.25,
        "bolster_step": 0.25,
        "evict_weight": 1.0,
    },
    EVIDENCE_SENSOR: {
        "min_points": 10,
        "init_stability": 0.18,
        "bolster_step": 0.085,
        "evict_weight": 0.5,
    },
}

FACT_THRESHOLD = 0.85
IDEA_THRESHOLD = 0.40
DORMANT_THRESHOLD = 0.10

LINEAR_ALPHA_PER_DAY = 0.02       # THOUGHT drops 0.02/day -> 0.25 reaches dormant (~0.10) in ~8 days
LOGISTIC_BETA = 0.12              # IDEA shifted-logistic steepness
LOGISTIC_HALF_LIFE_DAYS = 30.0    # IDEA decays slowly at first, faster around ~30 days unreinforced

BASE_CONTRADICTION_PENALTY = 0.35
SOFT_EXCLUSIVE_FACTOR = 0.50
TRIAGE_CONFIDENCE_FLOOR = 0.70

MAX_CONTEXT_TAGS = 3
MAX_FAN_OUT = 5
MAX_PROVENANCE = 12
MAX_DISTINCT_SOURCES = 64

CATEGORIES = (
    "GENERAL", "FOOD", "HEALTH", "SLEEP", "ACTIVITY", "HOME",
    "LIGHTING", "HABITS", "CAREER", "LOCATION", "RELATIONSHIPS", "PREFERENCES",
    "PROJECTS", "HOBBIES", "IDEAS",
)

# ---- Speed 1 Librarian routing cues (deterministic, sub-5ms, zero VRAM swap) ------------------------------------
CATEGORY_PATTERNS = {
    "FOOD": re.compile(
        r"\b(?:eat|eating|meal|meals|dinner|lunch|breakfast|snack|cook|cooking|recipe|recipes|"
        r"food|dish|dishes|cuisine|spicy|sweet|savory|sour|flavor|flavour|ingredient|ingredients|"
        r"restaurant|takeout|coffee|tea|drink|drinks|hungry|craving|taste|tastes|like to eat|"
        r"chinese|thai|italian|mexican|indian|japanese|sushi|ramen|noodles|chicken|tofu|peanut|peanuts)\b", re.I
    ),
    "HEALTH": re.compile(
        r"\b(?:allerg\w*|intoleran\w*|sensitiv\w*|symptom\w*|headache|migraine|stomach|bloat\w*|gass?y|gas|nause\w*|fatigue\w*|brain ?fog|"
        r"medicine|medication|supplement|doctor|health|caffeine|lactose|gluten|dairy|nuts|shellfish)\b", re.I
    ),
    "SLEEP": re.compile(
        r"\b(?:sleep|slept|sleeping|bedtime|wake|woke|nap|insomnia|tired|rested|rem|deep sleep|hours of sleep)\b", re.I
    ),
    "ACTIVITY": re.compile(
        r"\b(?:step|steps|walk|walking|walked|run|running|ran|jog|jogging|workout|exercise|gym|"
        r"trail|miles|km|cardio|active|activity|cycling|bike|swim)\b", re.I
    ),
    "LIGHTING": re.compile(
        r"\b(?:light|lights|lighting|lamp|lamps|dim|dimmed|dimming|bright|brightness|warm light|cool light|cozy)\b", re.I
    ),
    "HOME": re.compile(
        r"\b(?:thermostat|temperature|hvac|heater|ac|fan|blinds|curtains|living room|bedroom|kitchen|office|house|home)\b", re.I
    ),
    "HABITS": re.compile(
        r"\b(?:habit|habits|routine|routines|usually|normally|typically|every day|everyday|daily|often|always|tend to)\b", re.I
    ),
    "CAREER": re.compile(
        r"\b(?:work|works|working|job|company|employer|office|role|team|boss|coworker|career|commute)\b", re.I
    ),
    "LOCATION": re.compile(
        r"\b(?:live|lives|living|city|town|moved|move|based in|hometown|neighborhood|address|state|country)\b", re.I
    ),
    "RELATIONSHIPS": re.compile(
        r"\b(?:wife|husband|partner|spouse|mom|mother|dad|father|sister|brother|friend|family|kids|son|daughter)\b", re.I
    ),
    "PREFERENCES": re.compile(
        r"\b(?:prefer|prefers|preferred|favorite|favourite|like|likes|dislike|dislikes|hate|hates|avoid|avoids|enjoy|enjoys)\b", re.I
    ),
    "PROJECTS": re.compile(
        r"\b(?:project|projects|build|building|diy|workshop|renovat\w*|remodel|upgrade|plan|plans|roadmap|milestone\w*|goal|goals)\b", re.I
    ),
    "HOBBIES": re.compile(
        r"\b(?:hobby|hobbies|garden|gardening|woodworking|craft\w*|baking|sourdough|photography|music|guitar|piano|reading|books?|painting|gaming|3d print\w*)\b", re.I
    ),
    "IDEAS": re.compile(
        r"\b(?:idea|ideas|brainstorm\w*|connect\w*|inspir\w*|combin\w*|experiment\w*|try out|creative|concept|concepts|pattern|patterns)\b", re.I
    ),
}

CONTEXT_TAG_PATTERNS = (
    ("weekday", re.compile(r"\b(?:weekday|weekdays|workday|workdays|monday|tuesday|wednesday|thursday|friday)\b", re.I)),
    ("weekend", re.compile(r"\b(?:weekend|weekends|saturday|sunday)\b", re.I)),
    ("morning", re.compile(r"\b(?:morning|mornings|am|breakfast|wake)\b", re.I)),
    ("afternoon", re.compile(r"\b(?:afternoon|afternoons|lunch)\b", re.I)),
    ("evening", re.compile(r"\b(?:evening|evenings|dinner|tonight|pm)\b", re.I)),
    ("night", re.compile(r"\b(?:night|nights|bedtime|late)\b", re.I)),
    ("travel", re.compile(r"\b(?:travel|traveling|travelling|trip|hotel|away|vacation)\b", re.I)),
    ("trail", re.compile(r"\b(?:trail|trails|mountain|hike|hiking)\b", re.I)),
    ("living_room", re.compile(r"\bliving\s+room\b", re.I)),
    ("bedroom", re.compile(r"\bbedroom\b", re.I)),
    ("kitchen", re.compile(r"\bkitchen\b", re.I)),
    ("office", re.compile(r"\b(?:home\s+)?office\b", re.I)),
)

HISTORICAL_Q = re.compile(
    r"\b(?:used to|before|earlier|previously|last year|remember when|in the past|back when|ever liked|ever had|anymore|formerly)\b",
    re.I,
)

LOOP_BACK_STOP = frozenset(
    "the and for that this with from have what when where which who why how does did are was were "
    "about into your my our their its his her some any much many like likes know remember tell".split()
)

LIBRARIAN_SYSTEM = (
    "You route a user's question to a personal memory graph. "
    "Pick only matching categories from: " + ", ".join(CATEGORIES) + ". "
    'Reply with JSON only, no other text: '
    '{"target_categories": [], "extracted_entities": [], "context_tags": [], '
    '"temporal_scope": "CURRENT_STATE" or "HISTORICAL"}. '
    "Keep lists short (0-4 items). If the question is unrelated to personal facts/habits/preferences, return empty lists."
)


# ---- built-in canonical relation rules (any None field inherits tier defaults) ----------------------------------
DEFAULT_RULES = {
    "LIKES": {
        "aliases": ("LOVES", "ENJOYS", "FAVORITE_FOOD", "LIKES_FOOD", "LIKES_CUISINE",
                    "LIKES_FLAVOR", "LIKES_INGREDIENT"),
        "negative_aliases": ("DISLIKES", "HATES", "DISLIKES_FOOD", "DOES_NOT_LIKE"),
        "negative_label": "DISLIKES",
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": True,
        "default_evidence": None,
        "min_points": None,
        "decay_override": None,
        "tracks_stats": None,
        "max_per_day": None,
        "unit": None,
    },
    "PREFERS": {
        "aliases": ("FAVORITE", "PRIMARY", "PRIMARY_TOOL", "WANTS"),
        "negative_aliases": ("AVOIDS", "REFUSES", "DISPREFERS"),
        "negative_label": "AVOIDS",
        "exclusivity": EXCLUSIVITY_EXCLUSIVE,
        "signed": True,
        "default_evidence": None,
        "min_points": None,
        "decay_override": None,
        "tracks_stats": None,
        "max_per_day": None,
        "unit": None,
    },
    "HABIT": {
        "aliases": ("ROUTINE", "USUALLY", "DOES_OFTEN", "LIGHT_HABIT", "SLEEP_HABIT"),
        "negative_aliases": ("NEVER_DOES", "RARELY_DOES"),
        "negative_label": "AVOIDS_HABIT",
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": True,
        "default_evidence": EVIDENCE_SENSOR,
        "min_points": 7,
        "decay_override": None,
        "tracks_stats": True,
        "max_per_day": 1,
        "unit": None,
    },
    "BASELINE": {
        "aliases": ("AVERAGE", "TYPICAL", "SENSOR_PATTERN", "SLEEP_BASELINE",
                    "STEPS_BASELINE", "LIGHT_BASELINE"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_SENSOR,
        "min_points": 14,
        "decay_override": None,
        "tracks_stats": True,
        "max_per_day": None,
        "unit": None,
    },
    "CORRELATES_WITH": {
        "aliases": ("LINKED_TO", "RESULT_IN", "RESULTS_IN", "HELPS"),
        "negative_aliases": ("WORSENS", "HURTS", "DISRUPTS"),
        "negative_label": "NEGATIVELY_CORRELATES_WITH",
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": True,
        "default_evidence": EVIDENCE_INFERRED,
        "min_points": 6,
        "decay_override": None,
        "tracks_stats": None,
        "max_per_day": 1,
        "unit": None,
    },
    "ALLERGIC_TO": {
        "aliases": ("ALLERGY", "INTOLERANT_TO", "SENSITIVE_TO"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_DIRECT,
        "min_points": 1,
        "decay_override": DECAY_ZERO,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "LIVES_IN": {
        "aliases": ("PRIMARY_LOCATION", "HOME_CITY", "BASED_IN"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_EXCLUSIVE,
        "signed": False,
        "default_evidence": EVIDENCE_DIRECT,
        "min_points": 1,
        "decay_override": None,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "WORKS_AT": {
        "aliases": ("EMPLOYED_AT", "JOB_AT", "ROLE_AT"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_SOFT,
        "signed": False,
        "default_evidence": EVIDENCE_DIRECT,
        "min_points": 1,
        "decay_override": None,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "HAS_ATTRIBUTE": {
        "aliases": ("IS_A", "HAS_CUISINE", "HAS_FLAVOR", "HAS_INGREDIENT", "CATEGORY"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_INFERRED,
        "min_points": 1,
        "decay_override": None,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    # ---- General domain-agnostic structural & temporal data links ----
    "AT": {
        "aliases": ("LOCATED_IN", "STORED_AT", "KEPT_IN", "IN_ROOM", "LOCATION_OF"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_EXCLUSIVE,
        "signed": False,
        "default_evidence": EVIDENCE_DIRECT,
        "min_points": 1,
        "decay_override": None,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "PART_OF": {
        "aliases": ("BELONGS_TO", "MEMBER_OF", "IN_PROJECT", "SUB_OF", "CONTAINED_IN"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_DIRECT,
        "min_points": 1,
        "decay_override": None,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "DURING": {
        "aliases": ("ERA", "IN_ERA", "CHAPTER", "WHILE_AT", "FROM_PERIOD"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_DIRECT,
        "min_points": 1,
        "decay_override": None,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "REQUIRES": {
        "aliases": ("USES", "USES_PART", "NEEDS", "DEPENDS_ON", "TAKES_FILTER"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_DIRECT,
        "min_points": 1,
        "decay_override": DECAY_ZERO,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "AFFECTS": {
        "aliases": ("CAUSES", "TRIGGERS", "IMPROVES", "BOOSTS"),
        "negative_aliases": ("HARMS", "IMPAIRS", "DEGRADES"),
        "negative_label": "IMPAIRS",
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": True,
        "default_evidence": EVIDENCE_INFERRED,
        "min_points": 4,
        "decay_override": None,
        "tracks_stats": False,
        "max_per_day": 1,
        "unit": None,
    },
    "DERIVED_FROM": {
        "aliases": ("SUPPORTED_BY", "BASED_ON", "EXTRACTED_FROM"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_INFERRED,
        "min_points": 1,
        "decay_override": None,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "CONTRADICTS": {
        "aliases": ("CONFLICTS_WITH", "DISAGREES_WITH"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_INFERRED,
        "min_points": 1,
        "decay_override": None,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "SAME_AS": {
        "aliases": ("ALIAS_OF", "EQUALS", "AKA"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_DIRECT,
        "min_points": 1,
        "decay_override": DECAY_ZERO,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "SUPERSEDES": {
        "aliases": ("REPLACES", "UPDATES", "REPLACED"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_DIRECT,
        "min_points": 1,
        "decay_override": DECAY_ZERO,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
    "RELATED_TO": {
        "aliases": ("CONNECTS_TO", "ASSOCIATED_WITH", "INSPIRES", "COMPLEMENTS", "PAIRS_WITH", "USED_WITH"),
        "negative_aliases": (),
        "negative_label": None,
        "exclusivity": EXCLUSIVITY_ADDITIVE,
        "signed": False,
        "default_evidence": EVIDENCE_INFERRED,
        "min_points": 2,
        "decay_override": None,
        "tracks_stats": False,
        "max_per_day": None,
        "unit": None,
    },
}


SCHEMA = """
CREATE TABLE IF NOT EXISTS mg_rules (
  relation TEXT PRIMARY KEY,
  aliases TEXT NOT NULL DEFAULT '[]',
  negative_aliases TEXT NOT NULL DEFAULT '[]',
  negative_label TEXT,
  exclusivity TEXT,
  signed INTEGER,
  default_evidence TEXT,
  min_points INTEGER,
  decay_override TEXT,
  tracks_stats INTEGER,
  max_per_day INTEGER,
  unit TEXT
);
CREATE TABLE IF NOT EXISTS mg_nodes (
  id INTEGER PRIMARY KEY,
  canonical_name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'concept',
  category TEXT NOT NULL DEFAULT 'GENERAL',
  aliases TEXT NOT NULL DEFAULT '[]',
  owner TEXT,
  scope TEXT NOT NULL DEFAULT 'household',
  created REAL NOT NULL,
  updated REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS mg_nodes_uniq
  ON mg_nodes(canonical_name, COALESCE(owner, ''), scope);
CREATE INDEX IF NOT EXISTS mg_nodes_cat ON mg_nodes(category, scope);

CREATE TABLE IF NOT EXISTS mg_links (
  id INTEGER PRIMARY KEY,
  source_id INTEGER NOT NULL,
  target_id INTEGER NOT NULL,
  relation TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT 'GENERAL',
  context_tags TEXT NOT NULL DEFAULT '',
  exclusivity TEXT NOT NULL DEFAULT 'ADDITIVE',
  signed INTEGER NOT NULL DEFAULT 1,
  evidence TEXT NOT NULL DEFAULT 'inferred',
  status TEXT NOT NULL DEFAULT 'THOUGHT',
  stability_score REAL NOT NULL DEFAULT 0.25,
  anchor_stability REAL NOT NULL DEFAULT 0.25,
  anchor_ts REAL NOT NULL DEFAULT 0.0,
  decay_type TEXT NOT NULL DEFAULT 'LINEAR',
  dormant INTEGER NOT NULL DEFAULT 0,
  stat_count INTEGER NOT NULL DEFAULT 0,
  stat_mean REAL,
  stat_m2 REAL NOT NULL DEFAULT 0.0,
  stat_min REAL,
  stat_max REAL,
  stat_unit TEXT,
  evidence_count INTEGER NOT NULL DEFAULT 1,
  distinct_sources TEXT NOT NULL DEFAULT '[]',
  provenance TEXT NOT NULL DEFAULT '[]',
  access_count INTEGER NOT NULL DEFAULT 0,
  shown_count INTEGER NOT NULL DEFAULT 0,
  last_accessed_on REAL,
  created_on REAL NOT NULL,
  last_stated_on REAL NOT NULL,
  valid_from REAL NOT NULL,
  valid_to REAL,
  owner TEXT,
  scope TEXT NOT NULL DEFAULT 'household',
  superseded_by INTEGER,
  meta TEXT NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX IF NOT EXISTS mg_links_uniq
  ON mg_links(source_id, target_id, relation, context_tags, COALESCE(owner, ''), scope);
CREATE INDEX IF NOT EXISTS mg_links_active
  ON mg_links(dormant, status, category, scope);
CREATE INDEX IF NOT EXISTS mg_links_owner
  ON mg_links(owner, scope, dormant);
CREATE INDEX IF NOT EXISTS mg_links_src_rel
  ON mg_links(source_id, relation, context_tags, dormant);

CREATE TABLE IF NOT EXISTS mg_episodes (
  id INTEGER PRIMARY KEY,
  link_id INTEGER NOT NULL,
  ts REAL NOT NULL,
  day TEXT NOT NULL,
  value REAL,
  unit TEXT,
  sign INTEGER NOT NULL DEFAULT 1,
  certainty REAL NOT NULL DEFAULT 1.0,
  evidence TEXT NOT NULL DEFAULT 'inferred',
  source_ref TEXT NOT NULL DEFAULT '',
  quote TEXT NOT NULL DEFAULT '',
  compacted INTEGER NOT NULL DEFAULT 0,
  owner TEXT,
  scope TEXT NOT NULL DEFAULT 'household'
);
CREATE INDEX IF NOT EXISTS mg_episodes_link ON mg_episodes(link_id, compacted, ts);
CREATE INDEX IF NOT EXISTS mg_episodes_owner ON mg_episodes(owner, scope, compacted, ts);

CREATE TABLE IF NOT EXISTS mg_staging (
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  op TEXT NOT NULL,
  link_id INTEGER,
  patch TEXT NOT NULL,
  before_state TEXT,
  after_state TEXT,
  confidence REAL NOT NULL DEFAULT 1.0,
  reason TEXT NOT NULL DEFAULT '',
  flagged INTEGER NOT NULL DEFAULT 0,
  flag_reasons TEXT NOT NULL DEFAULT '[]',
  audit_status TEXT NOT NULL DEFAULT 'pending',
  owner TEXT,
  scope TEXT NOT NULL DEFAULT 'household'
);
CREATE INDEX IF NOT EXISTS mg_staging_flagged ON mg_staging(flagged, audit_status, ts);
"""


# ---- pure math & normalization helpers --------------------------------------------------------------------------
_HONORIFIC_DOT = re.compile(r"\b(mr|mrs|ms|dr|prof|sr|jr|st)\.\s*", re.I)


def normalize_name(name):
    """Canonical node name: lowercase, collapsed whitespace, underscores to spaces, honorific dots normalized."""
    s = str(name or "").replace("’", "'").strip().lower()
    s = _HONORIFIC_DOT.sub(r"\1 ", s)
    s = re.sub(r"[\s_]+", " ", s).strip(" ,.;:")
    return s.strip()


_NOT_IN_A_NAME = re.compile(r"[{}\[\]<>|`\\]")


def is_name(text):
    """Could this be the name of a thing or an idea? A small model cut off in the middle of its answer has put the rest of
    it (brackets, tags, whole sentences) where a name belongs (0.83)."""
    s = normalize_name(text)
    return bool(s) and len(s) <= 80 and len(s.split()) <= 12 and not _NOT_IN_A_NAME.search(s)


def normalize_relation_key(raw):
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(raw or "").strip().upper()).strip("_")
    return s


def normalize_tags(tags):
    """Sorted, deduplicated, coarse context tags (capped to MAX_CONTEXT_TAGS to prevent bucket explosion)."""
    if not tags:
        return []
    if isinstance(tags, str):
        raw = [x for x in re.split(r"[,;/]+", tags) if x.strip()]
    else:
        raw = list(tags)
    out = []
    for t in raw:
        k = re.sub(r"[^a-z0-9]+", "_", str(t or "").strip().lower()).strip("_")
        if k and k not in out:
            out.append(k)
    return sorted(out)[:MAX_CONTEXT_TAGS]


def tags_key(tags):
    return ",".join(normalize_tags(tags))


def iso_day(ts):
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d")


def iso_month(ts):
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m")


def _sign(val):
    return -1 if val < 0 else 1


def decay_magnitude(mag, decay_type, dt_days):
    """Decay |S| >= 0 over dt_days >= 0. Zero decay is constant; linear drops linearly; logistic follows
    a continuous shifted S-curve equal to mag at dt_days == 0 and smoothly declining around LOGISTIC_HALF_LIFE_DAYS."""
    m = max(0.0, min(1.0, float(mag)))
    dt = max(0.0, float(dt_days))
    if dt <= 0.0 or decay_type == DECAY_ZERO or m <= 0.0:
        return m
    if decay_type == DECAY_LINEAR:
        return max(0.0, m - LINEAR_ALPHA_PER_DAY * dt)
    if decay_type == DECAY_LOGISTIC:
        num = 1.0 + math.exp(-LOGISTIC_BETA * LOGISTIC_HALF_LIFE_DAYS)
        den = 1.0 + math.exp(LOGISTIC_BETA * (dt - LOGISTIC_HALF_LIFE_DAYS))
        return max(0.0, min(m, m * (num / den)))
    return m


def effective_stability(stability_score, decay_type, last_stated_on, now, status=None):
    """Live decayed signed stability at `now`."""
    s = float(stability_score)
    if status == STATUS_FACT and decay_type == DECAY_ZERO:
        return s
    dt_days = max(0.0, (float(now) - float(last_stated_on)) / 86400.0)
    mag = decay_magnitude(abs(s), decay_type, dt_days)
    return math.copysign(mag, s) if mag > 0.0 else 0.0


def welford_update(count, mean, m2, vmin, vmax, value):
    """Exact online Welford mean/M2/min/max update."""
    x = float(value)
    n = int(count or 0) + 1
    if n == 1 or mean is None:
        return 1, x, 0.0, x, x
    delta = x - float(mean)
    new_mean = float(mean) + delta / n
    delta2 = x - new_mean
    new_m2 = float(m2 or 0.0) + delta * delta2
    new_min = x if vmin is None else min(float(vmin), x)
    new_max = x if vmax is None else max(float(vmax), x)
    return n, new_mean, new_m2, new_min, new_max


def welford_std(count, m2):
    n = int(count or 0)
    if n < 2:
        return 0.0
    return math.sqrt(max(0.0, float(m2 or 0.0)) / (n - 1))


def contradiction_penalty(base_penalty, certainty, age_days, exclusivity=EXCLUSIVITY_EXCLUSIVE):
    """Spec dampening formula: Base * (soft factor) * gamma * (1 / (1 + age_factor)).
    Age factor is bounded in [0, 1] so a direct (gamma=1.0) contradiction always drops S=1.0 below 0.85."""
    gamma = max(0.0, min(1.0, float(certainty)))
    if gamma <= 0.0:
        return 0.0
    factor = SOFT_EXCLUSIVE_FACTOR if exclusivity == EXCLUSIVITY_SOFT else 1.0
    age_factor = min(1.0, max(0.0, float(age_days)) / 365.0)
    return float(base_penalty) * factor * gamma * (1.0 / (1.0 + age_factor))


# ---- MemGraph engine --------------------------------------------------------------------------------------------
class MemGraph:
    """SQLite-backed neuro-symbolic memory graph sharing Home Mind's mind.db (store.db + store.lock)."""

    def __init__(self, store, clock=None):
        self.store = store
        self.clock = clock or time.time
        with self.store.lock:
            self.store.db.executescript(SCHEMA)
            self.store.db.commit()
        cbs = getattr(self.store, "on_remember", None)
        if cbs is None:
            cbs = []
            self.store.on_remember = cbs
        if self._on_note_saved not in cbs:
            cbs.append(self._on_note_saved)

    # ---- canonical relation rule registry -----------------------------------------------------------------------
    def rules(self):
        """Merged built-in + custom SQLite relation rules."""
        out = {k: dict(v) for k, v in DEFAULT_RULES.items()}
        for r in self.store.db.execute("SELECT * FROM mg_rules"):
            rel = r["relation"]
            base = dict(out.get(rel) or {
                "aliases": (),
                "negative_aliases": (),
                "negative_label": None,
                "exclusivity": None,
                "signed": None,
                "default_evidence": None,
                "min_points": None,
                "decay_override": None,
                "tracks_stats": None,
                "max_per_day": None,
                "unit": None,
            })
            base["aliases"] = tuple(json.loads(r["aliases"] or "[]"))
            base["negative_aliases"] = tuple(json.loads(r["negative_aliases"] or "[]"))
            if r["negative_label"] is not None:
                base["negative_label"] = r["negative_label"]
            for col in ("exclusivity", "default_evidence", "min_points", "decay_override", "max_per_day", "unit"):
                if r[col] is not None:
                    base[col] = r[col]
            if r["signed"] is not None:
                base["signed"] = bool(r["signed"])
            if r["tracks_stats"] is not None:
                base["tracks_stats"] = bool(r["tracks_stats"])
            out[rel] = base
        return out

    def define_rule(self, relation, aliases=(), negative_aliases=(), negative_label=None,
                    exclusivity=None, signed=None, default_evidence=None, min_points=None,
                    decay_override=None, tracks_stats=None, max_per_day=None, unit=None):
        """Register or override a canonical relation rule. Any optional field may be left blank (None)
        to inherit sensible defaults from the link's evidence tier."""
        rel = normalize_relation_key(relation)
        if not rel:
            raise ValueError("relation name is required")
        if exclusivity is not None and exclusivity not in EXCLUSIVITIES:
            raise ValueError(f"exclusivity must be one of {EXCLUSIVITIES}")
        if default_evidence is not None and default_evidence not in EVIDENCE_TIERS:
            raise ValueError(f"default_evidence must be one of {tuple(EVIDENCE_TIERS)}")
        if decay_override is not None and decay_override not in DECAY_TYPES:
            raise ValueError(f"decay_override must be one of {DECAY_TYPES}")
        al = [normalize_relation_key(a) for a in (aliases or ()) if normalize_relation_key(a)]
        nal = [normalize_relation_key(a) for a in (negative_aliases or ()) if normalize_relation_key(a)]
        with self.store.lock:
            self.store.db.execute(
                "INSERT OR REPLACE INTO mg_rules "
                "(relation, aliases, negative_aliases, negative_label, exclusivity, signed, "
                " default_evidence, min_points, decay_override, tracks_stats, max_per_day, unit) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (rel, json.dumps(al), json.dumps(nal),
                 normalize_relation_key(negative_label) if negative_label else None,
                 exclusivity, None if signed is None else int(bool(signed)),
                 default_evidence, None if min_points is None else int(min_points),
                 decay_override, None if tracks_stats is None else int(bool(tracks_stats)),
                 None if max_per_day is None else int(max_per_day), unit),
            )
            self.store.db.commit()
        return self.rules()[rel]

    def resolve_relation(self, raw_relation, sign=1, allow_unknown=False):
        """Resolve a raw predicate into (canonical_relation, effective_sign, rule_dict).
        Negative aliases (e.g. DISLIKES, WORSENS) automatically map to the canonical relation with sign=-1."""
        key = normalize_relation_key(raw_relation)
        if not key:
            raise ValueError("relation is required")
        s = -1 if int(sign or 1) < 0 else 1
        reg = self.rules()
        if key in reg:
            return key, s, reg[key]
        for canon, rule in reg.items():
            if key in rule.get("aliases", ()):
                return canon, s, rule
            if key in rule.get("negative_aliases", ()):
                return canon, -s, rule
        if allow_unknown:
            return key, s, {
                "aliases": (), "negative_aliases": (), "negative_label": None,
                "exclusivity": None, "signed": None, "default_evidence": None,
                "min_points": None, "decay_override": None, "tracks_stats": None,
                "max_per_day": None, "unit": None,
            }
        raise ValueError(f"unknown canonical relation: {raw_relation!r}")

    def _effective_rule(self, rule, evidence=None):
        """Fill in any blank (None) fields on a relation rule from the evidence tier defaults."""
        ev = evidence or rule.get("default_evidence") or EVIDENCE_INFERRED
        if ev not in EVIDENCE_TIERS:
            raise ValueError(f"evidence must be one of {tuple(EVIDENCE_TIERS)}")
        tier = EVIDENCE_TIERS[ev]
        exclusivity = rule.get("exclusivity") or EXCLUSIVITY_ADDITIVE
        signed = True if rule.get("signed") is None else bool(rule["signed"])
        # If the rule didn't hardcode min_points (left blank), use the evidence tier default.
        # If the rule did set min_points, direct evidence still respects at most rule["min_points"].
        min_points = rule["min_points"] if rule.get("min_points") is not None else tier["min_points"]
        return {
            "evidence": ev,
            "exclusivity": exclusivity,
            "signed": signed,
            "min_points": max(1, int(min_points)),
            "init_stability": tier["init_stability"],
            "bolster_step": tier["bolster_step"],
            "decay_override": rule.get("decay_override"),
            "tracks_stats": rule.get("tracks_stats"),
            "max_per_day": rule.get("max_per_day"),
            "unit": rule.get("unit"),
            "negative_label": rule.get("negative_label"),
        }

    # ---- nodes & canonical alias resolution ---------------------------------------------------------------------
    def _node_dict(self, r):
        if not r:
            return None
        d = dict(r)
        d["aliases"] = json.loads(d.get("aliases") or "[]")
        return d

    def get_node(self, node_id):
        r = self.store.db.execute("SELECT * FROM mg_nodes WHERE id=?", (node_id,)).fetchone()
        return self._node_dict(r)

    def _entity_variants(self, target):
        """Surface variants for canonical entity lookup: singular/plural forms plus known household role aliases."""
        variants = {target}
        from .store import singular
        parts = target.split()
        if parts:
            last = parts[-1]
            prefix = parts[:-1]
            cands = {singular(last)}
            if last.endswith("ies") and len(last) > 4:
                cands.add(last[:-3] + "y")
            elif last.endswith("oes") and len(last) > 4:
                cands.add(last[:-2])
            elif last.endswith(("ches", "shes", "xes", "zes", "ses")) and len(last) > 4:
                cands.add(last[:-2])
            elif last.endswith("y") and len(last) > 3 and last[-2] not in "aeiou":
                cands.add(last[:-1] + "ies")
            elif last.endswith(("o", "ch", "sh", "x", "z")) and len(last) >= 3:
                cands.add(last + "es")
            elif len(last) >= 4 and not last.endswith("s"):
                cands.add(last + "s")
            for c in cands:
                if c and c != last:
                    variants.add(" ".join(prefix + [c]))
        # Strip leading "my "/"our "/"the " for alias lookup ("my partner" -> "noa")
        bare = re.sub(r"^(?:my|our|the)\s+", "", target).strip()
        if bare and bare != target:
            variants.add(bare)
        try:
            from . import structure
            exp = structure.expand_aliases(self.store, target)
            if exp and exp != target:
                added = exp[len(target):].strip()
                if added:
                    mapped = normalize_name(added)
                    if mapped:
                        variants.add(mapped)
        except Exception:  # noqa: BLE001
            pass
        return variants

    def find_node(self, name, owner=None, scope=None, viewer=None):
        """Resolve a node by canonical_name or any alias (with singular/plural and household-alias matching,
        respecting owner/scope visibility)."""
        target = normalize_name(name)
        if not target:
            return None
        variants = self._entity_variants(target)
        rows = self.store.db.execute("SELECT * FROM mg_nodes ORDER BY id").fetchall()
        # Prefer exact owner+scope match first, then exact canonical name, then alias/variant match.
        candidates = []
        for r in rows:
            if scope is not None and r["scope"] != scope:
                continue
            if scope == "personal" and (r["owner"] or "").lower() != (owner or "").lower():
                continue
            if not visible({"scope": r["scope"], "owner": r["owner"]}, viewer if viewer is not None else owner):
                continue
            aliases = set(json.loads(r["aliases"] or "[]"))
            cname = r["canonical_name"]
            if cname == target or target in aliases:
                match_rank = 0 if cname == target else 1
            elif cname in variants or (aliases & variants):
                match_rank = 2
            else:
                continue
            exact_owner = (r["owner"] or "").lower() == (owner or "").lower() and (scope is None or r["scope"] == scope)
            candidates.append((0 if exact_owner else 1, match_rank, r))
        if not candidates:
            return None
        candidates.sort(key=lambda x: (x[0], x[1], x[2]["id"]))
        return self._node_dict(candidates[0][2])

    def contested_links(self, viewer="", limit=5):
        """Return visible CONTESTED graph links for morning curation or user confirmation."""
        rows = self.store.db.execute(
            "SELECT l.*, ns.canonical_name AS source_name, nt.canonical_name AS target_name "
            "FROM mg_links l JOIN mg_nodes ns ON ns.id = l.source_id JOIN mg_nodes nt ON nt.id = l.target_id "
            "WHERE l.status='CONTESTED' AND l.valid_to IS NULL ORDER BY l.last_stated_on DESC LIMIT ?",
            (int(limit) * 4,),
        ).fetchall()
        out = []
        for r in rows:
            if not visible({"scope": r["scope"], "owner": r["owner"]}, viewer):
                continue
            d = self._link_dict(r)
            d["source_name"] = r["source_name"]
            d["target_name"] = r["target_name"]
            out.append(d)
            if len(out) >= limit:
                break
        return out

    def demote_matching(self, text, viewer=None, reason="user correction", limit=3):
        """Demote visible FACT/IDEA/THOUGHT graph links matching a corrected answer ('that's wrong') so stale graph
        facts stop contradicting the newly corrected note."""
        if not text:
            return []
        from .store import words as _words, STOP as _STOP
        plan = self.route_deterministic(text, viewer=viewer)
        ents = set(plan.get("extracted_entities") or ())
        tw = {w for w in _words(text) if len(w) >= 3 and w not in _STOP}
        if not ents and len(tw) < 2:
            return []
        rows = self.store.db.execute(
            "SELECT l.*, ns.canonical_name AS source_name, nt.canonical_name AS target_name "
            "FROM mg_links l JOIN mg_nodes ns ON ns.id = l.source_id JOIN mg_nodes nt ON nt.id = l.target_id "
            "WHERE l.valid_to IS NULL AND l.status IN ('FACT','IDEA','THOUGHT') ORDER BY l.last_stated_on DESC LIMIT 300"
        ).fetchall()
        demoted = []
        now = float(self.clock())
        with self.store.lock:
            for r in rows:
                if not visible({"scope": r["scope"], "owner": r["owner"]}, viewer):
                    continue
                sn = normalize_name(r["source_name"] or "")
                tn = normalize_name(r["target_name"] or "")
                s_hit = sn in ents or (sn != "user" and bool(set(_words(sn)) & tw))
                t_hit = tn in ents or (tn != "user" and bool(set(_words(tn)) & tw))
                # Require both endpoints (or non-user target + another word overlap) to avoid collateral demotions
                if not (t_hit and (s_hit or sn == "user")):
                    continue
                if sn == "user" and tn not in ents and len(set(_words(tn)) & tw) < 1:
                    continue
                new_s = max(0.0, abs(float(r["stability_score"])) - 0.35) * _sign(float(r["stability_score"]))
                self.store.db.execute(
                    "UPDATE mg_links SET status='CONTESTED', stability_score=?, anchor_stability=?, anchor_ts=?, last_stated_on=? WHERE id=?",
                    (new_s, new_s, now, now, r["id"]),
                )
                demoted.append(r["id"])
                if len(demoted) >= limit:
                    break
            if demoted:
                self.store.db.commit()
        return demoted

    def upsert_node(self, name, kind="concept", category="GENERAL", aliases=(),
                    owner=None, scope="household", ts=None):
        """Find existing node by canonical name or alias, or create one. Merges new aliases cleanly."""
        canon = normalize_name(name)
        if not canon:
            raise ValueError("node name is required")
        now = float(self.clock() if ts is None else ts)
        scope = "personal" if scope == "personal" and owner else "household"
        node_owner = owner if scope == "personal" else None
        norm_aliases = []
        for a in (aliases or ()):
            na = normalize_name(a)
            if na and na != canon and na not in norm_aliases:
                norm_aliases.append(na)

        existing = self.find_node(canon, owner=node_owner, scope=scope, viewer=node_owner)
        if not existing:
            for a in norm_aliases:
                existing = self.find_node(a, owner=node_owner, scope=scope, viewer=node_owner)
                if existing:
                    break
        if existing:
            merged = list(existing["aliases"])
            for a in ([canon] if canon != existing["canonical_name"] else []) + norm_aliases:
                if a and a != existing["canonical_name"] and a not in merged:
                    merged.append(a)
            cat = existing["category"]
            if cat == "GENERAL" and category and category != "GENERAL":
                cat = str(category).upper()
            with self.store.lock:
                self.store.db.execute(
                    "UPDATE mg_nodes SET aliases=?, category=?, updated=? WHERE id=?",
                    (json.dumps(merged), cat, now, existing["id"]),
                )
                self.store.db.commit()
            return self.get_node(existing["id"])

        cat = str(category or "GENERAL").upper()
        with self.store.lock:
            cur = self.store.db.execute(
                "INSERT INTO mg_nodes (canonical_name, kind, category, aliases, owner, scope, created, updated) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (canon, kind or "concept", cat, json.dumps(norm_aliases), node_owner, scope, now, now),
            )
            self.store.db.commit()
            nid = cur.lastrowid
        return self.get_node(nid)

    # ---- link helpers -------------------------------------------------------------------------------------------
    def _link_dict(self, r, now=None):
        if not r:
            return None
        d = dict(r)
        d["signed"] = bool(d["signed"])
        d["dormant"] = bool(d["dormant"])
        d["context_tags"] = [t for t in (d.get("context_tags") or "").split(",") if t]
        d["distinct_sources"] = json.loads(d.get("distinct_sources") or "[]")
        d["provenance"] = json.loads(d.get("provenance") or "[]")
        d["meta"] = json.loads(d.get("meta") or "{}")
        d["stats"] = {
            "count": int(d["stat_count"] or 0),
            "mean": d["stat_mean"],
            "std_dev": round(welford_std(d["stat_count"], d["stat_m2"]), 4) if d["stat_count"] else 0.0,
            "min": d["stat_min"],
            "max": d["stat_max"],
            "unit": d["stat_unit"],
            "context_tags": d["context_tags"],
        }
        if now is not None:
            anc_s = d["anchor_stability"] if d.get("anchor_ts") else d["stability_score"]
            anc_t = d["anchor_ts"] if d.get("anchor_ts") else d["last_stated_on"]
            d["effective_stability"] = effective_stability(
                anc_s, d["decay_type"], anc_t, now, status=d["status"]
            )
        return d

    def get_link(self, link_id, now=None):
        r = self.store.db.execute("SELECT * FROM mg_links WHERE id=?", (link_id,)).fetchone()
        return self._link_dict(r, now=now)

    def _raw_link_row(self, link_id):
        r = self.store.db.execute("SELECT * FROM mg_links WHERE id=?", (link_id,)).fetchone()
        return dict(r) if r else None

    def _find_link(self, source_id, target_id, relation, ctx_key, owner, scope):
        r = self.store.db.execute(
            "SELECT * FROM mg_links WHERE source_id=? AND target_id=? AND relation=? "
            "AND context_tags=? AND COALESCE(owner,'')=? AND scope=?",
            (source_id, target_id, relation, ctx_key, owner or "", scope),
        ).fetchone()
        return dict(r) if r else None

    def _next_status_and_decay(self, mag, evidence_count, eff_rule, current_status=None, contested=False):
        """Derive status & decay_type from |S|, evidence_count, and relation rule."""
        if contested:
            return STATUS_CONTESTED, DECAY_LOGISTIC
        if eff_rule.get("decay_override") == DECAY_ZERO and mag >= FACT_THRESHOLD and evidence_count >= eff_rule["min_points"]:
            return STATUS_FACT, DECAY_ZERO
        if mag >= FACT_THRESHOLD and evidence_count >= eff_rule["min_points"]:
            return STATUS_FACT, DECAY_ZERO
        if mag >= IDEA_THRESHOLD or current_status == STATUS_FACT:
            return STATUS_IDEA, DECAY_LOGISTIC
        # Repeated sensor_fact observations (e.g. weekend sleep/steps) use gentle logistic decay so
        # weekly patterns survive Mon-Fri gaps, while single-point glitches (count == 1) still decay linearly.
        if eff_rule.get("evidence") == EVIDENCE_SENSOR and evidence_count >= 2:
            return STATUS_THOUGHT, DECAY_LOGISTIC
        return STATUS_THOUGHT, DECAY_LINEAR

    # ---- core observation, bolster, contradiction, and fan-out --------------------------------------------------
    def observe(self, source, relation, target, *,
                sign=1, certainty=1.0, evidence=None, value=None, unit=None,
                context_tags=(), category="GENERAL", source_ref="", quote="",
                ts=None, valid_from=None, owner=None, scope="household",
                confidence=1.0, loop_back=False, allow_unknown_relation=False,
                record_staging=True):
        """Record a single observation or reinforcement into the graph.

        Handles:
        - Hypothetical / sarcasm guard (certainty <= 0 -> no-op).
        - Canonical relation & negative-alias normalization (e.g. DISLIKES -> LIKES, sign=-1).
        - Distinct-source deduplication for inferred links and max_per_day caps for high-frequency sensors.
        - Signed contradiction & demotion hysteresis on same link AND EXCLUSIVE/SOFT_EXCLUSIVE siblings.
        - Direct-vs-sensor protection (sensor_fact never silently erases a direct FACT).
        - Welford online running statistics isolated by context_tags.
        - Dormant wake-up preserving historical stats & evidence_count.
        - Staging buffer logging with automatic triage flagging.
        """
        now = float(self.clock() if ts is None else ts)
        vf = min(float(valid_from), now) if valid_from is not None else now
        gamma = max(0.0, min(1.0, float(certainty)))
        scope = "personal" if scope == "personal" and owner else "household"
        link_owner = owner if scope == "personal" else None
        cat = str(category or "GENERAL").upper()

        canon_rel, eff_sign, rule = self.resolve_relation(relation, sign=sign, allow_unknown=allow_unknown_relation)
        eff = self._effective_rule(rule, evidence=evidence)
        ctx = normalize_tags(context_tags)
        ctx_k = ",".join(ctx)

        if gamma <= 0.0:
            # Hypothetical / sarcasm / question: zero mutation!
            return {"changed": False, "reason": "zero_certainty", "link": None, "contested_links": []}

        if evidence == EVIDENCE_INFERRED and not (is_name(source) and is_name(target)):
            return {"changed": False, "reason": "not_a_name", "link": None, "contested_links": []}

        src_node = self.upsert_node(source, kind="entity", category=cat, owner=link_owner, scope=scope, ts=now)
        tgt_node = self.upsert_node(target, kind="concept", category=cat, owner=link_owner, scope=scope, ts=now)
        existing = self._find_link(src_node["id"], tgt_node["id"], canon_rel, ctx_k, link_owner, scope)
        before_state = dict(existing) if existing else None

        day = iso_day(now)
        stat_unit = unit or eff["unit"]
        src_ref = str(source_ref or "").strip()
        q_text = str(quote or "").strip()[:240]

        flag_reasons = []
        if loop_back:
            flag_reasons.append("loop_back")
        if float(confidence) < TRIAGE_CONFIDENCE_FLOOR:
            flag_reasons.append("low_confidence")

        contested_siblings = []
        created_new = existing is None

        if existing is None:
            # Unsigned relation with negative sign has nothing to demote yet -> no-op.
            if not eff["signed"] and eff_sign < 0:
                return {"changed": False, "reason": "unsigned_negative_no_target", "link": None, "contested_links": []}

            init_mag = eff["init_stability"] * gamma
            # Single-point direct rules (e.g. ALLERGIC_TO, LIVES_IN, WORKS_AT) with full certainty promote immediately.
            if eff["evidence"] == EVIDENCE_DIRECT and eff["min_points"] == 1 and gamma >= 0.85:
                init_mag = 1.0 if eff["decay_override"] == DECAY_ZERO else max(init_mag, 0.90)
            init_mag = max(0.0, min(1.0, init_mag))
            status, decay_type = self._next_status_and_decay(init_mag, 1, eff)
            if status == STATUS_FACT:
                init_mag = 1.0
                flag_reasons.append("crossed_fact_threshold")
            signed_s = init_mag * (eff_sign if eff["signed"] else 1)

            sc, sm, sm2, smin, smax = (0, None, 0.0, None, None)
            if value is not None:
                sc, sm, sm2, smin, smax = welford_update(0, None, 0.0, None, None, value)

            distinct = [src_ref] if src_ref else []
            prov = [{"ts": now, "source": src_ref, "quote": q_text, "evidence": eff["evidence"], "sign": eff_sign}] if (src_ref or q_text) else []
            meta = {"last_reinforce_day": day, "day_reinforce_count": 1}

            with self.store.lock:
                cur = self.store.db.execute(
                    "INSERT INTO mg_links ("
                    "source_id, target_id, relation, category, context_tags, exclusivity, signed, evidence, "
                    "status, stability_score, anchor_stability, anchor_ts, decay_type, dormant, "
                    "stat_count, stat_mean, stat_m2, stat_min, stat_max, stat_unit, "
                    "evidence_count, distinct_sources, provenance, access_count, shown_count, last_accessed_on, "
                    "created_on, last_stated_on, valid_from, valid_to, owner, scope, meta"
                    ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (src_node["id"], tgt_node["id"], canon_rel, cat, ctx_k, eff["exclusivity"], int(eff["signed"]),
                     eff["evidence"], status, signed_s, signed_s, now, decay_type, int(abs(signed_s) <= DORMANT_THRESHOLD),
                     sc, sm, sm2, smin, smax, stat_unit,
                     1, json.dumps(distinct), json.dumps(prov), 0, 0, None,
                     now, now, vf, None, link_owner, scope, json.dumps(meta)),
                )
                link_id = cur.lastrowid
                self.store.db.execute(
                    "INSERT INTO mg_episodes (link_id, ts, day, value, unit, sign, certainty, evidence, source_ref, quote, owner, scope) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (link_id, now, day, value, stat_unit, eff_sign, gamma, eff["evidence"], src_ref, q_text, link_owner, scope),
                )
                self.store.db.commit()

            # Check EXCLUSIVE / SOFT_EXCLUSIVE competing targets when a positive link is created.
            if eff_sign > 0 and eff["exclusivity"] in (EXCLUSIVITY_EXCLUSIVE, EXCLUSIVITY_SOFT):
                contested_siblings = self._dampen_competing(
                    src_node["id"], tgt_node["id"], canon_rel, ctx_k, link_owner, scope,
                    eff["exclusivity"], gamma, now, tgt_node["canonical_name"], new_link_id=link_id,
                )
        else:
            link_id = existing["id"]
            old_status = existing["status"]
            old_anc_s = float(existing["anchor_stability"] if existing.get("anchor_ts") else existing["stability_score"])
            old_anc_t = float(existing["anchor_ts"] if existing.get("anchor_ts") else existing["last_stated_on"])
            s_cur = effective_stability(old_anc_s, existing["decay_type"], old_anc_t, now, status=old_status)
            meta = json.loads(existing["meta"] or "{}")
            distinct = json.loads(existing["distinct_sources"] or "[]")
            prov = json.loads(existing["provenance"] or "[]")
            ev_count = int(existing["evidence_count"] or 1)
            link_ev = existing["evidence"]
            was_dormant = bool(existing["dormant"]) or abs(s_cur) <= DORMANT_THRESHOLD

            # Update Welford numeric stats unconditionally on every numeric sample.
            sc, sm, sm2, smin, smax = (
                existing["stat_count"], existing["stat_mean"], existing["stat_m2"],
                existing["stat_min"], existing["stat_max"],
            )
            if value is not None:
                sc, sm, sm2, smin, smax = welford_update(sc, sm, sm2, smin, smax, value)
                stat_unit = stat_unit or existing["stat_unit"]
            else:
                stat_unit = existing["stat_unit"] or stat_unit

            # Determine whether this observation reinforces the same polarity or contradicts it.
            cur_sign = _sign(s_cur) if abs(s_cur) > 1e-9 else _sign(old_anc_s)
            same_direction = (eff_sign == cur_sign) if eff["signed"] else (eff_sign > 0)

            # Check distinct-source deduplication (for inferred links) & max_per_day rate cap.
            duplicate_source = (
                same_direction
                and eff["evidence"] == EVIDENCE_INFERRED
                and bool(src_ref)
                and src_ref in distinct
            )
            day_capped = False
            if same_direction and eff["max_per_day"] is not None:
                if meta.get("last_reinforce_day") == day and int(meta.get("day_reinforce_count") or 0) >= int(eff["max_per_day"]):
                    day_capped = True

            contested_now = False
            new_anc_s = old_anc_s
            new_anc_t = old_anc_t
            if same_direction:
                # Upgrade evidence tier if a direct statement confirms an earlier inferred/sensor hypothesis.
                if eff["evidence"] == EVIDENCE_DIRECT and link_ev != EVIDENCE_DIRECT:
                    link_ev = EVIDENCE_DIRECT
                if src_ref and src_ref not in distinct:
                    distinct = (distinct + [src_ref])[-MAX_DISTINCT_SOURCES:]
                if not duplicate_source and not day_capped:
                    ev_count += 1
                    same_day = meta.get("last_reinforce_day") == day
                    meta["day_reinforce_count"] = int(meta.get("day_reinforce_count") or 0) + 1 if same_day else 1
                    meta["last_reinforce_day"] = day
                    base_mag = abs(s_cur)
                    # Seasonal dormant wake-up: recover smoothly if it had prior history.
                    if was_dormant and ev_count >= 2:
                        base_mag = max(base_mag, 0.22)
                    step = eff["bolster_step"] * gamma
                    if eff["evidence"] == EVIDENCE_DIRECT and eff["min_points"] == 1 and gamma >= 0.85:
                        new_mag = 1.0
                    elif base_mag < IDEA_THRESHOLD:
                        new_mag = min(1.0, base_mag + step)
                    else:
                        # Diminishing-returns climb in IDEA tier toward 1.0
                        headroom = max(0.05, 1.0 - base_mag)
                        if eff["evidence"] == EVIDENCE_SENSOR:
                            new_mag = min(1.0, base_mag + max(step * 0.65, step * headroom * 1.6))
                        else:
                            new_mag = min(1.0, base_mag + max(step * 0.80, step * headroom * 2.2))
                    # Respect min_points gate: do not overshoot FACT_THRESHOLD before hitting min_points.
                    eff_for_link = self._effective_rule(rule, evidence=link_ev)
                    if ev_count < eff_for_link["min_points"]:
                        new_mag = min(new_mag, FACT_THRESHOLD - 0.02)
                    status, decay_type = self._next_status_and_decay(new_mag, ev_count, eff_for_link, current_status=old_status)
                    if status == STATUS_FACT:
                        new_mag = 1.0
                        if old_status != STATUS_FACT:
                            flag_reasons.append("crossed_fact_threshold")
                    new_s = new_mag * (eff_sign if eff["signed"] else 1)
                    new_anc_s = new_s
                    new_anc_t = now
                    dormant_flag = int(abs(new_s) <= DORMANT_THRESHOLD)
                else:
                    # Deduplicated or daily-capped: preserve stability/status/anchor, still update stats & episode.
                    new_s = s_cur
                    status = old_status
                    decay_type = existing["decay_type"]
                    dormant_flag = int(existing["dormant"])
            else:
                # Contradictory signal (opposite sign on signed link, or negative demotion on unsigned link).
                age_days = max(0.0, (now - float(existing["last_stated_on"])) / 86400.0)
                base_pen = BASE_CONTRADICTION_PENALTY
                # Protect direct FACTs from silent sensor overwrite: sensor contradiction applies gentler penalty
                # and can only contest, never silently flip sign.
                if link_ev == EVIDENCE_DIRECT and eff["evidence"] == EVIDENCE_SENSOR:
                    pen = contradiction_penalty(base_pen * 0.5, gamma, age_days, EXCLUSIVITY_EXCLUSIVE)
                    new_mag = max(0.0, abs(s_cur) - pen)
                    if old_status == STATUS_FACT and new_mag < FACT_THRESHOLD:
                        contested_now = True
                        status, decay_type = STATUS_CONTESTED, DECAY_LOGISTIC
                        flag_reasons.append("contested")
                        flag_reasons.append("crossed_fact_threshold")
                    else:
                        status = old_status
                        decay_type = existing["decay_type"]
                    new_s = new_mag * cur_sign
                    dormant_flag = int(abs(new_s) <= DORMANT_THRESHOLD)
                elif eff["signed"] and link_ev != EVIDENCE_DIRECT and eff["evidence"] == EVIDENCE_DIRECT and old_status != STATUS_FACT:
                    # A direct user statement immediately overrides a weak inferred/sensor hypothesis!
                    link_ev = EVIDENCE_DIRECT
                    ev_count = 1
                    distinct = [src_ref] if src_ref else []
                    new_mag = max(eff["init_stability"] * gamma, 0.65 * gamma)
                    eff_for_link = self._effective_rule(rule, evidence=link_ev)
                    status, decay_type = self._next_status_and_decay(new_mag, ev_count, eff_for_link)
                    new_s = new_mag * eff_sign
                    dormant_flag = int(abs(new_s) <= DORMANT_THRESHOLD)
                else:
                    pen = contradiction_penalty(base_pen, gamma, age_days, EXCLUSIVITY_EXCLUSIVE)
                    if eff["signed"]:
                        # Push signed score across 0 toward opposite sign.
                        raw_new = s_cur + eff_sign * pen
                        if old_status == STATUS_FACT and abs(raw_new) < FACT_THRESHOLD:
                            contested_now = True
                            status, decay_type = STATUS_CONTESTED, DECAY_LOGISTIC
                            flag_reasons.append("contested")
                            flag_reasons.append("crossed_fact_threshold")
                            # Keep slight residual on original side until user resolves or repeats.
                            if _sign(raw_new) != cur_sign:
                                raw_new = 0.0
                        else:
                            eff_for_link = self._effective_rule(rule, evidence=link_ev)
                            if _sign(raw_new) != cur_sign and abs(raw_new) > DORMANT_THRESHOLD:
                                ev_count = 1
                                if eff["evidence"] == EVIDENCE_DIRECT:
                                    link_ev = EVIDENCE_DIRECT
                            status, decay_type = self._next_status_and_decay(
                                abs(raw_new), ev_count, eff_for_link,
                                contested=(old_status == STATUS_CONTESTED and _sign(raw_new) == cur_sign),
                            )
                        new_s = max(-1.0, min(1.0, raw_new))
                    else:
                        new_mag = max(0.0, abs(s_cur) - pen)
                        if old_status == STATUS_FACT and new_mag < FACT_THRESHOLD:
                            contested_now = True
                            status, decay_type = STATUS_CONTESTED, DECAY_LOGISTIC
                            flag_reasons.append("contested")
                            flag_reasons.append("crossed_fact_threshold")
                        else:
                            eff_for_link = self._effective_rule(rule, evidence=link_ev)
                            status, decay_type = self._next_status_and_decay(
                                new_mag, ev_count, eff_for_link,
                                contested=(old_status == STATUS_CONTESTED),
                            )
                        new_s = new_mag
                    dormant_flag = int(abs(new_s) <= DORMANT_THRESHOLD)
                new_anc_s = new_s
                new_anc_t = now

            if src_ref or q_text:
                prov = (prov + [{"ts": now, "source": src_ref, "quote": q_text,
                                 "evidence": eff["evidence"], "sign": eff_sign}])[-MAX_PROVENANCE:]

            with self.store.lock:
                self.store.db.execute(
                    "UPDATE mg_links SET "
                    "evidence=?, status=?, stability_score=?, anchor_stability=?, anchor_ts=?, decay_type=?, dormant=?, "
                    "stat_count=?, stat_mean=?, stat_m2=?, stat_min=?, stat_max=?, stat_unit=?, "
                    "evidence_count=?, distinct_sources=?, provenance=?, last_stated_on=?, meta=? "
                    "WHERE id=?",
                    (link_ev, status, new_s, new_anc_s, new_anc_t, decay_type, dormant_flag,
                     sc, sm, sm2, smin, smax, stat_unit,
                     ev_count, json.dumps(distinct), json.dumps(prov), now, json.dumps(meta),
                     link_id),
                )
                self.store.db.execute(
                    "INSERT INTO mg_episodes (link_id, ts, day, value, unit, sign, certainty, evidence, source_ref, quote, owner, scope) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (link_id, now, day, value, stat_unit, eff_sign, gamma, eff["evidence"], src_ref, q_text, link_owner, scope),
                )
                self.store.db.commit()

            if eff_sign > 0 and eff["exclusivity"] in (EXCLUSIVITY_EXCLUSIVE, EXCLUSIVITY_SOFT) and not contested_now:
                contested_siblings = self._dampen_competing(
                    src_node["id"], tgt_node["id"], canon_rel, ctx_k, link_owner, scope,
                    eff["exclusivity"], gamma, now, tgt_node["canonical_name"], new_link_id=link_id,
                )

        if contested_siblings and "contested" not in flag_reasons:
            flag_reasons.append("contested")

        after_state = self._raw_link_row(link_id)
        staging_id = None
        if record_staging:
            patch_payload = {
                "op": "CREATE_LINK" if created_new else ("BOLSTER" if eff_sign > 0 else "DEMOTE"),
                "source": src_node["canonical_name"],
                "relation": canon_rel,
                "target": tgt_node["canonical_name"],
                "sign": eff_sign,
                "certainty": gamma,
                "evidence": eff["evidence"],
                "value": value,
                "unit": stat_unit,
                "context_tags": ctx,
            }
            staging_id = self._record_staging(
                op=patch_payload["op"], link_id=link_id, patch=patch_payload,
                before_state=before_state, after_state=after_state,
                confidence=confidence, flag_reasons=flag_reasons,
                ts=now, owner=link_owner, scope=scope,
            )

        return {
            "changed": True,
            "created": created_new,
            "link": self.get_link(link_id, now=now),
            "contested_links": contested_siblings,
            "staging_id": staging_id,
            "flagged": bool(flag_reasons),
            "flag_reasons": flag_reasons,
        }

    def _dampen_competing(self, source_id, keep_target_id, relation, ctx_key, owner, scope,
                          exclusivity, certainty, now, new_target_name, new_link_id=None):
        """Apply contradiction dampening to competing targets on EXCLUSIVE / SOFT_EXCLUSIVE relations.
        Once a superseded link drops to dormant, closes its valid_to timestamp and links superseded_by."""
        rows = self.store.db.execute(
            "SELECT * FROM mg_links WHERE source_id=? AND relation=? AND context_tags=? "
            "AND COALESCE(owner,'')=? AND scope=? AND target_id!=? AND dormant=0 AND stability_score > 0",
            (source_id, relation, ctx_key, owner or "", scope, keep_target_id),
        ).fetchall()
        contested = []
        for r in rows:
            old_status = r["status"]
            anc_s = r["anchor_stability"] if r["anchor_ts"] else r["stability_score"]
            anc_t = r["anchor_ts"] if r["anchor_ts"] else r["last_stated_on"]
            s_cur = effective_stability(anc_s, r["decay_type"], anc_t, now, status=old_status)
            age_days = max(0.0, (now - float(r["last_stated_on"])) / 86400.0)
            pen = contradiction_penalty(BASE_CONTRADICTION_PENALTY, certainty, age_days, exclusivity)
            new_s = max(0.0, s_cur - pen)
            meta = json.loads(r["meta"] or "{}")
            new_status = old_status
            new_decay = r["decay_type"]
            if old_status == STATUS_FACT and new_s < FACT_THRESHOLD:
                new_status = STATUS_CONTESTED
                new_decay = DECAY_LOGISTIC
                meta["contested_by"] = new_target_name
                meta["contested_on"] = now
            elif old_status != STATUS_FACT and new_s < IDEA_THRESHOLD:
                new_status = STATUS_THOUGHT
                new_decay = DECAY_LINEAR
            dormant = int(new_s <= DORMANT_THRESHOLD)
            valid_to = r["valid_to"]
            sup_by = r["superseded_by"]
            if dormant:
                valid_to = valid_to if valid_to is not None else now
                if new_link_id is not None:
                    sup_by = int(new_link_id)
                meta["superseded_target"] = new_target_name
            # Reset decay anchor to (new_s, now) so newly CONTESTED links decay smoothly from contest time.
            with self.store.lock:
                self.store.db.execute(
                    "UPDATE mg_links SET status=?, stability_score=?, anchor_stability=?, anchor_ts=?, "
                    "decay_type=?, dormant=?, valid_to=?, superseded_by=?, meta=? WHERE id=?",
                    (new_status, new_s, new_s, now, new_decay, dormant, valid_to, sup_by, json.dumps(meta), r["id"]),
                )
                self.store.db.commit()
            if new_status == STATUS_CONTESTED:
                contested.append(self.get_link(r["id"], now=now))
        return contested

    def record_with_hypotheses(self, source, relation, target, hypotheses=(), *,
                               category="GENERAL", context_tags=(), source_ref="", quote="",
                               ts=None, owner=None, scope="household", certainty=1.0,
                               link_attributes=True):
        """Record a direct statement AND fan out up to MAX_FAN_OUT inferred hypotheses tied to that source.

        Example: 'I like Kung Pao chicken' ->
          direct:   (user) --[LIKES]--> (kung pao chicken)
          inferred: (user) --[LIKES]--> (chinese), (spicy savory), (peanuts)
          plus optional structural edges: (kung pao chicken) --[HAS_ATTRIBUTE]--> (chinese), ...
        """
        now = float(self.clock() if ts is None else ts)
        ref = source_ref or f"{normalize_name(target)}:{iso_day(now)}"
        primary = self.observe(
            source, relation, target,
            certainty=certainty, evidence=EVIDENCE_DIRECT,
            context_tags=context_tags, category=category,
            source_ref=ref, quote=quote, ts=now, owner=owner, scope=scope,
        )
        inferred_results = []
        for h in list(hypotheses or ())[:MAX_FAN_OUT]:
            if isinstance(h, dict):
                h_rel = h.get("relation") or relation
                h_tgt = h["target"]
                h_cat = h.get("category") or category
                h_sign = h.get("sign", 1)
                h_tags = h.get("context_tags", context_tags)
            else:
                h_rel, h_tgt = h[0], h[1]
                h_cat = h[2] if len(h) > 2 else category
                h_sign = h[3] if len(h) > 3 else 1
                h_tags = context_tags
            res = self.observe(
                source, h_rel, h_tgt,
                sign=h_sign, certainty=certainty, evidence=EVIDENCE_INFERRED,
                context_tags=h_tags, category=h_cat,
                source_ref=ref, quote=quote, ts=now, owner=owner, scope=scope,
            )
            inferred_results.append(res)
            if link_attributes:
                self.observe(
                    target, "HAS_ATTRIBUTE", h_tgt,
                    certainty=certainty, evidence=EVIDENCE_INFERRED,
                    category=h_cat, source_ref=ref, ts=now,
                    owner=owner, scope=scope, record_staging=False,
                )
        return {"primary": primary, "hypotheses": inferred_results}

    # ---- patch execution & staging audit/revert -----------------------------------------------------------------
    def _record_staging(self, op, link_id, patch, before_state, after_state,
                        confidence=1.0, flag_reasons=(), ts=None, owner=None, scope="household"):
        now = float(self.clock() if ts is None else ts)
        reasons = list(dict.fromkeys(flag_reasons or ()))
        flagged = int(bool(reasons))
        with self.store.lock:
            cur = self.store.db.execute(
                "INSERT INTO mg_staging (ts, op, link_id, patch, before_state, after_state, "
                "confidence, flagged, flag_reasons, audit_status, owner, scope) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (now, op, link_id, json.dumps(patch),
                 json.dumps(before_state) if before_state is not None else None,
                 json.dumps(after_state) if after_state is not None else None,
                 float(confidence), flagged, json.dumps(reasons),
                 "pending" if flagged else "auto_ok", owner, scope),
            )
            self.store.db.commit()
            return cur.lastrowid

    def apply_patch(self, patch, *, ts=None, owner=None, scope="household", loop_back=False):
        """Execute a structured Archivist JSON patch (CREATE_NODE, CREATE_LINK, BOLSTER, DEMOTE, UPDATE)."""
        if not isinstance(patch, dict) or not patch.get("op"):
            raise ValueError("patch must be a dict with 'op'")
        op = str(patch["op"]).upper()
        now = float(self.clock() if ts is None else ts)
        conf = float(patch.get("confidence", 1.0))

        if op == "CREATE_NODE":
            node = self.upsert_node(
                patch["canonical_name"],
                kind=patch.get("kind", "concept"),
                category=patch.get("category", "GENERAL"),
                aliases=patch.get("aliases") or (),
                owner=owner, scope=scope, ts=now,
            )
            return {"op": op, "node": node}

        if op in ("CREATE_LINK", "BOLSTER", "DEMOTE"):
            val_upd = patch.get("value_update") or {}
            value = val_upd.get("observed_value", patch.get("value"))
            unit = val_upd.get("unit", patch.get("unit"))
            certainty = float(patch.get("certainty", 1.0))

            if patch.get("target_link_id") is not None:
                lnk = self.get_link(int(patch["target_link_id"]))
                if not lnk:
                    raise ValueError(f"link {patch['target_link_id']} not found")
                src = self.get_node(lnk["source_id"])["canonical_name"]
                tgt = self.get_node(lnk["target_id"])["canonical_name"]
                rel = lnk["relation"]
                ctx = patch.get("context_tags", lnk["context_tags"])
                cat = patch.get("category", lnk["category"])
                ev = patch.get("evidence", lnk["evidence"])
                sign = patch.get("sign", -1 if op == "DEMOTE" else _sign(lnk["stability_score"]))
            else:
                src = patch["source"]
                rel = patch["relation"]
                tgt = patch["target"]
                ctx = patch.get("context_tags") or ()
                cat = patch.get("category", "GENERAL")
                ev = patch.get("evidence")
                sign = patch.get("sign", -1 if op == "DEMOTE" else 1)

            return self.observe(
                src, rel, tgt,
                sign=sign, certainty=certainty, evidence=ev,
                value=value, unit=unit, context_tags=ctx, category=cat,
                source_ref=patch.get("source_ref", ""), quote=patch.get("quote", ""),
                ts=now, valid_from=patch.get("valid_from"),
                owner=owner, scope=scope, confidence=conf, loop_back=loop_back,
            )

        if op == "UPDATE":
            lid = int(patch["target_link_id"])
            before = self._raw_link_row(lid)
            if not before:
                raise ValueError(f"link {lid} not found")
            allowed = ("category", "valid_from", "valid_to", "status", "stat_unit")
            sets, vals = [], []
            for k in allowed:
                if k in patch:
                    sets.append(f"{k}=?")
                    vals.append(patch[k])
            if not sets:
                return {"op": op, "changed": False, "link": self.get_link(lid, now=now)}
            vals.append(lid)
            with self.store.lock:
                self.store.db.execute(f"UPDATE mg_links SET {', '.join(sets)} WHERE id=?", vals)
                self.store.db.commit()
            after = self._raw_link_row(lid)
            reasons = ["low_confidence"] if conf < TRIAGE_CONFIDENCE_FLOOR else []
            if patch.get("status") == STATUS_CONTESTED:
                reasons.append("contested")
            sid = self._record_staging(
                op=op, link_id=lid, patch=patch, before_state=before, after_state=after,
                confidence=conf, flag_reasons=reasons, ts=now, owner=before["owner"], scope=before["scope"],
            )
            return {"op": op, "changed": True, "link": self.get_link(lid, now=now), "staging_id": sid}

        raise ValueError(f"unsupported patch op: {op!r}")

    def flagged_staging(self, limit=50):
        rows = self.store.db.execute(
            "SELECT * FROM mg_staging WHERE flagged=1 AND audit_status='pending' ORDER BY ts ASC LIMIT ?",
            (int(limit),),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["patch"] = json.loads(d["patch"] or "{}")
            d["flag_reasons"] = json.loads(d["flag_reasons"] or "[]")
            d["before_state"] = json.loads(d["before_state"]) if d["before_state"] else None
            d["after_state"] = json.loads(d["after_state"]) if d["after_state"] else None
            out.append(d)
        return out

    def revert_staging(self, staging_id):
        """Deterministically revert a staging entry back to its recorded before_state (or delete if newly created)."""
        r = self.store.db.execute("SELECT * FROM mg_staging WHERE id=?", (int(staging_id),)).fetchone()
        if not r:
            raise ValueError(f"staging {staging_id} not found")
        link_id = r["link_id"]
        before = json.loads(r["before_state"]) if r["before_state"] else None
        with self.store.lock:
            if before is None and link_id is not None:
                self.store.db.execute("DELETE FROM mg_episodes WHERE link_id=?", (link_id,))
                self.store.db.execute("DELETE FROM mg_links WHERE id=?", (link_id,))
            elif before is not None and link_id is not None:
                cols = [k for k in before.keys() if k != "id"]
                sets = ", ".join(f"{k}=?" for k in cols)
                self.store.db.execute(f"UPDATE mg_links SET {sets} WHERE id=?", [before[k] for k in cols] + [link_id])
            self.store.db.execute("UPDATE mg_staging SET audit_status='reverted' WHERE id=?", (int(staging_id),))
            self.store.db.commit()
        return {"reverted": True, "staging_id": int(staging_id), "link_id": link_id}

    # ---- passive decay sweep (dormant, never deletes) -----------------------------------------------------------
    def decay_sweep(self, now=None):
        """Materialize passive decay across all active non-ZERO links (idempotent via anchor_stability/anchor_ts).
        Links dropping to |S| <= DORMANT_THRESHOLD become dormant (never deleted)."""
        t = float(self.clock() if now is None else now)
        rows = self.store.db.execute(
            "SELECT id, status, stability_score, anchor_stability, anchor_ts, decay_type, last_stated_on "
            "FROM mg_links WHERE dormant=0 AND decay_type!='ZERO'"
        ).fetchall()
        went_dormant = 0
        demoted = 0
        with self.store.lock:
            for r in rows:
                anc_s = r["anchor_stability"] if r["anchor_ts"] else r["stability_score"]
                anc_t = r["anchor_ts"] if r["anchor_ts"] else r["last_stated_on"]
                s_eff = effective_stability(anc_s, r["decay_type"], anc_t, t, status=r["status"])
                mag = abs(s_eff)
                if mag <= DORMANT_THRESHOLD:
                    self.store.db.execute(
                        "UPDATE mg_links SET stability_score=?, dormant=1 WHERE id=?",
                        (s_eff, r["id"]),
                    )
                    went_dormant += 1
                elif r["status"] == STATUS_IDEA and mag < IDEA_THRESHOLD:
                    # Transitioning from LOGISTIC to LINEAR re-anchors cleanly at (s_eff, t).
                    self.store.db.execute(
                        "UPDATE mg_links SET stability_score=?, anchor_stability=?, anchor_ts=?, "
                        "status=?, decay_type=? WHERE id=?",
                        (s_eff, s_eff, t, STATUS_THOUGHT, DECAY_LINEAR, r["id"]),
                    )
                    demoted += 1
                else:
                    self.store.db.execute("UPDATE mg_links SET stability_score=? WHERE id=?", (s_eff, r["id"]))
            self.store.db.commit()
        return {"checked": len(rows), "went_dormant": went_dormant, "demoted_to_thought": demoted}

    # ---- compaction-first storage cap manager -------------------------------------------------------------------
    def compact_episodes(self, *, keep_recent_per_link=5, target_delete=None, min_age_days=0.0, now=None):
        """Roll old raw episodic rows into monthly aggregate rollups stored in link.meta['rollups'],
        then remove the compacted raw rows. Prioritizes sensor_fact -> inferred -> direct."""
        t = float(self.clock() if now is None else now)
        cutoff = t - max(0.0, float(min_age_days)) * 86400.0
        # Order candidate links: sensor_fact first, then inferred, then direct.
        order_case = "CASE evidence WHEN 'sensor_fact' THEN 0 WHEN 'inferred' THEN 1 ELSE 2 END"
        links = self.store.db.execute(
            f"SELECT id, meta, stat_unit FROM mg_links ORDER BY {order_case}, id"
        ).fetchall()

        compacted_total = 0
        links_compacted = 0
        for lnk in links:
            if target_delete is not None and compacted_total >= target_delete:
                break
            eps = self.store.db.execute(
                "SELECT * FROM mg_episodes WHERE link_id=? AND compacted=0 ORDER BY ts ASC",
                (lnk["id"],),
            ).fetchall()
            if len(eps) <= keep_recent_per_link:
                continue
            eligible = [e for e in eps[:-keep_recent_per_link] if e["ts"] <= cutoff]
            if not eligible:
                continue
            if target_delete is not None:
                need = target_delete - compacted_total
                eligible = eligible[:need]

            meta = json.loads(lnk["meta"] or "{}")
            rollups = dict(meta.get("rollups") or {})
            for e in eligible:
                period = iso_month(e["ts"])
                b = dict(rollups.get(period) or {
                    "count": 0, "num_count": 0, "mean": None, "m2": 0.0,
                    "min": None, "max": None, "unit": e["unit"] or lnk["stat_unit"],
                })
                b["count"] = int(b["count"]) + 1
                if e["value"] is not None:
                    nc, nm, nm2, nmin, nmax = welford_update(
                        b["num_count"], b["mean"], b["m2"], b["min"], b["max"], e["value"]
                    )
                    b.update({"num_count": nc, "mean": round(nm, 4), "m2": round(nm2, 6),
                              "std_dev": round(welford_std(nc, nm2), 4), "min": nmin, "max": nmax})
                rollups[period] = b
            meta["rollups"] = rollups
            ids = [e["id"] for e in eligible]
            qmarks = ",".join("?" for _ in ids)
            with self.store.lock:
                self.store.db.execute("UPDATE mg_links SET meta=? WHERE id=?", (json.dumps(meta), lnk["id"]))
                self.store.db.execute(f"DELETE FROM mg_episodes WHERE id IN ({qmarks})", ids)
                self.store.db.commit()
            compacted_total += len(ids)
            links_compacted += 1

        return {"compacted_episodes": compacted_total, "links_compacted": links_compacted}

    def enforce_storage_cap(self, *, max_episodes=5000, max_links=2000, keep_recent_per_link=5, now=None):
        """Tiered storage-pressure cleanup (only acts when over cap):
        1. Compact raw episodes into parent link rollups first (sensor_fact -> inferred -> direct).
        2. Only if total links still exceed max_links, evict lowest-value DORMANT non-FACT links,
           ranked by evidence tier, shown_count, access_count, recency, and |stability_score|.
        Confirmed FACTs, CONTESTED links, and active non-dormant links are never evicted."""
        t = float(self.clock() if now is None else now)
        ep_count = self.store.db.execute("SELECT COUNT(*) FROM mg_episodes WHERE compacted=0").fetchone()[0]
        link_count = self.store.db.execute("SELECT COUNT(*) FROM mg_links").fetchone()[0]

        compacted = {"compacted_episodes": 0, "links_compacted": 0}
        if ep_count > max_episodes:
            compacted = self.compact_episodes(
                keep_recent_per_link=keep_recent_per_link,
                target_delete=ep_count - max_episodes,
                now=t,
            )

        evicted_ids = []
        if link_count > max_links:
            # First ensure decay is up to date so dormant items are accurately identified.
            self.decay_sweep(now=t)
            need = link_count - max_links
            # Only dormant non-FACT, non-CONTESTED links are ever eligible for eviction.
            candidates = self.store.db.execute(
                "SELECT * FROM mg_links WHERE dormant=1 AND status NOT IN ('FACT', 'CONTESTED')"
            ).fetchall()

            def _retention_score(r):
                tier_w = EVIDENCE_TIERS.get(r["evidence"], EVIDENCE_TIERS[EVIDENCE_INFERRED])["evict_weight"]
                shown = int(r["shown_count"] or 0)
                accessed = int(r["access_count"] or 0)
                last_use = float(r["last_accessed_on"] or r["last_stated_on"] or 0.0)
                age_days = max(0.0, (t - last_use) / 86400.0)
                recency = 1.0 / (1.0 + age_days / 30.0)
                return (
                    shown * 5.0
                    + accessed * 1.5
                    + tier_w * 2.0
                    + abs(float(r["stability_score"])) * 2.0
                    + recency
                )

            ranked = sorted(candidates, key=_retention_score)
            to_evict = ranked[:need]
            if to_evict:
                evicted_ids = [r["id"] for r in to_evict]
                qmarks = ",".join("?" for _ in evicted_ids)
                with self.store.lock:
                    self.store.db.execute(f"DELETE FROM mg_episodes WHERE link_id IN ({qmarks})", evicted_ids)
                    self.store.db.execute(f"DELETE FROM mg_links WHERE id IN ({qmarks})", evicted_ids)
                    self.store.db.commit()

        protected_facts = self.store.db.execute("SELECT COUNT(*) FROM mg_links WHERE status='FACT'").fetchone()[0]
        return {
            "compacted_episodes": compacted["compacted_episodes"],
            "links_compacted": compacted["links_compacted"],
            "evicted_links": len(evicted_ids),
            "evicted_ids": evicted_ids,
            "protected_facts": protected_facts,
            "remaining_episodes": self.store.db.execute("SELECT COUNT(*) FROM mg_episodes").fetchone()[0],
            "remaining_links": self.store.db.execute("SELECT COUNT(*) FROM mg_links").fetchone()[0],
        }

    # ---- deterministic retrieval, usage tracking, and prompt formatting -----------------------------------------
    def query(self, *, categories=None, entities=None, relations=None, context_tags=None,
              viewer=None, include_dormant=False, min_idea_stability=IDEA_THRESHOLD,
              limit=10, now=None, record_access=True):
        """Deterministic graph pull (Speed 1 / Speed 2 loop-back).
        Pulls active FACT and CONTESTED links plus IDEA links with |S_eff| >= min_idea_stability.
        Excludes dormant links by default; include_dormant=True enables deep/loop-back recall."""
        t = float(self.clock() if now is None else now)
        cats = {str(c).upper() for c in (categories or ()) if c}
        rels = set()
        for r in (relations or ()):
            try:
                canon, _, _ = self.resolve_relation(r, allow_unknown=True)
                rels.add(canon)
            except ValueError:
                pass
        req_tags = set(normalize_tags(context_tags))
        ent_ids = set()
        for e in (entities or ()):
            n = self.find_node(e, viewer=viewer)
            if n:
                ent_ids.add(n["id"])
        if entities and not ent_ids:
            return []

        sql = "SELECT * FROM mg_links"
        if not include_dormant:
            sql += " WHERE dormant=0"
        rows = self.store.db.execute(sql).fetchall()

        node_cache = {}
        def _n(nid):
            if nid not in node_cache:
                node_cache[nid] = self.get_node(nid)
            return node_cache[nid]

        hits = []
        for r in rows:
            if not visible({"scope": r["scope"], "owner": r["owner"]}, viewer):
                continue
            if cats and r["category"] not in cats:
                continue
            if rels and r["relation"] not in rels:
                continue
            if ent_ids and r["source_id"] not in ent_ids and r["target_id"] not in ent_ids:
                continue
            l_tags = set(t for t in (r["context_tags"] or "").split(",") if t)
            if req_tags and not (req_tags <= l_tags):
                continue

            anc_s = r["anchor_stability"] if r["anchor_ts"] else r["stability_score"]
            anc_t = r["anchor_ts"] if r["anchor_ts"] else r["last_stated_on"]
            s_eff = effective_stability(anc_s, r["decay_type"], anc_t, t, status=r["status"])
            mag = abs(s_eff)
            is_ended = r["valid_to"] is not None and float(r["valid_to"]) <= t
            is_dormant = bool(r["dormant"]) or is_ended or (r["status"] != STATUS_FACT and mag <= DORMANT_THRESHOLD)
            if is_dormant and not include_dormant:
                continue
            if not include_dormant:
                if r["status"] not in (STATUS_FACT, STATUS_CONTESTED) and mag < float(min_idea_stability):
                    continue

            d = self._link_dict(r, now=t)
            d["source_name"] = (_n(r["source_id"]) or {}).get("canonical_name", "")
            d["target_name"] = (_n(r["target_id"]) or {}).get("canonical_name", "")
            hits.append(d)

        # Rank: CONTESTED first (needs clarification), then FACT, then IDEA/THOUGHT by |S_eff| + shown_count.
        prio = {STATUS_CONTESTED: 3, STATUS_FACT: 2, STATUS_IDEA: 1, STATUS_THOUGHT: 0}
        hits.sort(
            key=lambda d: (
                0 if d["dormant"] else 1,
                prio.get(d["status"], 0),
                abs(d["effective_stability"]),
                d["shown_count"],
                d["last_stated_on"],
            ),
            reverse=True,
        )
        hits = hits[:int(limit)]

        if record_access and hits:
            ids = [h["id"] for h in hits]
            qmarks = ",".join("?" for _ in ids)
            with self.store.lock:
                self.store.db.execute(
                    f"UPDATE mg_links SET access_count = access_count + 1, last_accessed_on=? WHERE id IN ({qmarks})",
                    [t] + ids,
                )
                self.store.db.commit()
            for h in hits:
                h["access_count"] = int(h["access_count"]) + 1
                h["last_accessed_on"] = t
        return hits

    def mark_shown(self, link_ids, now=None):
        """Record that specific links were actually surfaced in an answer (boosts storage retention)."""
        ids = [int(i) for i in (link_ids or ()) if i is not None]
        if not ids:
            return 0
        t = float(self.clock() if now is None else now)
        qmarks = ",".join("?" for _ in ids)
        with self.store.lock:
            self.store.db.execute(
                f"UPDATE mg_links SET shown_count = shown_count + 1, last_accessed_on=? WHERE id IN ({qmarks})",
                [t] + ids,
            )
            self.store.db.commit()
        return len(ids)

    def format_context(self, links):
        """Compact, minimal-token symbolic rendering for Speed 2 system prompts."""
        if not links:
            return ""
        reg = self.rules()
        lines = []
        for lnk in links:
            s_val = lnk.get("effective_stability", lnk["stability_score"])
            rel = lnk["relation"]
            if lnk.get("signed") and s_val < 0:
                neg = (reg.get(rel) or {}).get("negative_label")
                rel = neg or f"NOT_{rel}"
            parts = [rel, lnk["status"]]
            if lnk["status"] != STATUS_FACT:
                parts.append(f"S:{abs(s_val):.2f}")
            parts.append(lnk["evidence"])
            if lnk["evidence"] == EVIDENCE_INFERRED and lnk.get("distinct_sources"):
                parts[-1] += f" ({len(lnk['distinct_sources'])} sources)"
            st = lnk.get("stats") or {}
            if st.get("count") and st.get("mean") is not None:
                u = f" {st['unit']}" if st.get("unit") else ""
                parts.append(f"mean:{st['mean']:.1f}{u}, sd:{st['std_dev']:.1f}, n:{st['count']}")
            if lnk.get("context_tags"):
                parts.append("context:" + ",".join(lnk["context_tags"]))
            if lnk.get("valid_to") is not None:
                parts.append(f"ended:{iso_day(lnk['valid_to'])}")
            elif lnk.get("dormant"):
                parts.append("dormant")
            src = lnk.get("source_name") or (self.get_node(lnk["source_id"]) or {}).get("canonical_name", "?")
            tgt = lnk.get("target_name") or (self.get_node(lnk["target_id"]) or {}).get("canonical_name", "?")
            tail = ""
            if lnk["status"] == STATUS_CONTESTED:
                prev = (lnk.get("meta") or {}).get("contested_by")
                tail = f" [CONTESTED{f' vs {prev}' if prev else ''} — verify with user]"
            lines.append(f"({src}) --[{' | '.join(parts)}]--> ({tgt}){tail}")
        return "\n".join(lines)

    # ---- Speed 1 Librarian routing, 1-hop retrieval, and Speed 2 capped loop-back -------------------------------
    def _parse_json_obj(self, text):
        if not text:
            return None
        s = str(text).strip()
        m = re.search(r"\{.*\}", s, re.S)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except ValueError:
            return None

    def _node_index(self):
        """Cached parsed node names/aliases and first-word inverted index, auto-refreshed when mg_nodes changes."""
        stamp = tuple(self.store.db.execute(
            "SELECT COUNT(*), MAX(id), MAX(updated) FROM mg_nodes"
        ).fetchone())
        cached = getattr(self, "_node_idx_cache", None)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        rows = self.store.db.execute("SELECT id, canonical_name, aliases, owner, scope FROM mg_nodes").fetchall()
        by_word = {}
        nodes = []
        for r in rows:
            canon = r["canonical_name"]
            owner, scope = r["owner"], r["scope"]
            aliases = json.loads(r["aliases"] or "[]")
            names = [canon] + list(aliases)
            toks = set(re.findall(r"[a-z0-9]{3,}", canon))
            for al in aliases:
                toks.update(re.findall(r"[a-z0-9]{3,}", al))
            nodes.append((canon, owner, scope, toks))
            for nm in names:
                if not nm or nm == "user" or len(nm) < 3:
                    continue
                first = nm.split(" ", 1)[0]
                by_word.setdefault(first, []).append((canon, owner, scope, f" {nm} ", len(nm)))
        data = (by_word, nodes)
        self._node_idx_cache = (stamp, data)
        return data

    def route_deterministic(self, question, viewer=None):
        """Sub-5ms deterministic Speed 1 router: extracts categories, known node names/aliases,
        coarse context_tags, and temporal_scope without any LLM call or VRAM swap."""
        q = str(question or "")
        q_norm = " " + re.sub(r"[^a-z0-9]+", " ", q.lower()).strip() + " "

        cats = [cat for cat, rx in CATEGORY_PATTERNS.items() if rx.search(q)]
        ctx_tags = [tag for tag, rx in CONTEXT_TAG_PATTERNS if rx.search(q)][:MAX_CONTEXT_TAGS]
        temporal = "HISTORICAL" if HISTORICAL_Q.search(q) else "CURRENT_STATE"

        # Match visible known nodes (canonical_name or alias, len >= 3, excluding generic "user").
        by_word, _ = self._node_index()
        best_by_canon = {}
        for w in set(q_norm.split()):
            for canon, owner, scope, padded, nlen in by_word.get(w, ()):
                if nlen <= best_by_canon.get(canon, 0):
                    continue
                if padded in q_norm and visible({"scope": scope, "owner": owner}, viewer):
                    best_by_canon[canon] = nlen
        matched = sorted(((nlen, canon) for canon, nlen in best_by_canon.items()), key=lambda x: (-x[0], x[1]))
        entities = [name for _, name in matched[:6]]

        return {
            "target_categories": cats[:4],
            "extracted_entities": entities,
            "context_tags": normalize_tags(ctx_tags),
            "temporal_scope": temporal,
            "source": "deterministic",
        }

    async def route_with_model(self, question, model, store=None, viewer=None, timeout=4.0):
        """Optional small-LLM Speed 1 Librarian router (option librarian_model).
        Masks secrets for cloud models, merges LLM routing with deterministic node matches,
        and falls back cleanly to route_deterministic() on timeout or bad JSON."""
        base = self.route_deterministic(question, viewer=viewer)
        if not model or not question:
            return base
        from . import privacy as sec
        q_send = sec.mask_all(question) if sec.is_cloud(model) else question     # picking a shelf needs no values
        from .models import chat_json
        lib_schema = {
            "type": "object",
            "properties": {
                "target_categories": {"type": "array", "items": {"type": "string", "enum": list(CATEGORIES)}},
                "extracted_entities": {"type": "array", "items": {"type": "string"}},
                "context_tags": {"type": "array", "items": {"type": "string"}},
                "temporal_scope": {"type": "string", "enum": ["CURRENT_STATE", "HISTORICAL"]},
            },
            "required": ["target_categories", "extracted_entities"],
        }
        try:
            r = await asyncio.wait_for(
                chat_json(model, LIBRARIAN_SYSTEM, [{"role": "user", "content": q_send}],
                          schema=lib_schema, max_tokens=120, temperature=0),
                timeout,
            )
            plan = self._parse_json_obj(r.get("text") if isinstance(r, dict) else str(r))
        except Exception:  # noqa: BLE001 - deterministic fallback always keeps answers working
            return base
        if not plan:
            return base

        valid_cats = set(CATEGORIES)
        cats = list(base["target_categories"])
        for c in (plan.get("target_categories") or ()):
            cu = str(c or "").strip().upper()
            if cu in valid_cats and cu not in cats:
                cats.append(cu)
        ents = list(base["extracted_entities"])
        for e in (plan.get("extracted_entities") or ()):
            ne = normalize_name(e)
            if ne and ne != "user" and ne not in ents:
                ents.append(ne)
        tags = normalize_tags(list(base["context_tags"]) + list(plan.get("context_tags") or ()))
        temp = str(plan.get("temporal_scope") or "").upper()
        if temp not in ("CURRENT_STATE", "HISTORICAL"):
            temp = base["temporal_scope"]
        return {
            "target_categories": cats[:5],
            "extracted_entities": ents[:8],
            "context_tags": tags,
            "temporal_scope": temp,
            "source": "librarian_model",
        }

    _EXPAND_RELATIONS = (
        "HAS_ATTRIBUTE", "PART_OF", "REQUIRES", "AFFECTS", "CORRELATES_WITH",
        "RELATED_TO", "AT", "DURING", "SAME_AS", "DERIVED_FROM",
    )

    def _one_hop_links(self, seed_node_ids, viewer=None, include_dormant=False, now=None, limit=8,
                       hops=1, min_idea_stability=IDEA_THRESHOLD):
        """Follow 1-hop (or 2-hop when associative) structural, causal, and associative edges from seed entities
        (HAS_ATTRIBUTE, PART_OF, REQUIRES, AFFECTS, CORRELATES_WITH, RELATED_TO, AT, DURING, SAME_AS, DERIVED_FROM)
        to surface preferences, safety constraints, dependencies, and cross-domain bridges."""
        if not seed_node_ids:
            return []
        t = float(self.clock() if now is None else now)
        rel_marks = ",".join("?" for _ in self._EXPAND_RELATIONS)
        frontier = set(seed_node_ids)
        seen_ids = set(seed_node_ids)
        neighbor_names = []
        dormant_clause = "" if include_dormant else " AND (dormant=0 OR relation='HAS_ATTRIBUTE')"
        for _ in range(max(1, int(hops))):
            if not frontier:
                break
            f_list = list(frontier)
            qmarks = ",".join("?" for _ in f_list)
            rows = self.store.db.execute(
                f"SELECT * FROM mg_links WHERE (source_id IN ({qmarks}) OR target_id IN ({qmarks})) "
                f"AND relation IN ({rel_marks}){dormant_clause}",
                f_list + f_list + list(self._EXPAND_RELATIONS),
            ).fetchall()
            nxt = set()
            for r in rows:
                if not visible({"scope": r["scope"], "owner": r["owner"]}, viewer):
                    continue
                if not include_dormant and r["valid_to"] is not None and float(r["valid_to"]) <= t:
                    continue
                other_id = r["target_id"] if r["source_id"] in frontier else r["source_id"]
                if other_id not in seen_ids:
                    seen_ids.add(other_id)
                    n = self.get_node(other_id)
                    if n and n["canonical_name"] != "user":
                        neighbor_names.append(n["canonical_name"])
                        nxt.add(other_id)
            frontier = nxt
            if len(neighbor_names) >= 16:
                break
        if not neighbor_names:
            return []
        found = self.query(
            entities=neighbor_names[:12], viewer=viewer,
            include_dormant=include_dormant, min_idea_stability=min_idea_stability,
            limit=limit, now=t, record_access=False,
        )
        # Skip redundant HAS_ATTRIBUTE edges in the output; surface actionable preferences, allergies, causes & links.
        return [lnk for lnk in found if lnk["relation"] != "HAS_ATTRIBUTE"]

    def retrieve(self, question, *, viewer=None, limit=8, now=None, plan=None,
                 include_dormant=None, record_access=True, associative=False, extra_entities=None):
        """Speed 1 deterministic graph pull with multi-relation expansion and strict token-budget capping.
        When `associative=True`, expands up to 2 hops and surfaces tentative IDEA/THOUGHT associative links.
        `extra_entities` bridges note-extracted entities into the graph.
        Returns {'links': [...], 'plan': {...}, 'context': str}."""
        t = float(self.clock() if now is None else now)
        plan = plan or self.route_deterministic(question, viewer=viewer)
        cats = list(plan.get("target_categories") or ())
        ents = list(plan.get("extracted_entities") or ())
        for e in (extra_entities or ()):
            ne = normalize_name(e)
            if ne and ne != "user" and ne not in ents:
                ents.append(ne)
        ctx_tags = list(plan.get("context_tags") or ())
        deep = (plan.get("temporal_scope") == "HISTORICAL") if include_dormant is None else bool(include_dormant)
        min_stab = DORMANT_THRESHOLD if associative else IDEA_THRESHOLD

        if not cats and not ents:
            return {"links": [], "plan": plan, "context": ""}

        collected = {}
        tiers = {}  # link_id -> precision tier (3 = entity direct, 2 = 1-2 hop expansion, 1 = category)

        # 1. Direct entity hits (highest precision)
        if ents:
            ent_hits = self.query(
                entities=ents, context_tags=ctx_tags or None, viewer=viewer,
                include_dormant=deep, min_idea_stability=min_stab, limit=limit, now=t, record_access=False,
            )
            if not ent_hits and ctx_tags:
                ent_hits = self.query(
                    entities=ents, viewer=viewer, include_dormant=deep,
                    min_idea_stability=min_stab, limit=limit, now=t, record_access=False,
                )
            for h in ent_hits:
                if h["relation"] == "HAS_ATTRIBUTE":
                    continue
                collected[h["id"]] = h
                tiers[h["id"]] = 3

            # 2. Multi-relation neighbor expansion (1-hop default; 2-hop when associative)
            seed_ids = []
            for e in ents:
                n = self.find_node(e, viewer=viewer)
                if n and n["canonical_name"] != "user":
                    seed_ids.append(n["id"])
            for h in self._one_hop_links(seed_ids, viewer=viewer, include_dormant=deep, now=t, limit=limit,
                                         hops=2 if associative else 1, min_idea_stability=min_stab):
                collected.setdefault(h["id"], h)
                tiers[h["id"]] = max(tiers.get(h["id"], 0), 2)

        # 3. Category hits (respecting context_tags when present, falling back to untagged if empty)
        if cats:
            cat_hits = self.query(
                categories=cats, context_tags=ctx_tags or None, viewer=viewer,
                include_dormant=deep, min_idea_stability=min_stab, limit=limit, now=t, record_access=False,
            )
            if not cat_hits and ctx_tags:
                cat_hits = self.query(
                    categories=cats, viewer=viewer, include_dormant=deep,
                    min_idea_stability=min_stab, limit=limit, now=t, record_access=False,
                )
            for h in cat_hits:
                if h["relation"] == "HAS_ATTRIBUTE":
                    continue
                collected.setdefault(h["id"], h)
                tiers[h["id"]] = max(tiers.get(h["id"], 0), 1)

        if not collected:
            return {"links": [], "plan": plan, "context": ""}

        prio = {STATUS_CONTESTED: 3, STATUS_FACT: 2, STATUS_IDEA: 1, STATUS_THOUGHT: 0}
        ranked = sorted(
            collected.values(),
            key=lambda d: (
                1 if d["status"] == STATUS_CONTESTED else 0,
                tiers.get(d["id"], 0),
                0 if d["dormant"] else 1,
                prio.get(d["status"], 0),
                abs(d.get("effective_stability", d["stability_score"])),
                d["shown_count"],
                d["last_stated_on"],
            ),
            reverse=True,
        )[:int(limit)]

        if record_access and ranked:
            ids = [h["id"] for h in ranked]
            qmarks = ",".join("?" for _ in ids)
            with self.store.lock:
                self.store.db.execute(
                    f"UPDATE mg_links SET access_count = access_count + 1, last_accessed_on=? WHERE id IN ({qmarks})",
                    [t] + ids,
                )
                self.store.db.commit()
            for h in ranked:
                h["access_count"] = int(h["access_count"]) + 1
                h["last_accessed_on"] = t

        return {"links": ranked, "plan": plan, "context": self.format_context(ranked)}

    def _seed_nodes_for_topic(self, topic, viewer=None):
        """Resolve visible graph node IDs matching a free-text topic (exact name/alias + fuzzy token overlap)."""
        plan = self.route_deterministic(topic, viewer=viewer)
        ents = list(plan.get("extracted_entities") or ())
        toks = {w for w in re.findall(r"[a-z0-9]{3,}", str(topic or "").lower()) if w not in LOOP_BACK_STOP}
        if toks:
            _, nodes = self._node_index()
            for canon, owner, scope, words_in_node in nodes:
                if canon == "user" or not (toks & words_in_node):
                    continue
                if visible({"scope": scope, "owner": owner}, viewer) and canon not in ents:
                    ents.append(canon)
        out = []
        for e in ents[:8]:
            n = self.find_node(e, viewer=viewer)
            if n and n["canonical_name"] != "user" and n["id"] not in out:
                out.append(n["id"])
        return out, plan

    def find_connections(self, topic_a, topic_b=None, *, viewer=None, limit=8, max_hops=3, now=None):
        """Explore associative connections for one topic (2-hop neighborhood) or find shortest multi-hop paths
        bridging two topics across all visible MemGraph edges (excluding trivial 'user' hub hops)."""
        t = float(self.clock() if now is None else now)
        if not topic_b:
            seeds, plan = self._seed_nodes_for_topic(topic_a, viewer=viewer)
            ent_names = [self.get_node(nid)["canonical_name"] for nid in seeds if self.get_node(nid)]
            res = self.retrieve(topic_a, viewer=viewer, limit=limit, now=t, plan=plan,
                                associative=True, extra_entities=ent_names, record_access=False)
            return {"links": res["links"], "paths": [], "context": res["context"]}

        seeds_a, plan_a = self._seed_nodes_for_topic(topic_a, viewer=viewer)
        seeds_b, plan_b = self._seed_nodes_for_topic(topic_b, viewer=viewer)
        if not seeds_a or not seeds_b:
            # Fall back to combining associative retrieval for whichever side exists
            a_res = self.retrieve(topic_a, viewer=viewer, limit=max(2, limit // 2), now=t, plan=plan_a,
                                  associative=True, record_access=False)
            b_res = self.retrieve(topic_b, viewer=viewer, limit=max(2, limit // 2), now=t, plan=plan_b,
                                  associative=True, record_access=False)
            merged = list({x["id"]: x for x in (a_res["links"] + b_res["links"])}.values())[:limit]
            return {"links": merged, "paths": [], "context": self.format_context(merged)}

        # Build visible active adjacency map (skip generic 'user' node as intermediate bridge)
        rows = self.store.db.execute("SELECT * FROM mg_links WHERE dormant=0").fetchall()
        node_names = {}
        def _name(nid):
            if nid not in node_names:
                n = self.get_node(nid)
                node_names[nid] = n["canonical_name"] if n else ""
            return node_names[nid]

        adj = {}
        for r in rows:
            if not visible({"scope": r["scope"], "owner": r["owner"]}, viewer):
                continue
            d = self._link_dict(r, now=t)
            if d["status"] != STATUS_FACT and abs(d["effective_stability"]) <= DORMANT_THRESHOLD:
                continue
            d["source_name"] = _name(r["source_id"])
            d["target_name"] = _name(r["target_id"])
            adj.setdefault(r["source_id"], []).append((r["target_id"], d, "fwd"))
            adj.setdefault(r["target_id"], []).append((r["source_id"], d, "rev"))

        # BFS up to max_hops from seeds_a to seeds_b
        target_set = set(seeds_b)
        paths = []
        path_links = {}
        queue = [(sa, [sa], []) for sa in seeds_a]
        visited_best = {sa: 0 for sa in seeds_a}
        while queue and len(paths) < 4:
            cur, npath, epath = queue.pop(0)
            if len(epath) >= max_hops:
                continue
            for nxt, lnk, direction in adj.get(cur, ()):
                if nxt in npath:
                    continue
                # Avoid hopping through generic 'user' hub unless it's a direct target
                if _name(nxt) == "user" and nxt not in target_set:
                    continue
                new_npath = npath + [nxt]
                new_epath = epath + [(lnk, direction)]
                if nxt in target_set:
                    segs = []
                    for i, (el, dir_) in enumerate(new_epath):
                        a_nm, b_nm = _name(new_npath[i]), _name(new_npath[i + 1])
                        rel_lbl = self._display_relation(el)
                        segs.append(f"({a_nm}) --[{rel_lbl}]--> ({b_nm})" if dir_ == "fwd"
                                    else f"({a_nm}) <--[{rel_lbl}]-- ({b_nm})")
                        path_links[el["id"]] = el
                    paths.append(" ; ".join(segs))
                    if len(paths) >= 4:
                        break
                elif len(new_epath) < max_hops and visited_best.get(nxt, 99) >= len(new_epath):
                    visited_best[nxt] = len(new_epath)
                    queue.append((nxt, new_npath, new_epath))

        # Combine path links + direct context from both sides
        links_out = list(path_links.values())
        if len(links_out) < limit:
            seen_ids = {x["id"] for x in links_out}
            for topic, seeds, pln in ((topic_a, seeds_a, plan_a), (topic_b, seeds_b, plan_b)):
                ent_names = [_name(nid) for nid in seeds if _name(nid)]
                side = self.retrieve(topic, viewer=viewer, limit=limit, now=t, plan=pln,
                                     associative=True, extra_entities=ent_names, record_access=False)
                for lnk in side["links"]:
                    if lnk["id"] not in seen_ids and len(links_out) < limit:
                        links_out.append(lnk)
                        seen_ids.add(lnk["id"])
        ctx_parts = []
        if paths:
            ctx_parts.append("GRAPH CONNECTION PATHS:\n" + "\n".join(f"- {p}" for p in paths))
        fmt = self.format_context(links_out)
        if fmt:
            ctx_parts.append(fmt)
        return {"links": links_out, "paths": paths, "context": "\n".join(ctx_parts)}

    _COOCCUR_SKIP_SOURCES = frozenset({"home", "automations", "calendar", "ticktick", "habits", "tidy", "evening", "lme-skip"})

    def _on_note_saved(self, item_id, title, text, kind, source, meta, ts):
        """Lightweight post-remember listener: when a non-sensitive note mentions >=2 known MemGraph concepts,
        record tentative RELATED_TO co-occurrence links with zero LLM cost."""
        if kind in ("procedure", "thing") or source in self._COOCCUR_SKIP_SOURCES or str(source or "").startswith("pack:"):
            return 0
        m = meta or {}
        if m.get("sensitive") or m.get("secret") or m.get("held"):
            return 0
        scope = m.get("scope") or "household"
        owner = m.get("owner") if scope == "personal" else None
        return self.link_note_cooccurrences(
            f"{title or ''} {text or ''}".strip(),
            owner=owner, scope=scope, source_ref=f"note_cooccur:{item_id}", ts=ts,
        )

    def link_note_cooccurrences(self, text, *, owner=None, scope="household", source_ref="", ts=None, max_pairs=3):
        """Zero-LLM co-occurrence linking: uses the sub-1ms cached node index to link pairs of known non-user
        MemGraph concepts that appear together in one non-sensitive note."""
        if not text or len(text) < 8:
            return 0
        by_word, _ = self._node_index()
        if not by_word:
            return 0
        viewer = owner if scope == "personal" else ""
        plan = self.route_deterministic(text, viewer=viewer)
        ents = [e for e in (plan.get("extracted_entities") or ()) if e and e != "user"]
        if len(ents) < 2:
            return 0
        # Resolve distinct nodes and skip pairs where one name is a substring of another ("tea" inside "oolong tea")
        clean = []
        for e in ents:
            if not any(e != o and (f" {e} " in f" {o} " or f" {o} " in f" {e} ") for o in clean):
                clean.append(e)
        if len(clean) < 2:
            return 0
        from .privacy import mask_all
        quote = mask_all(re.sub(r"\s+", " ", text).strip())[:180]
        t = float(self.clock() if ts is None else ts)
        created = 0
        for i in range(len(clean)):
            for j in range(i + 1, len(clean)):
                if created >= max_pairs:
                    return created
                a, b = sorted((clean[i], clean[j]))
                na = self.find_node(a, viewer=viewer)
                nb = self.find_node(b, viewer=viewer)
                if not na or not nb or na["id"] == nb["id"]:
                    continue
                cat = na["category"] if na["category"] == nb["category"] else "IDEAS"
                ref = f"{source_ref}:{a}:{b}" if source_ref else f"note_cooccur:{a}:{b}"
                res = self.observe(
                    a, "RELATED_TO", b,
                    evidence=EVIDENCE_INFERRED, category=cat,
                    source_ref=ref, quote=quote,
                    ts=t, owner=owner if scope == "personal" else None, scope=scope,
                    record_staging=False,
                )
                if res.get("changed"):
                    created += 1
        return created

    def loop_back(self, question, *, viewer=None, exclude_ids=(), limit=6, now=None):
        """Speed 2 capped 1-hop deep recall (dormant + fuzzy node token overlap + category-wide dormant).
        Called only when Pass 1 produced an 'I don't know' answer on a typed query.
        Does NOT log to mg_staging until log_loop_back_hit() confirms a genuine true positive."""
        t = float(self.clock() if now is None else now)
        skip = {int(i) for i in (exclude_ids or ())}
        plan = self.route_deterministic(question, viewer=viewer)

        tokens = {
            w for w in re.findall(r"[a-z0-9]{3,}", str(question or "").lower())
            if w not in LOOP_BACK_STOP
        }

        # Fuzzy token match across visible node canonical names & aliases
        fuzzy_ents = list(plan["extracted_entities"])
        if tokens:
            _, nodes = self._node_index()
            for canon, owner, scope, words_in_node in nodes:
                if canon == "user" or not (tokens & words_in_node):
                    continue
                if not visible({"scope": scope, "owner": owner}, viewer):
                    continue
                if canon not in fuzzy_ents:
                    fuzzy_ents.append(canon)

        recovered = {}
        if fuzzy_ents:
            for h in self.query(
                entities=fuzzy_ents[:10], viewer=viewer, include_dormant=True,
                min_idea_stability=0.0, limit=limit * 2, now=t, record_access=False,
            ):
                if h["id"] not in skip and h["relation"] != "HAS_ATTRIBUTE":
                    recovered[h["id"]] = h
        if plan["target_categories"]:
            for h in self.query(
                categories=plan["target_categories"], viewer=viewer, include_dormant=True,
                min_idea_stability=0.0, limit=limit * 2, now=t, record_access=False,
            ):
                if h["id"] not in skip and h["relation"] != "HAS_ATTRIBUTE":
                    recovered.setdefault(h["id"], h)

        if not recovered:
            return {"links": [], "context": ""}

        hits = sorted(
            recovered.values(),
            key=lambda d: (
                1 if d["status"] == STATUS_CONTESTED else 0,
                1 if d["status"] == STATUS_FACT else 0,
                abs(d.get("effective_stability", d["stability_score"])),
                d["evidence_count"],
                d["last_stated_on"],
            ),
            reverse=True,
        )[:int(limit)]

        ids = [h["id"] for h in hits]
        qmarks = ",".join("?" for _ in ids)
        with self.store.lock:
            self.store.db.execute(
                f"UPDATE mg_links SET access_count = access_count + 1, last_accessed_on=? WHERE id IN ({qmarks})",
                [t] + ids,
            )
            self.store.db.commit()
        return {"links": hits, "context": self.format_context(hits)}

    def log_loop_back_hit(self, question, link_ids, *, viewer=None, ts=None):
        """Log a genuine true-positive Speed 2 loop-back miss into mg_staging for the Overnight Janitor / LoRA flywheel
        and mark the recovered links as shown."""
        ids = [int(i) for i in (link_ids or ()) if i is not None]
        if not ids:
            return None
        now = float(self.clock() if ts is None else ts)
        self.mark_shown(ids, now=now)
        scope = "personal" if viewer else "household"
        return self._record_staging(
            op="LOOP_BACK_HIT",
            link_id=ids[0],
            patch={"op": "LOOP_BACK_HIT", "question": str(question or "")[:300], "link_ids": ids},
            before_state=None,
            after_state={"recovered_link_ids": ids},
            confidence=0.65,
            flag_reasons=["loop_back"],
            ts=now,
            owner=viewer or None,
            scope=scope,
        )

    def used_links(self, answer_text, links):
        """Heuristic: which injected graph links actually contributed to the model's answer (for mark_shown)."""
        if not links or not answer_text:
            return []
        ans_low = str(answer_text).lower()
        ans_words = set(re.findall(r"[a-z0-9]{3,}", ans_low))
        used = []
        for lnk in links:
            tgt = (lnk.get("target_name") or "").lower()
            src = (lnk.get("source_name") or "").lower()
            cand_words = {
                w for w in re.findall(r"[a-z0-9]{3,}", f"{tgt} {'' if src == 'user' else src}")
                if w not in LOOP_BACK_STOP
            }
            if (tgt and tgt in ans_low) or (cand_words and (cand_words & ans_words)):
                used.append(lnk["id"])
                continue
            # Also credit CONTESTED links when the model asks a clarifying question, or numeric baselines matched by value.
            if lnk.get("status") == STATUS_CONTESTED and "?" in ans_low:
                used.append(lnk["id"])
                continue
            st = lnk.get("stats") or {}
            if st.get("mean") is not None:
                m_int = str(int(round(float(st["mean"]))))
                m_one = f"{float(st['mean']):.1f}"
                if re.search(rf"\b(?:{re.escape(m_int)}|{re.escape(m_one)})\b", ans_low):
                    used.append(lnk["id"])
        return used

    # ---- multi-person privacy & purge ---------------------------------------------------------------------------
    def purge_owner(self, owner):
        """Remove all personal graph data belonging to `owner` (called by Store.on_forget_name)."""
        if not owner:
            return 0
        key = str(owner).lower()
        with self.store.lock:
            n1 = self.store.db.execute(
                "DELETE FROM mg_episodes WHERE LOWER(COALESCE(owner,''))=? AND scope='personal'", (key,)
            ).rowcount
            n2 = self.store.db.execute(
                "DELETE FROM mg_staging WHERE LOWER(COALESCE(owner,''))=? AND scope='personal'", (key,)
            ).rowcount
            n3 = self.store.db.execute(
                "DELETE FROM mg_links WHERE LOWER(COALESCE(owner,''))=? AND scope='personal'", (key,)
            ).rowcount
            n4 = self.store.db.execute(
                "DELETE FROM mg_nodes WHERE LOWER(COALESCE(owner,''))=? AND scope='personal'", (key,)
            ).rowcount
            self.store.db.commit()
        return n1 + n2 + n3 + n4

    def stats_summary(self):
        """Compact counts for diagnostics and testing."""
        return {
            "nodes": self.store.db.execute("SELECT COUNT(*) FROM mg_nodes").fetchone()[0],
            "links": self.store.db.execute("SELECT COUNT(*) FROM mg_links").fetchone()[0],
            "active_links": self.store.db.execute("SELECT COUNT(*) FROM mg_links WHERE dormant=0").fetchone()[0],
            "dormant_links": self.store.db.execute("SELECT COUNT(*) FROM mg_links WHERE dormant=1").fetchone()[0],
            "facts": self.store.db.execute("SELECT COUNT(*) FROM mg_links WHERE status='FACT'").fetchone()[0],
            "contested": self.store.db.execute("SELECT COUNT(*) FROM mg_links WHERE status='CONTESTED'").fetchone()[0],
            "episodes": self.store.db.execute("SELECT COUNT(*) FROM mg_episodes").fetchone()[0],
            "flagged_staging": self.store.db.execute(
                "SELECT COUNT(*) FROM mg_staging WHERE flagged=1 AND audit_status='pending'"
            ).fetchone()[0],
        }

    # ---- visual brain graph snapshot & direct user edits --------------------------------------------------------
    def _display_relation(self, link_dict):
        rel = str(link_dict.get("relation") or "")
        s_val = float(link_dict.get("effective_stability", link_dict.get("stability_score", 0.0)))
        if link_dict.get("signed") and s_val < 0:
            neg = (self.rules().get(rel) or {}).get("negative_label")
            return neg or f"NOT_{rel}"
        return rel

    def snapshot(self, *, viewer=None, include_dormant=True, category=None, limit=120, include_notes=False, now=None):
        """Return a viewer-scoped visual graph snapshot (nodes, links with live stability + recent episodes,
        category counts, summary stats, and optional note-to-note links) for the Memory › Graph UI."""
        from .privacy import mask_all
        t = float(self.clock() if now is None else now)
        cat_filter = str(category).strip().upper() if category else None
        lim = max(1, min(300, int(limit or 120)))

        sql = "SELECT * FROM mg_links"
        if not include_dormant:
            sql += " WHERE dormant=0"
        rows = self.store.db.execute(sql).fetchall()

        node_cache = {}
        def _n(nid):
            if nid not in node_cache:
                node_cache[nid] = self.get_node(nid)
            return node_cache[nid]

        all_visible = []
        cat_counts = {}
        summary = {"total_links": 0, "facts": 0, "ideas": 0, "thoughts": 0,
                   "contested": 0, "dormant": 0, "retired": 0, "sensor_facts": 0, "note_links": 0}

        for r in rows:
            if not visible({"scope": r["scope"], "owner": r["owner"]}, viewer):
                continue
            d = self._link_dict(r, now=t)
            mag = abs(d["effective_stability"])
            is_retired = d.get("valid_to") is not None and float(d["valid_to"]) <= t
            is_dorm = bool(d["dormant"]) or is_retired or (d["status"] != STATUS_FACT and mag <= DORMANT_THRESHOLD)
            d["dormant"] = is_dorm
            if is_dorm and not include_dormant:
                continue

            summary["total_links"] += 1
            if is_retired:
                summary["retired"] += 1
            if is_dorm:
                summary["dormant"] += 1
            elif d["status"] == STATUS_CONTESTED:
                summary["contested"] += 1
            elif d["status"] == STATUS_FACT:
                summary["facts"] += 1
            elif d["status"] == STATUS_IDEA:
                summary["ideas"] += 1
            else:
                summary["thoughts"] += 1
            if d["evidence"] == EVIDENCE_SENSOR:
                summary["sensor_facts"] += 1

            cat_key = str(d.get("category") or "GENERAL").upper()
            cat_counts[cat_key] = cat_counts.get(cat_key, 0) + 1
            if cat_filter and cat_filter != "ALL" and cat_key != cat_filter:
                continue

            sn = _n(r["source_id"]) or {}
            tn = _n(r["target_id"]) or {}
            all_visible.append({
                "id": d["id"],
                "kind": "graph",
                "source": f"mg:{r['source_id']}",
                "target": f"mg:{r['target_id']}",
                "source_id": r["source_id"],
                "target_id": r["target_id"],
                "source_name": sn.get("canonical_name") or f"#{r['source_id']}",
                "target_name": tn.get("canonical_name") or f"#{r['target_id']}",
                "relation": d["relation"],
                "display_relation": self._display_relation(d),
                "category": cat_key,
                "status": d["status"],
                "evidence": d["evidence"],
                "stability_score": round(float(d["stability_score"]), 4),
                "effective_stability": round(float(d["effective_stability"]), 4),
                "signed": d["signed"],
                "dormant": is_dorm,
                "retired": is_retired,
                "valid_from": d.get("valid_from"),
                "valid_to": d.get("valid_to"),
                "superseded_by": d.get("superseded_by"),
                "context_tags": d["context_tags"],
                "stats": d["stats"],
                "shown_count": int(d["shown_count"] or 0),
                "evidence_count": int(d["evidence_count"] or 0),
                "last_stated_on": d["last_stated_on"],
                "scope": d["scope"],
                "owner": d["owner"],
            })

        prio = {STATUS_CONTESTED: 3, STATUS_FACT: 2, STATUS_IDEA: 1, STATUS_THOUGHT: 0}
        all_visible.sort(
            key=lambda x: (0 if x["dormant"] else 1, prio.get(x["status"], 0),
                           abs(x["effective_stability"]), x["shown_count"], x["last_stated_on"]),
            reverse=True,
        )
        links_out = all_visible[:lim]

        # Attach last 4 episodes per returned link (secret-scrubbed)
        if links_out:
            lids = [x["id"] for x in links_out]
            qmarks = ",".join("?" for _ in lids)
            ep_rows = self.store.db.execute(
                f"SELECT link_id, ts, value, unit, quote, source_ref FROM mg_episodes "
                f"WHERE link_id IN ({qmarks}) ORDER BY ts DESC",
                lids,
            ).fetchall()
            ep_map = {}
            for er in ep_rows:
                bucket = ep_map.setdefault(er["link_id"], [])
                if len(bucket) < 4:
                    bucket.append({
                        "ts": er["ts"],
                        "value": er["value"],
                        "unit": er["unit"],
                        "quote": mask_all(str(er["quote"] or ""))[:180],
                        "source_ref": er["source_ref"] or "",
                    })
            for x in links_out:
                x["episodes"] = ep_map.get(x["id"], [])

        # Build deduplicated node map
        nodes_map = {}
        def _add_mg_node(raw_id, cat_hint):
            key = f"mg:{raw_id}"
            if key not in nodes_map:
                nd = _n(raw_id) or {}
                nm = nd.get("canonical_name") or f"#{raw_id}"
                is_user = nm.lower() == "user" or nd.get("node_type") == "USER"
                nodes_map[key] = {
                    "id": key,
                    "raw_id": raw_id,
                    "kind": "graph",
                    "label": "You" if is_user else nm,
                    "name": nm,
                    "node_type": "USER" if is_user else (nd.get("node_type") or "ENTITY"),
                    "category": "USER" if is_user else cat_hint,
                    "is_user": is_user,
                    "degree": 0,
                }
            nodes_map[key]["degree"] += 1

        for x in links_out:
            _add_mg_node(x["source_id"], x["category"])
            _add_mg_node(x["target_id"], x["category"])

        # Optional overlay: active non-secret note-to-note links from store.db (1 best edge per symmetric note pair)
        if include_notes:
            sym_kinds = {"same_thing", "shared_concept", "semantic", "related"}
            n_rows = self.store.db.execute(
                "SELECT l.a, l.b, l.kind, COALESCE(w.weight, 0.7) AS weight, "
                "ia.title AS ta, ia.shelf AS sa, ia.meta AS ma, "
                "ib.title AS tb, ib.shelf AS sb, ib.meta AS mb "
                "FROM links l "
                "LEFT JOIN link_weights w ON w.a = l.a AND w.b = l.b AND w.kind = l.kind "
                "JOIN items ia ON ia.id = l.a AND ia.status = 'active' "
                "JOIN items ib ON ib.id = l.b AND ib.status = 'active' "
                "ORDER BY CASE LOWER(l.kind) WHEN 'same_thing' THEN 4 WHEN 'related' THEN 3 "
                "WHEN 'semantic' THEN 2 WHEN 'shared_concept' THEN 1 ELSE 5 END DESC, "
                "COALESCE(w.weight, 0.7) DESC, l.a DESC LIMIT 160"
            ).fetchall()
            seen_note_pairs = set()
            added_note_edges = 0
            for nr in n_rows:
                if added_note_edges >= 80:
                    break
                lk = str(nr["kind"] or "related").lower()
                if lk in sym_kinds:
                    pkey = (min(nr["a"], nr["b"]), max(nr["a"], nr["b"]))
                    if pkey in seen_note_pairs:
                        continue
                    seen_note_pairs.add(pkey)
                ma = json.loads(nr["ma"] or "{}")
                mb = json.loads(nr["mb"] or "{}")
                if ma.get("secret") or mb.get("secret") or ma.get("sensitive") or mb.get("sensitive"):
                    continue
                if not visible(ma, viewer) or not visible(mb, viewer):
                    continue
                ka, kb = f"note:{nr['a']}", f"note:{nr['b']}"
                for k, raw_id, title, shelf in ((ka, nr["a"], nr["ta"], nr["sa"]), (kb, nr["b"], nr["tb"], nr["sb"])):
                    if k not in nodes_map:
                        nodes_map[k] = {
                            "id": k, "raw_id": raw_id, "kind": "note",
                            "label": (title or f"Note #{raw_id}")[:36],
                            "name": title or f"Note #{raw_id}",
                            "node_type": "NOTE", "category": "NOTES",
                            "shelf": shelf or "", "is_user": False, "degree": 0,
                        }
                    nodes_map[k]["degree"] += 1
                summary["note_links"] += 1
                added_note_edges += 1
                w = round(min(1.0, max(0.2, float(nr["weight"] or 0.7))), 3)
                links_out.append({
                    "id": f"note:{nr['a']}-{nr['b']}-{nr['kind']}",
                    "kind": "note",
                    "source": ka, "target": kb,
                    "source_id": nr["a"], "target_id": nr["b"],
                    "source_name": nr["ta"] or f"Note #{nr['a']}",
                    "target_name": nr["tb"] or f"Note #{nr['b']}",
                    "relation": lk.upper(),
                    "display_relation": lk.upper(),
                    "category": "NOTES", "status": "NOTE", "evidence": "note",
                    "stability_score": w, "effective_stability": w,
                    "signed": False, "dormant": False, "context_tags": [],
                    "stats": {"count": 0}, "shown_count": 0, "evidence_count": 1,
                    "episodes": [],
                })

        return {
            "nodes": list(nodes_map.values()),
            "links": links_out,
            "categories": dict(sorted(cat_counts.items())),
            "summary": summary,
        }

    def confirm_link(self, link_id, *, viewer=None, now=None):
        """User explicitly confirms a link (promotes IDEA/THOUGHT/CONTESTED/dormant/retired to active FACT)."""
        if viewer == "":
            raise PermissionError("guests cannot edit memory graph links")
        t = float(self.clock() if now is None else now)
        row = self.store.db.execute("SELECT * FROM mg_links WHERE id=?", (int(link_id),)).fetchone()
        if not row or not visible({"scope": row["scope"], "owner": row["owner"]}, viewer):
            raise KeyError(f"link {link_id} not found")
        cur_s = float(row["stability_score"] or 0.0)
        new_s = -0.95 if (row["signed"] and cur_s < 0) else 0.95
        before = dict(row)
        with self.store.lock:
            self.store.db.execute(
                "UPDATE mg_links SET status=?, stability_score=?, anchor_stability=?, anchor_ts=?, "
                "dormant=0, valid_to=NULL, superseded_by=NULL, last_stated_on=?, decay_type=?, evidence=? WHERE id=?",
                (STATUS_FACT, new_s, new_s, t, t, DECAY_ZERO,       # someone said it's so: it doesn't fade by itself
                 EVIDENCE_DIRECT if row["evidence"] == EVIDENCE_INFERRED else row["evidence"], int(link_id)),
            )
            self.store.db.execute(
                "INSERT INTO mg_staging(ts, op, patch, before_state, link_id, confidence, flagged, audit_status, reason, owner, scope) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (t, "USER_CONFIRM", json.dumps({"link_id": int(link_id), "stability": new_s}),
                 json.dumps(before, default=str), int(link_id), 1.0, 0, "approved", "confirmed by user",
                 row["owner"], row["scope"]),
            )
            self.store.db.commit()
        updated = self.store.db.execute("SELECT * FROM mg_links WHERE id=?", (int(link_id),)).fetchone()
        return self._link_dict(updated, now=t)

    def forget_link(self, link_id, *, viewer=None, delete=False, now=None):
        """User hides (marks dormant) or permanently deletes a memory graph link."""
        if viewer == "":
            raise PermissionError("guests cannot edit memory graph links")
        t = float(self.clock() if now is None else now)
        row = self.store.db.execute("SELECT * FROM mg_links WHERE id=?", (int(link_id),)).fetchone()
        if not row or not visible({"scope": row["scope"], "owner": row["owner"]}, viewer):
            raise KeyError(f"link {link_id} not found")
        before = dict(row)
        with self.store.lock:
            if delete:
                self.store.db.execute("DELETE FROM mg_episodes WHERE link_id=?", (int(link_id),))
                self.store.db.execute("DELETE FROM mg_links WHERE id=?", (int(link_id),))
                self.store.db.execute(
                    "INSERT INTO mg_staging(ts, op, patch, before_state, link_id, confidence, flagged, audit_status, reason, owner, scope) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (t, "USER_DELETE", json.dumps({"link_id": int(link_id)}),
                     json.dumps(before, default=str), int(link_id), 1.0, 0, "approved", "deleted by user",
                     row["owner"], row["scope"]),
                )
                self.store.db.commit()
                return {"id": int(link_id), "deleted": True}
            self.store.db.execute(
                "UPDATE mg_links SET dormant=1, stability_score=0.0, anchor_stability=0.0, anchor_ts=? WHERE id=?",
                (t, int(link_id)),
            )
            self.store.db.execute(
                "INSERT INTO mg_staging(ts, op, patch, before_state, link_id, confidence, flagged, audit_status, reason, owner, scope) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (t, "USER_FORGET", json.dumps({"link_id": int(link_id)}),
                 json.dumps(before, default=str), int(link_id), 1.0, 0, "approved", "hidden by user",
                 row["owner"], row["scope"]),
            )
            self.store.db.commit()
        updated = self.store.db.execute("SELECT * FROM mg_links WHERE id=?", (int(link_id),)).fetchone()
        return self._link_dict(updated, now=t)

    def retire_unnamed(self, now=None):
        """Links a model guessed whose end isn't a name (is_name): kept, but marked past, so nothing uses them."""
        n = 0
        for r in self.store.db.execute(
                "SELECT l.id, a.canonical_name AS a, b.canonical_name AS b FROM mg_links l JOIN mg_nodes a ON a.id=l.source_id "
                "JOIN mg_nodes b ON b.id=l.target_id WHERE l.evidence=? AND l.valid_to IS NULL", (EVIDENCE_INFERRED,)).fetchall():
            if not (is_name(r["a"]) and is_name(r["b"])):
                self.retire_link(r["id"], reason="not a name: a cut-off model answer", now=now)
                n += 1
        return n

    def retire_link(self, link_id, *, superseded_by=None, reason="", viewer=None, now=None):
        """Mark a link as historical (sets valid_to=now and dormant=1) while preserving its truth & evidence
        for HISTORICAL queries ('where did I used to live?', 'what filter did the old house use?')."""
        if viewer == "":
            raise PermissionError("guests cannot edit memory graph links")
        t = float(self.clock() if now is None else now)
        row = self.store.db.execute("SELECT * FROM mg_links WHERE id=?", (int(link_id),)).fetchone()
        if not row or not visible({"scope": row["scope"], "owner": row["owner"]}, viewer):
            raise KeyError(f"link {link_id} not found")
        before = dict(row)
        meta = json.loads(row["meta"] or "{}")
        if reason:
            meta["retired_reason"] = str(reason)[:160]
        sup_id = int(superseded_by) if superseded_by is not None else row["superseded_by"]
        with self.store.lock:
            self.store.db.execute(
                "UPDATE mg_links SET dormant=1, valid_to=?, superseded_by=?, meta=? WHERE id=?",
                (t, sup_id, json.dumps(meta), int(link_id)),
            )
            self.store.db.execute(
                "INSERT INTO mg_staging(ts, op, patch, before_state, link_id, confidence, flagged, audit_status, reason, owner, scope) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (t, "USER_RETIRE", json.dumps({"link_id": int(link_id), "valid_to": t, "superseded_by": sup_id}),
                 json.dumps(before, default=str), int(link_id), 1.0, 0, "approved",
                 str(reason or "marked past by user")[:160], row["owner"], row["scope"]),
            )
            self.store.db.commit()
        updated = self.store.db.execute("SELECT * FROM mg_links WHERE id=?", (int(link_id),)).fetchone()
        return self._link_dict(updated, now=t)

    def close_era(self, name, *, replacement=None, viewer=None, now=None):
        """Close out a place, home, job, or life chapter (e.g. 'Oak St House') by retiring every active visible
        link connected to it (sets valid_to=now, dormant=1). If replacement is given (e.g. 'Austin House'),
        records a SUPERSEDES link from the new era/place to the old one."""
        if viewer == "":
            raise PermissionError("guests cannot edit memory graph links")
        nm = normalize_name(name)
        if not nm:
            raise ValueError("give an era or place name to close")
        t = float(self.clock() if now is None else now)
        # Collect all visible nodes matching this era/place name
        rows = self.store.db.execute("SELECT * FROM mg_nodes").fetchall()
        era_ids = set()
        for nr in rows:
            if not visible({"scope": nr["scope"], "owner": nr["owner"]}, viewer):
                continue
            aliases = json.loads(nr["aliases"] or "[]")
            if nr["canonical_name"] == nm or nm in aliases:
                era_ids.add(nr["id"])
        if not era_ids:
            raise KeyError(f"no node matching '{name}'")

        sup_link = None
        rep_nm = normalize_name(replacement) if replacement else ""
        if rep_nm and rep_nm != nm:
            sc = "personal" if viewer else "household"
            res = self.observe(
                rep_nm, "SUPERSEDES", nm,
                evidence=EVIDENCE_DIRECT, category="GENERAL",
                quote=f"{rep_nm} supersedes {nm}", ts=t,
                owner=viewer or None, scope=sc,
            )
            sup_link = res.get("link")
        sup_id = sup_link["id"] if sup_link else None

        qmarks = ",".join("?" for _ in era_ids)
        e_list = list(era_ids)
        l_rows = self.store.db.execute(
            f"SELECT * FROM mg_links WHERE (source_id IN ({qmarks}) OR target_id IN ({qmarks})) "
            "AND dormant=0 AND (valid_to IS NULL OR valid_to > ?)",
            e_list + e_list + [t],
        ).fetchall()

        retired = []
        for lr in l_rows:
            if sup_id is not None and lr["id"] == sup_id:
                continue
            if lr["relation"] == "SUPERSEDES":
                continue
            if not visible({"scope": lr["scope"], "owner": lr["owner"]}, viewer):
                continue
            retired.append(self.retire_link(
                lr["id"], superseded_by=sup_id,
                reason=f"closed era '{nm}'" + (f" -> '{rep_nm}'" if rep_nm else ""),
                viewer=viewer, now=t,
            ))
        return {
            "era": nm,
            "replacement": rep_nm or None,
            "retired_count": len(retired),
            "retired_ids": [x["id"] for x in retired],
            "supersedes_link": sup_link,
        }

    def add_link(self, source, relation, target, *, category="GENERAL", sign=1,
                 context_tags=(), quote="", viewer=None, now=None):
        """Directly create or reinforce a general graph link from the UI or API."""
        if viewer == "":
            raise PermissionError("guests cannot edit memory graph links")
        src = str(source or "").strip() or "user"
        tgt = str(target or "").strip()
        if not tgt:
            raise ValueError("give a target")
        rel_raw = str(relation or "").strip()
        if not rel_raw:
            raise ValueError("give a relation")
        cat = str(category or "GENERAL").strip().upper()
        if cat not in CATEGORIES:
            cat = "GENERAL"
        sgn = -1 if int(sign or 1) < 0 else 1
        sc = "personal" if viewer else "household"
        t = float(self.clock() if now is None else now)
        res = self.observe(
            src, rel_raw, tgt,
            sign=sgn, certainty=1.0, evidence=EVIDENCE_DIRECT,
            category=cat, context_tags=context_tags or (),
            quote=str(quote or "").strip()[:240],
            source_ref=f"user:{iso_day(t)}",
            ts=t, owner=viewer or None, scope=sc,
        )
        # Direct user-created general links should immediately stand as confirmed FACTs if not already
        lnk = res.get("link")
        if lnk and lnk.get("status") != STATUS_FACT and not lnk.get("dormant"):
            lnk = self.confirm_link(lnk["id"], viewer=viewer, now=t)
            res["link"] = lnk
        return res

    @staticmethod
    def time_tags(ts, *, include_tod=True):
        """Coarse day-type and time-of-day context tags from a local timestamp."""
        dt = datetime.fromtimestamp(float(ts))
        day_tag = "weekend" if dt.weekday() >= 5 else "weekday"
        if not include_tod:
            return [day_tag]
        h = dt.hour
        if 5 <= h < 12:
            tod = "morning"
        elif 12 <= h < 17:
            tod = "afternoon"
        elif 17 <= h < 22:
            tod = "evening"
        else:
            tod = "night"
        return [day_tag, tod]

    def _has_sensor_ref(self, source_ref, owner=None, scope="household"):
        if not source_ref:
            return False
        s_scope = "personal" if scope == "personal" and owner else "household"
        s_owner = owner if s_scope == "personal" else None
        ep = self.store.db.execute(
            "SELECT 1 FROM mg_episodes WHERE source_ref=? AND COALESCE(owner,'')=? AND scope=? LIMIT 1",
            (source_ref, s_owner or "", s_scope),
        ).fetchone()
        if ep:
            return True
        # Also check distinct_sources on links so compacted older days aren't double-counted on re-sync.
        needle = f'%"{source_ref}"%'
        lnk = self.store.db.execute(
            "SELECT 1 FROM mg_links WHERE distinct_sources LIKE ? AND COALESCE(owner,'')=? AND scope=? LIMIT 1",
            (needle, s_owner or "", s_scope),
        ).fetchone()
        return bool(lnk)

    def ingest_sensor(self, metric, value, *, relation="BASELINE", unit=None,
                      context_tags=(), category="GENERAL", ts=None,
                      owner=None, scope="household", source_ref="", dedupe_ref=True):
        """Deterministic high-frequency sensor/telemetry ingestion (sleep, steps, lights, thermostat).
        Writes as evidence='sensor_fact' with zero LLM cost, respects daily/min_points caps,
        and deduplicates idempotently by source_ref so repeated refreshes never skew Welford stats."""
        if value is None:
            return {"changed": False, "reason": "no_value", "link": None, "contested_links": []}
        try:
            fval = float(value)
        except (TypeError, ValueError):
            return {"changed": False, "reason": "non_numeric", "link": None, "contested_links": []}
        if not math.isfinite(fval):
            return {"changed": False, "reason": "non_finite", "link": None, "contested_links": []}
        now = float(self.clock() if ts is None else ts)
        ref = source_ref or f"sensor:{normalize_name(metric)}:{iso_day(now)}"
        if dedupe_ref and self._has_sensor_ref(ref, owner=owner, scope=scope):
            return {"changed": False, "reason": "duplicate_sensor_ref", "link": None, "contested_links": []}
        return self.observe(
            "user", relation, metric,
            evidence=EVIDENCE_SENSOR, value=fval, unit=unit,
            context_tags=context_tags, category=category,
            source_ref=ref, ts=now, owner=owner, scope=scope, record_staging=False,
        )

    def ingest_day_row(self, row, *, owner=None, scope=None):
        """Idempotently ingest finalized daily watch/health/bedroom readings from a patterns.py day row.
        Personal watch metrics (sleep, bedtime, steps, readiness, HRV, resting HR) stay personal when an
        owner is provided; bedroom overnight climate stays household."""
        if not isinstance(row, dict) or not row.get("day"):
            return {"ingested": 0, "skipped": 0}
        day_str = str(row["day"])
        try:
            dt = datetime.strptime(day_str, "%Y-%m-%d")
        except ValueError:
            return {"ingested": 0, "skipped": 0}
        day_ts = dt.timestamp() + 12 * 3600
        day_tag = "weekend" if dt.weekday() >= 5 else "weekday"

        # Previous day's finalized step count belongs to day - 1's weekday/weekend bucket!
        prev_ts = day_ts - 86400.0
        prev_tag = "weekend" if datetime.fromtimestamp(prev_ts).weekday() >= 5 else "weekday"

        p_scope = scope or ("personal" if owner else "household")
        p_owner = owner if p_scope == "personal" else None

        specs = [
            # (field, metric, relation, unit, category, tags, ts, lo, hi, row_owner, row_scope)
            ("sleep_h", "sleep", "SLEEP_BASELINE", "hours", "SLEEP", [day_tag], day_ts, 0.5, 20.0, p_owner, p_scope),
            ("bedtime", "bedtime", "SLEEP_BASELINE", "hour", "SLEEP", [day_tag], day_ts, 18.0, 30.0, p_owner, p_scope),
            ("steps_prev", "daily steps", "STEPS_BASELINE", "steps", "ACTIVITY", [prev_tag], prev_ts, 100.0, 100000.0, p_owner, p_scope),
            ("readiness", "readiness", "BASELINE", "score", "HEALTH", [day_tag], day_ts, 1.0, 100.0, p_owner, p_scope),
            ("hrv", "hrv", "BASELINE", "ms", "HEALTH", [day_tag], day_ts, 5.0, 300.0, p_owner, p_scope),
            ("resting_hr", "resting heart rate", "BASELINE", "bpm", "HEALTH", [day_tag], day_ts, 30.0, 140.0, p_owner, p_scope),
            ("room_night_temp", "bedroom overnight temperature", "BASELINE", "°F", "HOME", ["night", day_tag], day_ts, 35.0, 105.0, None, "household"),
            ("room_night_hum", "bedroom overnight humidity", "BASELINE", "pct", "HOME", ["night", day_tag], day_ts, 5.0, 100.0, None, "household"),
        ]
        ingested = skipped = 0
        for field, metric, rel, unit, cat, tags, ts_val, lo, hi, r_owner, r_scope in specs:
            raw = row.get(field)
            if raw is None:
                continue
            try:
                v = float(raw)
            except (TypeError, ValueError):
                continue
            if not (lo <= v <= hi):
                continue
            ref = f"day:{day_str}:{field}"
            res = self.ingest_sensor(
                metric, v, relation=rel, unit=unit, context_tags=tags,
                category=cat, ts=ts_val, owner=r_owner, scope=r_scope,
                source_ref=ref, dedupe_ref=True,
            )
            if res.get("changed"):
                ingested += 1
            else:
                skipped += 1
        return {"ingested": ingested, "skipped": skipped}

    def sync_patterns(self, patterns, days=60, *, owner=None, scope=None):
        """Idempotently backfill/sync up to `days` of daily rows from patterns.py into sensor_fact baselines."""
        if patterns is None:
            return {"days": 0, "ingested": 0, "skipped": 0}
        try:
            rows = patterns.rows(int(days)) or []
        except Exception:  # noqa: BLE001
            return {"days": 0, "ingested": 0, "skipped": 0}
        ingested = skipped = 0
        for row in rows:
            rep = self.ingest_day_row(row, owner=owner, scope=scope)
            ingested += rep["ingested"]
            skipped += rep["skipped"]
        return {"days": len(rows), "ingested": ingested, "skipped": skipped}

    def ingest_device_state(self, entity_id, catalog_entry, state, ts=None, *, owner=None, scope="household"):
        """Ingest meaningful Home Assistant device preference signals (light brightness, thermostat setpoint,
        fan speed) as sensor_fact HABIT links bucketed to 10-min windows to avoid slider chatter."""
        if not catalog_entry or state in (None, "unavailable", "unknown"):
            return {"changed": False, "reason": "ignored_state"}
        dom = catalog_entry.get("domain") or str(entity_id or "").split(".")[0]
        attrs = catalog_entry.get("attrs") or {}
        name = normalize_name(catalog_entry.get("name") or entity_id or "")
        if not name:
            return {"changed": False, "reason": "no_name"}
        now = float(self.clock() if ts is None else ts)
        tags = self.time_tags(now, include_tod=True)
        bucket = int(now // 600)

        if dom == "light" and str(state).lower() == "on" and attrs.get("brightness") is not None:
            try:
                pct = round(float(attrs["brightness"]) / 2.55)
            except (TypeError, ValueError):
                return {"changed": False, "reason": "bad_brightness"}
            if not (1 <= pct <= 100):
                return {"changed": False, "reason": "out_of_range"}
            return self.ingest_sensor(
                name, pct, relation="HABIT", unit="pct", context_tags=tags,
                category="LIGHTING", ts=now, owner=owner, scope=scope,
                source_ref=f"ha:{entity_id}:{bucket}", dedupe_ref=True,
            )

        if dom == "climate" and attrs.get("temperature") is not None:
            try:
                temp = float(attrs["temperature"])
            except (TypeError, ValueError):
                return {"changed": False, "reason": "bad_temperature"}
            if not (45.0 <= temp <= 95.0 or 10.0 <= temp <= 35.0):
                return {"changed": False, "reason": "out_of_range"}
            unit = catalog_entry.get("unit") or ("°C" if temp <= 35.0 else "°F")
            return self.ingest_sensor(
                name, temp, relation="HABIT", unit=unit, context_tags=tags,
                category="HOME", ts=now, owner=owner, scope=scope,
                source_ref=f"ha:{entity_id}:{bucket}", dedupe_ref=True,
            )

        if dom == "fan" and str(state).lower() == "on" and attrs.get("percentage") is not None:
            try:
                pct = float(attrs["percentage"])
            except (TypeError, ValueError):
                return {"changed": False, "reason": "bad_percentage"}
            if not (1.0 <= pct <= 100.0):
                return {"changed": False, "reason": "out_of_range"}
            return self.ingest_sensor(
                name, pct, relation="HABIT", unit="pct", context_tags=tags,
                category="HOME", ts=now, owner=owner, scope=scope,
                source_ref=f"ha:{entity_id}:{bucket}", dedupe_ref=True,
            )

        return {"changed": False, "reason": "unsupported_device"}

    def ingest_workout(self, entries, ts=None, *, owner=None, scope="household", item_id=None):
        """Ingest structured workout entries from fitness.py (duration/distance/weight) as ACTIVITY habits."""
        if not entries:
            return {"ingested": 0}
        now = float(self.clock() if ts is None else ts)
        tags = self.time_tags(now, include_tod=True)
        day_str = iso_day(now)
        ingested = 0
        for idx, e in enumerate(entries):
            if not isinstance(e, dict):
                continue
            ex = normalize_name(e.get("exercise") or "")
            if not ex:
                continue
            val, unit = None, None
            if e.get("minutes") is not None:
                val, unit = e["minutes"], "min"
            elif e.get("miles") is not None:
                val, unit = e["miles"], "miles"
            elif e.get("km") is not None:
                val, unit = e["km"], "km"
            elif e.get("distance") is not None:
                val, unit = e["distance"], e.get("dist_unit") or "miles"
            elif e.get("weight") is not None:
                val, unit = e["weight"], e.get("unit") or "lb"
            ref = f"workout:{item_id or day_str}:{idx}:{ex}"
            if val is not None:
                res = self.ingest_sensor(
                    ex, val, relation="HABIT", unit=unit, context_tags=tags,
                    category="ACTIVITY", ts=now, owner=owner, scope=scope,
                    source_ref=ref, dedupe_ref=True,
                )
            else:
                res = self.observe(
                    "user", "HABIT", ex, evidence=EVIDENCE_SENSOR,
                    context_tags=tags, category="ACTIVITY", source_ref=ref,
                    ts=now, owner=owner, scope=scope, record_staging=False,
                )
            if res.get("changed"):
                ingested += 1
        return {"ingested": ingested}


# ---- Speed 3 Async Read-Before-Write Archivist ------------------------------------------------------------------
SARCASM_OR_HYPO = re.compile(
    r"\b(?:just kidding|jk|lol jk|hypothetically|what if i|if i ever|if i worked|if i lived|"
    r"imagine if i|pretend i|suppose i)\b",
    re.I,
)
PURE_QUESTION_START = re.compile(
    r"^\s*(?:what|where|when|who|why|how|which|is|are|was|were|do|does|did|can|could|should|would|will|have|has|any)\b",
    re.I,
)
TRIVIAL_TURN = re.compile(
    r"^\s*(?:ok|okay|thanks|thank you|got it|sure|yes|no|nope|yep|stop|cancel|never ?mind|cool|nice|great)[.!?\s]*$",
    re.I,
)

ARCHIVIST_SYSTEM = (
    "You are the background memory graph Archivist. Read ONLY the user's message and the existing candidate "
    "graph links, then emit structured JSON patches for durable preferences, habits, facts, projects, hobbies, "
    "ideas, dependencies, allergies, or contradictions the user stated.\n"
    "Rules:\n"
    "- Allowed canonical relations ONLY: LIKES, DISLIKES, PREFERS, AVOIDS, HABIT, BASELINE, CORRELATES_WITH, "
    "ALLERGIC_TO, LIVES_IN, WORKS_AT, AT, PART_OF, DURING, REQUIRES, AFFECTS, RELATED_TO, SAME_AS, SUPERSEDES.\n"
    "- Allowed categories: " + ", ".join(CATEGORIES) + ".\n"
    "- Use PART_OF, REQUIRES, AFFECTS, CORRELATES_WITH, and RELATED_TO to capture how projects, tools, habits, "
    "and ideas connect (not only 'user -> target' links).\n"
    "- Skip pure questions, commands, jokes, sarcasm, hypotheticals (if unsure, set certainty=0.0).\n"
    "- If an existing candidate link matches, use op='BOLSTER' or op='DEMOTE' with its target_link_id.\n"
    "- When a user states a concrete preference, project, or idea (e.g. 'I like Kung Pao chicken' or 'I am building "
    "a solar garage workshop'), include up to 3 tentative inferred 'hypotheses' (attributes, related topics, or "
    "complementary concepts) that will start as low-stability THOUGHTs.\n"
    "- Never extract secrets, codes, passwords, or facts about third parties as user facts.\n"
    'Reply with JSON only: {"patches": [{"op": "CREATE_LINK|BOLSTER|DEMOTE", "target_link_id": null, '
    '"source": "user", "relation": "LIKES", "target": "...", "sign": 1, "certainty": 1.0, '
    '"evidence": "direct", "category": "FOOD", "context_tags": [], "value": null, "unit": null, '
    '"confidence": 0.9, "hypotheses": [{"relation": "LIKES", "target": "...", "category": "FOOD"}]}]}. '
    'If nothing durable was stated, reply {"patches": []}.'
)


def _float_or(v, default):
    """A number a model wrote, or the default for null, words or nan."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


class Archivist:
    """Speed 3 asynchronous Read-Before-Write graph writer with per-owner locks and zero reply latency."""

    def __init__(self, memgraph, models=None, model_name=None, personal_rule="first_person", max_queue=64):
        self.memgraph = memgraph
        self.models = models
        self.model_name = model_name
        self.personal_rule = personal_rule
        self.max_queue = int(max_queue)
        self._locks = {}
        self._queue = None
        self._worker = None

    def _lock_for(self, owner):
        key = str(owner or "_").lower()
        lk = self._locks.get(key)
        if lk is None:
            lk = asyncio.Lock()
            self._locks[key] = lk
        return lk

    def should_skip(self, text):
        s = str(text or "").strip()
        if len(s) < 6 or TRIVIAL_TURN.match(s):
            return True
        if s.endswith("?") and PURE_QUESTION_START.match(s) and not re.search(r"\b(?:i |i'm |i've |my )", s, re.I):
            return True
        return False

    def enqueue(self, user_text, *, owner=None, ts=None):
        """Non-blocking enqueue after a reply is sent (zero hot-path latency).
        Guests (owner == '') and trivial messages are ignored immediately."""
        if owner == "" or not self.model_name or self.models is None:
            return False
        if self.should_skip(user_text):
            return False
        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=self.max_queue)
        if self._queue.full():
            return False
        self._queue.put_nowait({"text": str(user_text), "owner": owner, "ts": ts})
        return True

    def start(self):
        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=self.max_queue)
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run_loop())
        return self._worker

    async def _run_loop(self):
        while True:
            item = await self._queue.get()
            try:
                await self.process_turn(item["text"], owner=item["owner"], ts=item["ts"])
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - background ingestion never crashes the add-on
                pass
            finally:
                self._queue.task_done()

    async def drain(self):
        """Process all queued turns (useful in tests and graceful flush)."""
        if self._queue is None:
            return 0
        n = 0
        while not self._queue.empty():
            item = self._queue.get_nowait()
            try:
                await self.process_turn(item["text"], owner=item["owner"], ts=item["ts"])
                n += 1
            finally:
                self._queue.task_done()
        return n

    async def process_turn(self, user_text, *, owner=None, ts=None, model=None, timeout=15.0):
        """Read-Before-Write ingestion for ONE user message under per-owner asyncio.Lock.
        Masks secrets before calling the model, enforces sarcasm gamma=0, validates canonical predicates,
        and applies patches + capped inferred hypotheses."""
        if owner == "" or self.should_skip(user_text):
            return {"applied": 0, "skipped": "guest_or_trivial", "results": []}

        m_obj = model
        if m_obj is None:
            if not self.model_name or self.models is None:
                return {"applied": 0, "skipped": "no_model", "results": []}
            m_obj = self.models.get(self.model_name)

        from . import privacy as sec
        from .speakers import scope_for

        now = float(self.memgraph.clock() if ts is None else ts)
        # Mask any secrets/codes BEFORE the Archivist LLM ever sees the text!
        safe_text = sec.mask_all(str(user_text or ""))
        if SARCASM_OR_HYPO.search(safe_text):
            return {"applied": 0, "skipped": "hypothetical_or_sarcasm", "results": []}

        scope, link_owner = scope_for(safe_text, owner, self.personal_rule) if owner else ("household", None)

        async with self._lock_for(link_owner):
            # Read-Before-Write candidate pull so the Archivist bolsters/demotes existing links instead of duplicating!
            cands = self.memgraph.retrieve(
                safe_text, viewer=owner, include_dormant=True, limit=8, now=now, record_access=False
            )
            cand_lines = []
            for lnk in cands.get("links") or ():
                cand_lines.append(
                    f"- id={lnk['id']} ({lnk.get('source_name')}) --[{lnk['relation']} | {lnk['status']} | "
                    f"S:{lnk['stability_score']:.2f}]--> ({lnk.get('target_name')})"
                )
            prompt = f"User message: {safe_text}\n"
            if cand_lines:
                prompt += "Existing candidate links:\n" + "\n".join(cand_lines) + "\n"
            else:
                prompt += "Existing candidate links: (none)\n"

            from .models import chat_json
            arch_schema = {
                "type": "object",
                "properties": {
                    "patches": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "op": {"type": "string", "enum": ["CREATE_LINK", "BOLSTER", "DEMOTE", "CREATE_NODE", "UPDATE"]},
                                "target_link_id": {"type": ["integer", "null"]},
                                "source": {"type": "string"},
                                "relation": {"type": ["string", "null"]},
                                "target": {"type": ["string", "null"]},
                                "category": {"type": ["string", "null"]},
                                "confidence": {"type": ["number", "null"]},
                                "context_tags": {"type": "array", "items": {"type": "string"}},
                                "sign": {"type": ["integer", "null"]},
                                "certainty": {"type": ["number", "null"]},
                                "evidence": {"type": ["string", "null"]},
                                "value": {"type": ["number", "string", "null"]},
                                "unit": {"type": ["string", "null"]},
                                "hypotheses": {"type": "array", "items": {"type": "object"}},
                            },
                            "required": ["op"],
                        },
                    }
                },
                "required": ["patches"],
            }
            try:
                r = await asyncio.wait_for(
                    chat_json(m_obj, ARCHIVIST_SYSTEM, [{"role": "user", "content": prompt}],
                              schema=arch_schema, max_tokens=450, temperature=0),
                    timeout,
                )
                parsed = self.memgraph._parse_json_obj(r.get("text") if isinstance(r, dict) else str(r))
            except Exception as e:  # noqa: BLE001
                return {"applied": 0, "error": str(e)[:160], "results": []}

            patches = (parsed or {}).get("patches")
            if not isinstance(patches, list):
                return {"applied": 0, "results": []}

            results = []
            for p in patches[:MAX_FAN_OUT]:
                if not isinstance(p, dict):
                    continue
                op = str(p.get("op") or "CREATE_LINK").upper()
                if op not in ("CREATE_LINK", "BOLSTER", "DEMOTE", "CREATE_NODE", "UPDATE"):
                    continue
                # Normalize self-references ("I", "me", "myself") -> "user"
                src = normalize_name(p.get("source") or "user")
                if src in ("i", "me", "myself", "the user", "person", ""):
                    src = "user"
                rel = p.get("relation")
                if op in ("CREATE_LINK", "BOLSTER", "DEMOTE") and p.get("target_link_id") is None:
                    if not rel or not p.get("target"):
                        continue
                    try:
                        self.memgraph.resolve_relation(rel, allow_unknown=False)
                    except ValueError:
                        continue  # reject unknown LLM-invented predicates!
                certainty = _float_or(p.get("certainty"), 1.0)
                if certainty <= 0.0:
                    continue
                conf = _float_or(p.get("confidence"), 0.85)
                cat = str(p.get("category") or "GENERAL").upper()
                if cat not in CATEGORIES:
                    cat = "GENERAL"

                hyps = p.get("hypotheses") or []
                try:
                    if op == "CREATE_LINK" and hyps and p.get("target_link_id") is None:
                        clean_hyps = []
                        for h in list(hyps)[:MAX_FAN_OUT]:
                            if not isinstance(h, dict) or not h.get("target"):
                                continue
                            h_rel = h.get("relation") or rel
                            try:
                                self.memgraph.resolve_relation(h_rel, allow_unknown=False)
                            except ValueError:
                                continue
                            clean_hyps.append({
                                "relation": h_rel,
                                "target": h["target"],
                                "category": str(h.get("category") or cat).upper(),
                                "sign": h.get("sign", 1),
                            })
                        res = self.memgraph.record_with_hypotheses(
                            src, rel, p["target"], hypotheses=clean_hyps,
                            category=cat, context_tags=p.get("context_tags") or (),
                            quote=safe_text[:200], ts=now, owner=link_owner, scope=scope,
                            certainty=certainty,
                        )
                        results.append(res["primary"])
                    else:
                        clean_patch = dict({k: v for k, v in p.items() if v is not None}, op=op, source=src, category=cat,
                                           confidence=conf, certainty=certainty, quote=safe_text[:200])
                        res = self.memgraph.apply_patch(clean_patch, ts=now, owner=link_owner, scope=scope)
                        results.append(res)
                except Exception:  # noqa: BLE001 - one bad patch never aborts valid siblings
                    continue

            return {"applied": len(results), "results": results}


# ---- Offline Janitor (Overnight Audit, Decay, Compaction, Backfill) & Flywheel Export ---------------------------
JANITOR_AUDIT_SYSTEM = (
    "You audit a flagged memory graph mutation made by a smaller model. Decide whether the write is accurate "
    "or should be reverted back to its before_state.\n"
    'Reply with JSON only: {"verdict": "approve" or "revert", "reason": "short reason", '
    '"corrected_patch": null or corrected JSON patch}.'
)

GOLDEN_REPLAY_EXAMPLES = (
    # ---- [RETRIEVE] routing examples across all 15 categories & temporal scopes ---------------------------------
    {
        "mode": "[RETRIEVE]",
        "input": "What spicy dinner should I make tonight?",
        "output": {"target_categories": ["FOOD"], "extracted_entities": [], "context_tags": ["evening"], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "How much do I sleep on weekends?",
        "output": {"target_categories": ["SLEEP"], "extracted_entities": ["sleep"], "context_tags": ["weekend"], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "Is there anything in Thai curry I need to watch out for?",
        "output": {"target_categories": ["HEALTH", "FOOD"], "extracted_entities": ["thai curry"], "context_tags": [], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "How should I set the living room lamps for movie night?",
        "output": {"target_categories": ["LIGHTING", "PREFERENCES"], "extracted_entities": ["living room lamps"], "context_tags": ["evening"], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "What temperature do we keep the bedroom at night?",
        "output": {"target_categories": ["HOME", "SLEEP"], "extracted_entities": ["bedroom", "temperature"], "context_tags": ["night"], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "What workouts do I usually do on weekday mornings?",
        "output": {"target_categories": ["ACTIVITY", "HABITS"], "extracted_entities": ["workouts"], "context_tags": ["morning", "weekday"], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "Where did I use to work before my current job?",
        "output": {"target_categories": ["CAREER"], "extracted_entities": ["work"], "context_tags": [], "temporal_scope": "HISTORICAL"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "Which city did we move here from?",
        "output": {"target_categories": ["LOCATION"], "extracted_entities": ["city"], "context_tags": [], "temporal_scope": "HISTORICAL"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "What kind of coffee does my sister like?",
        "output": {"target_categories": ["RELATIONSHIPS", "FOOD"], "extracted_entities": ["sister", "coffee"], "context_tags": [], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "What tools do I still need for the solar workshop project?",
        "output": {"target_categories": ["PROJECTS"], "extracted_entities": ["solar workshop"], "context_tags": [], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "What woodworking or 3D printing ideas connect to my garden beds?",
        "output": {"target_categories": ["HOBBIES", "IDEAS", "PROJECTS"], "extracted_entities": ["woodworking", "3d printing", "garden beds"], "context_tags": [], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "Why have I been waking up tired after late espresso?",
        "output": {"target_categories": ["SLEEP", "HEALTH", "HABITS"], "extracted_entities": ["espresso", "sleep"], "context_tags": ["evening"], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "What books or podcasts am I into lately?",
        "output": {"target_categories": ["HOBBIES", "PREFERENCES"], "extracted_entities": ["books", "podcasts"], "context_tags": [], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "What was my running baseline last summer?",
        "output": {"target_categories": ["ACTIVITY"], "extracted_entities": ["running"], "context_tags": ["summer"], "temporal_scope": "HISTORICAL"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "Brainstorm weekend DIY ideas using the spare walnut boards.",
        "output": {"target_categories": ["IDEAS", "HOBBIES", "PROJECTS"], "extracted_entities": ["walnut boards"], "context_tags": ["weekend"], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "How does my morning routine affect my focus at work?",
        "output": {"target_categories": ["HABITS", "CAREER"], "extracted_entities": ["morning routine", "focus"], "context_tags": ["morning"], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "Do I avoid dairy or gluten when baking sourdough?",
        "output": {"target_categories": ["HEALTH", "FOOD", "HOBBIES"], "extracted_entities": ["dairy", "gluten", "sourdough"], "context_tags": [], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "Where is our family cabin located and who goes with us?",
        "output": {"target_categories": ["LOCATION", "RELATIONSHIPS"], "extracted_entities": ["family cabin"], "context_tags": [], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "What general notes do I have about the boiler maintenance?",
        "output": {"target_categories": ["HOME", "GENERAL"], "extracted_entities": ["boiler"], "context_tags": [], "temporal_scope": "CURRENT_STATE"},
        "golden": True,
    },
    {
        "mode": "[RETRIEVE]",
        "input": "What did I used to hate eating as a kid?",
        "output": {"target_categories": ["FOOD", "PREFERENCES"], "extracted_entities": [], "context_tags": [], "temporal_scope": "HISTORICAL"},
        "golden": True,
    },
    # ---- [INGEST] positive examples: preferences, health, habits, career, location, relationships ----------------
    {
        "mode": "[INGEST]",
        "input": "I'm allergic to peanuts.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "ALLERGIC_TO", "target": "peanuts", "certainty": 1.0, "evidence": "direct", "category": "HEALTH"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I love Kung Pao chicken.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "LIKES", "target": "kung pao chicken", "certainty": 1.0, "evidence": "direct", "category": "FOOD", "hypotheses": [{"relation": "LIKES", "target": "chinese", "category": "FOOD"}, {"relation": "LIKES", "target": "spicy savory", "category": "FOOD"}]}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I can't stand cilantro in tacos.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "DISLIKES", "target": "cilantro", "certainty": 1.0, "evidence": "direct", "category": "FOOD"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I prefer warm dim lighting in the living room after 8pm.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "PREFERS", "target": "warm dim lighting", "certainty": 1.0, "evidence": "direct", "category": "LIGHTING", "context_tags": ["evening", "living room"]}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I avoid caffeine after 2pm because it wrecks my sleep.",
        "output": {"patches": [
            {"op": "CREATE_LINK", "source": "user", "relation": "AVOIDS", "target": "afternoon caffeine", "certainty": 1.0, "evidence": "direct", "category": "HEALTH", "context_tags": ["afternoon"]},
            {"op": "CREATE_LINK", "source": "afternoon caffeine", "relation": "AFFECTS", "target": "sleep", "certainty": 0.9, "evidence": "direct", "category": "SLEEP"},
        ]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I usually walk 8,000 steps before work every weekday.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "HABIT", "target": "morning walk", "certainty": 0.95, "evidence": "direct", "category": "ACTIVITY", "value": 8000, "unit": "steps", "context_tags": ["morning", "weekday"]}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "My normal resting heart rate is around 58 bpm.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "BASELINE", "target": "resting heart rate", "certainty": 0.95, "evidence": "direct", "category": "HEALTH", "value": 58, "unit": "bpm"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I normally get 7.5 hours of sleep on weeknights.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "BASELINE", "target": "sleep duration", "certainty": 0.95, "evidence": "direct", "category": "SLEEP", "value": 7.5, "unit": "hours", "context_tags": ["weekday"]}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "We live in Portland now.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "LIVES_IN", "target": "portland", "certainty": 1.0, "evidence": "direct", "category": "LOCATION"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I work at Northstar Robotics as a firmware engineer.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "WORKS_AT", "target": "northstar robotics", "certainty": 1.0, "evidence": "direct", "category": "CAREER"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "We keep the bedroom thermostat at 66 degrees overnight.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "bedroom thermostat", "relation": "AT", "target": "66 degrees", "certainty": 0.95, "evidence": "direct", "category": "HOME", "value": 66, "unit": "F", "context_tags": ["night"]}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "My partner Maya is vegetarian.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "maya", "relation": "PREFERS", "target": "vegetarian food", "certainty": 1.0, "evidence": "direct", "category": "RELATIONSHIPS"}]},
        "golden": True,
    },
    # ---- [INGEST] structural, causal, project, hobby & idea connection examples ---------------------------------
    {
        "mode": "[INGEST]",
        "input": "I'm building a solar-powered battery cart for the garage workshop.",
        "output": {"patches": [
            {"op": "CREATE_LINK", "source": "user", "relation": "RELATED_TO", "target": "solar battery cart", "certainty": 1.0, "evidence": "direct", "category": "PROJECTS", "hypotheses": [{"relation": "LIKES", "target": "solar diy", "category": "HOBBIES"}]},
            {"op": "CREATE_LINK", "source": "solar battery cart", "relation": "PART_OF", "target": "garage workshop", "certainty": 0.95, "evidence": "direct", "category": "PROJECTS"},
        ]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "The greenhouse irrigation project requires a 12V solenoid valve and moisture sensors.",
        "output": {"patches": [
            {"op": "CREATE_LINK", "source": "greenhouse irrigation", "relation": "REQUIRES", "target": "12v solenoid valve", "certainty": 1.0, "evidence": "direct", "category": "PROJECTS"},
            {"op": "CREATE_LINK", "source": "greenhouse irrigation", "relation": "REQUIRES", "target": "moisture sensors", "certainty": 1.0, "evidence": "direct", "category": "PROJECTS"},
        ]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Late heavy dinners always correlate with bad deep sleep for me.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "late heavy dinner", "relation": "CORRELATES_WITH", "target": "poor deep sleep", "certainty": 0.9, "evidence": "direct", "category": "SLEEP"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I love weekend woodworking and making hand-cut dovetail boxes.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "LIKES", "target": "woodworking", "certainty": 1.0, "evidence": "direct", "category": "HOBBIES", "context_tags": ["weekend"], "hypotheses": [{"relation": "RELATED_TO", "target": "dovetail joinery", "category": "HOBBIES"}]}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Idea: combine my 3D printer with cedar slats to make modular herb planters.",
        "output": {"patches": [
            {"op": "CREATE_LINK", "source": "modular herb planters", "relation": "REQUIRES", "target": "3d printer", "certainty": 0.85, "evidence": "direct", "category": "IDEAS"},
            {"op": "CREATE_LINK", "source": "modular herb planters", "relation": "RELATED_TO", "target": "cedar slats", "certainty": 0.85, "evidence": "direct", "category": "IDEAS"},
        ]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I practice classical guitar during my lunch break.",
        "output": {"patches": [
            {"op": "CREATE_LINK", "source": "user", "relation": "HABIT", "target": "classical guitar", "certainty": 0.95, "evidence": "direct", "category": "HOBBIES"},
            {"op": "CREATE_LINK", "source": "classical guitar", "relation": "DURING", "target": "lunch break", "certainty": 0.9, "evidence": "direct", "category": "HABITS"},
        ]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Our kitchen remodel includes under-cabinet LED strips and a quiet range hood.",
        "output": {"patches": [
            {"op": "CREATE_LINK", "source": "under-cabinet led strips", "relation": "PART_OF", "target": "kitchen remodel", "certainty": 0.95, "evidence": "direct", "category": "PROJECTS"},
            {"op": "CREATE_LINK", "source": "quiet range hood", "relation": "PART_OF", "target": "kitchen remodel", "certainty": 0.95, "evidence": "direct", "category": "PROJECTS"},
        ]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Heavy deadlifts on Fridays leave my lower back tight for Saturday trail runs.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "friday deadlifts", "relation": "AFFECTS", "target": "saturday trail runs", "certainty": 0.9, "evidence": "direct", "category": "ACTIVITY"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Bambu P1S is the same machine I call the workshop printer.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "bambu p1s", "relation": "SAME_AS", "target": "workshop printer", "certainty": 1.0, "evidence": "direct", "category": "HOBBIES"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "We switched from gas lawn care to an electric mower this spring.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "electric mower", "relation": "SUPERSEDES", "target": "gas lawn care", "certainty": 0.95, "evidence": "direct", "category": "HOME"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I enjoy baking crusty sourdough boules on Sunday mornings.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "LIKES", "target": "baking sourdough", "certainty": 1.0, "evidence": "direct", "category": "HOBBIES", "context_tags": ["sunday", "morning"]}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "I prefer dark-roast pour-over coffee over espresso.",
        "output": {"patches": [{"op": "CREATE_LINK", "source": "user", "relation": "PREFERS", "target": "dark-roast pour-over coffee", "certainty": 1.0, "evidence": "direct", "category": "FOOD"}]},
        "golden": True,
    },
    # ---- [INGEST] BOLSTER / DEMOTE with candidate links ----------------------------------------------------------
    {
        "mode": "[INGEST]",
        "input": "Yes, I really do love spicy ramen.\nCANDIDATES: [#12 user LIKES ramen]",
        "output": {"patches": [{"op": "BOLSTER", "target_link_id": 12, "source": "user", "relation": "LIKES", "target": "ramen", "certainty": 1.0, "evidence": "direct", "category": "FOOD"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Actually I stopped drinking cow milk, I can't tolerate lactose anymore.\nCANDIDATES: [#19 user LIKES milk]",
        "output": {"patches": [
            {"op": "DEMOTE", "target_link_id": 19, "source": "user", "relation": "LIKES", "target": "milk", "certainty": 1.0, "evidence": "direct", "category": "FOOD"},
            {"op": "CREATE_LINK", "source": "user", "relation": "AVOIDS", "target": "lactose", "certainty": 1.0, "evidence": "direct", "category": "HEALTH"},
        ]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Forget the pergola idea, we aren't building it.\nCANDIDATES: [#41 user RELATED_TO backyard pergola]",
        "output": {"patches": [{"op": "DEMOTE", "target_link_id": 41, "source": "user", "relation": "RELATED_TO", "target": "backyard pergola", "certainty": 1.0, "evidence": "direct", "category": "PROJECTS"}]},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Confirmed, I still jog every Tuesday and Thursday morning.\nCANDIDATES: [#7 user HABIT morning jog]",
        "output": {"patches": [{"op": "BOLSTER", "target_link_id": 7, "source": "user", "relation": "HABIT", "target": "morning jog", "certainty": 1.0, "evidence": "direct", "category": "ACTIVITY"}]},
        "golden": True,
    },
    # ---- [INGEST] hard negatives: jokes, hypotheticals, questions, commands, secrets, third-party chatter --------
    {
        "mode": "[INGEST]",
        "input": "If I lived in Tokyo, I'd eat ramen every day lol jk.",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Turn off the kitchen lights and lock the front door.",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "What's the weather like tomorrow morning?",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "What is the boiling point of ethanol?",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "My bank PIN is 8492 and the alarm code is 1104.",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "The wifi password is maple-cedar-44.",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "My coworker Bob said he hates Mondays and loves golf.",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Imagine if we raised penguins in the backyard, haha.",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Thanks, that was helpful!",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Remind me to buy milk at 5pm today.",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Do you think I should try rock climbing sometime?",
        "output": {"patches": []},
        "golden": True,
    },
    {
        "mode": "[INGEST]",
        "input": "Good morning, what's on my calendar?",
        "output": {"patches": []},
        "golden": True,
    },
)


class Janitor:
    """Offline Janitor for Overnight upkeep: passive decay, compaction-first storage caps,
    targeted flagged-staging audit with deterministic rollback, and optional small-batch backfill."""

    DEFAULT_MAX_EPISODES = 5000
    DEFAULT_MAX_LINKS = 2000

    def __init__(self, memgraph):
        self.memgraph = memgraph

    async def audit_staging(self, model, limit=20, timeout=20.0):
        """Audit ONLY flagged pending staging rows (CONTESTED, 0.85 boundary, loop_back, confidence < 0.70)."""
        if model is None:
            return {"audited": 0, "approved": 0, "reverted": 0, "kept_pending": 0}
        from .privacy import is_cloud, mask_all

        flagged = self.memgraph.flagged_staging(limit=limit)
        approved = reverted = kept = 0
        for row in flagged:
            payload = {
                "op": row["op"],
                "flag_reasons": row["flag_reasons"],
                "confidence": row["confidence"],
                "patch": row["patch"],
                "before_state": row["before_state"],
                "after_state": row["after_state"],
            }
            msg = json.dumps(payload, default=str)[:2000]
            if is_cloud(model):
                msg = mask_all(msg)
            from .models import chat_json
            audit_schema = {
                "type": "object",
                "properties": {
                    "verdict": {"type": "string", "enum": ["approve", "revert"]},
                    "reason": {"type": "string"},
                    "corrected_patch": {"type": ["object", "null"]},
                },
                "required": ["verdict", "reason"],
            }
            try:
                r = await asyncio.wait_for(
                    chat_json(model, JANITOR_AUDIT_SYSTEM, [{"role": "user", "content": msg}],
                              schema=audit_schema, max_tokens=200, temperature=0),
                    timeout,
                )
                dec = self.memgraph._parse_json_obj(r.get("text") if isinstance(r, dict) else str(r))
            except Exception:  # noqa: BLE001
                kept += 1
                continue
            verdict = str((dec or {}).get("verdict") or "").strip().lower()
            reason = str((dec or {}).get("reason") or "")[:300]
            corr = (dec or {}).get("corrected_patch")
            note = json.dumps({"reason": reason, "corrected_patch": corr}) if corr else reason
            if verdict == "approve":
                with self.memgraph.store.lock:
                    self.memgraph.store.db.execute(
                        "UPDATE mg_staging SET audit_status='approved', reason=? WHERE id=?",
                        (note, row["id"]),
                    )
                    self.memgraph.store.db.commit()
                approved += 1
            elif verdict == "revert":
                self.memgraph.revert_staging(row["id"])
                with self.memgraph.store.lock:
                    self.memgraph.store.db.execute(
                        "UPDATE mg_staging SET reason=? WHERE id=?",
                        (note, row["id"]),
                    )
                    self.memgraph.store.db.commit()
                reverted += 1
            else:
                kept += 1
        return {"audited": approved + reverted + kept, "approved": approved, "reverted": reverted, "kept_pending": kept}

    async def backfill_notes(self, model, limit=10):
        """Optional small-batch cold-start backfill from existing active notes in items (respecting privacy/secrets)."""
        if model is None or limit <= 0:
            return {"checked": 0, "applied": 0}
        cursor = int(self.memgraph.store.kv_get("memgraph_backfill_cursor") or 0)
        rows = self.memgraph.store.db.execute(
            "SELECT id, title, body, created, source, meta FROM items "
            "WHERE id > ? AND status='active' AND kind NOT IN ('procedure','thing') "
            "AND source NOT IN ('email','home','automations','calendar','ticktick') "
            "AND source NOT LIKE 'pack:%' ORDER BY id ASC LIMIT ?",
            (cursor, int(limit)),
        ).fetchall()
        if not rows:
            return {"checked": 0, "applied": 0}
        arch = Archivist(self.memgraph)
        applied = 0
        last_id = cursor
        for r in rows:
            last_id = r["id"]
            meta = json.loads(r["meta"] or "{}")
            if meta.get("sensitive") or meta.get("secret") or meta.get("held"):
                continue
            text = (r["body"] or r["title"] or "").strip()
            owner = meta.get("owner") if meta.get("scope") == "personal" else None
            res = await arch.process_turn(text, owner=owner, ts=r["created"], model=model)
            applied += int(res.get("applied") or 0)
        self.memgraph.store.kv_set("memgraph_backfill_cursor", last_id)
        return {"checked": len(rows), "applied": applied, "cursor": last_id}

    SYNTHESIS_SYSTEM = (
        "You read a short set of recent household notes and graph facts and identify up to 3 genuine, useful "
        "connections or grounded ideas that link TWO distinct concepts present in the notes.\n"
        "Rules:\n"
        "- Only connect concepts that ACTUALLY appear in the notes below. Never invent facts, tools, dates, or people.\n"
        "- Skip trivial restatements; focus on complementary ideas, shared constraints, dependencies, or patterns.\n"
        "- Keep each note/insight under 160 characters.\n"
        'Reply with JSON only: {"connections": [{"source": "concept A", "target": "concept B", '
        '"relation": "RELATED_TO|REQUIRES|AFFECTS|CORRELATES_WITH|PART_OF", "category": "IDEAS|PROJECTS|HOBBIES|HOME|FOOD|HEALTH|HABITS", '
        '"insight": "short grounded connection or idea"}]}. If none stand out, reply {"connections": []}.'
    )

    def _discover_structural_bridges(self, *, max_pairs=10, now=None):
        """Deterministic, zero-LLM bridge discovery: finds pairs of active non-user nodes sharing >= 2 structural,
        attribute, or causal neighbors within compatible privacy scopes, and records tentative inferred RELATED_TO
        links so associative retrieval can bridge them later."""
        t = float(self.memgraph.clock() if now is None else now)
        rows = self.memgraph.store.db.execute(
            "SELECT * FROM mg_links WHERE dormant=0 AND relation IN "
            "('HAS_ATTRIBUTE','PART_OF','REQUIRES','AFFECTS','CORRELATES_WITH','AT','DURING')"
        ).fetchall()
        # Group non-user nodes -> {(neighbor_id, relation)} and track direct pairs + node metadata
        node_info = {}
        def _ninfo(nid):
            if nid not in node_info:
                node_info[nid] = self.memgraph.get_node(nid)
            return node_info[nid]

        direct = set()
        nbrs_by_node = {}  # (node_id, scope, owner_low) -> set of shared neighbor_ids
        for r in self.memgraph.store.db.execute("SELECT source_id, target_id FROM mg_links WHERE dormant=0"):
            direct.add((min(r["source_id"], r["target_id"]), max(r["source_id"], r["target_id"])))

        for r in rows:
            s_node, t_node = _ninfo(r["source_id"]), _ninfo(r["target_id"])
            if not s_node or not t_node:
                continue
            if s_node["canonical_name"] == "user" or t_node["canonical_name"] == "user":
                continue
            scope_key = (r["scope"], (r["owner"] or "").lower())
            nbrs_by_node.setdefault((r["source_id"], scope_key), set()).add(r["target_id"])
            nbrs_by_node.setdefault((r["target_id"], scope_key), set()).add(r["source_id"])

        # Group by scope_key so personal data never mixes across owners
        by_scope = {}
        for (nid, sk), nset in nbrs_by_node.items():
            if len(nset) >= 2:
                by_scope.setdefault(sk, []).append((nid, nset))

        created = 0
        for (scope, owner_low), entries in by_scope.items():
            entries.sort(key=lambda x: x[0])
            candidates = []
            for i in range(len(entries)):
                id_a, set_a = entries[i]
                for j in range(i + 1, len(entries)):
                    id_b, set_b = entries[j]
                    if (min(id_a, id_b), max(id_a, id_b)) in direct:
                        continue
                    shared = set_a & set_b
                    if len(shared) >= 2:
                        candidates.append((len(shared), id_a, id_b, shared))
            candidates.sort(key=lambda x: -x[0])
            for _, id_a, id_b, shared in candidates[:max_pairs]:
                na, nb = _ninfo(id_a), _ninfo(id_b)
                if not na or not nb:
                    continue
                via_names = [(_ninfo(x) or {}).get("canonical_name", "") for x in sorted(shared)[:3]]
                via_names = [v for v in via_names if v]
                cat = na["category"] if na["category"] == nb["category"] else "IDEAS"
                owner_val = na["owner"] if scope == "personal" else None
                res = self.memgraph.observe(
                    na["canonical_name"], "RELATED_TO", nb["canonical_name"],
                    evidence=EVIDENCE_INFERRED, category=cat,
                    source_ref=f"bridge:{min(id_a, id_b)}:{max(id_a, id_b)}",
                    quote=f"Shared links via {', '.join(via_names)}"[:180],
                    ts=t, owner=owner_val, scope=scope, record_staging=False,
                )
                if res.get("changed"):
                    created += 1
                    direct.add((min(id_a, id_b), max(id_a, id_b)))
                if created >= max_pairs:
                    return created
        return created

    async def discover_connections(self, model=None, *, max_pairs=10, note_days=14, now=None, synthesize=False):
        """Discover cross-note and cross-graph associative links overnight.
        1. Deterministic (always runs, zero LLM cost): note concept-link backfill + note co-occurrence graph linking +
           structural MemGraph bridge discovery.
        2. Optional LLM synthesis (`synthesize=True` and `model` provided): proposes up to 3 grounded cross-note
           connections per privacy bucket, secret-scrubbed and validated against actual notes."""
        t = float(self.memgraph.clock() if now is None else now)
        note_links = 0
        if hasattr(self.memgraph.store, "backfill_concept_links"):
            try:
                bf = self.memgraph.store.backfill_concept_links(days=max(14, int(note_days)), limit=80)
                note_links = int(bf.get("links_added") or 0)
            except Exception:  # noqa: BLE001
                note_links = 0
        cooccur_links = 0
        try:
            since_co = t - max(14, int(note_days)) * 86400
            co_rows = self.memgraph.store.db.execute(
                "SELECT id, title, body, created, meta FROM items WHERE status='active' AND created >= ? "
                "AND kind NOT IN ('procedure','thing') "
                "AND source NOT IN ('home','automations','calendar','ticktick','habits','tidy','evening') "
                "AND source NOT LIKE 'pack:%' ORDER BY id DESC LIMIT 60",
                (since_co,),
            ).fetchall()
            for cr in co_rows:
                try:
                    cm = json.loads(cr["meta"] or "{}")
                except ValueError:
                    cm = {}
                if cm.get("secret") or cm.get("sensitive") or cm.get("held"):
                    continue
                cscope = cm.get("scope") or "household"
                cowner = cm.get("owner") if cscope == "personal" else None
                cooccur_links += self.memgraph.link_note_cooccurrences(
                    f"{cr['title'] or ''} {cr['body'] or ''}".strip(),
                    owner=cowner, scope=cscope, source_ref=f"note_cooccur:{cr['id']}", ts=t,
                )
        except Exception:  # noqa: BLE001
            pass
        graph_bridges = self._discover_structural_bridges(max_pairs=max_pairs, now=t) + cooccur_links
        synthesized = 0

        if synthesize and model is not None:
            from .privacy import mask_all
            since = t - max(1, int(note_days)) * 86400
            rows = self.memgraph.store.db.execute(
                "SELECT id, title, body, shelf, meta FROM items WHERE status='active' AND created >= ? "
                "AND kind NOT IN ('procedure','thing') "
                "AND source NOT IN ('home','automations','calendar','ticktick','habits','tidy','evening') "
                "AND source NOT LIKE 'pack:%' ORDER BY id DESC LIMIT 40",
                (since,),
            ).fetchall()
            buckets = {}
            for r in rows:
                try:
                    meta = json.loads(r["meta"] or "{}")
                except ValueError:
                    meta = {}
                if meta.get("secret") or meta.get("sensitive") or meta.get("held"):
                    continue
                scope = meta.get("scope") or "household"
                owner = meta.get("owner") if scope == "personal" else None
                buckets.setdefault((scope, owner), []).append(r)

            allowed_rels = {"RELATED_TO", "REQUIRES", "AFFECTS", "CORRELATES_WITH", "PART_OF"}
            for (scope, owner), items in buckets.items():
                if len(items) < 3:
                    continue
                lines = []
                corpus_low = ""
                for it in items[:15]:
                    snippet = mask_all(f"{it['title']}: {it['body'][:160]}")
                    lines.append(f"- [{it['shelf']}] {snippet}")
                    corpus_low += " " + snippet.lower()
                prompt = "Recent notes:\n" + "\n".join(lines)
                from .models import chat_json
                synth_schema = {
                    "type": "object",
                    "properties": {
                        "connections": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "source": {"type": "string"},
                                    "target": {"type": "string"},
                                    "relation": {"type": "string", "enum": sorted(allowed_rels)},
                                    "category": {"type": "string"},
                                    "reason": {"type": "string"},
                                },
                                "required": ["source", "target", "relation"],
                            },
                        }
                    },
                    "required": ["connections"],
                }
                try:
                    r = await asyncio.wait_for(
                        chat_json(model, self.SYNTHESIS_SYSTEM, [{"role": "user", "content": prompt}],
                                  schema=synth_schema, max_tokens=320, temperature=0.2),
                        25.0,
                    )
                    parsed = self.memgraph._parse_json_obj(r.get("text") if isinstance(r, dict) else str(r))
                except Exception:  # noqa: BLE001
                    continue
                conns = (parsed or {}).get("connections")
                if not isinstance(conns, list):
                    continue
                for c in conns[:3]:
                    if not isinstance(c, dict):
                        continue
                    src = normalize_name(c.get("source"))
                    tgt = normalize_name(c.get("target"))
                    rel = normalize_relation_key(c.get("relation") or "RELATED_TO")
                    if not src or not tgt or src == tgt or src == "user" or tgt == "user" or rel not in allowed_rels:
                        continue
                    # Grounding check: key words from both concepts must appear in the actual notes!
                    src_toks = [w for w in re.findall(r"[a-z0-9]{3,}", src) if w not in LOOP_BACK_STOP]
                    tgt_toks = [w for w in re.findall(r"[a-z0-9]{3,}", tgt) if w not in LOOP_BACK_STOP]
                    if not src_toks or not tgt_toks:
                        continue
                    if not any(w in corpus_low for w in src_toks) or not any(w in corpus_low for w in tgt_toks):
                        continue
                    cat = str(c.get("category") or "IDEAS").upper()
                    if cat not in CATEGORIES:
                        cat = "IDEAS"
                    insight = mask_all(str(c.get("insight") or ""))[:180]
                    res = self.memgraph.observe(
                        src, rel, tgt,
                        evidence=EVIDENCE_INFERRED, category=cat,
                        source_ref=f"overnight_synthesis:{iso_day(t)}:{src}:{tgt}",
                        quote=insight, ts=t, owner=owner, scope=scope, record_staging=False,
                    )
                    if res.get("changed"):
                        synthesized += 1

        return {"note_links": note_links, "graph_bridges": graph_bridges, "synthesized": synthesized}

    async def run_nightly(self, model=None, *, max_episodes=None, max_links=None,
                          audit_limit=20, backfill_limit=0, discover=True, synthesize=False, now=None):
        """Run nightly graph upkeep: passive decay -> storage-cap compaction/eviction -> flagged staging audit ->
        associative connection discovery."""
        t = float(self.memgraph.clock() if now is None else now)
        decay = self.memgraph.decay_sweep(now=t)
        self.memgraph.retire_unnamed(now=t)
        cap = self.memgraph.enforce_storage_cap(
            max_episodes=self.DEFAULT_MAX_EPISODES if max_episodes is None else int(max_episodes),
            max_links=self.DEFAULT_MAX_LINKS if max_links is None else int(max_links),
            now=t,
        )
        audit = await self.audit_staging(model, limit=audit_limit) if model is not None else {
            "audited": 0, "approved": 0, "reverted": 0, "kept_pending": 0
        }
        out = {"decay": decay, "storage": cap, "audit": audit}
        if discover:
            out["connections"] = await self.discover_connections(
                model=model if synthesize else None, now=t, synthesize=bool(synthesize and model is not None),
            )
        if backfill_limit and model is not None:
            out["backfill"] = await self.backfill_notes(model, limit=backfill_limit)
        return out


def export_training_dataset(memgraph, *, output_path=None, max_examples=500, replay_ratio=0.30):
    """Export audited staging decisions & true-positive loop-back misses as a secret-scrubbed 70/30
    (new corrections / golden replay) dual-mode JSONL dataset for LoRA fine-tuning."""
    from .privacy import mask_all, mask_deep

    rows = memgraph.store.db.execute(
        "SELECT * FROM mg_staging WHERE audit_status IN ('approved', 'reverted') "
        "OR (op='LOOP_BACK_HIT' AND flagged=1) ORDER BY ts DESC LIMIT ?",
        (int(max_examples),),
    ).fetchall()

    fresh = []
    for r in rows:
        patch = json.loads(r["patch"] or "{}")
        if r["op"] == "LOOP_BACK_HIT":
            q = mask_all(str(patch.get("question") or ""))
            fresh.append({
                "mode": "[RETRIEVE]",
                "input": q,
                "output": {"recovered_link_ids": patch.get("link_ids") or []},
                "audit_status": r["audit_status"],
                "golden": False,
            })
        else:
            q = mask_all(str(patch.get("quote") or f"{patch.get('source', 'user')} {patch.get('relation', '')} {patch.get('target', '')}"))
            target_out = {"patches": [patch]} if r["audit_status"] == "approved" else {"patches": []}
            if r["audit_status"] == "reverted" and r["reason"]:
                try:
                    meta_r = json.loads(r["reason"])
                    if isinstance(meta_r, dict) and meta_r.get("corrected_patch"):
                        target_out = {"patches": [meta_r["corrected_patch"]]}
                except ValueError:
                    pass
            fresh.append({
                "mode": "[INGEST]",
                "input": q,
                "output": mask_deep(target_out),
                "audit_status": r["audit_status"],
                "golden": False,
            })

    # Mix replay anchors to achieve ~replay_ratio (default 30% golden replay / 70% new corrections)
    ratio = max(0.0, min(0.5, float(replay_ratio)))
    if fresh and ratio > 0:
        n_replay = max(1, int(round(len(fresh) * ratio / (1.0 - ratio))))
    else:
        n_replay = len(GOLDEN_REPLAY_EXAMPLES) if ratio > 0 else 0
    replay = [dict(GOLDEN_REPLAY_EXAMPLES[i % len(GOLDEN_REPLAY_EXAMPLES)]) for i in range(n_replay)]
    records = fresh + replay

    if output_path:
        with open(output_path, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    return {
        "total": len(records),
        "fresh": len(fresh),
        "replay": len(replay),
        "replay_share": round(len(replay) / len(records), 3) if records else 0.0,
        "records": records,
    }


def eval_regression_gate(candidate, baseline, *, min_delta=0.02, max_hallucination=0.05):
    """Deterministic LoRA promotion gate: requires >= +2% accuracy/F1 gain over baseline,
    zero regression on golden replay, and hallucination rate <= 5%."""
    c_acc = float(candidate.get("accuracy", 0.0))
    b_acc = float(baseline.get("accuracy", 0.0))
    c_gold = float(candidate.get("golden_score", 1.0))
    b_gold = float(baseline.get("golden_score", 1.0))
    c_hall = float(candidate.get("hallucination_rate", 0.0))

    reasons = []
    if c_acc - b_acc < float(min_delta) - 1e-9:
        reasons.append(f"accuracy gain {c_acc - b_acc:+.3f} < required +{min_delta:.3f}")
    if c_gold < b_gold - 1e-9:
        reasons.append(f"golden replay regressed ({c_gold:.3f} < {b_gold:.3f})")
    if c_hall > float(max_hallucination) + 1e-9:
        reasons.append(f"hallucination rate {c_hall:.3f} > max {max_hallucination:.3f}")
    return {
        "promote": not reasons,
        "delta": round(c_acc - b_acc, 4),
        "reasons": reasons,
    }

