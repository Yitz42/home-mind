# Tuned Ollama Modelfile Presets for Home Mind Small LLMs

Ready-to-use `Modelfile` presets tuned for fast, grounded local inference on small hardware (CPU, 4–12 GB GPUs, Apple Silicon).

## Presets

| File | Target Role | Context | Temp | Why these settings |
|---|---|---:|---:|---|
| `Modelfile.brain-small` | Main answering model (`home-mind-brain` or stock `qwen3:4b`/`qwen3:1.7b`) | 8192 | 0.15 | Enough headroom for notes + graph + docs without silent truncation; `min_p 0.05` & `<think>` stop guard prevent rambling |
| `Modelfile.specialist-json` | `memgraph-lora` / `home-mind-keeper` | 4096 | 0.0 | Greedy deterministic JSON decoding with compact `num_predict 256` and no `<think>` waste |
| `Modelfile.control` | `home-mind-control` (FunctionGemma-270M) | 4096 | 0.0 | Single-slot tool-schema prefix caching with greedy decoding |
| `Modelfile.persona` | `jeeves-style` (Qwen3-0.6B LoRA) | 2048 | 0.3 | Short, crisp style rewrites capped at 120 tokens |

## Quick Start

### Zero-training stock model tuning
```bash
ollama pull qwen3:4b
ollama create home-mind-qwen4b -f tools/modelfiles/Modelfile.brain-small
```

### Recommended Ollama Server Environment (KV-cache & speed)
Set these on the machine running Ollama for lower VRAM usage and faster repeated prompts:
```bash
export OLLAMA_FLASH_ATTENTION=1
export OLLAMA_KV_CACHE_TYPE=q8_0
export OLLAMA_KEEP_ALIVE=30m
```

### Quantization Guide (`q4_k_m` vs `q8_0`)
- **CPU / 4 GB VRAM**: pass `"quant": "q4_k_m"` to `/api/trainer/start` (requires `llama-quantize` on the worker; halves memory and speeds up CPU decode ~1.6–2×).
- **8 GB+ VRAM**: keep default `"q8_0"` for maximum JSON and grounding precision on 0.6B–1.7B models.
