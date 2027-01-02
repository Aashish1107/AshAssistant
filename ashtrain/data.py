"""Trajectories -> training samples (standard library only).

A trajectory is one AshCode request: the conversation (system, user, assistant
turns with tool calls, tool results) plus how it ended. AshCode writes them when
`trajectories.enabled` is on (or `--log-trajectory FILE`), ashbench adds whether
the task's check passed, and `/rate good|bad` adds your verdict.

The filter follows the recipe the RLM paper used for RLM-Qwen3-8B: keep the
trajectories that succeeded, drop the ones that ended after a single turn, turn
every assistant turn into one sample (its history in, its output out), drop
turns longer than the model can read, and drop turns with broken tool calls
instead of training on them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple


@dataclass
class FilterStats:
    trajectories: int = 0
    kept: int = 0
    dropped_failed: int = 0
    dropped_single_turn: int = 0
    samples: int = 0
    dropped_long: int = 0
    dropped_broken: int = 0
    reasons: Dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


SUBCALLS = ".subcalls.jsonl"


def read_jsonl(paths: Iterable[Path], subcalls: bool = False) -> Iterator[Dict[str, Any]]:
    """Trajectory records, or (subcalls=True) sub-call records, from files or folders."""
    for path in paths:
        if path.is_dir():
            files = [f for f in sorted(path.rglob("*.jsonl")) if f.name.endswith(SUBCALLS) == subcalls]
        else:
            files = [path]
        for f in files:
            with open(f, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if line:
                        try:
                            yield json.loads(line)
                        except ValueError:
                            continue


def succeeded(traj: Dict[str, Any]) -> Optional[bool]:
    """True/False when we know, None when nobody judged it."""
    outcome = traj.get("outcome") or {}
    if "passed" in outcome:
        return bool(outcome["passed"])
    rating = traj.get("rating")
    if rating in ("good", "bad"):
        return rating == "good"
    return None


def _valid_tool_calls(message: Dict[str, Any], tool_names: set) -> bool:
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        if tool_names and fn.get("name") not in tool_names:
            return False
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            return False
        if not isinstance(args, dict):
            return False
    return True


def samples_from(traj: Dict[str, Any], max_chars: int, stats: FilterStats) -> List[Dict[str, Any]]:
    messages = traj.get("messages") or []
    tools = traj.get("tools") or []
    names = {t.get("function", {}).get("name") for t in tools}
    out = []
    for i, m in enumerate(messages):
        if m.get("role") != "assistant":
            continue
        history = messages[:i]
        if not any(h.get("role") == "user" for h in history):
            continue
        target = {k: v for k, v in m.items() if k in ("role", "content", "tool_calls", "reasoning_content")}
        if not _valid_tool_calls(target, names):
            stats.dropped_broken += 1
            continue
        if (target.get("content") or "").startswith("[Request interrupted"):
            stats.dropped_broken += 1
            continue
        size = len(json.dumps(history, ensure_ascii=False)) + len(json.dumps(target, ensure_ascii=False))
        if size > max_chars:
            stats.dropped_long += 1
            continue
        out.append({"messages": history + [target], "tools": tools,
                    "meta": {"source": traj.get("source", ""), "turn": i}})
    return out


def build_sft(paths: Iterable[Path], out_path: Path, max_chars: int = 100_000,
              include_unjudged: bool = False) -> FilterStats:
    """Write the SFT samples as JSONL: {"messages": [...], "tools": [...]} per line."""
    stats = FilterStats()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as out:
        for traj in read_jsonl(paths):
            stats.trajectories += 1
            ok = succeeded(traj)
            if ok is False or (ok is None and not include_unjudged):
                stats.dropped_failed += 1
                continue
            turns = sum(1 for m in traj.get("messages") or [] if m.get("role") == "assistant")
            if turns < 2:
                stats.dropped_single_turn += 1
                continue
            stats.kept += 1
            for sample in samples_from(traj, max_chars, stats):
                out.write(json.dumps(sample, ensure_ascii=False) + "\n")
                stats.samples += 1
    return stats


def build_subcall_sft(paths: Iterable[Path], out_path: Path, max_chars: int = 60_000) -> FilterStats:
    """Ash-mini's distillation set: the sub-calls Ash-Core answered in runs that passed
    (local only: the teacher is Ash-Core itself). Truncated and empty answers are dropped."""
    stats = FilterStats()
    seen = set()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as out:
        for rec in read_jsonl(paths, subcalls=True):
            stats.trajectories += 1
            if succeeded(rec) is not True:
                stats.dropped_failed += 1
                continue
            answer = (rec.get("answer") or "").strip()
            if not answer or rec.get("finish_reason") == "length":
                stats.dropped_broken += 1
                continue
            prompt = rec.get("prompt") or ""
            if len(prompt) + len(answer) > max_chars:
                stats.dropped_long += 1
                continue
            key = hash((prompt, answer))
            if key in seen:
                continue
            seen.add(key)
            stats.kept += 1
            sample = {"messages": [{"role": "system", "content": rec.get("system") or ""},
                                   {"role": "user", "content": prompt},
                                   {"role": "assistant", "content": answer}], "tools": [],
                      "meta": {"source": rec.get("source", ""), "teacher": rec.get("model", "")}}
            out.write(json.dumps(sample, ensure_ascii=False) + "\n")
            stats.samples += 1
    return stats


def decision_examples(paths: Iterable[Path]) -> List[Tuple[List[Dict[str, Any]], str]]:
    """(conversation so far, the next action) pairs for the decision head:
    the action is the tool the assistant called next, or "answer" when it replied."""
    pairs = []
    for traj in read_jsonl(paths):
        if succeeded(traj) is False:
            continue
        messages = traj.get("messages") or []
        for i, m in enumerate(messages):
            if m.get("role") != "assistant" or not any(h.get("role") == "user" for h in messages[:i]):
                continue
            calls = m.get("tool_calls") or []
            label = (calls[0].get("function") or {}).get("name") if calls else "answer"
            if label:
                pairs.append((messages[:i], label))
    return pairs
