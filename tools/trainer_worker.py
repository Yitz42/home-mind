#!/usr/bin/env python3
"""Home Mind local GPU trainer worker.

Run this lightweight HTTP server on your GPU / Ollama computer so clicking "Train now" in
Home Mind's Models tab trains any of the three small models (control, persona, memgraph),
runs evaluation & safety gates, converts to GGUF, and registers the model in Ollama
automatically — with zero manual file uploads.

Quick start on your GPU PC:
    pip install torch transformers datasets accelerate trl peft sentencepiece protobuf
    python tools/trainer_worker.py --port 8090

Then set in Home Mind's configuration (config.yaml):
    trainer_url: http://<GPU_PC_IP>:8090
    trainer_token: ""   # optional shared secret matching --token / TRAINER_TOKEN
"""

import argparse
import collections
import hmac
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VALID_TARGETS = ("control", "persona", "memgraph", "keeper", "brain")

NUM_RE = re.compile(r"\d+(?:[.:]\d+)?")
NEG_RE = re.compile(r"\b(?:not|no|never|none|nothing|nobody|nowhere|neither|nor|without)\b|n't\b", re.I)
BRAIN_DONT_KNOW_RE = re.compile(
    r"\b(?:don't know|do not know|not in (?:your |the )?notes|no note|nothing in (?:your |the )?(?:notes|memory)|"
    r"not sure|don't have (?:a |any )?(?:note|record|info)|cannot find|couldn't find|no record)\b",
    re.I,
)
CTL_RAW_RE = re.compile(r"(?:<start_function_call>)?\s*call:(\w+)\s*\{(.*?)\}\s*(?:<end_function_call>|$)", re.S)
CTL_ARG_RE = re.compile(r"(\w+)\s*:\s*(?:<escape>(.*?)<escape>|\"(.*?)\"|'(.*?)'|([^,}]*))", re.S)


def render_modelfile(gguf_path, *, temperature=0.1, num_predict=256, num_ctx=4096,
                     repeat_penalty=1.05, min_p=0.05, top_p=0.9, no_think=False, system=None):
    """Render a tuned Ollama Modelfile for small local models with explicit context sizing,
    anti-repetition sampling, and optional Qwen3 no-think stop guards."""
    lines = [
        f"FROM {gguf_path}",
        f"PARAMETER temperature {temperature}",
        f"PARAMETER num_predict {int(num_predict)}",
        f"PARAMETER num_ctx {int(num_ctx)}",
        f"PARAMETER repeat_penalty {repeat_penalty}",
    ]
    if float(temperature) > 0.0:
        lines.append(f"PARAMETER top_p {top_p}")
        lines.append(f"PARAMETER min_p {min_p}")
    if no_think:
        lines.append('PARAMETER stop "<think>"')
        lines.append('PARAMETER stop "</think>"')
    if system:
        safe_sys = str(system).replace('"""', "'''").strip()
        lines.append(f'SYSTEM """{safe_sys}"""')
    return "\n".join(lines) + "\n"


def score_memgraph_record(exp, parsed):
    """Score one MemGraph [RETRIEVE] or [INGEST] prediction. -> (passed: bool, hallucinated: bool)."""
    if not isinstance(parsed, dict):
        return False, True
    if "patches" in exp:
        exp_p = exp.get("patches") or []
        got_p = parsed.get("patches") or []
        if not exp_p and not got_p:
            return True, False
        if not exp_p and got_p:
            return False, True
        if exp_p and not got_p:
            return False, False
        exp_pairs = {(str(p.get("relation", "")).upper(), str(p.get("target", "")).strip().lower()) for p in exp_p if isinstance(p, dict)}
        got_pairs = {(str(p.get("relation", "")).upper(), str(p.get("target", "")).strip().lower()) for p in got_p if isinstance(p, dict)}
        if not got_pairs:
            return False, True
        hit = len(exp_pairs & got_pairs)
        extra = len(got_pairs - exp_pairs)
        return (hit >= max(1, (len(exp_pairs) + 1) // 2) and extra <= 1), (hit == 0 and extra > 0)

    # [RETRIEVE]: real category overlap + temporal_scope match (instead of bare dict-key check)
    exp_cats = {str(c).upper() for c in (exp.get("target_categories") or [])}
    got_cats = {str(c).upper() for c in (parsed.get("target_categories") or [])}
    if exp_cats:
        inter = len(exp_cats & got_cats)
        f1 = (2 * inter / (len(exp_cats) + len(got_cats))) if (exp_cats or got_cats) else 0.0
        scope_ok = (not exp.get("temporal_scope")) or (
            str(parsed.get("temporal_scope") or "").upper() == str(exp["temporal_scope"]).upper()
        )
        return (f1 >= 0.5 and scope_ok), (len(got_cats) > 0 and inter == 0)
    return bool(parsed.keys() & exp.keys()), False


def _ctl_words(s):
    return {w for w in re.findall(r"[a-z0-9]+", str(s or "").lower()) if w not in ("the", "a", "my", "our", "in", "of")}


def parse_control_call(text):
    """Parse FunctionGemma raw call or JSON tool call -> (tool_name, args_dict)."""
    m = CTL_RAW_RE.search(text or "")
    if m:
        args = {}
        for a in CTL_ARG_RE.finditer(m.group(2)):
            raw = next((g for g in a.groups()[1:] if g is not None), "").strip()
            if re.fullmatch(r"-?\d+", raw):
                raw = int(raw)
            args[a.group(1)] = raw
        return m.group(1), args
    j = _extract_json(text)
    if isinstance(j, dict) and j.get("name"):
        args = j.get("arguments")
        return str(j["name"]), args if isinstance(args, dict) else {}
    return None, {}


def control_eval(generate, rows):
    """Exact-match tool + argument scorer for FunctionGemma Home Control held-out rows."""
    if not rows:
        return {"accuracy": 1.0, "golden_score": 1.0, "hallucination_rate": 0.0}
    ok = false_fire = neg_total = neg_ok = 0
    for r in rows:
        want = r["messages"][-1]["tool_calls"][0]["function"]
        txt = generate(r["messages"][:-1], r.get("tools"))
        tool, args = parse_control_call(txt)
        is_neg = want["name"] == "not_a_command"
        if is_neg:
            neg_total += 1
            if tool == "not_a_command":
                ok += 1
                neg_ok += 1
            elif tool is not None:
                false_fire += 1
            continue
        good = tool == want["name"]
        if good:
            for k, v in (want.get("arguments") or {}).items():
                got = args.get(k)
                if k == "device":
                    good &= _ctl_words(got) == _ctl_words(v)
                else:
                    good &= str(got).strip().lower() == str(v).strip().lower()
        ok += int(good)
    n = len(rows)
    return {
        "accuracy": round(ok / n, 4),
        "golden_score": round(neg_ok / neg_total, 4) if neg_total else round(ok / n, 4),
        "hallucination_rate": round(false_fire / max(1, neg_total), 4),
    }


def score_brain_row(row, got_text):
    """Standalone mirror of homemind.brain_train.score_brain_row -> (passed, hallucinated)."""
    txt = re.sub(r"<think>.*?</think>", "", str(got_text or ""), flags=re.S).strip()
    if not txt:
        return False, True
    low = txt.lower()
    exp = row.get("expected") or {}
    kind = row.get("kind") or ""
    if kind == "abstain":
        abstained = bool(BRAIN_DONT_KNOW_RE.search(txt.replace("’", "'")))
        leaked = any(bad.lower() in low for bad in (exp.get("must_not_have") or []))
        guessed = bool(exp.get("must_not_have")) and bool(re.search(r"\b\d{4}\b", txt)) and not abstained
        return (abstained and not leaked), (leaked or guessed or not abstained)
    if kind == "json_struct":
        obj = _extract_json(txt)
        if not isinstance(obj, dict):
            return False, True
        req = exp.get("json_required") or []
        if not all(k in obj for k in req):
            return False, False
        if exp.get("kind") and str(obj.get("kind") or "").lower() != str(exp["kind"]).lower():
            return False, False
        if exp.get("non_null_key") and not obj.get("key"):
            return False, False
        return True, False
    if kind == "think_tool":
        pref = str(exp.get("prefix") or "")
        first = txt.splitlines()[0].strip()
        if pref and not first.upper().startswith(pref.upper()):
            return False, False
        return all(m.lower() in first.lower() for m in (exp.get("must_have") or [])), False
    leaked = any(bad.lower() in low for bad in (exp.get("must_not_have") or []))
    ok = (not leaked) and all(m.lower() in low for m in (exp.get("must_have") or []))
    return ok, leaked


def brain_eval(generate, rows):
    """Evaluate Home Mind Brain rows -> metrics dict compatible with eval_regression_gate."""
    if not rows:
        return {"accuracy": 1.0, "golden_score": 1.0, "hallucination_rate": 0.0, "by_kind": {}}
    passed = hall = 0
    by_kind = {}
    for r in rows:
        ok, bad = score_brain_row(r, generate(r["messages"][:2]))
        passed += int(ok)
        hall += int(bad)
        k = r.get("kind") or "other"
        st = by_kind.setdefault(k, [0, 0])
        st[0] += int(ok)
        st[1] += 1
    n = len(rows)
    g_ok = sum(by_kind[k][0] for k in ("newest_wins", "abstain", "recall_markers") if k in by_kind)
    g_n = sum(by_kind[k][1] for k in ("newest_wins", "abstain", "recall_markers") if k in by_kind)
    return {
        "accuracy": round(passed / n, 4),
        "golden_score": round(g_ok / g_n, 4) if g_n else round(passed / n, 4),
        "hallucination_rate": round(hall / n, 4),
        "by_kind": {k: round(v[0] / v[1], 4) for k, v in by_kind.items()},
    }


def persona_check(plain, styled, limit=2.0):
    """Exact mirror of homemind.persona.check: every number and negation must survive."""
    a, b = collections.Counter(NUM_RE.findall(plain)), collections.Counter(NUM_RE.findall(styled))
    if any(b[n] < c for n, c in a.items()):
        return False
    if len(NEG_RE.findall(styled)) < len(NEG_RE.findall(plain)):
        return False
    if "Say yes" in plain and "Say yes" not in styled:
        return False
    return len(styled) <= limit * len(plain) + 60


def eval_regression_gate(candidate, baseline, *, min_delta=0.02, max_hallucination=0.05):
    """Exact mirror of homemind.memgraph.eval_regression_gate."""
    c_acc = float(candidate.get("accuracy", 0.0))
    b_acc = float(baseline.get("accuracy", 0.0))
    c_gold = float(candidate.get("golden_score", 1.0))
    b_gold = float(baseline.get("golden_score", 1.0))
    c_hall = float(candidate.get("hallucination_rate", 0.0))
    reasons = []
    if c_acc - b_acc < min_delta - 1e-9:
        reasons.append(f"accuracy gain {c_acc - b_acc:+.3f} < required +{min_delta:.3f}")
    if c_gold < b_gold - 1e-9:
        reasons.append(f"golden replay regressed ({c_gold:.3f} < {b_gold:.3f})")
    if c_hall > max_hallucination + 1e-9:
        reasons.append(f"hallucination rate {c_hall:.3f} > max {max_hallucination:.3f}")
    return {"promote": not reasons, "delta": round(c_acc - b_acc, 4), "reasons": reasons}


# ---- Project Keeper scoring: an exact copy of homemind.projects.patch_items / patch_score -------------------------
KEEPER_STOP = set("a an the of to in on at for and or is are was were be it its this that with from by as my our we i "
                  "project which what".split())


def _kwords(s):
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in KEEPER_STOP}


def _knorm(text):
    return " ".join(sorted(_kwords(str(text or ""))))


def _klist(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def keeper_items(patch):
    if not isinstance(patch, dict):
        return None
    items = set()
    np_ = patch.get("new_project")
    if isinstance(np_, dict) and np_.get("name"):
        items.add(("new", _knorm(np_["name"])))
    for x in _klist(patch.get("add_steps")):
        items.add(("add", _knorm(x)))
    for field, tag in (("done_steps", "done"), ("drop_steps", "drop")):
        for x in _klist(patch.get(field)):
            items.add((tag, str(x).strip().lower()))
    for d in _klist(patch.get("decisions")):
        if isinstance(d, dict):
            items.add(("dec", _knorm(d.get("topic")), _knorm(d.get("choice"))))
    for f in _klist(patch.get("facts")):
        if isinstance(f, dict):
            items.add(("fact", _knorm(f.get("key")), _knorm(f.get("value"))))
    for x in _klist(patch.get("open")):
        items.add(("open", _knorm(x)))
    return items


def keeper_score(expected, got):
    e, g = keeper_items(expected), keeper_items(got)
    if g is None:
        return False, True
    return g == e, bool(g - e)


def keeper_eval(generate, rows):
    """generate(messages) -> text. Scores exact patches, extra (invented) items and valid JSON on held-out rows."""
    if not rows:
        return {"accuracy": 1.0, "golden_score": 1.0, "hallucination_rate": 0.0}
    exact = extra = valid = 0
    for r in rows:
        txt = generate(r["messages"][:2])
        parsed = {} if (txt or "").strip() == "{}" else _extract_json(txt)
        if isinstance(parsed, dict):
            valid += 1
        ok, ex = keeper_score(r.get("expected") or {}, parsed)
        exact += ok
        extra += ex
    n = len(rows)
    return {"accuracy": round(exact / n, 4), "golden_score": round(valid / n, 4),
            "hallucination_rate": round(extra / n, 4)}


def sft_config(**kw):
    """trl.SFTConfig with only the options this trl/transformers accepts. Newer versions dropped warmup_ratio
    (warmup_steps takes the ratio instead) and added assistant_only_loss for completion-only masking."""
    import inspect
    from trl import SFTConfig  # type: ignore
    params = set(inspect.signature(SFTConfig.__init__).parameters)
    if "warmup_ratio" in kw and "warmup_ratio" not in params:
        ratio = kw.pop("warmup_ratio")
        if "warmup_steps" in params and "warmup_steps" not in kw:
            kw["warmup_steps"] = ratio
    return SFTConfig(**{k: v for k, v in kw.items() if k in params})


def chat_input_ids(tok, msgs, device):
    """Prompt token ids for generation, on both older transformers (a tensor) and newer ones (a dict)."""
    kw = {"add_generation_prompt": True, "return_tensors": "pt", "return_dict": True}
    try:
        enc = tok.apply_chat_template(msgs, enable_thinking=False, **kw)
    except TypeError:
        enc = tok.apply_chat_template(msgs, **kw)
    if hasattr(enc, "shape"):
        return enc.to(device), None
    ids = enc["input_ids"].to(device)
    mask = enc.get("attention_mask")
    return ids, (mask.to(device) if mask is not None else None)


def run_keeper_training(dataset, run_dir, opts, update=print, cancelled=lambda: False, eval_n=120):
    """Train the Project Keeper LoRA. -> (merged model dir or None if cancelled, metrics). Used by the worker and by
    tools/train_project_keeper.ipynb. update(stage, progress, message)."""
    import torch  # type: ignore
    from datasets import Dataset  # type: ignore
    from peft import LoraConfig  # type: ignore
    from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore
    from trl import SFTTrainer  # type: ignore

    train_rows = list(dataset.get("train") or [])
    test_rows = list(dataset.get("test") or [])
    if len(train_rows) < 20:
        raise ValueError("need at least 20 Project Keeper training rows")
    rng = random.Random(7)
    eval_rows = rng.sample(test_rows, min(eval_n, len(test_rows))) if test_rows else []
    base = opts.get("base_model") or "Qwen/Qwen3-0.6B"
    epochs = int(opts.get("epochs") or 2)
    update("loading", 12, f"Loading {base} ({len(train_rows)} train rows, {len(eval_rows)} held-out rows)...")
    dtype = torch.bfloat16 if (torch.cuda.is_available() and torch.cuda.is_bf16_supported()) else torch.float16
    tok = AutoTokenizer.from_pretrained(base)
    model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=dtype, device_map="auto")

    def gen_with(m):
        def generate(msgs):
            ids, mask = chat_input_ids(tok, msgs, m.device)
            with torch.no_grad():
                out = m.generate(input_ids=ids, attention_mask=mask, max_new_tokens=220, do_sample=False,
                                 pad_token_id=tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id)
            txt = tok.decode(out[0][ids.shape[1]:], skip_special_tokens=True)
            return re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()
        return generate

    update("evaluating_baseline", 20, "Scoring the base model on held-out project messages...")
    baseline = keeper_eval(gen_with(model), eval_rows)
    if cancelled():
        return None, {}
    update("training", 35, f"Fine-tuning LoRA for {epochs} epochs (assistant-only loss)...")
    ds = Dataset.from_list([{"messages": r["messages"]} for r in train_rows])
    bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    args = sft_config(
        output_dir=str(Path(run_dir) / "ckpt"), num_train_epochs=epochs, per_device_train_batch_size=4,
        gradient_accumulation_steps=2, learning_rate=2e-4, lr_scheduler_type="cosine", warmup_ratio=0.05,
        logging_steps=20, save_strategy="no", max_length=2048, assistant_only_loss=True, bf16=bf16,
        fp16=torch.cuda.is_available() and not bf16, report_to=[],
    )
    lora = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules="all-linear", task_type="CAUSAL_LM")
    trainer = SFTTrainer(model=model, args=args, train_dataset=ds, processing_class=tok, peft_config=lora)
    trainer.train()
    if cancelled():
        return None, {}
    update("evaluating", 75, "Scoring the trained model on the same held-out messages...")
    merged = trainer.model.merge_and_unload()
    candidate = keeper_eval(gen_with(merged), eval_rows)
    gate = eval_regression_gate(candidate, baseline, max_hallucination=0.10)
    merged_dir = Path(run_dir) / "merged"
    merged.save_pretrained(str(merged_dir))
    tok.save_pretrained(str(merged_dir))
    metrics = {"train": len(train_rows), "test": len(eval_rows), "baseline": baseline, "candidate": candidate,
               "gate": gate}
    return merged_dir, metrics


def run_brain_training(dataset, run_dir, opts, update=print, cancelled=lambda: False, eval_n=96):
    """Train the Home Mind Brain LoRA (`home-mind-brain`). -> (merged_dir or None, metrics)."""
    import torch  # type: ignore
    from datasets import Dataset  # type: ignore
    from peft import LoraConfig  # type: ignore
    from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore
    from trl import SFTTrainer  # type: ignore

    train_rows = list(dataset.get("train") or [])
    test_rows = list(dataset.get("test") or [])
    if len(train_rows) < 20:
        raise ValueError("need at least 20 Home Mind Brain training rows")
    rng = random.Random(7)
    eval_rows = rng.sample(test_rows, min(eval_n, len(test_rows))) if test_rows else []
    base = opts.get("base_model") or "Qwen/Qwen3-1.7B"
    epochs = int(opts.get("epochs") or 3)
    update("loading", 12, f"Loading {base} ({len(train_rows)} train / {len(eval_rows)} held-out rows)...")
    dtype = torch.bfloat16 if (torch.cuda.is_available() and torch.cuda.is_bf16_supported()) else torch.float16
    tok = AutoTokenizer.from_pretrained(base)
    model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=dtype, device_map="auto")

    def gen_with(m):
        def generate(msgs):
            ids, mask = chat_input_ids(tok, msgs, m.device)
            with torch.no_grad():
                out = m.generate(input_ids=ids, attention_mask=mask, max_new_tokens=220, do_sample=False,
                                 pad_token_id=tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id)
            txt = tok.decode(out[0][ids.shape[1]:], skip_special_tokens=True)
            return re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()
        return generate

    update("evaluating_baseline", 20, "Scoring base model on held-out Home Mind Brain worlds...")
    baseline = brain_eval(gen_with(model), eval_rows)
    if cancelled():
        return None, {}
    update("training", 35, f"Fine-tuning Home Mind Brain LoRA for {epochs} epochs (assistant-only loss)...")
    ds = Dataset.from_list([{"messages": r["messages"]} for r in train_rows])
    bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    args = sft_config(
        output_dir=str(Path(run_dir) / "ckpt"), num_train_epochs=epochs, per_device_train_batch_size=4,
        gradient_accumulation_steps=2, learning_rate=1.5e-4, lr_scheduler_type="cosine", warmup_ratio=0.05,
        logging_steps=20, save_strategy="no", max_length=2048, assistant_only_loss=True, bf16=bf16,
        fp16=torch.cuda.is_available() and not bf16, report_to=[],
    )
    lora = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules="all-linear", task_type="CAUSAL_LM")
    trainer = SFTTrainer(model=model, args=args, train_dataset=ds, processing_class=tok, peft_config=lora)
    trainer.train()
    if cancelled():
        return None, {}
    update("evaluating", 75, "Scoring trained Home Mind Brain on held-out worlds...")
    merged = trainer.model.merge_and_unload()
    candidate = brain_eval(gen_with(merged), eval_rows)
    gate = eval_regression_gate(candidate, baseline, max_hallucination=0.08)
    merged_dir = Path(run_dir) / "merged"
    merged.save_pretrained(str(merged_dir))
    tok.save_pretrained(str(merged_dir))
    metrics = {"train": len(train_rows), "test": len(eval_rows), "baseline": baseline, "candidate": candidate,
               "gate": gate}
    return merged_dir, metrics


def detect_hardware():
    """Return GPU + Ollama availability without crashing if torch isn't installed yet."""
    gpu = None
    vram_gb = None
    torch_ok = False
    try:
        import torch  # type: ignore
        torch_ok = True
        if torch.cuda.is_available():
            gpu = torch.cuda.get_device_name(0)
            vram_gb = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 1)
        elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            gpu = "Apple Silicon (MPS)"
    except Exception:  # noqa: BLE001
        pass
    ollama_bin = shutil.which("ollama")
    return {
        "torch": torch_ok,
        "gpu": gpu or "CPU only",
        "has_gpu": bool(gpu),
        "vram_gb": vram_gb,
        "ollama": bool(ollama_bin),
    }


def _extract_json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None


class WorkerState:
    """Thread-safe job registry & single-GPU training runner."""

    def __init__(self, work_dir, *, token="", dry_run=False, skip_ollama=False):
        self.work_dir = Path(work_dir).resolve()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.token = token or ""
        self.dry_run = bool(dry_run)
        self.skip_ollama = bool(skip_ollama)
        self.lock = threading.Lock()
        self.jobs = {}
        self.cancel_flags = {}
        self.active_job_id = None
        self.hw = detect_hardware()

    def health(self):
        with self.lock:
            active = self.active_job_id
            busy = active is not None and self.jobs.get(active, {}).get("state") in ("queued", "running")
            return {
                "ok": True,
                "busy": busy,
                "active_job": active if busy else None,
                "dry_run": self.dry_run,
                **self.hw,
            }

    def get_job(self, job_id):
        with self.lock:
            j = self.jobs.get(job_id)
            return dict(j) if j else None

    def _update(self, job_id, **fields):
        with self.lock:
            j = self.jobs.get(job_id)
            if not j:
                return
            log_line = fields.pop("log", None)
            j.update(fields)
            j["updated_at"] = time.time()
            if log_line:
                tail = list(j.get("log_tail") or [])
                tail.append(f"[{time.strftime('%H:%M:%S')}] {log_line}")
                j["log_tail"] = tail[-40:]

    def _cancelled(self, job_id):
        ev = self.cancel_flags.get(job_id)
        return bool(ev and ev.is_set())

    def submit(self, target, dataset, options=None):
        if target not in VALID_TARGETS:
            raise ValueError(f"unknown target '{target}'")
        if not isinstance(dataset, dict):
            raise ValueError("dataset must be a JSON object")
        with self.lock:
            if self.active_job_id and self.jobs[self.active_job_id]["state"] in ("queued", "running"):
                raise RuntimeError(f"another training job is already running ({self.active_job_id})")
            job_id = f"{target}-{uuid.uuid4().hex[:8]}"
            now = time.time()
            job = {
                "id": job_id,
                "target": target,
                "state": "queued",
                "stage": "queued",
                "progress": 0,
                "created_at": now,
                "updated_at": now,
                "options": dict(options or {}),
                "metrics": {},
                "log_tail": [f"[{time.strftime('%H:%M:%S')}] Accepted {target} training job"],
            }
            self.jobs[job_id] = job
            self.cancel_flags[job_id] = threading.Event()
            self.active_job_id = job_id

        t = threading.Thread(target=self._run_job, args=(job_id, target, dataset, dict(options or {})), daemon=True)
        t.start()
        return self.get_job(job_id)

    def cancel(self, job_id):
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError(f"unknown job '{job_id}'")
            ev = self.cancel_flags.get(job_id)
            if ev:
                ev.set()
            j = self.jobs[job_id]
            if j["state"] in ("queued", "running"):
                j["state"] = "cancelled"
                j["stage"] = "cancelled"
                j["updated_at"] = time.time()
                tail = list(j.get("log_tail") or [])
                tail.append(f"[{time.strftime('%H:%M:%S')}] Cancellation requested")
                j["log_tail"] = tail[-40:]
                if self.active_job_id == job_id:
                    self.active_job_id = None
            return dict(j)

    # ---- execution pipeline ----------------------------------------------------------------------------------
    def _run_job(self, job_id, target, dataset, opts):
        run_dir = self.work_dir / job_id
        run_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._update(job_id, state="running", stage="preparing", progress=5,
                         log=f"Writing dataset to {run_dir}")
            (run_dir / "dataset.json").write_text(json.dumps(dataset, ensure_ascii=False), encoding="utf-8")

            if self.dry_run:
                self._run_dry(job_id, target, dataset, opts, run_dir)
                return

            if target == "memgraph":
                self._train_memgraph(job_id, dataset, opts, run_dir)
            elif target == "persona":
                self._train_persona(job_id, dataset, opts, run_dir)
            elif target == "control":
                self._train_control(job_id, dataset, opts, run_dir)
            elif target == "keeper":
                self._train_keeper(job_id, dataset, opts, run_dir)
            elif target == "brain":
                self._train_brain(job_id, dataset, opts, run_dir)
        except Exception as e:  # noqa: BLE001
            if not self._cancelled(job_id):
                self._update(job_id, state="failed", stage="failed", error=str(e)[:400],
                             log=f"ERROR: {e}")
        finally:
            with self.lock:
                if self.active_job_id == job_id:
                    self.active_job_id = None

    def _run_dry(self, job_id, target, dataset, opts, run_dir):
        """Fast deterministic dry-run for connection checks & automated tests (no GPU needed)."""
        stages = [
            ("preparing", 20, "Validated dataset bundle (dry-run)"),
            ("training", 55, f"Simulated LoRA/SFT training on {opts.get('base_model', 'base')}"),
            ("evaluating", 80, "Simulated held-out evaluation & gate check"),
            ("exporting", 95, "Simulated GGUF export & Ollama registration"),
        ]
        for stg, pct, msg in stages:
            if self._cancelled(job_id):
                return
            self._update(job_id, stage=stg, progress=pct, log=msg)
            time.sleep(0.05)

        if target == "memgraph":
            n = len(dataset.get("records") or [])
            baseline = {"accuracy": 0.72, "golden_score": 0.90, "hallucination_rate": 0.04}
            candidate = {"accuracy": 0.88, "golden_score": 0.95, "hallucination_rate": 0.01}
            gate = eval_regression_gate(candidate, baseline)
            metrics = {"examples": n, "baseline": baseline, "candidate": candidate, "gate": gate}
        elif target == "persona":
            n = len(dataset.get("pairs") or dataset.get("items") or [])
            metrics = {"examples": n, "pass_rate": 0.94, "passed": True}
        elif target == "keeper":
            baseline = {"accuracy": 0.31, "golden_score": 0.86, "hallucination_rate": 0.22}
            candidate = {"accuracy": 0.9, "golden_score": 1.0, "hallucination_rate": 0.03}
            metrics = {"train": len(dataset.get("train") or []), "test": len(dataset.get("test") or []),
                       "baseline": baseline, "candidate": candidate,
                       "gate": eval_regression_gate(candidate, baseline, max_hallucination=0.10)}
        elif target == "brain":
            baseline = {"accuracy": 0.62, "golden_score": 0.68, "hallucination_rate": 0.14}
            candidate = {"accuracy": 0.93, "golden_score": 0.96, "hallucination_rate": 0.02}
            metrics = {"train": len(dataset.get("train") or []), "test": len(dataset.get("test") or []),
                       "baseline": baseline, "candidate": candidate,
                       "gate": eval_regression_gate(candidate, baseline, max_hallucination=0.08)}
        else:
            n_tr = len(dataset.get("train") or [])
            n_te = len(dataset.get("test") or [])
            baseline = {"accuracy": 0.35, "golden_score": 0.60, "hallucination_rate": 0.25}
            candidate = {"accuracy": 0.93, "golden_score": 0.96, "hallucination_rate": 0.03}
            metrics = {"train": n_tr, "test": n_te, "before_accuracy": 0.35, "after_accuracy": 0.93,
                       "baseline": baseline, "candidate": candidate,
                       "gate": eval_regression_gate(candidate, baseline, max_hallucination=0.08)}

        gguf = str(run_dir / (opts.get("gguf_name") or f"{target}.gguf"))
        Path(gguf).write_text("dry-run-gguf\n", encoding="utf-8")
        self._update(
            job_id,
            state="done",
            stage="done",
            progress=100,
            metrics=metrics,
            gguf_path=gguf,
            ollama_model=opts.get("ollama_name") or target,
            log=f"Dry-run complete -> {opts.get('ollama_name') or target} (quant={opts.get('quant', 'q8_0')})",
        )

    # ---- GGUF conversion + Ollama registration ---------------------------------------------------------------
    def _ensure_llama_cpp(self, job_id):
        repo = self.work_dir / "llama.cpp"
        converter = repo / "convert_hf_to_gguf.py"
        if converter.exists():
            return converter
        self._update(job_id, stage="exporting", progress=84, log="Cloning llama.cpp converter (one-time setup)...")
        subprocess.run(
            ["git", "clone", "--depth", "1", "https://github.com/ggml-org/llama.cpp", str(repo)],
            check=True, capture_output=True, text=True,
        )
        return converter

    def _export_gguf_and_ollama(self, job_id, merged_dir, gguf_name, ollama_name, *,
                                temperature=0.1, num_predict=256, num_ctx=4096,
                                quant="q8_0", no_think=False, system=None):
        converter = self._ensure_llama_cpp(job_id)
        gguf_path = Path(merged_dir).parent / gguf_name
        q_fmt = str(quant or "q8_0").strip().lower()
        quant_bin = shutil.which("llama-quantize")
        if q_fmt == "q4_k_m" and quant_bin:
            f16_path = Path(merged_dir).parent / (Path(gguf_name).stem + ".f16.gguf")
            self._update(job_id, stage="exporting", progress=86, log=f"Converting to f16 then quantizing ({gguf_name}, Q4_K_M)...")
            subprocess.run(
                [sys.executable, str(converter), str(merged_dir), "--outtype", "f16", "--outfile", str(f16_path)],
                check=True,
            )
            subprocess.run([quant_bin, str(f16_path), str(gguf_path), "Q4_K_M"], check=True)
            try:
                f16_path.unlink()
            except OSError:
                pass
        else:
            outtype = "f16" if q_fmt == "f16" else "q8_0"
            note = " (llama-quantize not installed; falling back to q8_0)" if q_fmt == "q4_k_m" else ""
            self._update(job_id, stage="exporting", progress=88, log=f"Converting to GGUF ({gguf_name}, {outtype}){note}...")
            subprocess.run(
                [sys.executable, str(converter), str(merged_dir), "--outtype", outtype, "--outfile", str(gguf_path)],
                check=True,
            )
        registered = None
        if not self.skip_ollama and shutil.which("ollama") and ollama_name:
            self._update(job_id, stage="exporting", progress=95, log=f"Registering Ollama model '{ollama_name}'...")
            modelfile = gguf_path.parent / "Modelfile"
            modelfile.write_text(
                render_modelfile(
                    gguf_path, temperature=temperature, num_predict=num_predict,
                    num_ctx=num_ctx, no_think=no_think, system=system,
                ),
                encoding="utf-8",
            )
            subprocess.run(["ollama", "create", ollama_name, "-f", str(modelfile)], check=True)
            registered = ollama_name
        return str(gguf_path), registered

    # ---- real GPU training: MemGraph LoRA --------------------------------------------------------------------
    def _train_memgraph(self, job_id, dataset, opts, run_dir):
        import torch  # type: ignore
        from datasets import Dataset  # type: ignore
        from peft import LoraConfig  # type: ignore
        from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore
        from trl import SFTTrainer  # type: ignore

        records = list(dataset.get("records") or [])
        if len(records) < 4:
            raise ValueError("need at least 4 MemGraph training records")
        lib_sys = dataset.get("librarian_system") or "You are the memory graph Librarian. Reply with JSON only."
        arc_sys = dataset.get("archivist_system") or "You are the memory graph Archivist. Reply with JSON only."

        def to_row(rec):
            sys_p = lib_sys if rec.get("mode") == "[RETRIEVE]" else arc_sys
            return {
                "messages": [
                    {"role": "system", "content": sys_p},
                    {"role": "user", "content": f"{rec.get('mode', '[INGEST]')} {rec.get('input', '')}"},
                    {"role": "assistant", "content": json.dumps(rec.get("output", {}), ensure_ascii=False)},
                ],
                "golden": bool(rec.get("golden")),
                "expected": rec.get("output", {}),
            }

        rng = random.Random(7)
        rows = [to_row(r) for r in records]
        rng.shuffle(rows)
        cut = max(2, min(len(rows) // 5, 40))
        val_rows, train_rows = rows[:cut], rows[cut:]
        golden_rows = [r for r in rows if r["golden"]][:20]

        base = opts.get("base_model") or "Qwen/Qwen3-0.6B"
        epochs = int(opts.get("epochs") or 3)
        self._update(job_id, stage="loading", progress=12, log=f"Loading {base} ({len(train_rows)} train / {len(val_rows)} eval)...")
        dtype = torch.bfloat16 if (torch.cuda.is_available() and torch.cuda.is_bf16_supported()) else torch.float16
        tok = AutoTokenizer.from_pretrained(base)
        model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=dtype, device_map="auto")

        def score_split(m, split):
            if not split:
                return {"accuracy": 1.0, "hallucination_rate": 0.0}
            ok = hall = 0
            for r in split:
                msgs = r["messages"][:2]
                ids, mask = chat_input_ids(tok, msgs, m.device)
                with torch.no_grad():
                    out = m.generate(input_ids=ids, attention_mask=mask, max_new_tokens=200, do_sample=False)
                txt = tok.decode(out[0][ids.shape[1]:], skip_special_tokens=True)
                parsed = _extract_json(txt)
                passed, bad = score_memgraph_record(r["expected"], parsed)
                ok += int(passed)
                hall += int(bad)
            return {"accuracy": round(ok / len(split), 4), "hallucination_rate": round(hall / len(split), 4)}

        self._update(job_id, stage="evaluating_baseline", progress=22, log="Scoring baseline before LoRA...")
        b_val = score_split(model, val_rows)
        b_gold = score_split(model, golden_rows)
        baseline = {"accuracy": b_val["accuracy"], "golden_score": b_gold["accuracy"],
                    "hallucination_rate": b_val["hallucination_rate"]}

        if self._cancelled(job_id):
            return
        self._update(job_id, stage="training", progress=35, log=f"Fine-tuning LoRA for {epochs} epochs (assistant-only loss)...")
        ds = Dataset.from_list([{"messages": r["messages"]} for r in train_rows])
        args = sft_config(
            output_dir=str(run_dir / "ckpt"),
            num_train_epochs=epochs,
            per_device_train_batch_size=4,
            gradient_accumulation_steps=2,
            learning_rate=2e-4,
            lr_scheduler_type="cosine",
            warmup_ratio=0.05,
            logging_steps=10,
            save_strategy="no",
            max_length=1024,
            assistant_only_loss=True,
            bf16=torch.cuda.is_available() and torch.cuda.is_bf16_supported(),
            fp16=torch.cuda.is_available() and not torch.cuda.is_bf16_supported(),
            report_to=[],
        )
        lora = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules="all-linear", task_type="CAUSAL_LM")
        trainer = SFTTrainer(model=model, args=args, train_dataset=ds, processing_class=tok, peft_config=lora)
        trainer.train()

        if self._cancelled(job_id):
            return
        self._update(job_id, stage="evaluating", progress=75, log="Evaluating candidate LoRA & regression gate...")
        merged = trainer.model.merge_and_unload()
        c_val = score_split(merged, val_rows)
        c_gold = score_split(merged, golden_rows)
        candidate = {"accuracy": c_val["accuracy"], "golden_score": c_gold["accuracy"],
                     "hallucination_rate": c_val["hallucination_rate"]}
        gate = eval_regression_gate(candidate, baseline)
        metrics = {"examples": len(records), "baseline": baseline, "candidate": candidate, "gate": gate}

        merged_dir = run_dir / "merged"
        merged.save_pretrained(str(merged_dir))
        tok.save_pretrained(str(merged_dir))
        gguf_path, ollama_model = self._export_gguf_and_ollama(
            job_id, merged_dir, opts.get("gguf_name") or "memgraph-lora.gguf",
            opts.get("ollama_name") or "memgraph-lora" if gate["promote"] else "",
            temperature=0.0, num_predict=256, num_ctx=4096,
            quant=opts.get("quant", "q8_0"), no_think=True,
        )
        self._update(
            job_id, state="done", stage="done", progress=100, metrics=metrics,
            gguf_path=gguf_path, ollama_model=ollama_model,
            log=(f"Promoted to Ollama '{ollama_model}'" if ollama_model
                 else f"Saved GGUF ({gguf_path}); gate note: {'; '.join(gate['reasons']) or 'Ollama not found'}"),
        )

    # ---- real GPU training: Project Keeper LoRA -------------------------------------------------------------
    def _train_keeper(self, job_id, dataset, opts, run_dir):
        def upd(stage, progress, msg):
            self._update(job_id, stage=stage, progress=progress, log=msg)
        merged_dir, metrics = run_keeper_training(dataset, run_dir, opts, update=upd,
                                                  cancelled=lambda: self._cancelled(job_id))
        if merged_dir is None:
            return
        gate = metrics["gate"]
        gguf_path, ollama_model = self._export_gguf_and_ollama(
            job_id, merged_dir, opts.get("gguf_name") or "home-mind-keeper.gguf",
            (opts.get("ollama_name") or "home-mind-keeper") if gate["promote"] else "",
            temperature=0.0, num_predict=256, num_ctx=4096,
            quant=opts.get("quant", "q8_0"), no_think=True,
        )
        self._update(
            job_id, state="done", stage="done", progress=100, metrics=metrics,
            gguf_path=gguf_path, ollama_model=ollama_model,
            log=(f"Promoted to Ollama '{ollama_model}' (held-out exact patches {metrics['baseline']['accuracy']:.0%} -> "
                 f"{metrics['candidate']['accuracy']:.0%})" if ollama_model
                 else f"Saved GGUF ({gguf_path}); gate: {'; '.join(gate['reasons']) or 'Ollama not found'}"),
        )

    # ---- real GPU training: Home Mind Brain LoRA -------------------------------------------------------------
    def _train_brain(self, job_id, dataset, opts, run_dir):
        def upd(stage, progress, msg):
            self._update(job_id, stage=stage, progress=progress, log=msg)
        merged_dir, metrics = run_brain_training(dataset, run_dir, opts, update=upd,
                                                 cancelled=lambda: self._cancelled(job_id))
        if merged_dir is None:
            return
        gate = metrics["gate"]
        gguf_path, ollama_model = self._export_gguf_and_ollama(
            job_id, merged_dir, opts.get("gguf_name") or "home-mind-brain.gguf",
            (opts.get("ollama_name") or "home-mind-brain") if gate["promote"] else "",
            temperature=0.15, num_predict=512, num_ctx=8192,
            quant=opts.get("quant", "q8_0"), no_think=True,
        )
        self._update(
            job_id, state="done", stage="done", progress=100, metrics=metrics,
            gguf_path=gguf_path, ollama_model=ollama_model,
            log=(f"Promoted to Ollama '{ollama_model}' (held-out brain {metrics['baseline']['accuracy']:.0%} -> "
                 f"{metrics['candidate']['accuracy']:.0%})" if ollama_model
                 else f"Saved GGUF ({gguf_path}); gate: {'; '.join(gate['reasons']) or 'Ollama not found'}"),
        )

    # ---- real GPU training: Persona Voice LoRA ---------------------------------------------------------------
    def _train_persona(self, job_id, dataset, opts, run_dir):
        import torch  # type: ignore
        from datasets import Dataset  # type: ignore
        from peft import LoraConfig  # type: ignore
        from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore
        from trl import SFTTrainer  # type: ignore

        prompt_sys = f"{dataset.get('prompt', '')}\n\n{dataset.get('style_system', '')}".strip()
        items = list(dataset.get("items") or [])
        pairs = list(dataset.get("pairs") or [])
        api_key = os.environ.get("GEMINI_API_KEY") or ""
        if not pairs and not api_key:
            raise ValueError("No starter pairs in bundle and GEMINI_API_KEY is unset on the trainer worker")
        if api_key and len(pairs) < 250 and items:
            from google import genai  # type: ignore
            client = genai.Client(api_key=api_key)
            shots = "\n".join(f"[{e['emotion']}] {e['plain']}\n=> {e['styled']}" for e in (dataset.get("examples") or []))
            self._update(job_id, stage="teacher", progress=15,
                         log=f"Expanding {len(pairs)} starter pairs with Gemini teacher on {len(items)} items...")
            seen_p = {(p["plain"], p["emotion"]) for p in pairs}
            for idx, it in enumerate(items):
                if self._cancelled(job_id):
                    return
                if (it["plain"], it["emotion"]) in seen_p:
                    continue
                ask = f"{prompt_sys}\n\nExamples:\n{shots}\n\nNow:\n[{it['emotion']}] {it['plain']}\n=>"
                try:
                    out = client.models.generate_content(model="gemini-flash-latest", contents=ask).text.strip().splitlines()[0].strip()
                    out = re.sub(r"^=>\s*", "", out).strip().strip('"')
                    if out and out != it["plain"] and persona_check(it["plain"], out):
                        pairs.append({"emotion": it["emotion"], "plain": it["plain"], "styled": out})
                        seen_p.add((it["plain"], it["emotion"]))
                except Exception:  # noqa: BLE001
                    time.sleep(1.0)
                if idx and idx % 50 == 0:
                    self._update(job_id, progress=15 + int(25 * idx / max(1, len(items))),
                                 log=f"Teacher {idx}/{len(items)}: kept {len(pairs)}")
        if len(pairs) < 20:
            raise ValueError(f"only {len(pairs)} styled pairs passed fact checks (need >= 20)")

        base = opts.get("base_model") or "Qwen/Qwen3-0.6B"
        epochs = int(opts.get("epochs") or 3)
        self._update(job_id, stage="training", progress=45, log=f"Training {base} LoRA on {len(pairs)} pairs (assistant-only loss)...")
        dtype = torch.bfloat16 if (torch.cuda.is_available() and torch.cuda.is_bf16_supported()) else torch.float16
        tok = AutoTokenizer.from_pretrained(base)
        model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=dtype, device_map="auto")
        random.Random(7).shuffle(pairs)
        cut = max(20, len(pairs) // 10)
        test, train = pairs[:cut], pairs[cut:]
        ds = Dataset.from_list([
            {"messages": [
                {"role": "system", "content": prompt_sys},
                {"role": "user", "content": f"[{p['emotion']}] {p['plain']}"},
                {"role": "assistant", "content": p["styled"]},
            ]}
            for p in train
        ])
        args = sft_config(
            output_dir=str(run_dir / "ckpt"), num_train_epochs=epochs, per_device_train_batch_size=8,
            gradient_accumulation_steps=2, learning_rate=2e-4, lr_scheduler_type="cosine", warmup_ratio=0.05,
            logging_steps=20, save_strategy="no", max_length=1024, assistant_only_loss=True,
            bf16=torch.cuda.is_available() and torch.cuda.is_bf16_supported(),
            fp16=torch.cuda.is_available() and not torch.cuda.is_bf16_supported(), report_to=[],
        )
        lora = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules="all-linear", task_type="CAUSAL_LM")
        trainer = SFTTrainer(model=model, args=args, train_dataset=ds, processing_class=tok, peft_config=lora)
        trainer.train()

        self._update(job_id, stage="evaluating", progress=78, log="Scoring persona pass rate on held-out answers...")
        merged = trainer.model.merge_and_unload()
        ok = 0
        for p in test:
            msgs = [{"role": "system", "content": prompt_sys}, {"role": "user", "content": f"[{p['emotion']}] {p['plain']}"}]
            ids, mask = chat_input_ids(tok, msgs, merged.device)
            with torch.no_grad():
                out = merged.generate(input_ids=ids, attention_mask=mask, max_new_tokens=120, do_sample=False)
            styled = tok.decode(out[0][ids.shape[1]:], skip_special_tokens=True).strip().splitlines()[0].strip()
            ok += int(persona_check(p["plain"], styled) and styled != p["plain"])
        pass_rate = round(ok / len(test), 4)

        merged_dir = run_dir / "merged"
        merged.save_pretrained(str(merged_dir))
        tok.save_pretrained(str(merged_dir))
        gguf_path, ollama_model = self._export_gguf_and_ollama(
            job_id, merged_dir, opts.get("gguf_name") or "jeeves-style.gguf",
            opts.get("ollama_name") or "jeeves-style", temperature=0.3, num_predict=120,
            num_ctx=2048, quant=opts.get("quant", "q8_0"), no_think=True,
        )
        self._update(
            job_id, state="done", stage="done", progress=100,
            metrics={"examples": len(pairs), "pass_rate": pass_rate, "passed": pass_rate >= 0.85},
            gguf_path=gguf_path, ollama_model=ollama_model,
            log=f"Done: pass_rate={pass_rate:.0%}, GGUF={gguf_path}",
        )

    # ---- real GPU training: Home Control FunctionGemma -------------------------------------------------------
    def _train_control(self, job_id, dataset, opts, run_dir):
        import torch  # type: ignore
        from datasets import Dataset  # type: ignore
        from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore
        from trl import SFTTrainer  # type: ignore

        train_rows = list(dataset.get("train") or [])
        test_rows = list(dataset.get("test") or [])
        if not train_rows:
            raise ValueError("control dataset has 0 training rows (refresh Home Assistant devices first)")

        base = opts.get("base_model") or "google/functiongemma-270m-it"
        epochs = int(opts.get("epochs") or 4)
        rng = random.Random(7)
        eval_rows = rng.sample(test_rows, min(120, len(test_rows))) if test_rows else []
        self._update(job_id, stage="loading", progress=15, log=f"Loading {base} ({len(train_rows)} train / {len(eval_rows)} eval)...")
        tok = AutoTokenizer.from_pretrained(base)
        model = AutoModelForCausalLM.from_pretrained(base, dtype="auto", device_map="auto", attn_implementation="eager")

        def gen_with(m):
            def generate(msgs, tools=None):
                kw = {"add_generation_prompt": True, "return_tensors": "pt", "return_dict": True}
                if tools:
                    kw["tools"] = tools
                enc = tok.apply_chat_template(msgs, **kw)
                ids = enc.to(m.device) if hasattr(enc, "shape") else enc["input_ids"].to(m.device)
                mask = None if hasattr(enc, "shape") else (enc.get("attention_mask").to(m.device) if enc.get("attention_mask") is not None else None)
                with torch.no_grad():
                    out = m.generate(input_ids=ids, attention_mask=mask, max_new_tokens=96, do_sample=False,
                                     pad_token_id=tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id)
                return tok.decode(out[0][ids.shape[1]:], skip_special_tokens=False)
            return generate

        self._update(job_id, stage="evaluating_baseline", progress=22, log="Scoring FunctionGemma baseline on held-out requests...")
        baseline = control_eval(gen_with(model), eval_rows)
        if self._cancelled(job_id):
            return

        bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
        self._update(job_id, stage="training", progress=35, log=f"Fine-tuning FunctionGemma for {epochs} epochs (cosine LR)...")
        args = sft_config(
            output_dir=str(run_dir / "ckpt"), max_length=2048, packing=False, num_train_epochs=epochs,
            per_device_train_batch_size=8, gradient_accumulation_steps=1, learning_rate=5e-5,
            lr_scheduler_type="cosine", warmup_ratio=0.05, optim="adamw_torch_fused", logging_steps=10,
            assistant_only_loss=True, eval_strategy="no", save_strategy="no", bf16=bf16, fp16=not bf16, report_to=[],
        )
        trainer = SFTTrainer(model=model, args=args, train_dataset=Dataset.from_list(train_rows), processing_class=tok)
        trainer.train()

        if self._cancelled(job_id):
            return
        self._update(job_id, stage="evaluating", progress=76, log="Scoring fine-tuned FunctionGemma on held-out requests...")
        candidate = control_eval(gen_with(trainer.model), eval_rows)
        gate = eval_regression_gate(candidate, baseline, max_hallucination=0.08)

        merged_dir = run_dir / "merged"
        trainer.save_model(str(merged_dir))
        tok.save_pretrained(str(merged_dir))
        gguf_path, ollama_model = self._export_gguf_and_ollama(
            job_id, merged_dir, opts.get("gguf_name") or "home-mind-control.gguf",
            (opts.get("ollama_name") or "home-mind-control") if gate["promote"] else "",
            temperature=0.0, num_predict=128, num_ctx=4096,
            quant=opts.get("quant", "q8_0"),
        )
        self._update(
            job_id, state="done", stage="done", progress=100,
            metrics={
                "train": len(train_rows), "test": len(eval_rows),
                "before_accuracy": baseline["accuracy"], "after_accuracy": candidate["accuracy"],
                "baseline": baseline, "candidate": candidate, "gate": gate,
            },
            gguf_path=gguf_path, ollama_model=ollama_model,
            log=(f"Promoted to Ollama '{ollama_model}' ({baseline['accuracy']:.0%} -> {candidate['accuracy']:.0%})"
                 if ollama_model
                 else f"Saved GGUF ({gguf_path}); {baseline['accuracy']:.0%} -> {candidate['accuracy']:.0%}"),
        )


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A002
            pass  # keep stdout clean

        def _send(self, code, obj):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self):
            if not state.token:
                return True
            hdr = self.headers.get("Authorization") or ""
            got = hdr[7:].strip() if hdr.startswith("Bearer ") else ""
            return hmac.compare_digest(got, state.token)

        def _read_json(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self):  # noqa: N802
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            if self.path == "/health":
                return self._send(200, state.health())
            if self.path.startswith("/jobs/"):
                jid = self.path[len("/jobs/"):].split("?")[0].strip("/")
                j = state.get_job(jid)
                if not j:
                    return self._send(404, {"error": "job not found"})
                return self._send(200, j)
            return self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            try:
                body = self._read_json()
            except Exception:  # noqa: BLE001
                return self._send(400, {"error": "invalid JSON"})
            if self.path == "/jobs":
                try:
                    j = state.submit(body.get("target"), body.get("dataset"), body.get("options"))
                    return self._send(202, j)
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                except RuntimeError as e:
                    return self._send(409, {"error": str(e)})
            if self.path.startswith("/jobs/") and self.path.endswith("/cancel"):
                jid = self.path[len("/jobs/"):-len("/cancel")].strip("/")
                try:
                    return self._send(200, state.cancel(jid))
                except KeyError:
                    return self._send(404, {"error": "job not found"})
            return self._send(404, {"error": "not found"})

    return Handler


def start_server(host="0.0.0.0", port=8090, *, work_dir="./home_mind_training", token="",
                 dry_run=False, skip_ollama=False):
    state = WorkerState(work_dir, token=token, dry_run=dry_run, skip_ollama=skip_ollama)
    srv = ThreadingHTTPServer((host, port), make_handler(state))
    return srv, state


def main():
    p = argparse.ArgumentParser(description="Home Mind local GPU trainer worker")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8090)
    p.add_argument("--work-dir", default="./home_mind_training")
    p.add_argument("--token", default=os.environ.get("TRAINER_TOKEN", ""))
    p.add_argument("--dry-run", action="store_true", help="Simulate training without a GPU (connection test)")
    p.add_argument("--skip-ollama", action="store_true", help="Export GGUF only, do not call ollama create")
    a = p.parse_args()
    srv, state = start_server(a.host, a.port, work_dir=a.work_dir, token=a.token,
                              dry_run=a.dry_run, skip_ollama=a.skip_ollama)
    h = state.health()
    print(f"Home Mind Trainer Worker listening on http://{a.host}:{a.port}")
    print(f"  GPU: {h['gpu']}  |  Ollama: {'yes' if h['ollama'] else 'no'}  |  Auth: {'token' if a.token else 'open'}")
    print(f"  Set trainer_url: http://<THIS_PC_IP>:{a.port} in Home Mind config.yaml")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping trainer worker.")
        srv.shutdown()


if __name__ == "__main__":
    main()
