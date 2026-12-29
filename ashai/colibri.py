"""Install, start, stop and inspect colibri (https://github.com/JustVugg/colibri).

colibri does the heavy lifting: its setup detects the hardware, builds (or
downloads) the engine for the CPU/Vulkan/CUDA, downloads the model with resume
and writes a run configuration (setup.json). This module drives its `coli`
launcher and adds AshCode's memory profiles on top.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .memory import MemoryPlan

REPO_URL = "https://github.com/JustVugg/colibri"
IS_WINDOWS = sys.platform == "win32"
PATCH_DIR = Path(__file__).with_name("patches")


def ash_home() -> Path:
    home = os.environ.get("ASHCODE_HOME")
    return Path(home).expanduser() if home else Path.home() / ".ashcode"


def setup_home() -> Path:
    """Where colibri's setup keeps setup.json, its state and logs."""
    if os.environ.get("COLI_SETUP_HOME"):
        return Path(os.environ["COLI_SETUP_HOME"]).expanduser()
    if IS_WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "colibri"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "colibri"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "colibri"


class ColibriError(Exception):
    pass


class Colibri:
    def __init__(self, root: Optional[Path] = None, out: Callable[[str], None] = print):
        self.root = Path(root).expanduser() if root else ash_home() / "colibri"
        self.out = out

    @classmethod
    def from_settings(cls, local_ai: Optional[Dict[str, Any]] = None, out: Callable[[str], None] = print) -> "Colibri":
        local_ai = local_ai or {}
        root = local_ai.get("colibri_dir") or os.environ.get("ASHAI_COLIBRI_DIR") or ""
        if not root:
            cfg = read_setup_config()
            launcher = (cfg or {}).get("launcher")
            # An existing colibri checkout the user set up by hand: use it.
            if launcher and Path(launcher).is_file() and Path(launcher).parent.name == "c":
                root = str(Path(launcher).parent.parent)
        return cls(Path(root) if root else None, out=out)

    # ------------------------------------------------------------------
    # the checkout
    # ------------------------------------------------------------------
    @property
    def coli(self) -> Path:
        return self.root / "c" / "coli"

    def installed(self) -> bool:
        return self.coli.is_file()

    # ------------------------------------------------------------------
    # Ash's engine patches (ashai/patches/*.patch), kept on top of upstream
    # ------------------------------------------------------------------
    def patches(self) -> List[Path]:
        return sorted(PATCH_DIR.glob("*.patch")) if PATCH_DIR.is_dir() else []

    def _git_apply(self, patch: Path, *flags: str) -> bool:
        git = shutil.which("git")
        if not git or not (self.root / ".git").exists():
            return False
        proc = subprocess.run([git, "-C", str(self.root), "apply", *flags, str(patch)],
                              capture_output=True, text=True)
        return proc.returncode == 0

    def patch_state(self, patch: Path) -> str:
        """applied | applicable | conflict"""
        if self._git_apply(patch, "--reverse", "--check"):
            return "applied"
        if self._git_apply(patch, "--check"):
            return "applicable"
        return "conflict"

    def apply_patches(self) -> Dict[str, str]:
        """Apply Ash's patches that are not applied yet. A patch that no longer fits the
        upstream sources is skipped with a warning: colibri still works, without it."""
        result = {}
        for patch in self.patches():
            state = self.patch_state(patch)
            if state == "applicable":
                state = "applied" if self._git_apply(patch) else "conflict"
                if state == "applied":
                    self.out(f"Applied Ash's engine patch {patch.name}")
            if state == "conflict":
                self.out(f"warning: {patch.name} does not fit this colibri version; continuing without it "
                         "(AshCode's hidden-state features stay off)")
            result[patch.name] = state
        return result

    def revert_patches(self) -> None:
        for patch in reversed(self.patches()):
            if self.patch_state(patch) == "applied":
                self._git_apply(patch, "--reverse")

    def ensure_checkout(self, update: bool = False) -> None:
        git = shutil.which("git")
        if self.installed():
            if update and git and (self.root / ".git").exists():
                self.out(f"Updating colibri in {self.root} ...")
                self.revert_patches()
                subprocess.run([git, "-C", str(self.root), "pull", "--ff-only"], check=False)
            self.apply_patches()
            return
        if not git:
            raise ColibriError("git is not installed. Install git (https://git-scm.com/downloads) "
                               f"or download {REPO_URL}/archive/refs/heads/main.zip and unzip it to {self.root}")
        self.root.parent.mkdir(parents=True, exist_ok=True)
        self.out(f"Downloading colibri into {self.root} ...")
        proc = subprocess.run([git, "clone", "--depth", "1", REPO_URL, str(self.root)])
        if proc.returncode != 0 or not self.installed():
            raise ColibriError(f"git clone of {REPO_URL} failed")
        self.apply_patches()

    # ------------------------------------------------------------------
    # running coli
    # ------------------------------------------------------------------
    def _argv(self, *args: str) -> List[str]:
        if not self.installed():
            raise ColibriError(f"colibri is not installed in {self.root}; run `ashai install` first")
        return [sys.executable, str(self.coli), *args]

    def run(self, *args: str, env: Optional[Dict[str, str]] = None, capture: bool = False,
            timeout: Optional[float] = None) -> subprocess.CompletedProcess:
        full_env = dict(os.environ)
        full_env.update(env or {})
        full_env.setdefault("PYTHONUNBUFFERED", "1")
        return subprocess.run(self._argv(*args), env=full_env, cwd=str(self.root / "c"),
                              capture_output=capture, text=True, timeout=timeout)

    def run_json(self, *args: str, timeout: float = 120) -> Any:
        proc = self.run(*args, capture=True, timeout=timeout)
        text = (proc.stdout or "").strip()
        # Some commands print progress lines before the JSON document.
        for start in (0, text.find("{"), text.find("[")):
            if start < 0:
                continue
            try:
                return json.loads(text[start:])
            except ValueError:
                continue
        raise ColibriError(f"`coli {' '.join(args)}` did not return JSON:\n{(proc.stderr or text)[-1500:]}")

    # ------------------------------------------------------------------
    # inspection
    # ------------------------------------------------------------------
    def list_models(self) -> List[Dict[str, Any]]:
        data = self.run_json("setup", "--list", "--all", "--json", timeout=180)
        if isinstance(data, dict):
            data = data.get("models") or data.get("catalog") or []
        return [row for row in data if isinstance(row, dict)]

    def config(self) -> Optional[Dict[str, Any]]:
        return read_setup_config()

    def is_set_up(self) -> bool:
        cfg = self.config()
        return bool(cfg and cfg.get("status") == "ready" and cfg.get("model_dir")
                    and Path(cfg["model_dir"]).exists())

    def status(self) -> Dict[str, Any]:
        try:
            data = self.run_json("status", "--json", timeout=60)
            return data if isinstance(data, dict) else {"raw": data}
        except (ColibriError, subprocess.SubprocessError, OSError) as error:
            return {"error": str(error)}

    def base_url(self) -> str:
        cfg = self.config() or {}
        urls = cfg.get("urls") or {}
        if urls.get("openai_base_url"):
            return str(urls["openai_base_url"])
        host = cfg.get("host", "127.0.0.1")
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"
        return f"http://{host}:{cfg.get('port', 8000)}/v1"

    # ------------------------------------------------------------------
    # install
    # ------------------------------------------------------------------
    def install(self, model_id: str, models_dir: Optional[str] = None, backend: Optional[str] = None,
                ctx: Optional[int] = None, reconfigure: bool = False) -> int:
        """Run colibri's setup for `model_id` without starting it. Streams its output.
        Safe to rerun: the build and the download resume where they stopped."""
        args = ["setup", "--yes", "--model", model_id, "--no-start", "--no-browser"]
        if models_dir:
            args += ["--dir", str(Path(models_dir).expanduser())]
        if backend and backend != "auto":
            args += ["--backend", backend]
        if ctx is not None:
            args += ["--ctx", str(int(ctx))]
        if reconfigure:
            args.append("--reconfigure")
        return self.run(*args).returncode

    # ------------------------------------------------------------------
    # start / stop
    # ------------------------------------------------------------------
    def serve_command(self, plan: Optional[MemoryPlan], ctx: Optional[int] = None) -> tuple:
        """(argv, env) to run `coli serve` on the configured model with a memory plan."""
        cfg = self.config()
        if not cfg:
            raise ColibriError("colibri is not set up yet; run `ashai install`")
        launcher = cfg.get("launcher") or str(self.coli)
        args = list(cfg.get("args") or ["serve", "--model", cfg["model_dir"]])
        if args and args[0] == "web":
            args[0] = "serve"          # the API alone; AshCode is the UI
        args = [a for a in args if a not in ("--no-browser", "--no-ui")]
        if plan is not None:
            if plan.auto_tier and "--auto-tier" not in args:
                args.append("--auto-tier")
            if not plan.auto_tier:
                args = [a for a in args if a != "--auto-tier"]
            args += plan.args
        if ctx:
            args = _replace_flag(args, "--ctx", str(int(ctx)))
        env = dict(cfg.get("env") or {})
        if plan is not None:
            env.update(plan.env)
        env.update({k: v for k, v in os.environ.items()})   # what the user exported wins
        env["PYTHONUNBUFFERED"] = "1"
        return [sys.executable, launcher, *args], env

    def start(self, plan: Optional[MemoryPlan] = None, ctx: Optional[int] = None,
              foreground: bool = False) -> subprocess.Popen:
        argv, env = self.serve_command(plan, ctx)
        if foreground:
            return subprocess.Popen(argv, env=env)
        logs = ash_home() / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        log_path = logs / "colibri-serve.log"
        handle = open(log_path, "a", encoding="utf-8", errors="replace")
        handle.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(argv)}\n")
        if plan is not None:
            handle.write(f"--- {plan.describe()}\n")
        handle.flush()
        kwargs: Dict[str, Any] = dict(stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                                      env=env, cwd=str(Path(argv[1]).parent))
        if IS_WINDOWS:
            kwargs["creationflags"] = 0x00000200 | 0x08000000   # new group, no console window
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(argv, **kwargs)
        (ash_home() / "colibri-serve.pid").write_text(str(proc.pid))
        return proc

    def wait_ready(self, base_url: str, proc: Optional[subprocess.Popen] = None,
                   timeout: float = 1800, on_tick: Optional[Callable[[float], None]] = None) -> bool:
        """Poll /v1/models until the server answers (loading a model can take minutes)."""
        started = time.monotonic()
        while time.monotonic() - started < timeout:
            if proc is not None and proc.poll() is not None:
                return False
            if server_ready(base_url):
                return True
            if on_tick:
                on_tick(time.monotonic() - started)
            time.sleep(2)
        return False

    def stop(self) -> int:
        cfg = self.config() or {}
        args = ["stop"]
        if cfg.get("port"):
            args += ["--port", str(cfg["port"])]
        return self.run(*args).returncode

    def plan(self, as_json: bool = False) -> int:
        cfg = self.config() or {}
        if not cfg.get("model_dir"):
            raise ColibriError("no model is set up yet; run `ashai install`")
        args = ["plan", "--model", cfg["model_dir"]]
        if as_json:
            args.append("--json")
        return self.run(*args).returncode

    def tune(self) -> int:
        cfg = self.config() or {}
        if not cfg.get("model_dir"):
            raise ColibriError("no model is set up yet; run `ashai install`")
        return self.run("tune", "--model", cfg["model_dir"]).returncode

    def logs(self, lines: int = 50) -> str:
        own = ash_home() / "logs" / "colibri-serve.log"
        if own.is_file():
            text = own.read_text("utf-8", "replace").splitlines()
            return "\n".join(text[-lines:])
        proc = self.run("logs", "-n", str(lines), capture=True)
        return proc.stdout or proc.stderr


def read_setup_config() -> Optional[Dict[str, Any]]:
    path = setup_home() / "setup.json"
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def server_ready(base_url: str, timeout: float = 3) -> bool:
    req = urllib.request.Request(base_url.rstrip("/") + "/models",
                                 headers={"Authorization": "Bearer local"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _replace_flag(args: List[str], flag: str, value: str) -> List[str]:
    out = list(args)
    if flag in out:
        i = out.index(flag)
        if i + 1 < len(out):
            out[i + 1] = value
            return out
    return out + [flag, value]
