"""Which local model to run for a coding agent.

AshCode needs a chat model that calls tools. Every id below is a model colibri's
setup installs (c/setup_catalog.py), restricted to the families whose colibri
engine supports tool calling (GLM, DeepSeek V4, Kimi K3, MiMo, Qwen3.6, Qwen3.8;
Inkling and OLMoE answer tool requests with HTTP 400, so they are left out).

When colibri is installed, its own estimator (`coli setup --list --all --json`,
which measures this machine's RAM bandwidth and disk) decides how fast each
model runs here; the estimates below are only a fallback taken from colibri's
published measurements.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .hardware import Hardware


@dataclass
class Model:
    id: str
    name: str
    family: str
    download_gb: float
    ram_min_gb: float
    ram_good_gb: float
    rank: int              # colibri's capability rank (higher = more capable)
    size_class: str        # small: runs from RAM; large: streams experts from the SSD
    summary: str
    license: str = ""
    coding: int = 0        # bonus for code/agent work when ranks tie


TOOL_MODELS: List[Model] = [
    Model("qwen3-coder-30b", "Qwen3-Coder-30B-A3B", "qwen36", 19.4, 8, 18, 20, "small",
          "code and tool calls, no thinking; 3B active of 30B", "Apache-2.0", coding=5),
    Model("qwen36-35b", "Qwen3.6-35B-A3B", "qwen36", 23.1, 10, 20, 30, "small",
          "chat with thinking and tools; 3B active of 35B", "Apache-2.0", coding=3),
    Model("deepseek-v4-flash-reap", "DeepSeek V4 Flash REAP 150B", "deepseek_v4", 84.7, 16, 32, 40, "large",
          "DeepSeek V4 Flash with 132 of its 256 experts", "MIT"),
    Model("qwen38-flash-next-iq2xs", "Qwen3.8-Flash-Next UD-IQ2_XS", "qwen38", 80.0, 16, 54, 44, "large",
          "125B MoE, 2-bit experts and MTP head; vision and tools", "Apache-2.0", coding=2),
    Model("qwen38-flash-next-iq3", "Qwen3.8-Flash-Next UD-IQ3_XXS", "qwen38", 87.8, 16, 62, 47, "large",
          "125B MoE, 3-bit experts and MTP head; vision and tools", "Apache-2.0", coding=2),
    Model("deepseek-v4-flash", "DeepSeek V4 Flash", "deepseek_v4", 166.9, 16, 32, 50, "large",
          "284B MoE with tools", "MIT"),
    Model("qwen38-flash-next", "Qwen3.8-Flash-Next", "qwen38", 185.6, 24, 32, 50, "large",
          "125B MoE (+51B n-gram), official FP8 converted to int4; vision and tools", "Apache-2.0", coding=2),
    Model("mimo-v2.6-flash", "MiMo-V2.6 Flash", "mimo", 171.8, 32, 52, 60, "large",
          "309B MoE with vision and tools", "MIT"),
    Model("glm-5.2", "GLM-5.2", "glm", 429.3, 16, 24, 80, "large",
          "744B MoE, colibri's reference model, with MTP head", "MIT", coding=3),
    Model("glm-5.3", "GLM-5.3", "glm", 419.3, 16, 24, 80, "large",
          "744B MoE, same engine, no MTP head", "MIT", coding=3),
    Model("mimo-v2.6-pro", "MiMo-V2.6 Pro", "mimo", 563.6, 54, 64, 90, "large",
          "1.02T MoE with vision and tools", "MIT"),
    Model("kimi-k3", "Kimi K3", "kimi", 1561.0, 32, 64, 100, "large",
          "2.8T MoE, the largest", "Modified MIT"),
    Model("kimi-k3.1-pro", "Kimi K3.1 Pro", "kimi", 1561.3, 32, 64, 110, "large",
          "2.8T MoE with sparse attention past 2048 tokens", "Modified MIT"),
]

NO_TOOL_HINTS = ("inkling", "olmoe", "image", "laya", "gliner", "clef")
# colibri engine families with tool calling (docs/api.md, "Tool-calling support").
TOOL_FAMILIES = {"glm", "glm53", "deepseek_v4", "deepseek_v41", "kimi", "mimo", "qwen36", "qwen38"}

PROFILES = {
    # name: (minimum estimated decode tok/s, allow SSD-streaming models)
    "fast": (20.0, False),
    "balanced": (8.0, False),
    "max": (0.0, True),
}


def by_id(model_id: str) -> Optional[Model]:
    return next((m for m in TOOL_MODELS if m.id == model_id), None)


def supports_tools(model_id: str, family: Optional[str] = None) -> bool:
    if family:
        return family in TOOL_FAMILIES
    if by_id(model_id):
        return True
    low = model_id.lower()
    return not any(h in low for h in NO_TOOL_HINTS)


# --------------------------------------------------------------------------
# Fallback estimate (when colibri's own estimator is not available yet)
# --------------------------------------------------------------------------

def _ram(hw: Hardware) -> float:
    # A "16 GB" PC reports about 15.6 GB: compare with a little slack.
    return hw.ram_total_gb * 1.05


def estimate(model: Model, hw: Hardware) -> Tuple[float, str]:
    """(decode tok/s, tier) from colibri's published measurements. Rough on purpose."""
    vram = hw.best_vram_gb
    ram = _ram(hw)
    if ram < model.ram_min_gb:
        return 0.0, "needs-ram"
    if model.size_class == "small":
        if vram >= 22:
            return 90.0, "gpu"          # RTX PRO 4000 24 GB: 93-105 tok/s
        if vram >= 8:
            return 20.0, "hybrid"       # RTX 3070 8 GB: 11-30 tok/s
        if hw.apple_silicon:
            return 15.0, "ram"
        if ram >= model.ram_good_gb:
            return 8.0, "ram"           # CPU: 6-14 tok/s
        return 4.0, "ssd"
    if model.family == "qwen38" and model.download_gb < 100:
        if vram >= 22 and ram >= model.ram_good_gb:
            return 40.0, "hybrid"       # 24 GB card + 62 GB RAM: 41-56 tok/s
        if ram >= model.ram_good_gb:
            return 8.0, "ram"           # CPU: 7.5-9.3 tok/s
        return 3.0, "ssd"
    if model.family == "qwen38":
        return (3.5 if ram >= 60 else 2.0), "ssd"
    if model.family == "deepseek_v4":
        if vram >= 22 and ram >= 60:
            return 6.0, "hybrid"
        return (1.2 if ram >= 60 else 0.9), "ssd"
    if model.family == "mimo":
        return (2.5 if model.rank < 90 else 0.7), "ssd"
    if model.family == "glm":
        if ram >= 120:
            return 1.8, "ram"
        return (1.0 if vram >= 12 else 0.3), "ssd"
    if model.family == "kimi":
        return 0.1, "ssd"
    return 1.0, "ssd"


@dataclass
class Candidate:
    model_id: str
    name: str
    download_gb: float
    ram_min_gb: float
    rank: int
    fits: bool
    reason: str
    tok_s: float
    tier: str
    where: str = ""
    coding: int = 0
    colibri_recommended: bool = False
    raw: Dict[str, Any] = field(default_factory=dict)


def candidates_from_colibri(rows: List[Dict[str, Any]]) -> List[Candidate]:
    """Rows of `coli setup --list --all --json`, keeping the tool-capable chat models."""
    out = []
    for row in rows:
        model_id = str(row.get("id", ""))
        if not model_id or not supports_tools(model_id, row.get("family")):
            continue
        if row.get("modality") not in (None, "text") or row.get("kind") in ("image", "decision"):
            continue
        known = by_id(model_id)
        est = row.get("estimate") or {}
        out.append(Candidate(
            model_id=model_id, name=row.get("name") or (known.name if known else model_id),
            download_gb=float(row.get("download_gb") or (known.download_gb if known else 0)),
            ram_min_gb=float(row.get("ram_min_gb") or (known.ram_min_gb if known else 0)),
            rank=int(row.get("rank") or (known.rank if known else 0)),
            fits=bool(row.get("fits")), reason=str(row.get("reason") or row.get("status") or ""),
            tok_s=float(est.get("tok_s") or 0.0), tier=str(est.get("tier") or ""),
            where=str(est.get("where") or ""), coding=known.coding if known else 0,
            colibri_recommended=bool(row.get("recommended")), raw=row))
    return out


def candidates_offline(hw: Hardware) -> List[Candidate]:
    out = []
    for m in TOOL_MODELS:
        tok_s, tier = estimate(m, hw)
        need_disk = m.download_gb * 1.02 + 2
        ram_ok = _ram(hw) >= m.ram_min_gb
        disk_ok = hw.disk_free_gb >= need_disk
        fits = ram_ok and disk_ok
        problems = []
        if not ram_ok:
            problems.append(f"needs {m.ram_min_gb:.0f} GB of RAM")
        if not disk_ok:
            problems.append(f"needs {need_disk:.0f} GB free on the disk")
        reason = "; ".join(problems) or "fits"
        out.append(Candidate(m.id, m.name, m.download_gb, m.ram_min_gb, m.rank, fits, reason,
                             tok_s if fits else 0.0, tier if fits else "", coding=m.coding))
    return out


def pick(cands: List[Candidate], profile: str = "balanced") -> Optional[Candidate]:
    """The most capable model that runs at a usable speed for an agent here.

    A coding agent re-reads a growing context and makes many calls per request,
    so "balanced" asks for about 8 tok/s or more and no SSD streaming; "fast"
    asks for 20; "max" takes the most capable model that fits, however slowly it
    streams its experts from the disk.
    """
    min_speed, allow_ssd = PROFILES.get(profile, PROFILES["balanced"])
    fitting = [c for c in cands if c.fits]
    if not fitting:
        return None

    def key(c: Candidate):
        return (c.rank, c.coding, c.tok_s)

    usable = [c for c in fitting if c.tok_s >= min_speed and (allow_ssd or c.tier != "ssd")]
    if usable:
        return max(usable, key=key)
    # Nothing reaches the bar: the fastest model that fits.
    return max(fitting, key=lambda c: (c.tok_s, c.rank))
