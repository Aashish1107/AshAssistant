"""Ash-Sense: a small embedding model beside Ash (the VL-JEPA pattern, arXiv 2512.10942).

VL-JEPA answers in an embedding space and decodes text only when it is needed.
Ash keeps that idea where it pays on a PC: a ~0.6B embedding model, run on the
CPU so the GPU stays with Ash-Core, finds the code that matters (so fewer tokens
reach the big model) and watches long-running output, waking Ash only when the
output's meaning changes.

The runtime is llama.cpp's `llama-server --embedding` (OpenAI-compatible
/v1/embeddings). The default model is Qwen3-Embedding-0.6B, one of the text
encoders VL-JEPA validated (with EmbeddingGemma-300M).
"""

from __future__ import annotations

import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .colibri import ash_home

IS_WINDOWS = sys.platform == "win32"
RELEASES = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
MODELS = {
    # id: (Hugging Face repo, preferred quant, pooling, query instruction)
    "qwen3-embedding-0.6b": ("Qwen/Qwen3-Embedding-0.6B-GGUF", "Q8_0", "last",
                             "Instruct: Given a code search query, retrieve relevant code snippets\nQuery: "),
    "embeddinggemma-300m": ("ggml-org/embeddinggemma-300M-GGUF", "Q8_0", "mean", "task: code retrieval | query: "),
}
DEFAULT_MODEL = "qwen3-embedding-0.6b"
DEFAULT_PORT = 8090


class SenseError(Exception):
    pass


def sense_dir() -> Path:
    return ash_home() / "sense"


def _get_json(url: str, timeout: float = 30) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "ashai", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _download(url: str, dest: Path, out: Callable[[str], None]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    done = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={"User-Agent": "ashai", **({"Range": f"bytes={done}-"} if done else {})})
    with urllib.request.urlopen(req, timeout=60) as resp:
        if done and resp.status != 206:
            done = 0
        total = int(resp.headers.get("Content-Length") or 0) + done
        with open(part, "ab" if done else "wb") as handle:
            last = time.monotonic()
            while True:
                block = resp.read(1 << 20)
                if not block:
                    break
                handle.write(block)
                done += len(block)
                if time.monotonic() - last > 2:
                    pct = f"{done / total * 100:.0f}%" if total else f"{done >> 20} MB"
                    out(f"  {dest.name}: {pct}")
                    last = time.monotonic()
    part.replace(dest)


def pick_asset(assets: List[Dict[str, Any]], system: Optional[str] = None,
               machine: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The CPU build of llama.cpp for this OS (the embedder stays off the GPU)."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    arm = machine in ("arm64", "aarch64")
    names = [(a, a.get("name", "").lower()) for a in assets]
    if system == "windows":
        want = [r"bin-win-cpu-(arm64)" if arm else r"bin-win-cpu-x64", r"bin-win-.*avx2.*x64", r"bin-win-.*x64"]
        avoid = ("cuda", "vulkan", "hip", "sycl", "opencl", "kompute", "cudart")
    elif system == "darwin":
        want = [r"bin-macos-arm64" if arm else r"bin-macos-x64"]
        avoid = ()
    else:
        want = [r"bin-ubuntu-(arm64|aarch64)" if arm else r"bin-ubuntu-x64", r"bin-linux-x64"]
        avoid = ("cuda", "vulkan", "hip", "sycl", "opencl", "rocm")
    for pattern in want:
        for asset, name in names:
            if re.search(pattern, name) and name.endswith((".zip", ".tar.gz")) and not any(x in name for x in avoid):
                return asset
    return None


class Sense:
    def __init__(self, settings: Optional[Dict[str, Any]] = None, out: Callable[[str], None] = print):
        self.settings = dict(settings or {})
        self.out = out
        self.model_id = self.settings.get("model") or DEFAULT_MODEL
        self.port = int(self.settings.get("port") or DEFAULT_PORT)

    # ---- paths -----------------------------------------------------------
    @property
    def bin_dir(self) -> Path:
        return sense_dir() / "llama.cpp"

    def server_exe(self) -> Optional[Path]:
        custom = self.settings.get("server_exe")
        if custom and Path(custom).is_file():
            return Path(custom)
        name = "llama-server.exe" if IS_WINDOWS else "llama-server"
        found = sorted(self.bin_dir.rglob(name)) if self.bin_dir.exists() else []
        if found:
            return found[0]
        on_path = shutil.which("llama-server")
        return Path(on_path) if on_path else None

    def model_path(self) -> Optional[Path]:
        folder = sense_dir() / "models" / self.model_id
        files = sorted(folder.glob("*.gguf")) if folder.exists() else []
        return files[0] if files else None

    @property
    def base_url(self) -> str:
        return self.settings.get("base_url") or f"http://127.0.0.1:{self.port}/v1"

    # ---- install ---------------------------------------------------------
    def install(self) -> None:
        if self.server_exe() is None:
            release = _get_json(RELEASES)
            asset = pick_asset(release.get("assets") or [])
            if not asset:
                raise SenseError("no llama.cpp CPU build for this OS in the latest release; "
                                 "install llama.cpp and set sense.server_exe to its llama-server")
            self.out(f"Downloading llama.cpp {release.get('tag_name')} ({asset['name']}) ...")
            archive = sense_dir() / asset["name"]
            _download(asset["browser_download_url"], archive, self.out)
            self.bin_dir.mkdir(parents=True, exist_ok=True)
            if asset["name"].endswith(".zip"):
                with zipfile.ZipFile(archive) as zf:
                    zf.extractall(self.bin_dir)
            else:
                import tarfile
                with tarfile.open(archive) as tf:
                    tf.extractall(self.bin_dir, filter="data") if sys.version_info >= (3, 12) else tf.extractall(self.bin_dir)
            archive.unlink(missing_ok=True)
            exe = self.server_exe()
            if exe and not IS_WINDOWS:
                exe.chmod(0o755)
        if self.model_path() is None:
            repo, quant, _, _ = MODELS.get(self.model_id, MODELS[DEFAULT_MODEL])
            endpoint = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
            info = _get_json(f"{endpoint}/api/models/{repo}")
            files = [s["rfilename"] for s in info.get("siblings", []) if s.get("rfilename", "").endswith(".gguf")]
            choice = next((f for f in files if quant.lower() in f.lower()), files[0] if files else None)
            if not choice:
                raise SenseError(f"no GGUF file found in {repo}")
            self.out(f"Downloading {repo}/{choice} ...")
            _download(f"{endpoint}/{repo}/resolve/main/{choice}",
                      sense_dir() / "models" / self.model_id / Path(choice).name, self.out)

    # ---- run -------------------------------------------------------------
    def running(self) -> bool:
        root = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
        try:
            with urllib.request.urlopen(root + "/health", timeout=2) as resp:
                return resp.status == 200
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def start(self, wait: float = 120) -> bool:
        if self.running():
            return True
        exe, model = self.server_exe(), self.model_path()
        if not exe or not model:
            raise SenseError("Ash-Sense is not installed; run `ashai sense install`")
        _, _, pooling, _ = MODELS.get(self.model_id, MODELS[DEFAULT_MODEL])
        threads = max(1, min(8, (os.cpu_count() or 4) // 2))
        argv = [str(exe), "-m", str(model), "--embedding", "--pooling", pooling, "--host", "127.0.0.1",
                "--port", str(self.port), "-c", "8192", "-ub", "8192", "-b", "8192", "-t", str(threads),
                "-ngl", "0"]
        log = ash_home() / "logs" / "sense.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        handle = open(log, "a", encoding="utf-8", errors="replace")
        kwargs: Dict[str, Any] = dict(stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT)
        if IS_WINDOWS:
            kwargs["creationflags"] = 0x00000200 | 0x08000000
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(argv, **kwargs)
        (sense_dir() / "server.pid").write_text(str(proc.pid))
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return False
            if self.running():
                return True
            time.sleep(1)
        return False

    def stop(self) -> bool:
        pid_file = sense_dir() / "server.pid"
        if not pid_file.exists():
            return False
        try:
            pid = int(pid_file.read_text().strip())
            if IS_WINDOWS:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
            else:
                import signal
                os.kill(pid, signal.SIGTERM)
        except (ValueError, OSError):
            pass
        pid_file.unlink(missing_ok=True)
        return True

    def query_prefix(self) -> str:
        return MODELS.get(self.model_id, MODELS[DEFAULT_MODEL])[3]
