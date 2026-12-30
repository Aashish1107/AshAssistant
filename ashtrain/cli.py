"""ashtrain: fine-tune Ash on AshCode's own work (Tier B).

  python -m ashtrain pipeline                    everything below, in order, resumable
  python -m ashtrain check                       what this PC can train
  python -m ashtrain data --out sft.jsonl        trajectories -> SFT samples (RLM-style filter)
  python -m ashtrain data --subcalls --out mini.jsonl   Ash-Core's sub-call answers -> Ash-mini's set
  python -m ashtrain sft --model Qwen/Qwen3-4B --data sft.jsonl --out runs/sft --load-4bit
  python -m ashtrain mhc-compare ...same args... plain vs mHC retrofit, held-out loss
  python -m ashtrain export --base Qwen/Qwen3-4B --adapter runs/mini/adapter --out runs/mini --deploy
  python -m ashtrain head --out head.json        decision head on Ash-Core's hidden states
  python -m ashtrain think --model Qwen/Qwen3-1.7B --data sft.jsonl --out link.pt

Trajectories come from AshCode (settings: "trajectories": {"enabled": true}, then
/rate good|bad) and from ashbench runs (labelled pass/fail by each task's check).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional


def _home() -> Path:
    import os
    home = os.environ.get("ASHCODE_HOME")
    return Path(home).expanduser() if home else Path.home() / ".ashcode"


def cmd_check(a) -> int:
    try:
        import torch
    except ImportError:
        print("PyTorch is not installed: pip install -r requirements-train.txt\n"
              "(Windows + NVIDIA: pip install torch --index-url https://download.pytorch.org/whl/cu128 first)")
        return 1
    print(f"torch {torch.__version__}")
    if torch.cuda.is_available():
        props = torch.cuda.get_device_properties(0)
        vram = props.total_memory / 1024 ** 3
        print(f"GPU: {props.name}, {vram:.1f} GB")
        if vram < 12:
            print("  -> QLoRA (--load-4bit) on dense models up to ~8B (Qwen3-4B is the comfortable fit);"
                  " Ash-Core's MoE needs a rented 24-80 GB GPU")
        elif vram < 40:
            print("  -> QLoRA up to ~14B dense; Qwen3.6-35B-A3B in 4-bit is tight")
        else:
            print("  -> QLoRA of Qwen3.6-35B-A3B fits")
    else:
        print("No CUDA GPU: training runs on the CPU, only for tiny models (tests, the decision head)")
    for mod in ("transformers", "peft", "bitsandbytes"):
        try:
            m = __import__(mod)
            print(f"{mod} {getattr(m, '__version__', '?')}")
        except Exception:
            print(f"{mod}: not installed")
    return 0


def cmd_data(a) -> int:
    from .data import build_sft, build_subcall_sft
    inputs = [Path(p) for p in (a.inputs or [str(_home() / "trajectories")])]
    if a.subcalls:
        stats = build_subcall_sft(inputs, Path(a.out))
        print(json.dumps(stats.as_dict(), indent=2))
        if not stats.samples:
            print("No sub-call samples yet: run `ashbench collect` (logs-, aggregate- tasks use the python tool).")
        return 0 if stats.samples else 1
    stats = build_sft(inputs, Path(a.out), max_chars=a.max_chars, include_unjudged=a.include_unjudged)
    print(json.dumps(stats.as_dict(), indent=2))
    if not stats.samples:
        print("No samples: rate requests with /rate good (with trajectories on) or run ashbench first.")
    return 0 if stats.samples else 1


def _sft_config(a):
    from .sft import SFTConfig
    return SFTConfig(model=a.model, data=a.data, out=a.out, steps=a.steps, batch=a.batch,
                     micro_batch=a.micro_batch, lr=a.lr, max_len=a.max_len, lora_r=a.lora_r,
                     load_4bit=a.load_4bit, mhc=getattr(a, "mhc", False), mhc_streams=a.mhc_streams,
                     eval_every=a.eval_every, seed=a.seed)


def cmd_sft(a) -> int:
    from .sft import train
    report = train(_sft_config(a))
    print(f"held-out loss {report['eval_loss_start']:.4f} -> {report['eval_loss']:.4f}; adapter in {a.out}/adapter")
    return 0


def cmd_mhc_compare(a) -> int:
    from .sft import compare_mhc
    result = compare_mhc(_sft_config(a))
    print(f"plain {result['plain']:.4f} vs mHC {result['mhc']:.4f}: {result['verdict']}")
    return 0


def cmd_head(a) -> int:
    from ashcode.config import load_config
    from ashcode.llm import ChatClient
    from ashcode.sense import Embedder
    from .data import decision_examples
    from .head import DecisionHead, label_texts, train_head

    config = load_config()
    client = ChatClient(a.base_url or config["base_url"], config.get("api_key", "local"), config.get("model", ""))
    sense = config.get("sense") or {}
    embedder = Embedder(a.sense_url or sense.get("base_url", "http://127.0.0.1:8090/v1"), dims=int(sense.get("dims", 256)))
    pairs = decision_examples([Path(p) for p in (a.inputs or [str(_home() / "trajectories")])])
    if len(pairs) < 10:
        print(f"only {len(pairs)} decisions in the trajectories; collect more first")
        return 1
    from ashcode.tools import ToolRegistry, default_tools
    texts = label_texts(ToolRegistry(default_tools(python=True, search=True)).schemas())
    labels_present = sorted({label for _, label in pairs if label in texts})
    label_emb = dict(zip(labels_present, embedder.embed([texts[l] for l in labels_present])))
    feats, labels = [], []
    for i, (messages, label) in enumerate(pairs):
        if label not in label_emb:
            continue
        feats.append(client.hidden_state(messages, a.pooling)["embedding"])
        labels.append(label)
        if (i + 1) % 25 == 0:
            print(f"  hidden states: {i + 1}/{len(pairs)}")
    split = max(1, int(len(feats) * 0.8))
    data = train_head(feats[:split], labels[:split], label_emb, epochs=a.epochs)
    head = DecisionHead(data)
    held = [(f, l) for f, l in zip(feats[split:], labels[split:])]
    acc = sum(head.predict(f)[0] == l for f, l in held) / max(1, len(held))
    head.save_json(Path(a.out))
    print(f"decision head: {len(labels_present)} decisions, held-out accuracy {acc:.3f} on {len(held)}; saved {a.out}")
    return 0


def cmd_think(a) -> int:
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from .latent import train_link
    from .sft import _normalize_messages, load_samples

    tok = AutoTokenizer.from_pretrained(a.model)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = AutoModelForCausalLM.from_pretrained(
        a.model, torch_dtype=torch.bfloat16 if device == "cuda" else torch.float32).to(device)
    examples = []
    for sample in load_samples(a.data):
        msgs = _normalize_messages(sample["messages"])
        if msgs[-1].get("tool_calls") or not msgs[-1].get("content"):
            continue
        ctx = tok.apply_chat_template(msgs[:-1], tokenize=False, add_generation_prompt=True)
        ctx_ids = tok(ctx, return_tensors="pt", add_special_tokens=False)["input_ids"][:, -a.max_len:]
        ans_ids = tok(msgs[-1]["content"], return_tensors="pt", add_special_tokens=False)["input_ids"][:, :256]
        if ans_ids.shape[1]:
            examples.append((ctx_ids, ans_ids))
    if not examples:
        print("no text answers in the data to train on")
        return 1
    link = None
    for stage, steps in (("inner", a.inner_steps), ("outer", a.steps)):
        if steps:
            link = train_link(model, examples, m=a.m, stage=stage, steps=steps, link=link)
    torch.save({"m": a.m, "state": link.state_dict(), "model": a.model}, a.out)
    print(f"saved the RecursiveLink to {a.out} (m={a.m})")
    return 0


def cmd_export(a) -> int:
    from .export import export
    result = export(a.base, a.adapter, a.out, quant=a.quant, deploy=a.deploy, llama_cpp=a.llama_cpp)
    print(json.dumps(result, indent=2))
    return 0


def cmd_pipeline(a) -> int:
    from .pipeline import Pipeline
    return Pipeline(a).run()


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ashtrain", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("check", help="what this PC can train")
    pp = sub.add_parser("pipeline", help="the whole loop: baseline, collect, data, train Ash-mini, deploy, re-bench")
    pp.add_argument("--base", default="Qwen/Qwen3-4B", help="Ash-mini's base model (default Qwen/Qwen3-4B)")
    pp.add_argument("--count", type=int, default=300, help="generated tasks to collect")
    pp.add_argument("--attempts", type=int, default=2)
    pp.add_argument("--parallel", type=int, default=2)
    pp.add_argument("--label", default="local", help="the collection's name (resumable)")
    pp.add_argument("--min-samples", type=int, default=100, help="sub-call samples needed before training")
    pp.add_argument("--steps", type=int, help="SFT steps (default: sized to the data, at most 300)")
    pp.add_argument("--max-len", type=int, default=4096)
    pp.add_argument("--quant", default="Q4_K_M")
    pp.add_argument("--from", dest="from_step", choices=("preflight", "baseline", "collect", "data", "sft",
                                                          "export", "after"), help="rerun from this step")
    pp.add_argument("--yes", "-y", action="store_true", help="do not ask before downloads")
    pd = sub.add_parser("data", help="trajectories -> SFT samples")
    pd.add_argument("inputs", nargs="*", help="trajectory files or folders (default ~/.ashcode/trajectories)")
    pd.add_argument("--out", required=True)
    pd.add_argument("--max-chars", type=int, default=100_000, help="drop longer turns (the paper's 100K-char cut)")
    pd.add_argument("--include-unjudged", action="store_true", help="also keep trajectories nobody rated")
    pd.add_argument("--subcalls", action="store_true",
                    help="build Ash-mini's set instead: sub-calls Ash-Core answered in passing runs")
    for name in ("sft", "mhc-compare"):
        ps = sub.add_parser(name, help="LoRA/QLoRA fine-tune" if name == "sft" else "plain vs mHC retrofit")
        ps.add_argument("--model", required=True, help="Hugging Face model id or folder")
        ps.add_argument("--data", required=True)
        ps.add_argument("--out", required=True)
        ps.add_argument("--steps", type=int, default=300)
        ps.add_argument("--batch", type=int, default=64)
        ps.add_argument("--micro-batch", type=int, default=1)
        ps.add_argument("--lr", type=float, default=2e-4)
        ps.add_argument("--max-len", type=int, default=4096)
        ps.add_argument("--lora-r", type=int, default=16)
        ps.add_argument("--load-4bit", action="store_true", help="QLoRA (NVIDIA, bitsandbytes)")
        ps.add_argument("--mhc-streams", type=int, default=4)
        ps.add_argument("--eval-every", type=int, default=50)
        ps.add_argument("--seed", type=int, default=0)
        if name == "sft":
            ps.add_argument("--mhc", action="store_true", help="add the mHC retrofit (experimental)")
    pe = sub.add_parser("export", help="merge a LoRA, convert to GGUF, and (with --deploy) make it Ash-mini")
    pe.add_argument("--base", required=True, help="the base model the adapter was trained on")
    pe.add_argument("--adapter", required=True, help="the adapter folder (runs/<name>/adapter)")
    pe.add_argument("--out", required=True)
    pe.add_argument("--quant", default="Q4_K_M", help="Q4_K_M (needs llama-quantize), q8_0, f16 or bf16")
    pe.add_argument("--deploy", action="store_true", help="import into colibri and use it as Ash-mini")
    pe.add_argument("--llama-cpp", help="a llama.cpp source folder (default: fetched into ~/.ashcode/sense)")
    ph = sub.add_parser("head", help="decision head on Ash-Core's hidden states (needs the colibri patch)")
    ph.add_argument("inputs", nargs="*")
    ph.add_argument("--out", required=True)
    ph.add_argument("--base-url")
    ph.add_argument("--sense-url")
    ph.add_argument("--pooling", choices=("last", "mean"), default="last")
    ph.add_argument("--epochs", type=int, default=300)
    pt = sub.add_parser("think", help="Ash-Think: train a RecursiveLink (small dense models)")
    pt.add_argument("--model", required=True)
    pt.add_argument("--data", required=True)
    pt.add_argument("--out", required=True)
    pt.add_argument("--m", type=int, default=80, help="latent steps (the paper's plateau)")
    pt.add_argument("--inner-steps", type=int, default=100)
    pt.add_argument("--steps", type=int, default=200)
    pt.add_argument("--max-len", type=int, default=2048)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    ap = build_parser()
    a = ap.parse_args(argv)
    handlers = {"check": cmd_check, "pipeline": cmd_pipeline, "data": cmd_data, "sft": cmd_sft,
                "mhc-compare": cmd_mhc_compare, "export": cmd_export, "head": cmd_head, "think": cmd_think}
    if not a.cmd:
        ap.print_help()
        return 0
    return handlers[a.cmd](a)
