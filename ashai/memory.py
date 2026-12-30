"""How many experts ("nodes") colibri keeps in memory.

A mixture-of-experts model only uses a few of its experts for each token
(Qwen3.6-35B-A3B: 8 of 256 per layer, about 3B of 35B parameters). colibri keeps
the always-needed dense part (attention, shared experts, embeddings) in RAM and
treats the routed experts as a cache over the disk: a per-layer LRU of expert
slots, plus an optional pinned "hot set" learned from your own routing history
(.coli_usage). Experts that are not needed are not in memory; they are read
from the SSD when the router asks for them.

The profiles map onto colibri's documented knobs (docs/tuning.md, docs/ENVIRONMENT.md):
  --cap N       expert-cache slots per layer (the starting point)
  CAP_RAISE=0   keep the cap fixed instead of growing it when RAM allows
  --ram GB      RAM budget for the expert working set (default: ~88% of free RAM)
  --auto-tier   let colibri's planner size the cache (and VRAM tier) to this machine
  PIN=auto      pin the hottest experts from your usage history; PIN_GB its budget
  AUTOPIN=0     do not auto-pin a hot set
  PIPE=1        overlap expert disk reads with compute (byte-identical output)
  PILOT=1       router-lookahead prefetch of the next layer's experts
  DIRECT=1      O_DIRECT expert reads: often faster on NVMe, measure on yours
  --kv-slots N  N conversations decoded together (Ash-Context's parallel sub-calls)

"lean" is the strict form of SAR's bounded residency (arXiv 2111.06483): a fixed
number of expert slots per layer plus the loader's prefetch, so memory use never
grows; the router's gated sum over experts is exact whatever is resident.
None of them changes the model's output: placement only changes speed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .hardware import Hardware

PROFILE_TEXT = {
    "lean": ("Keep only the experts the current tokens need: a fixed per-layer cache (the "
             "engine's default slots, not grown), no pinned hot set. Everything else stays on "
             "the disk until the router asks for it. Lowest RAM use; slower when experts miss."),
    "balanced": ("colibri's planner sizes the expert cache to the RAM (and VRAM) this machine has "
                 "free, and the experts your own work uses most are pinned from your routing "
                 "history. The rest streams from the disk on demand."),
    "speed": ("A large pinned hot set (half the free RAM) on top of the planned cache, so most "
              "experts answer from memory and the disk mostly drops out of decoding."),
}


@dataclass
class MemoryPlan:
    profile: str
    args: List[str] = field(default_factory=list)       # extra `coli serve` flags
    env: Dict[str, str] = field(default_factory=dict)   # extra engine environment
    auto_tier: bool = True
    notes: List[str] = field(default_factory=list)

    def describe(self) -> str:
        parts = [f"memory profile: {self.profile}"]
        if self.args:
            parts.append("flags " + " ".join(self.args))
        if self.env:
            parts.append("env " + " ".join(f"{k}={v}" for k, v in sorted(self.env.items())))
        if self.auto_tier:
            parts.append("--auto-tier")
        return " · ".join(parts)


def build_plan(profile: str = "balanced", hw: Optional[Hardware] = None, *,
               ram_gb: Optional[int] = None, cap: Optional[int] = None,
               pin_gb: Optional[float] = None, prefetch: bool = False,
               direct: bool = False, kv_slots: Optional[int] = None,
               vram_gb: Optional[float] = None) -> MemoryPlan:
    profile = profile if profile in PROFILE_TEXT else "balanced"
    plan = MemoryPlan(profile=profile)
    plan.env["PIPE"] = "1"
    if profile == "lean":
        plan.auto_tier = False
        plan.env.update({"CAP_RAISE": "0", "AUTOPIN": "0"})
        plan.notes.append("only the experts each token routes to (plus a small per-layer LRU) stay in RAM")
    elif profile == "balanced":
        plan.auto_tier = True
        plan.env["PIN"] = "auto"
        plan.notes.append("the planner sizes the cache to the free RAM; hot experts are learned and pinned")
    else:
        plan.auto_tier = True
        plan.env["PIN"] = "auto"
        if pin_gb is None and hw and hw.ram_available_gb:
            pin_gb = max(2.0, round(hw.ram_available_gb * 0.5, 1))
        plan.notes.append("a large pinned hot set keeps most experts resident")
    if pin_gb is not None:
        plan.env["PIN"] = plan.env.get("PIN", "auto")
        plan.env["PIN_GB"] = f"{float(pin_gb):g}"
        plan.env.pop("AUTOPIN", None)
    if ram_gb:
        plan.args += ["--ram", str(int(ram_gb))]
    if cap:
        plan.args += ["--cap", str(int(cap))]
        plan.auto_tier = False if profile == "lean" else plan.auto_tier
    if kv_slots and int(kv_slots) > 1:
        # Ash-Context (RLM): the conversation on slot 0, parallel sub-calls on the others,
        # decoded together so each expert read serves every slot (docs/api.md, KV contexts).
        plan.args += ["--kv-slots", str(min(16, int(kv_slots)))]
        plan.notes.append(f"{min(16, int(kv_slots))} KV slots: parallel sub-calls share each expert read")
    if vram_gb is not None:
        # the card is shared with Ash-mini: Ash-Core plans its tier inside this budget
        plan.args += ["--vram", f"{float(vram_gb):g}"]
        plan.notes.append(f"{float(vram_gb):g} GB of VRAM (the rest is Ash-mini's)")
    if prefetch:
        plan.env["PILOT"] = "1"
    if direct:
        plan.env["DIRECT"] = "1"
    return plan
