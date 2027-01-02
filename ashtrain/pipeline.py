"""`ashtrain pipeline`: the whole local training loop as one resumable command.

  preflight  PyTorch with CUDA, colibri set up, Ash-Core and Ash-mini reachable
  baseline   ashbench run --label baseline (once)
  collect    ashbench collect: Ash runs generated tasks; every attempt is labelled by the
             task's own check; sub-calls are answered by Ash-Core (the teacher)
  data       ashtrain data --subcalls (Ash-mini's set) and the whole-trajectory set
  sft        QLoRA of Ash-mini's base model on the sub-call set, sized to the data
  export     merge, GGUF (Q4_K_M), import into colibri as Ash-mini, restart it
  after      ashbench run --label after-mini, compared with the baseline

Each finished step is recorded in ~/.ashcode/train/pipeline.json, so after a stop
(Ctrl+C, a reboot) the same command carries on. `--from STEP` reruns from a step.
Nothing leaves the PC; the only downloads are the models the steps need, and the
pipeline asks before each one unless --yes.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

STEPS = ["preflight", "baseline", "collect", "data", "sft", "export", "after"]
ROOT = Path(__file__).resolve().parents[1]


def _home() -> Path:
    home = os.environ.get("ASHCODE_HOME")
    return Path(home).expanduser() if home else Path.home() / ".ashcode"


def train_dir() -> Path:
    return _home() / "train"


def sft_steps(samples: int, batch: int = 64, epochs: float = 3.0, cap: int = 300) -> int:
    """The RLM paper's run: 300 steps of batch 64 over ~1K samples (about 3 passes per
    root turn). With less data, keep about `epochs` passes instead of overfitting."""
    return max(10, min(cap, math.ceil(epochs * samples / batch)))


class Pipeline:
    def __init__(self, args: Any, run: Optional[Callable[[List[str]], int]] = None,
                 ask: Optional[Callable[[str], bool]] = None, log: Callable[[str], None] = print):
        self.a = args
        self.log = log
        self._run = run or self._subprocess
        self._ask = ask or self._prompt
        self.state_path = train_dir() / "pipeline.json"
        try:
            self.state: Dict[str, Any] = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.state = {"done": [], "results": {}}

    # ---- plumbing ---------------------------------------------------------
    def _subprocess(self, argv: List[str]) -> int:
        env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""))
        self.log("  $ " + " ".join(argv[2:] if argv[:2] == [sys.executable, "-m"] else argv))
        return subprocess.run(argv, env=env).returncode

    def _prompt(self, question: str) -> bool:
        if self.a.yes:
            return True
        try:
            return input(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")
        except EOFError:
            return False

    def py(self, module: str, *args: str) -> int:
        return self._run([sys.executable, "-m", module, *args])

    def save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def finish(self, step: str, **result: Any) -> None:
        if step not in self.state["done"]:
            self.state["done"].append(step)
        self.state["results"][step] = dict(result, at=time.strftime("%Y-%m-%d %H:%M"))
        self.save()

    # ---- the steps ---------------------------------------------------------
    def preflight(self) -> bool:
        problems: List[str] = []
        try:
            import torch
            if not torch.cuda.is_available():
                problems.append("PyTorch has no CUDA: pip install torch --index-url https://download.pytorch.org/whl/cu128")
        except ImportError:
            problems.append('PyTorch is missing: pip install torch --index-url https://download.pytorch.org/whl/cu128 '
                            '&& pip install -e ".[train]"')
        for mod in ("transformers", "peft", "bitsandbytes", "sentencepiece"):
            try:
                __import__(mod)
            except ImportError:
                problems.append(f'{mod} is missing: pip install -e ".[train]"')
        sys.path.insert(0, str(ROOT))
        from ashai.colibri import read_setup_config
        colibri_ready = (read_setup_config() or {}).get("status") == "ready"
        if not colibri_ready:
            problems.append("colibri and Ash-Core are not set up: ashcode setup")
        from ashcode.config import load_config
        mini = (load_config().data.get("mini") or {})
        if colibri_ready and not mini.get("model_dir"):
            if self._ask("Ash-mini (Qwen3-4B, about 2.5 GB) is not installed. Download it now?"):
                if self.py("ashai", "mini", "install") != 0:
                    problems.append("ashai mini install failed")
            else:
                problems.append("Ash-mini is not installed: ashai mini install")
        if problems:
            self.log("Before training:\n" + "\n".join(f"  - {p}" for p in problems))
            return False
        self.finish("preflight")
        return True

    def baseline(self) -> bool:
        if self.py("ashbench", "run", "--label", "baseline") not in (0, 1):   # 1 = some tasks failed: fine
            return False
        self.finish("baseline", report=_latest_report("baseline"))
        return True

    def collect(self) -> bool:
        rc = self.py("ashbench", "collect", "--count", str(self.a.count), "--attempts", str(self.a.attempts),
                     "--parallel", str(self.a.parallel), "--label", self.a.label)
        if rc != 0:
            return False
        self.finish("collect")
        return True

    def data(self) -> bool:
        folder = train_dir()
        folder.mkdir(parents=True, exist_ok=True)
        traj = str(_home() / "trajectories")
        self.py("ashtrain", "data", traj, "--subcalls", "--out", str(folder / "mini.jsonl"))
        self.py("ashtrain", "data", traj, "--out", str(folder / "sft.jsonl"))
        samples = _count_lines(folder / "mini.jsonl")
        if samples < self.a.min_samples:
            self.log(f"Only {samples} sub-call samples (want {self.a.min_samples}+). Collect more: rerun with "
                     f"--count {self.a.count * 2}, or weight the tasks that use sub-calls with "
                     "--families logs,aggregate on `ashbench collect`.")
            return False
        self.finish("data", subcall_samples=samples, trajectory_samples=_count_lines(folder / "sft.jsonl"))
        return True

    def sft(self) -> bool:
        samples = int(self.state["results"].get("data", {}).get("subcall_samples") or
                      _count_lines(train_dir() / "mini.jsonl"))
        steps = self.a.steps or sft_steps(samples)
        out = train_dir() / "runs" / "mini"
        self.log(f"Fine-tuning {self.a.base} on {samples} samples for {steps} steps (QLoRA, batch 64)")
        rc = self.py("ashtrain", "sft", "--model", self.a.base, "--data", str(train_dir() / "mini.jsonl"),
                     "--out", str(out), "--steps", str(steps), "--load-4bit", "--max-len", str(self.a.max_len))
        if rc != 0:
            return False
        report = _read_json(out / "report.json")
        self.finish("sft", steps=steps, eval_loss_start=report.get("eval_loss_start"),
                    eval_loss=report.get("eval_loss"))
        return True

    def export(self) -> bool:
        out = train_dir() / "runs" / "mini"
        rc = self.py("ashtrain", "export", "--base", self.a.base, "--adapter", str(out / "adapter"),
                     "--out", str(out), "--quant", self.a.quant, "--deploy")
        if rc != 0:
            return False
        self.py("ashai", "mini", "stop")
        if self.py("ashai", "mini", "start") != 0:
            return False
        self.finish("export")
        return True

    def after(self) -> bool:
        if self.py("ashbench", "run", "--label", "after-mini") not in (0, 1):
            return False
        before, after = self.state["results"].get("baseline", {}).get("report"), _latest_report("after-mini")
        self.finish("after", report=after)
        if before and after:
            self.py("ashbench", "compare", before, after)
            a, b = _read_json(Path(before)).get("summary", {}), _read_json(Path(after)).get("summary", {})
            if b.get("passed", 0) < a.get("passed", 0):
                self.log("Ash-mini made the benchmark worse: `ashai mini off` sends sub-calls back to Ash-Core.")
            else:
                self.log("Ash-mini is in use. Keep collecting (the command resumes) to train it further.")
        return True

    def run(self) -> int:
        start = STEPS.index(self.a.from_step) if self.a.from_step else 0
        if self.a.from_step:
            self.state["done"] = [s for s in self.state["done"] if STEPS.index(s) < start]
            self.save()
        for step in STEPS[start:]:
            if step in self.state["done"]:
                self.log(f"[{step}] done earlier, skipping")
                continue
            self.log(f"\n[{step}]")
            if not getattr(self, step)():
                self.log(f"[{step}] stopped. Fix the above and run the same command: it resumes here.")
                return 1
        self.log("\nTraining loop complete.")
        return 0


def _count_lines(path: Path) -> int:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return sum(1 for line in handle if line.strip())
    except OSError:
        return 0


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _latest_report(label: str) -> Optional[str]:
    reports = sorted((_home() / "bench").glob(f"*-{label}.json"))
    return str(reports[-1]) if reports else None
