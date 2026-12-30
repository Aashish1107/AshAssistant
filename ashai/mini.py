"""Ash-mini: the small model that answers Ash-Context's sub-calls.

The user's choice for Tier B: a small dense model, fine-tuned locally by ashtrain on
the sub-calls Ash-Core answered in passing runs, serves llm_query/llm_batch on a
second colibri server. Ash-Core's own KV slots and expert cache stay with the main
conversation, and sub-calls run at a small model's speed. This is how the RLM paper
paired a big root model (GPT-5) with a small sub-call model (GPT-5-mini).

colibri's qwen36 engine runs Qwen3 dense GGUFs (docs/gguf.md, "qwen3"); LoRA adapters
are GLM-only there, so a fine-tuned Ash-mini is merged and exported to GGUF first
(`ashtrain export`), then imported here with `ashai mini use FILE.gguf`.

The 8 GB card is split: Ash-mini gets `mini.vram_gb` (default 3 GB, enough for a
Q4_K_M 4B model), Ash-Core the rest (`--vram`), so the two servers never fight over it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .colibri import Colibri, ColibriError, ash_home, server_ready

DEFAULT_REPO = "Qwen/Qwen3-4B-GGUF"
DEFAULT_QUANT = "Q4_K_M"
DEFAULT_PORT = 8001
IS_WINDOWS = sys.platform == "win32"


def mini_dir() -> Path:
    return ash_home() / "mini"


class Mini:
    def __init__(self, settings: Optional[Dict[str, Any]] = None, colibri: Optional[Colibri] = None,
                 out: Callable[[str], None] = print):
        self.settings = dict(settings or {})
        self.colibri = colibri or Colibri.from_settings({}, out=out)
        self.out = out
        self.port = int(self.settings.get("port") or DEFAULT_PORT)

    @property
    def base_url(self) -> str:
        return self.settings.get("base_url") or f"http://127.0.0.1:{self.port}/v1"

    def model_dir(self) -> Optional[Path]:
        d = self.settings.get("model_dir")
        return Path(d) if d and Path(d).exists() else None

    def running(self) -> bool:
        return server_ready(self.base_url)

    # ---- install / deploy --------------------------------------------------
    def download_base(self, repo: str = DEFAULT_REPO, quant: str = DEFAULT_QUANT) -> Path:
        from .sense import _download, _get_json
        endpoint = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
        info = _get_json(f"{endpoint}/api/models/{repo}")
        files = [s["rfilename"] for s in info.get("siblings", []) if s.get("rfilename", "").endswith(".gguf")]
        choice = next((f for f in files if quant.lower() in f.lower()), None) or \
            next((f for f in files if "q8_0" in f.lower()), files[0] if files else None)
        if not choice:
            raise ColibriError(f"no GGUF file in {repo}")
        dest = mini_dir() / "models" / Path(choice).name
        if not dest.exists():
            self.out(f"Downloading {repo}/{choice} ...")
            _download(f"{endpoint}/{repo}/resolve/main/{choice}", dest, self.out)
        return dest

    def use(self, gguf: Path) -> Path:
        """Import a GGUF into colibri (a model directory that points at it) and make it Ash-mini."""
        gguf = Path(gguf).expanduser().resolve()
        out = mini_dir() / (gguf.stem + ".colibri")
        if not (out / "config.json").exists():
            proc = self.colibri.run("import", str(gguf), "--out", str(out))
            if proc.returncode != 0 or not (out / "config.json").exists():
                raise ColibriError(f"coli import of {gguf} failed")
        self.settings["model_dir"] = str(out)
        return out

    # ---- run ---------------------------------------------------------------
    def serve_command(self) -> tuple:
        model = self.model_dir()
        if not model:
            raise ColibriError("Ash-mini is not installed; run `ashai mini install`")
        cfg = self.colibri.config() or {}
        launcher = cfg.get("launcher") or str(self.colibri.coli)
        args = ["serve", "--model", str(model), "--host", "127.0.0.1", "--port", str(self.port),
                "--kv-slots", str(int(self.settings.get("kv_slots") or 4)),
                "--ctx", str(int(self.settings.get("ctx") or 32768))]
        if cfg.get("backend") in ("cuda", "vulkan"):
            args += ["--gpu", "auto", "--vram", f"{float(self.settings.get('vram_gb', 3)):g}"]
        env = dict(cfg.get("env") or {})
        env.update(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        return [sys.executable, launcher, *args], env

    def start(self, wait: float = 600) -> bool:
        if self.running():
            return True
        argv, env = self.serve_command()
        log = ash_home() / "logs" / "mini-serve.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        handle = open(log, "a", encoding="utf-8", errors="replace")
        handle.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(argv)}\n")
        handle.flush()
        kwargs: Dict[str, Any] = dict(stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT, env=env,
                                      cwd=str(Path(argv[1]).parent))
        if IS_WINDOWS:
            kwargs["creationflags"] = 0x00000200 | 0x08000000
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(argv, **kwargs)
        (mini_dir()).mkdir(parents=True, exist_ok=True)
        (mini_dir() / "server.pid").write_text(str(proc.pid))
        return self.colibri.wait_ready(self.base_url, proc, timeout=wait)

    def stop(self) -> int:
        return self.colibri.run("stop", "--port", str(self.port)).returncode


def core_vram_budget(gpu_vram_gb: float, mini: Dict[str, Any]) -> Optional[float]:
    """Ash-Core's VRAM when Ash-mini shares the card: what is left, minus a margin."""
    if not mini.get("enabled") or gpu_vram_gb <= 0:
        return None
    return max(0.0, round(gpu_vram_gb - float(mini.get("vram_gb", 3)) - 0.5, 1))
