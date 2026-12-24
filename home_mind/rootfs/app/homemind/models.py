"""Connections to models: small ones on other computers (Ollama, LM Studio, anything OpenAI-compatible), Claude
directly (Anthropic API), and the models Home Assistant already has set up (AI Task / conversation agents), so
Haiku can be used with no second API key.

Every model is used the same way: chat(system, messages) -> {"text", "ms", "tokens", "tokens_in", "tokens_out"}.
"""
import asyncio
import contextlib
import json
import os
import re
import logging
import time

import aiohttp

from .ha import SUPERVISOR  # noqa: E402  (overridable for local testing)

log = logging.getLogger("homemind.models")
USAGE = None        # set by the app: f(model, ok, tokens_in, tokens_out, ms) records each call (see usage.py)


class ModelError(Exception):
    pass


def _use(*a):
    if USAGE:
        try:
            USAGE(*a)
        except Exception:  # noqa: BLE001  (counting must never break a call)
            pass


class _ThinkFilter:
    """Strips <think>...</think> blocks from a token stream, even when tags split across chunks."""
    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self):
        self.buf = ""
        self.inside = False

    def feed(self, chunk):
        if not chunk:
            return ""
        self.buf += chunk
        out = []
        while self.buf:
            if self.inside:
                i = self.buf.find(self.CLOSE)
                if i >= 0:
                    self.buf = self.buf[i + len(self.CLOSE):]
                    self.inside = False
                    continue
                self.buf = self.buf[-(len(self.CLOSE) - 1):]
                break
            i = self.buf.find(self.OPEN)
            if i >= 0:
                if i:
                    out.append(self.buf[:i])
                self.buf = self.buf[i + len(self.OPEN):]
                self.inside = True
                continue
            hold = 0
            for k in range(min(len(self.buf), len(self.OPEN) - 1), 0, -1):
                if self.OPEN.startswith(self.buf[-k:]):
                    hold = k
                    break
            if hold:
                if len(self.buf) > hold:
                    out.append(self.buf[:-hold])
                    self.buf = self.buf[-hold:]
            else:
                out.append(self.buf)
                self.buf = ""
            break
        return "".join(out)

    def flush(self):
        if self.inside or not self.buf:
            self.buf = ""
            return ""
        rem, self.buf = self.buf, ""
        return rem


def sends_temperature(model):
    """Whether a Claude model takes a temperature. Claude 3 and Claude 4.0 to 4.6 do; Opus 4.7 and every 5.x model
    reject a non-default one with HTTP 400, so it is left out for them (and for names this code doesn't know yet)."""
    m = (model or "").lower()
    if m.startswith("claude-3") or "claude-instant" in m:
        return True
    v = re.search(r"-(\d+)(?:-(\d{1,2}))?(?:-\d{8}|$|[^\d])", m.replace("claude-", "-", 1))
    if not v:
        return False
    major, minor = int(v.group(1)), int(v.group(2) or 0)
    return major < 4 or (major == 4 and minor <= 6)


def json_in(text):
    """The JSON object or list in a reply, or None: fences, a lead-in or a closing remark around it don't matter."""
    t, dec, i = text or "", json.JSONDecoder(), 0
    for _ in range(64):
        starts = [k for k in (t.find("{", i), t.find("[", i)) if k >= 0]
        if not starts:
            return None
        pos = min(starts)
        try:
            v, _ = dec.raw_decode(t, pos)
        except ValueError:
            # a real object that is broken or cut off is no answer: the pieces inside it would pass for the whole
            # ("turn off the lamp and lock the door" did only the lamp)
            if re.match(r'\{\s*"|\[\s*[\[{"]', t[pos:]):
                return None
            i = pos + 1
            continue
        if isinstance(v, (dict, list)):
            return v
        i = pos + 1
    return None


def _fits(v, schema):
    """Has the reply the shape asked for: object or list, with the keys it must have?"""
    if v is None:
        return False
    if isinstance(schema.get("anyOf"), list):
        return any(_fits(v, s) for s in schema["anyOf"] if isinstance(s, dict))
    kind = schema.get("type")
    if kind == "array":
        return isinstance(v, list)
    if kind == "object":
        return isinstance(v, dict) and set(schema.get("required") or []) <= set(v)
    return True


async def chat_json(model, system, messages, schema=None, **kw):
    """Call model.chat for a JSON reply. An Ollama model is asked in plain words first and the reply checked; only one that
    isn't the JSON asked for is asked again held to the schema. Held to it from the start, a small model printed blanks up
    to its limit (6 to 14 seconds for an empty reply) or left parts out: of the same device requests 46 of 60 came out
    right, against 51 of 52 asked plainly, in a quarter of the time (0.88.0). OpenAI-compatible servers get the schema."""
    if schema is None:
        return await model.chat(system, messages, **kw)
    first = None
    if getattr(model, "type", "") == "ollama":
        sys_ = system or ""
        if "json" not in (sys_ + " ".join(str(m.get("content")) for m in messages)).lower():
            sys_ = (sys_ + "\nReply with JSON only, on one line.").strip()
        first = await model.chat(sys_, messages, **kw)
        if _fits(json_in(first.get("text")), schema):
            return first
    try:
        r = await model.chat(system, messages, schema=schema, **kw)
    except TypeError:
        return first or await model.chat(system, messages, **kw)
    if first is not None and json_in(r.get("text")) is None:
        return first
    return r


def default_model(models, names):
    """The model for a job that names none: Haiku when it's connected, else the one that answers first (Models.
    preferred, the fallback order), else the first listed. The first listed used to be taken, which loaded a second
    model on a GPU that holds one and pushed the answering model out."""
    if "haiku" in names:
        return "haiku"
    up = getattr(models, "up", None)
    pref = [n for n in (getattr(models, "preferred", None) or []) if n in names]
    awake = [n for n in pref if up is None or up(n) is not False]
    return (awake or pref or list(names) or [None])[0]


class Model:
    owner = None                # the Models this belongs to: loading is shared there (Models.load_first)
    busy = 0                    # calls under way
    last_used = 0.0             # when the last one ended (time.monotonic)

    def __init__(self, cfg, session):
        self.cfg = dict(cfg)
        self.name = cfg["name"]
        self.type = cfg.get("type", "openai")
        self.session = session
        # a computer that's asleep or off fails in seconds (connect), not after the whole answer's time (total)
        self.timeout = aiohttp.ClientTimeout(total=float(cfg.get("timeout") or 120),
                                             sock_connect=float(cfg.get("connect_timeout") or 4))

    def endpoint(self):
        """(host, port) of the computer this model runs on, for the up/asleep check; None for services in
        Home Assistant and for cloud APIs without a url."""
        from urllib.parse import urlsplit
        url = self.cfg.get("url") or ("http://localhost:11434" if self.type == "ollama" else "")
        if not url or self.type not in ("ollama", "openai"):
            return None
        u = urlsplit(url if "//" in url else "http://" + url)
        if not u.hostname:
            return None
        return u.hostname, u.port or (443 if u.scheme == "https" else 80)

    def describe(self):
        d = {k: v for k, v in self.cfg.items() if k != "api_key"}
        d["has_key"] = bool(self.cfg.get("api_key"))
        return d

    # #45: Anthropic prompt caching. Claude caches a prefix only when it is long enough (1,024 to 4,096 tokens by
    # model), so only long, repeated prefixes are marked: a big system prompt, and the part of a message before
    # cache_until (the whole log in model+context tests, asked again for every question).
    CACHE_MIN_TOKENS = 4096

    def _cacheable(self, text):
        return len(text or "") / 4 >= int(self.cfg.get("cache_min_tokens") or self.CACHE_MIN_TOKENS)

    def _with_cache(self, messages, cache_until):
        if self.type != "anthropic" or not cache_until or not messages or self.cfg.get("cache") is False:
            return messages
        m0 = messages[0]
        c = m0.get("content")
        if not isinstance(c, str) or cache_until not in c:
            return messages
        head, tail = c.split(cache_until, 1)
        if not self._cacheable(head):
            return messages
        blocks = [{"type": "text", "text": head, "cache_control": {"type": "ephemeral"}},
                  {"type": "text", "text": cache_until + tail}]
        return [dict(m0, content=blocks)] + list(messages[1:])

    async def chat(self, system, messages, max_tokens=800, temperature=0.2, cache_until=None, schema=None):
        """schema: a JSON schema the reply must follow. Ollama and OpenAI-compatible servers (llama.cpp) constrain
        decoding to it, so a small model can only write valid JSON with the allowed values; other types ignore it."""
        t0 = time.monotonic()
        fn = getattr(self, f"_chat_{self.type}", None)
        if fn is None:
            raise ModelError(f"unknown model type {self.type}")
        messages = self._with_cache(messages, cache_until)
        self._cached = None
        kw = {"schema": schema} if schema and self.type in ("ollama", "openai") else {}
        try:
            text, tokens = await fn(system, messages, max_tokens, temperature, **kw)
        except Exception as e:
            _use(self.name, False, None, None, int((time.monotonic() - t0) * 1000))
            if isinstance(e, asyncio.TimeoutError):
                raise ModelError(f"{self.name}: timed out after {self.timeout.total:g}s") from e
            if isinstance(e, aiohttp.ClientError):
                raise ModelError(self._clean(f"{self.name}: {type(e).__name__}: {e}")) from e
            raise
        tin, tout = tokens if isinstance(tokens, tuple) else (None, None)
        total = (tin or 0) + (tout or 0) if isinstance(tokens, tuple) else tokens
        ms = int((time.monotonic() - t0) * 1000)
        if self.type != "mock":
            _use(self.name, True, tin, tout, ms)
        if isinstance(text, list):          # content as parts ([{"type": "text", "text": ...}]), as some servers send
            text = "".join(str(p.get("text") or "") for p in text if isinstance(p, dict))
        text = text if isinstance(text, str) else ""
        # a thinking model (qwen3, deepseek-r1) through any server: its reasoning is not the answer, and a reply cut
        # off while still thinking has no answer at all
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
        text = re.sub(r"^\s*<think>.*\Z", "", text, flags=re.S)
        out = {"text": text.strip(), "ms": ms, "tokens": total if total else None,
               "tokens_in": tin, "tokens_out": tout, "model": self.name}
        if getattr(self, "_cached", None):
            out["tokens_cached"] = self._cached
        return out

    async def chat_stream(self, system, messages, on_delta, max_tokens=800, temperature=0.2, cache_until=None):
        """Stream text deltas to on_delta(chunk) as they arrive (for openai, ollama, anthropic), returning the same
        result dict as chat(). Types without streaming fall back cleanly to chat()."""
        fn = getattr(self, f"_stream_{self.type}", None)
        if fn is None or on_delta is None:
            r = await self.chat(system, messages, max_tokens, temperature, cache_until)
            if on_delta is not None and r.get("text"):
                on_delta(r["text"])
            return r
        t0 = time.monotonic()
        messages = self._with_cache(messages, cache_until)
        self._cached = None
        filt = _ThinkFilter()
        parts = []

        def emit(chunk):
            clean = filt.feed(chunk)
            if clean:
                parts.append(clean)
                on_delta(clean)

        try:
            tokens = await fn(system, messages, max_tokens, temperature, emit)
            tail = filt.flush()
            if tail:
                parts.append(tail)
                on_delta(tail)
        except Exception as e:
            _use(self.name, False, None, None, int((time.monotonic() - t0) * 1000))
            if isinstance(e, asyncio.TimeoutError):
                raise ModelError(f"{self.name}: timed out after {self.timeout.total:g}s") from e
            if isinstance(e, aiohttp.ClientError):
                raise ModelError(self._clean(f"{self.name}: {type(e).__name__}: {e}")) from e
            raise
        tin, tout = tokens if isinstance(tokens, tuple) else (None, None)
        total = (tin or 0) + (tout or 0) if isinstance(tokens, tuple) else tokens
        ms = int((time.monotonic() - t0) * 1000)
        if self.type != "mock":
            _use(self.name, True, tin, tout, ms)
        text = "".join(parts).strip()
        out = {"text": text, "ms": ms, "tokens": total if total else None,
               "tokens_in": tin, "tokens_out": tout, "model": self.name}
        if getattr(self, "_cached", None):
            out["tokens_cached"] = self._cached
        return out

    async def _post_lines(self, url, payload, headers=None):
        """POST a streaming JSON request and yield decoded lines, raising ModelError on HTTP >= 400."""
        async with self.session.post(url, json=payload, headers=headers or {}, timeout=self.timeout) as r:
            if r.status >= 400:
                body = await r.text()
                raise ModelError(self._clean(f"{self.name}: HTTP {r.status}: {body[:300]}"))
            buf = b""
            async for chunk in r.content.iter_any():
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    yield line.decode("utf-8", "replace").strip()
            if buf.strip():
                yield buf.decode("utf-8", "replace").strip()

    async def _stream_openai(self, system, messages, max_tokens, temperature, emit):
        import json
        url = (self.cfg.get("url") or "http://localhost:11434/v1").rstrip("/")
        if not url.endswith("/chat/completions"):
            url = url + ("/chat/completions" if url.endswith("/v1") else "/v1/chat/completions")
        headers = {"Authorization": f"Bearer {self.cfg['api_key']}"} if self.cfg.get("api_key") else {}
        msgs = ([{"role": "system", "content": system}] if system else []) + messages
        payload = self._openai_body({"model": self.cfg.get("model", ""), "messages": msgs, "max_tokens": max_tokens,
                                     "temperature": temperature, "stream": True})
        tin, tout = 0, 0
        async for line in self._post_lines(url, payload, headers):
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                j = json.loads(data)
            except ValueError:
                continue
            self._said_error(j)
            u = j.get("usage") or {}
            if u:
                tin, tout = u.get("prompt_tokens") or tin, u.get("completion_tokens") or tout
            ch = (j.get("choices") or [{}])[0]
            delta = (ch.get("delta") or {}).get("content")
            if isinstance(delta, str) and delta:
                emit(delta)
        return (tin, tout) if (tin or tout) else None

    async def _stream_ollama(self, system, messages, max_tokens, temperature, emit):
        import json
        url = (self.cfg.get("url") or "http://localhost:11434").rstrip("/")
        msgs = ([{"role": "system", "content": system}] if system else []) + messages
        opts = self._ollama_options(max_tokens, temperature)
        body = {"model": self.cfg.get("model", ""), "messages": msgs, "stream": True,
                "think": bool(self.cfg.get("think", False)), "options": opts}
        ka = self._keep_alive()
        if ka is not None:
            body["keep_alive"] = ka
        tin, tout = 0, 0
        async with self._ready():
            async for line in self._post_lines(url + "/api/chat", body):
                if not line:
                    continue
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                self._said_error(j)
                txt = (j.get("message") or {}).get("content")
                if isinstance(txt, str) and txt:
                    emit(txt)
                if j.get("done"):
                    tin = j.get("prompt_eval_count") or tin
                    tout = j.get("eval_count") or tout
        return (tin, tout) if (tin or tout) else None

    async def _stream_anthropic(self, system, messages, max_tokens, temperature, emit):
        import json
        if not self.cfg.get("api_key"):
            raise ModelError(f"{self.name}: needs api_key")
        url = (self.cfg.get("url") or "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        sysp = system or ""
        if sysp and self.cfg.get("cache") is not False and self._cacheable(sysp):
            sysp = [{"type": "text", "text": sysp, "cache_control": {"type": "ephemeral"}}]
        payload = {"model": self.cfg.get("model") or "claude-haiku-5-5", "max_tokens": max_tokens,
                   "system": sysp, "messages": messages, "stream": True}
        if sends_temperature(payload["model"]):
            payload["temperature"] = temperature
        headers = {"x-api-key": self.cfg["api_key"], "anthropic-version": "2023-06-01"}
        tin, tout = 0, 0
        async for line in self._post_lines(url, payload, headers):
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            try:
                j = json.loads(data)
            except ValueError:
                continue
            self._said_error(j)
            t = j.get("type")
            if t == "content_block_delta":
                d = j.get("delta") or {}
                if d.get("type") == "text_delta" and d.get("text"):
                    emit(d["text"])
            elif t == "message_start":
                u = (j.get("message") or {}).get("usage") or {}
                tin = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (
                    u.get("cache_creation_input_tokens") or 0)
                self._cached = u.get("cache_read_input_tokens") or None
            elif t == "message_delta":
                u = j.get("usage") or {}
                tout = u.get("output_tokens") or tout
        return (tin, tout) if (tin or tout) else None

    async def check(self):
        try:
            r = await self.chat("Reply with the single word: ok", [{"role": "user", "content": "ping"}], max_tokens=10)
            return {"name": self.name, "ok": True, "ms": r["ms"], "reply": r["text"][:60]}
        except Exception as e:  # noqa: BLE001 - report any failure
            return {"name": self.name, "ok": False, "error": str(e)[:300]}

    # busy or briefly down (Anthropic's 529 "overloaded", a 429 rate limit, a proxy's 502/503): asked once more after
    # a short wait, so one blip doesn't fail a question or a night's pass. Never more than once, never a long wait.
    RETRY_STATUS = (429, 500, 502, 503, 504, 529)
    RETRY_WAIT_MAX = 20.0

    def _clean(self, text):
        """An error text without the API key (some servers echo the key they were given)."""
        k = self.cfg.get("api_key")
        return text.replace(k, "<api_key>") if k and isinstance(k, str) and len(k) >= 4 else text

    def _said_error(self, j):
        """A server can answer 200 and then say it failed ({"type": "error"}, {"error": ...}): that's no answer."""
        e = j.get("error") if isinstance(j, dict) else None
        if e or (isinstance(j, dict) and j.get("type") == "error"):
            m = e.get("message") or e.get("type") if isinstance(e, dict) else e
            raise ModelError(self._clean(f"{self.name}: {str(m or 'the server reported an error')[:300]}"))

    async def _post_model(self, url, payload, headers=None):
        """_post, with a lost connection or a timeout told as ModelError (and never the key)."""
        try:
            j = await self._post(url, payload, headers)
        except asyncio.TimeoutError as e:
            raise ModelError(f"{self.name}: timed out after {self.timeout.total or 0:g}s") from e
        except aiohttp.ClientError as e:
            raise ModelError(self._clean(f"{self.name}: {type(e).__name__}: {e}")) from e
        self._said_error(j)
        return j

    def _retry_wait(self, r):
        try:
            w = float((r.headers or {}).get("retry-after") or 2)
        except (TypeError, ValueError, AttributeError):
            w = 2.0
        return max(0.5, w) if w <= self.RETRY_WAIT_MAX else None

    async def _post(self, url, payload, headers=None):
        for attempt in (1, 2):
            async with self.session.post(url, json=payload, headers=headers or {}, timeout=self.timeout) as r:
                body = await r.text()
                status = r.status
                wait = self._retry_wait(r) if status in self.RETRY_STATUS and attempt == 1 else None
            if wait is not None:
                await asyncio.sleep(wait)
                continue
            break
        if status >= 400:
            raise ModelError(self._clean(f"{self.name}: HTTP {status}: {body[:300]}"))
        try:
            import json
            return json.loads(body)
        except ValueError as e:
            raise ModelError(self._clean(f"{self.name}: not JSON: {body[:200]}")) from e

    def _keep_alive(self):
        """A bare number ("-1", "0", "300") goes to Ollama as a number of seconds: newer Ollama rejects it as text
        ("missing unit in duration"). Text with a unit ("10m", "24h") is sent as is. Falls back to the keep-warm
        duration set by Models.keep_loaded() so /api/chat calls never reset Ollama's timer back to 5 minutes."""
        v = self.cfg.get("keep_alive")
        if v is None or v == "":
            v = getattr(self, "_default_keep_alive", None)
        if isinstance(v, str) and re.fullmatch(r"\s*-?\d+\s*", v):
            return int(v)
        return v

    _THINKING_MODELS = re.compile(r"\b(?:qwen3|deepseek[-_]?r1|qwq)\b", re.I)

    NUM_CTX = 8192

    def runner_options(self):
        """The options Ollama loads a model WITH. A call whose options differ from the loaded ones makes Ollama load
        the model again (live, 0.80.0: keep-warm sent none, so it loaded bolt with the server's 4096 context, the next
        question asked for 8192 and waited 18.6 s for a second load, and the next keep-warm loaded it back). Every
        request to Ollama, keep-warm included, sends exactly these."""
        opts = {k: int(self.cfg[k]) for k in ("num_gpu", "num_ctx", "num_thread") if self.cfg.get(k) is not None}
        opts.setdefault("num_ctx", self.NUM_CTX)
        return opts

    @contextlib.asynccontextmanager
    async def _ready(self):
        """Around every Ollama call: the model loaded first, apart from this call's own time limit (load_first), and
        the call counted, so keep-warm knows when another model has finished with the GPU."""
        self.busy += 1
        try:
            if self.owner is not None:
                await self.owner.load_first(self)
            yield
        finally:
            self.busy -= 1
            self.last_used = time.monotonic()

    def _ollama_options(self, max_tokens, temperature):
        """Sampling & context defaults tuned for small local Ollama models (honoring per-model cfg overrides)."""
        opts = {"num_predict": max_tokens, "temperature": temperature, **self.runner_options()}
        if self.cfg.get("top_k") is not None:
            opts["top_k"] = int(self.cfg["top_k"])
        for k in ("top_p", "min_p", "repeat_penalty"):
            if self.cfg.get(k) is not None:
                opts[k] = float(self.cfg[k])
        if float(temperature or 0.0) > 0.0:
            opts.setdefault("top_p", 0.9)
            opts.setdefault("min_p", 0.05)
            opts.setdefault("repeat_penalty", 1.05)
        else:
            opts.setdefault("repeat_penalty", 1.02)
        return opts

    # ---- OpenAI-compatible (Ollama /v1, LM Studio, llama.cpp server, vLLM, OpenAI) ------------------------------
    def _openai_body(self, body):
        """think: false turns a thinking model's reasoning off (Qwen-style chat templates on llama.cpp server, vLLM,
        LM Studio), as Ollama models already run: reasoning eats the token budget and a cut-off reply is empty.
        Also disables thinking automatically for known thinking-by-default model names unless think: true is set."""
        think = self.cfg.get("think")
        mname = str(self.cfg.get("model") or "")
        if think is False or (think is None and mname and self._THINKING_MODELS.search(mname)):
            body["chat_template_kwargs"] = {"enable_thinking": False}
        for k in ("top_p", "min_p", "repeat_penalty"):
            if self.cfg.get(k) is not None:
                body[k] = float(self.cfg[k])
        return body

    async def _chat_openai(self, system, messages, max_tokens, temperature, schema=None):
        url = (self.cfg.get("url") or "http://localhost:11434/v1").rstrip("/")
        if not url.endswith("/chat/completions"):
            url = url + ("/chat/completions" if url.endswith("/v1") else "/v1/chat/completions")
        headers = {"Authorization": f"Bearer {self.cfg['api_key']}"} if self.cfg.get("api_key") else {}
        msgs = ([{"role": "system", "content": system}] if system else []) + messages
        body = self._openai_body({"model": self.cfg.get("model", ""), "messages": msgs, "max_tokens": max_tokens,
                                  "temperature": temperature, "stream": False})
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
        j = await self._post(url, body, headers)
        self._said_error(j)
        u = j.get("usage") or {}
        ch = j.get("choices")
        msg = ch[0].get("message") if isinstance(ch, list) and ch and isinstance(ch[0], dict) else None
        if not isinstance(msg, dict):
            raise ModelError(f"{self.name}: the reply had no answer in it")
        return msg.get("content") or "", (u.get("prompt_tokens") or 0, u.get("completion_tokens") or 0)

    async def call_tool(self, messages, tools, system=None, max_tokens=96):
        """One tool call from a small function-calling model (localctl: FunctionGemma fine-tuned on this house).
        Ollama's /api/chat or an OpenAI-compatible server (llama.cpp's llama-server --jinja) with tools=. Returns
        {"tool_calls": [...] or None, "text": raw reply, "ms"}: localctl.parse_call reads either form, because a server
        that doesn't know FunctionGemma's call format hands back the raw "call:name{...}" text instead."""
        t0 = time.monotonic()
        msgs = ([{"role": "developer", "content": system}] if system else []) + messages
        if self.type == "ollama":
            url = (self.cfg.get("url") or "http://localhost:11434").rstrip("/")
            body = {"model": self.cfg.get("model", ""), "messages": msgs, "tools": tools, "stream": False,
                    "options": {"num_predict": max_tokens, "temperature": 0, **self.runner_options()}}
            ka = self._keep_alive()
            if ka is not None:
                body["keep_alive"] = ka
            async with self._ready():
                j = await self._post_model(url + "/api/chat", body)
            m = j.get("message") or {}
        elif self.type == "openai":
            url = (self.cfg.get("url") or "http://localhost:8080/v1").rstrip("/")
            if not url.endswith("/chat/completions"):
                url = url + ("/chat/completions" if url.endswith("/v1") else "/v1/chat/completions")
            headers = {"Authorization": f"Bearer {self.cfg['api_key']}"} if self.cfg.get("api_key") else {}
            j = await self._post_model(url, {"model": self.cfg.get("model", ""), "messages": msgs, "tools": tools,
                                       "max_tokens": max_tokens, "temperature": 0, "stream": False}, headers)
            m = (j.get("choices") or [{}])[0].get("message") or {}
        else:
            raise ModelError(f"{self.name}: tool calls need an ollama or openai model (llama-server), not {self.type}")
        ms = int((time.monotonic() - t0) * 1000)
        _use(self.name, True, 0, 0, ms)
        return {"tool_calls": m.get("tool_calls"), "text": m.get("content") or "", "ms": ms}

    async def embed(self, texts):
        """Vectors for texts (#10): Ollama's /api/embed, or an OpenAI-compatible /v1/embeddings. Option embed_model
        names the model; its "embed_model" field (or "model") is the embedding model to ask for."""
        name = self.cfg.get("embed_model") or self.cfg.get("model", "")
        if self.type == "mock":
            return [[float(len(t) % 7 + 1), float(len(t.split()) % 5 + 1), 1.0] for t in texts]
        if self.type == "ollama":
            url = (self.cfg.get("url") or "http://localhost:11434").rstrip("/")
            j = await self._post_model(url + "/api/embed", {"model": name, "input": texts})
            if not isinstance(j.get("embeddings"), list):
                raise ModelError(f"{self.name}: the reply had no vectors in it")
            return j["embeddings"]
        if self.type == "openai":
            url = (self.cfg.get("url") or "http://localhost:11434/v1").rstrip("/")
            url = url + ("/embeddings" if url.endswith("/v1") else "/v1/embeddings")
            headers = {"Authorization": f"Bearer {self.cfg['api_key']}"} if self.cfg.get("api_key") else {}
            j = await self._post_model(url, {"model": name, "input": texts}, headers)
            if not isinstance(j.get("data"), list):
                raise ModelError(f"{self.name}: the reply had no vectors in it")
            return [d["embedding"] for d in sorted(j["data"], key=lambda d: d.get("index", 0))]
        raise ModelError(f"{self.name}: type {self.type} can't make embeddings (use ollama or openai)")

    # ---- Ollama native ---------------------------------------------------------------------------------------------
    async def _chat_ollama(self, system, messages, max_tokens, temperature, schema=None):
        url = (self.cfg.get("url") or "http://localhost:11434").rstrip("/")
        if schema and "json" not in ((system or "") + " ".join(str(m.get("content")) for m in messages)).lower():
            # held to a schema it wasn't told about, a small model pads with blank lines: 107 tokens for a 16-token answer
            system = ((system or "") + "\nReply with JSON only, on one line.").strip()
        msgs = ([{"role": "system", "content": system}] if system else []) + messages
        opts = self._ollama_options(max_tokens, temperature)
        body = {"model": self.cfg.get("model", ""), "messages": msgs, "stream": False,
                "think": bool(self.cfg.get("think", False)), "options": opts}
        if schema:
            body["format"] = schema
        ka = self._keep_alive()
        if ka is not None:
            body["keep_alive"] = ka                              # how long it stays loaded ("5m", "0", "-1")
        async with self._ready():
            j = await self._post(url + "/api/chat", body)
        text = (j.get("message") or {}).get("content", "")
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
        return text, (j.get("prompt_eval_count") or 0, j.get("eval_count") or 0)

    # ---- Anthropic API -----------------------------------------------------------------------------------------------
    async def _chat_anthropic(self, system, messages, max_tokens, temperature):
        if not self.cfg.get("api_key"):
            raise ModelError(f"{self.name}: needs api_key")
        url = (self.cfg.get("url") or "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        sysp = system or ""
        if sysp and self.cfg.get("cache") is not False and self._cacheable(sysp):
            sysp = [{"type": "text", "text": sysp, "cache_control": {"type": "ephemeral"}}]
        payload = {"model": self.cfg.get("model") or "claude-haiku-5-5", "max_tokens": max_tokens,
                   "system": sysp, "messages": messages}
        if sends_temperature(payload["model"]):
            payload["temperature"] = temperature
        j = await self._post(url, payload, {"x-api-key": self.cfg["api_key"], "anthropic-version": "2023-06-01"})
        text = "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
        u = j.get("usage") or {}
        tin = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
        self._cached = u.get("cache_read_input_tokens") or None
        return text, (tin, u.get("output_tokens") or 0)

    async def messages_tools(self, system, messages, tools, max_tokens=700, tool_choice=None):
        """One Messages API turn with tools (toolloop.py). Anthropic models only. Returns the response as sent:
        {"content": [...blocks], "stop_reason", "usage"}; the caller appends content back unchanged."""
        if self.type != "anthropic":
            raise ModelError(f"{self.name}: tools need an anthropic model, not {self.type}")
        if not self.cfg.get("api_key"):
            raise ModelError(f"{self.name}: needs api_key")
        t0 = time.monotonic()
        url = (self.cfg.get("url") or "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        body = {"model": self.cfg.get("model") or "claude-haiku-5-5", "max_tokens": max_tokens, "system": system or "",
                "messages": messages, "tools": tools}
        if tool_choice:
            body["tool_choice"] = tool_choice
        try:
            j = await self._post_model(url, body, {"x-api-key": self.cfg["api_key"], "anthropic-version": "2023-06-01"})
        except Exception:
            _use(self.name, False, None, None, int((time.monotonic() - t0) * 1000))
            raise
        u = j.get("usage") or {}
        _use(self.name, True, (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0),
             u.get("output_tokens") or 0, int((time.monotonic() - t0) * 1000))
        return j

    # ---- Home Assistant's own models -----------------------------------------------------------------------------
    def _ha_headers(self):
        tok = os.environ.get("SUPERVISOR_TOKEN")
        if not tok:
            raise ModelError(f"{self.name}: not running inside Home Assistant (no SUPERVISOR_TOKEN)")
        return {"Authorization": f"Bearer {tok}"}

    @staticmethod
    def _flatten(system, messages):
        parts = [system] if system else []
        for m in messages:
            parts.append(("" if m["role"] == "user" else "Assistant: ") + m["content"])
        return "\n\n".join(parts)

    async def _chat_ha_ai_task(self, system, messages, max_tokens, temperature):
        j = await self._post(f"{SUPERVISOR}/core/api/services/ai_task/generate_data?return_response",
                             {"task_name": "home_mind", "entity_id": self.cfg.get("entity_id") or "ai_task.claude_ai_task",
                              "instructions": self._flatten(system, messages)}, self._ha_headers())
        data = (j.get("service_response") or {}).get("data")
        return (data if isinstance(data, str) else str(data or "")), None

    async def _chat_ha_conversation(self, system, messages, max_tokens, temperature):
        j = await self._post(f"{SUPERVISOR}/core/api/conversation/process",
                             {"text": self._flatten(system, messages),
                              "agent_id": self.cfg.get("entity_id") or "conversation.claude_conversation"},
                             self._ha_headers())
        speech = ((j.get("response") or {}).get("speech") or {}).get("plain") or {}
        return speech.get("speech", ""), None

    # ---- mock: no model at all, for checking the plumbing ---------------------------------------------------------
    async def _chat_mock(self, system, messages, max_tokens, temperature):
        """Answers by copying the context line that shares the most words with the question (newest wins ties).
        It is a floor, not a model: anything a real model scores below this is a model problem."""
        q = messages[-1]["content"]
        ask = q.split("QUESTION:")[-1]
        lines = [ln for ln in q.split("\n") if ln.strip().startswith("[")]
        qw = set(re.findall(r"[a-z0-9]+", ask.lower()))
        best, bs = "", 0
        for i, ln in enumerate(lines):
            s = len(qw & set(re.findall(r"[a-z0-9]+", ln.lower())))
            if s >= bs and s > 0:
                best, bs = ln, s
        return (best or "I don't know."), 0


class Models:
    WATCH_SECONDS = 30          # how often the computers models run on are checked (a quick connect, no model call)

    def __init__(self, configs):
        self.session = None
        self.configs = configs or []
        self.models = {}
        self.hosts = {}         # "host:port" -> {"up", "since", "checked", "ms"}
        self._watch = None
        self._loads = {}        # (url, Ollama model) -> the load under way, shared by everyone waiting for it
        self.preferred = []     # the order models answer in (option fallback): default_model()

    async def start(self, watch=True):
        conn_cls = getattr(aiohttp, "TCPConnector", None)
        self.session = (aiohttp.ClientSession(connector=conn_cls(keepalive_timeout=120, ttl_dns_cache=300))
                        if conn_cls is not None else aiohttp.ClientSession())
        self.models = {c["name"]: Model(c, self.session) for c in self.configs if c.get("name")}
        for m in self.models.values():
            m.owner = self
        if "mock" not in self.models:
            self.models["mock"] = Model({"name": "mock", "type": "mock"}, self.session)
        if watch and any(m.endpoint() for m in self.models.values()):
            await self.probe_all()
            self._watch = asyncio.create_task(self._watch_loop())

    async def stop(self):
        for t in [self._watch, *self._loads.values()]:
            if t:
                t.cancel()
        if self.session:
            await self.session.close()

    async def probe(self, host, port, timeout=2.0):
        """Is the computer there? A TCP connect only: cheap, and it doesn't load a model."""
        key = f"{host}:{port}"
        t0 = time.monotonic()
        try:
            _, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
            w.close()
            up = True
        except Exception:  # noqa: BLE001 - asleep, off, restarting, wrong address
            up = False
        now = time.time()
        old = self.hosts.get(key)
        if old is None or old["up"] != up:
            if old is not None:
                log.info("model computer %s is %s", key, "back" if up else "unreachable (asleep, off or restarting)")
            self.hosts[key] = {"up": up, "since": now}
        self.hosts[key].update(checked=now, ms=int((time.monotonic() - t0) * 1000) if up else None)
        return up

    async def probe_all(self):
        eps = {m.endpoint() for m in self.models.values()} - {None}
        await asyncio.gather(*(self.probe(h, p) for h, p in eps))

    async def _watch_loop(self):
        while True:
            await asyncio.sleep(self.WATCH_SECONDS)
            try:
                await self.probe_all()
                if self.on_probe is not None:
                    await self.on_probe()
            except Exception as e:  # noqa: BLE001
                log.warning("model watch: %s", e)

    on_probe = None             # called after each round of checks (the away alert)

    def away_changes(self, sent, hours, now=None):
        """Which computers to tell about: ('away', key, since) once a computer has been away `hours`, ('back', key,
        since) when one that was told about answers again. `sent` (key -> since) is kept by the caller."""
        now = now or time.time()
        out = []
        for key, h in list(self.hosts.items()):
            if not h["up"] and now - h["since"] >= hours * 3600 and sent.get(key) != h["since"]:
                sent[key] = h["since"]
                out.append(("away", key, h["since"]))
            elif h["up"] and key in sent:
                sent.pop(key)
                out.append(("back", key, h["since"]))
        return out

    def on_host(self, key):
        """The model names on one computer ('host:port')."""
        return [m.name for m in self.models.values() if m.endpoint() and f"{m.endpoint()[0]}:{m.endpoint()[1]}" == key]

    def up(self, name):
        """True/False for a model whose computer is checked; None when it isn't (Home Assistant, cloud)."""
        m = self.models.get(name)
        ep = m.endpoint() if m else None
        h = self.hosts.get(f"{ep[0]}:{ep[1]}") if ep else None
        return None if h is None else h["up"]

    def mark(self, name, up):
        """A call just failed to connect (or worked): the computer's state now, without waiting for the next check."""
        m = self.models.get(name)
        ep = m.endpoint() if m else None
        if ep:
            key = f"{ep[0]}:{ep[1]}"
            if (self.hosts.get(key) or {}).get("up") != up:
                self.hosts[key] = {"up": up, "since": time.time(), "checked": time.time(), "ms": None}

    def get(self, name):
        if name not in self.models:
            raise ModelError(f"no model named {name!r}; have: {', '.join(self.models)}")
        return self.models[name]

    def list(self):
        out = []
        for m in self.models.values():
            d = m.describe()
            ep = m.endpoint()
            if ep:
                h = self.hosts.get(f"{ep[0]}:{ep[1]}") or {}
                d.update(host=f"{ep[0]}:{ep[1]}", up=h.get("up"), up_since=h.get("since"), checked=h.get("checked"))
            out.append(d)
        return out

    async def check_all(self):
        return await asyncio.gather(*(m.check() for m in self.models.values()))

    # ---- what's loaded on the Ollama computers, and unloading it (0.59.1) ----------------------------------------
    def ollama_hosts(self):
        """Each Ollama server once: base url -> the Home Mind model names that use it."""
        out = {}
        for m in self.models.values():
            if m.type == "ollama":
                url = (m.cfg.get("url") or "http://localhost:11434").rstrip("/")
                out.setdefault(url, []).append(m.name)
        return out

    async def _ollama(self, method, url, body=None, timeout=10):
        t = aiohttp.ClientTimeout(total=timeout, sock_connect=4)
        async with self.session.request(method, url, json=body, timeout=t) as r:
            text = await r.text()
            if r.status >= 400:
                raise ModelError(f"HTTP {r.status}: {text[:200]}")
            import json
            return json.loads(text) if text.strip() else {}

    async def loaded(self):
        """What each Ollama computer has in memory now (its /api/ps): the model, its size, and how much of it is on
        the GPU. A model partly or wholly on the CPU answers many times slower."""
        out = []
        for url, names in self.ollama_hosts().items():
            try:
                ps = await self._ollama("GET", url + "/api/ps")
            except Exception as e:  # noqa: BLE001 - asleep, off, old Ollama
                out.append({"url": url, "names": names, "error": str(e) or type(e).__name__, "models": []})
                continue
            ms = []
            for x in ps.get("models") or []:
                size, vram = int(x.get("size") or 0), int(x.get("size_vram") or 0)
                ms.append({"model": x.get("model") or x.get("name"), "size_gb": round(size / 1e9, 2),
                           "gpu_share": round(vram / size, 2) if size else None,
                           "where": "GPU" if size and vram >= size else "CPU" if not vram else
                           f"{round(100 * vram / size)}% GPU", "until": x.get("expires_at"),
                           **({"context": x["context_length"]} if x.get("context_length") else {})})
            out.append({"url": url, "names": names, "models": ms})
        return out

    async def in_memory(self, name, max_age=30):
        """True when an Ollama model is loaded on its computer right now, False when it isn't, None when unknown
        (not Ollama, or the computer didn't say). Asked of Ollama at most every `max_age` seconds."""
        m = self.models.get(name)
        if m is None or m.type != "ollama":
            return None
        cache = self.__dict__.setdefault("_in_mem", {"t": -1e9, "ids": None})
        if time.monotonic() - cache["t"] > max_age:
            try:
                hosts = await asyncio.wait_for(self.loaded(), 2)
                cache["ids"] = {(h["url"], x["model"]) for h in hosts for x in h["models"]}
            except Exception:  # noqa: BLE001
                cache["ids"] = None
            cache["t"] = time.monotonic()
        if cache["ids"] is None:
            return None
        url = (m.cfg.get("url") or "http://localhost:11434").rstrip("/")
        mid = m.cfg.get("model", "")
        return any(u.rstrip("/") == url and (x == mid or x.split(":")[0] == mid.split(":")[0] and ":" not in mid)
                   for u, x in cache["ids"])

    async def load_first(self, m):
        """Before a call to an Ollama model that isn't in memory: load it as a job of its own, shared by every caller,
        and wait for it. A caller that runs out of time (a voice answer has 8 s, a load takes 10 or more) stops
        waiting, and the load goes on, so the next question finds the model there; a load tied to the question was
        dropped with it and started again from nothing each time. A failed load is left for the call itself to report."""
        if self.up(m.name) is False or await self.in_memory(m.name) is not False:
            return
        await asyncio.shield(self.start_load(m.name))

    def start_load(self, name):
        """The load of an Ollama model, as a task of its own (the one under way when there is one)."""
        m = self.models[name]
        key = ((m.cfg.get("url") or "http://localhost:11434").rstrip("/"), m.cfg.get("model", ""))
        job = self._loads.get(key)
        if job is None or job.done():
            m._load_began = time.monotonic()
            job = self._loads[key] = asyncio.create_task(self._load(m, *key))
        return job

    async def load_wait(self, name):
        """Seconds until a model that isn't in memory could start answering, from how long its last load took; None
        when it's loaded or that isn't known."""
        m = self.models.get(name)
        took = getattr(m, "_load_took", None)
        if m is None or m.type != "ollama" or not took or await self.in_memory(name) is not False:
            return None
        job = self._loads.get(((m.cfg.get("url") or "http://localhost:11434").rstrip("/"), m.cfg.get("model", "")))
        return max(0.0, took - (time.monotonic() - m._load_began)) if job is not None and not job.done() else took

    async def _load(self, m, url, mid):
        body = {"model": mid, "options": m.runner_options()}
        ka = m._keep_alive()
        if ka is not None:
            body["keep_alive"] = ka
        t0 = time.monotonic()
        try:
            await self._ollama("POST", url + "/api/generate", body, timeout=m.timeout.total)
            m._load_took = time.monotonic() - t0
            log.info("loaded %s (%d ms)", m.name, int(m._load_took * 1000))
        except Exception as e:  # noqa: BLE001
            log.info("loading %s: %s", m.name, str(e) or type(e).__name__)
        finally:
            self.__dict__.pop("_in_mem", None)          # what's in memory just changed: ask again
            self._loads.pop((url, mid), None)

    def displaced(self, name, quiet=60):
        """Another of our models on the same computer was used since `name` was last asked for, and has been idle for
        `quiet` seconds: it may have pushed `name` out, and is done with the GPU."""
        m = self.models.get(name)
        if m is None or m.type != "ollama":
            return False
        others = [x for x in self.models.values() if x is not m and x.type == "ollama" and
                  x.endpoint() == m.endpoint() and x.cfg.get("model") != m.cfg.get("model")]
        last = max((x.last_used for x in others), default=0)
        return bool(last > max(m.last_used, getattr(m, "_kept_at", 0)) and not any(x.busy for x in others) and
                    time.monotonic() - last >= quiet)

    async def keep_loaded(self, name, keep="30m"):
        """Load an Ollama model (an empty generate loads it and returns at once when it already is) and keep it for
        `keep`. True when it answered. Other model types: nothing to do."""
        m = self.models.get(name)
        if m is None or m.type != "ollama":
            return False
        url = (m.cfg.get("url") or "http://localhost:11434").rstrip("/")
        t0 = time.monotonic()
        await self._ollama("POST", url + "/api/generate", {"model": m.cfg.get("model", ""), "keep_alive": keep,
                                                           "options": m.runner_options()}, timeout=120)
        took = time.monotonic() - t0
        if took > 1:                                    # it wasn't loaded: that's what a load costs here
            m._load_took = took
        self.__dict__.pop("_in_mem", None)
        m._kept_at = time.monotonic()
        if not m.cfg.get("keep_alive"):
            m._default_keep_alive = keep
        return True

    async def unload(self, which=None):
        """Unload from memory (Ollama keep_alive 0; nothing is deleted, the next call loads it again). which: a
        Home Mind model name, an Ollama model id, or None / "all" for everything loaded on every Ollama computer."""
        targets = []                                 # (base url, ollama model id)
        if which and which != "all":
            m = self.models.get(which)
            if m is not None:
                if m.type != "ollama":
                    raise ModelError(f"{which} is a {m.type} model: only Ollama models can be unloaded from here "
                                     "(stop a llama.cpp server on its own computer)")
                targets.append(((m.cfg.get("url") or "http://localhost:11434").rstrip("/"), m.cfg.get("model", "")))
        hosts = await self.loaded()
        for h in hosts:
            for x in h["models"]:
                if not which or which == "all" or x["model"] == which or (
                        targets and x["model"] == targets[0][1] and h["url"] == targets[0][0]):
                    if (h["url"], x["model"]) not in targets:
                        targets.append((h["url"], x["model"]))
        if which and which != "all" and not targets:
            raise ModelError(f"nothing named {which!r} is loaded (loaded: "
                             f"{', '.join(x['model'] for h in hosts for x in h['models']) or 'nothing'})")
        done = []
        for url, mid in targets:
            try:
                await self._ollama("POST", url + "/api/generate", {"model": mid, "keep_alive": 0}, timeout=30)
                done.append({"url": url, "model": mid, "unloaded": True})
            except Exception as e:  # noqa: BLE001
                done.append({"url": url, "model": mid, "unloaded": False, "error": str(e) or type(e).__name__})
        log.info("unloaded: %s", [(d["model"], d["unloaded"]) for d in done])
        return {"unloaded": done, "loaded": await self.loaded()}
