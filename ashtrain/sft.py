"""LoRA / QLoRA fine-tuning on AshCode's samples, with the optional mHC retrofit.

Defaults follow the RLM paper's RLM-Qwen3-8B run (batch 64, 300 steps), with
the batch built by gradient accumulation so it fits one consumer card:

  8 GB NVIDIA (yours):  --load-4bit, a dense model up to ~8B (Qwen3-4B / Qwen3-8B),
                        micro-batch 1, --max-len 4096, gradient checkpointing.
  Ash-Core's MoE (Qwen3.6-35B-A3B and up): a rented 24-80 GB GPU.

The loss covers only the last assistant turn of each sample (its history is
input), which is how the paper turned each root turn into one sample.
`compare_mhc` trains the same data twice, plain and with mHC, from the same seed,
and reports held-out loss: colibri gets mHC support only if mHC wins.
"""

from __future__ import annotations

import json
import math
import random
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class SFTConfig:
    model: str
    data: str
    out: str
    steps: int = 300
    batch: int = 64                  # effective batch (micro_batch x accumulation)
    micro_batch: int = 1
    lr: float = 2e-4
    max_len: int = 4096
    lora_r: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    load_4bit: bool = False
    mhc: bool = False
    mhc_streams: int = 4
    mhc_lr: float = 1e-3
    eval_fraction: float = 0.1
    eval_every: int = 50
    seed: int = 0
    gradient_checkpointing: bool = True
    target_modules: List[str] = field(default_factory=lambda: [
        "q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])


def _normalize_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """OpenAI-style messages -> what HF chat templates expect (tool arguments as dicts)."""
    out = []
    for m in messages:
        m = {k: v for k, v in m.items() if k in ("role", "content", "tool_calls", "tool_call_id", "name")}
        if m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                fn = dict(c.get("function") or {})
                if isinstance(fn.get("arguments"), str):
                    try:
                        fn["arguments"] = json.loads(fn["arguments"] or "{}")
                    except ValueError:
                        fn["arguments"] = {}
                calls.append({"type": "function", "id": c.get("id"), "function": fn})
            m["tool_calls"] = calls
        if m.get("content") is None:
            m["content"] = ""
        out.append(m)
    return out


def encode_sample(tokenizer: Any, sample: Dict[str, Any], max_len: int) -> Optional[Dict[str, List[int]]]:
    """input_ids and labels, with -100 on everything but the final assistant turn."""
    messages = _normalize_messages(sample["messages"])
    tools = sample.get("tools") or None
    try:
        full = tokenizer.apply_chat_template(messages, tools=tools, tokenize=False)
        prefix = tokenizer.apply_chat_template(messages[:-1], tools=tools, tokenize=False,
                                               add_generation_prompt=True)
    except Exception:
        return None
    if not full.startswith(prefix):
        return None
    full_ids = tokenizer(full, add_special_tokens=False)["input_ids"]
    prefix_len = len(tokenizer(prefix, add_special_tokens=False)["input_ids"])
    if len(full_ids) > max_len or prefix_len >= len(full_ids):
        return None
    labels = [-100] * prefix_len + full_ids[prefix_len:]
    return {"input_ids": full_ids, "labels": labels}


def load_samples(path: str) -> List[Dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as handle:
        return [json.loads(l) for l in handle if l.strip()]


def _batches(items: List[Dict[str, List[int]]], size: int, pad_id: int, rng: random.Random):
    import torch
    order = list(range(len(items)))
    while True:
        rng.shuffle(order)
        for i in range(0, len(order), size):
            chunk = [items[j] for j in order[i:i + size]]
            width = max(len(c["input_ids"]) for c in chunk)
            ids = torch.full((len(chunk), width), pad_id, dtype=torch.long)
            labels = torch.full((len(chunk), width), -100, dtype=torch.long)
            mask = torch.zeros((len(chunk), width), dtype=torch.long)
            for r, c in enumerate(chunk):
                n = len(c["input_ids"])
                ids[r, :n] = torch.tensor(c["input_ids"])
                labels[r, :n] = torch.tensor(c["labels"])
                mask[r, :n] = 1
            yield ids, labels, mask


def train(cfg: SFTConfig, model: Any = None, tokenizer: Any = None, log: Any = print) -> Dict[str, Any]:
    import torch
    from peft import LoraConfig, get_peft_model

    log = log or (lambda *_: None)
    torch.manual_seed(cfg.seed)
    rng = random.Random(cfg.seed)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if tokenizer is None:
        from transformers import AutoTokenizer
        tokenizer = AutoTokenizer.from_pretrained(cfg.model)
    if model is None:
        from transformers import AutoModelForCausalLM
        kwargs: Dict[str, Any] = {"torch_dtype": torch.bfloat16 if device == "cuda" else torch.float32}
        if cfg.load_4bit:
            from transformers import BitsAndBytesConfig
            kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=torch.bfloat16)
            kwargs["device_map"] = {"": 0}
        model = AutoModelForCausalLM.from_pretrained(cfg.model, **kwargs)
        if cfg.load_4bit:
            from peft import prepare_model_for_kbit_training
            model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=cfg.gradient_checkpointing)
        else:
            model.to(device)
    device = next(model.parameters()).device
    if cfg.gradient_checkpointing and hasattr(model, "gradient_checkpointing_enable"):
        model.gradient_checkpointing_enable()
        if hasattr(model, "enable_input_require_grads"):
            model.enable_input_require_grads()
    present = {name.rsplit(".", 1)[-1] for name, _ in model.named_modules()}
    targets = [t for t in cfg.target_modules if t in present] or None
    model = get_peft_model(model, LoraConfig(r=cfg.lora_r, lora_alpha=cfg.lora_alpha,
                                             lora_dropout=cfg.lora_dropout, target_modules=targets,
                                             task_type="CAUSAL_LM"))
    groups = [{"params": [p for p in model.parameters() if p.requires_grad], "lr": cfg.lr}]
    if cfg.mhc:
        from .mhc import mhc_parameters, retrofit_mhc
        retrofit_mhc(model.get_base_model(), cfg.mhc_streams)
        params = mhc_parameters(model)
        for p in params:
            p.requires_grad_(True)
        groups.append({"params": params, "lr": cfg.mhc_lr})

    samples = [s for s in (encode_sample(tokenizer, x, cfg.max_len) for x in load_samples(cfg.data)) if s]
    if len(samples) < 2:
        raise ValueError(f"only {len(samples)} usable samples in {cfg.data}")
    rng.shuffle(samples)
    n_eval = max(1, int(len(samples) * cfg.eval_fraction))
    eval_set, train_set = samples[:n_eval], samples[n_eval:]
    pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else (tokenizer.eos_token_id or 0)
    batches = _batches(train_set, cfg.micro_batch, pad, rng)
    accum = max(1, cfg.batch // cfg.micro_batch)
    opt = torch.optim.AdamW(groups, weight_decay=0.0)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1.0, (s + 1) / max(1, cfg.steps // 20)) * 0.5 * (1 + math.cos(math.pi * s / cfg.steps)))

    def evaluate() -> float:
        model.eval()
        total, count = 0.0, 0
        with torch.no_grad():
            for ids, labels, mask in _batches(eval_set, cfg.micro_batch, pad, random.Random(0)):
                loss = model(input_ids=ids.to(device), attention_mask=mask.to(device), labels=labels.to(device)).loss
                total += float(loss)
                count += 1
                if count >= len(eval_set):
                    break
        model.train()
        return total / max(1, count)

    history = []
    started = time.time()
    model.train()
    first_eval = evaluate()
    for step in range(cfg.steps):
        for _ in range(accum):
            ids, labels, mask = next(batches)
            loss = model(input_ids=ids.to(device), attention_mask=mask.to(device), labels=labels.to(device)).loss
            (loss / accum).backward()
        torch.nn.utils.clip_grad_norm_([p for g in groups for p in g["params"]], 1.0)
        opt.step()
        sched.step()
        opt.zero_grad()
        if (step + 1) % cfg.eval_every == 0 or step == cfg.steps - 1:
            ev = evaluate()
            history.append({"step": step + 1, "train_loss": float(loss), "eval_loss": ev})
            log(f"  sft step {step + 1}/{cfg.steps}: train {float(loss):.4f}, held-out {ev:.4f}")
    out = Path(cfg.out)
    out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(out / "adapter"))
    report: Dict[str, Any] = {"config": asdict(cfg), "samples": {"train": len(train_set), "eval": len(eval_set)},
                              "eval_loss_start": first_eval, "history": history,
                              "eval_loss": history[-1]["eval_loss"] if history else first_eval,
                              "seconds": round(time.time() - started, 1)}
    if cfg.mhc:
        from .mhc import mixing_report, save_mhc
        save_mhc(model.get_base_model(), str(out / "mhc.pt"))
        report["mhc"] = mixing_report(model.get_base_model())
    (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def compare_mhc(cfg: SFTConfig, log: Any = print, model_factory: Any = None, tokenizer: Any = None) -> Dict[str, Any]:
    """The experiment the mHC decision depends on: same data, same seed, with and without."""
    results = {}
    for label, use in (("plain", False), ("mhc", True)):
        run = SFTConfig(**{**asdict(cfg), "mhc": use, "out": str(Path(cfg.out) / label)})
        log(f"[{label}]")
        model = model_factory() if model_factory else None
        results[label] = train(run, model=model, tokenizer=tokenizer, log=log)["eval_loss"]
    results["mhc_wins"] = results["mhc"] < results["plain"]
    results["verdict"] = ("mHC lowered held-out loss: worth adding colibri engine support"
                          if results["mhc_wins"] else "mHC did not beat the plain fine-tune: keep it out of the engine")
    Path(cfg.out).mkdir(parents=True, exist_ok=True)
    (Path(cfg.out) / "mhc_comparison.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results
