"""Web lookups for current facts (#55): when a question asks about the world as it is now ("what's the price of",
"latest version of", "is X still open", "news about") and the memory has nothing good, a few search results are
added to the context, dated and with their links, so the model can answer and say where it came from.

Option `web_search`: "" (off), "searxng" (option `web_search_url`, your own SearXNG with JSON output on) or "brave"
(option `web_search_key`). Only the question goes out, and never one that holds a secret or a household member's
name; nothing from your notes is sent.
"""
import logging
import re
from datetime import datetime

log = logging.getLogger("homemind.web")

CURRENT = re.compile(
    r"\b(?:current(?:ly)?|latest|newest|today'?s?|right now|these days|this (?:week|month|year)|news|price of|cost of|"
    r"how much (?:is|does|are)|still (?:open|available|alive|running|on sale)|open (?:today|now|on)|weather|forecast|"
    r"who (?:is|are) the (?:current |new )?(?:ceo|president|prime minister|mayor|governor|owner|head|coach)|"
    r"exchange rate|stock|score|released?|version of|recall(?:ed)? on|opening hours|hours for)\b", re.I)
PERSONAL = re.compile(r"\b(?:my|our|mine|ours|i|me|we|us)\b", re.I)
RESULTS = 3


def wants(question, weak):
    """A question about the world now that the memory couldn't answer well (and isn't about the household)."""
    q = question or ""
    if not CURRENT.search(q):
        return False
    if PERSONAL.search(q) and not re.search(r"\b(?:price|cost|weather|forecast|news|open|hours|recall)", q, re.I):
        return False          # "what's my current router password" is a memory question, not a web one
    return bool(weak)


def safe_to_send(question, people=()):
    from .privacy import is_sensitive
    if is_sensitive(question):
        return False
    low = question.lower()
    return not any(p and re.search(rf"\b{re.escape(p.lower())}\b", low) for p in people)


_FILLER_LEAD = re.compile(
    r"^\s*(?:(?:hey|ok|okay)\s+\w+[,.!]?\s+)?"
    r"(?:please\s+|can you\s+|could you\s+|would you\s+|tell me\s+|check\s+|look up\s+|search(?: for)?\s+)+",
    re.I,
)
_FILLER_TAIL = re.compile(r"\s*\b(?:right now|currently|please|for me)\b[\s?.!]*$", re.I)


def clean_query(question):
    """Strip conversational filler ('hey jeeves, can you tell me ... right now?') while leaving clean questions verbatim."""
    raw = re.sub(r"\s+", " ", (question or "").strip())
    q = _FILLER_LEAD.sub("", raw).strip()
    q = _FILLER_TAIL.sub("", q).strip()
    if q == raw:
        return raw
    q = q.strip(" ?.!,'\"")
    return q if len(q.split()) >= 2 else raw


def _domain(url):
    from urllib.parse import urlsplit
    try:
        host = (urlsplit(url or "").hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:  # noqa: BLE001
        return ""


def _select_results(query, rows, limit=RESULTS):
    """Deduplicate by domain and prefer results whose title/snippet match the query's content words."""
    qw = {w for w in re.findall(r"[a-z0-9]{3,}", (query or "").lower())
          if w not in {"the", "and", "for", "what", "when", "where", "who", "how", "are", "was", "does", "current", "latest"}}
    seen_doms = set()
    scored = []
    for idx, r in enumerate(rows or ()):
        dom = _domain(r.get("url"))
        if dom and dom in seen_doms:
            continue
        if dom:
            seen_doms.add(dom)
        txt = f"{r.get('title') or ''} {r.get('text') or ''}".lower()
        rw = set(re.findall(r"[a-z0-9]{3,}", txt))
        overlap = len(qw & rw) if qw else 0
        has_date = 0.5 if r.get("date") else 0.0
        # Preserve search engine rank while rewarding keyword coverage and dated snippets
        score = overlap * 1.5 + has_date - idx * 0.35
        scored.append((score, idx, r))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [r for _, _, r in scored[:limit]]


class Web:
    def __init__(self, opts, session_fn):
        self.kind = (opts.get("web_search") or "").lower()
        self.url = (opts.get("web_search_url") or "").rstrip("/")
        self.key = opts.get("web_search_key") or ""
        self.people = [p.get("name") if isinstance(p, dict) else str(p) for p in (opts.get("people") or [])]
        self.session_fn = session_fn

    @property
    def on(self):
        return (self.kind == "searxng" and bool(self.url)) or (self.kind == "brave" and bool(self.key))

    async def search(self, q):
        import aiohttp
        t = aiohttp.ClientTimeout(total=3)
        fetch_n = RESULTS * 2
        sq = clean_query(q)
        if self.kind == "searxng":
            async with self.session_fn().get(self.url + "/search", params={"q": sq, "format": "json"}, timeout=t) as r:
                r.raise_for_status()
                j = await r.json(content_type=None)
            res = j.get("results") or []
            rows = [{"title": x.get("title", ""), "url": x.get("url", ""), "text": x.get("content", ""),
                     "date": x.get("publishedDate")} for x in res[:fetch_n]]
            return _select_results(sq, rows, RESULTS)
        if self.kind == "brave":
            async with self.session_fn().get("https://api.search.brave.com/res/v1/web/search",
                                             params={"q": sq, "count": fetch_n},
                                             headers={"X-Subscription-Token": self.key, "Accept": "application/json"},
                                             timeout=t) as r:
                r.raise_for_status()
                j = await r.json(content_type=None)
            res = (j.get("web") or {}).get("results") or []
            rows = [{"title": x.get("title", ""), "url": x.get("url", ""), "text": x.get("description", ""),
                     "date": x.get("page_age") or x.get("age")} for x in res[:fetch_n]]
            return _select_results(sq, rows, RESULTS)
        return []

    async def lines(self, question, weak):
        if not self.on or not wants(question, weak) or not safe_to_send(question, self.people):
            return ""
        try:
            res = await self.search(question)
        except Exception as e:  # noqa: BLE001 - the memory still answers
            log.warning("web search: %s", e)
            return ""
        if not res:
            return ""
        today = datetime.now().strftime("%Y-%m-%d")
        clean = lambda s: re.sub(r"<[^>]+>", "", re.sub(r"\s+", " ", s or "")).strip()[:400]
        out = [f"FROM THE WEB (searched {today}; current facts, not your notes. Name the site when you use one):"]
        for x in res:
            out.append(f"- {clean(x['title'])} ({x['url']}{', ' + str(x['date'])[:10] if x.get('date') else ''}): "
                       f"{clean(x['text'])}")
        return "\n".join(out)
