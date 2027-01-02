"""The providers' official Python packages, installed the first time they are needed.

They go into AshCode's own folder (~/.ashcode/pylib/py3XX), not into the user's Python, so
nothing else on the computer changes and removing that folder undoes it. The versions are the
ones AshCode was tested with: the same major version, this minor or newer.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

PACKAGES = {
    "anthropic": {"spec": "anthropic>=2.25,<3", "label": "Anthropic's Python package (anthropic)"},
    "openai": {"spec": "openai>=3.77,<4", "label": "OpenAI's Python package (openai)"},
}
MIN_PYTHON = (3, 10)


class SDKMissing(Exception):
    """The package is not installed and was not installed now."""


def lib_dir() -> Path:
    from ..config import ash_home
    return ash_home() / "pylib" / f"py{sys.version_info[0]}{sys.version_info[1]}"


def add_to_path() -> None:
    d = str(lib_dir())
    if Path(d).is_dir() and d not in sys.path:
        sys.path.insert(0, d)


def available(name: str) -> bool:
    add_to_path()
    try:
        importlib.import_module(name)
        return True
    except ImportError:
        return False


def load(name: str):
    add_to_path()
    try:
        return importlib.import_module(name)
    except ImportError:
        raise SDKMissing(f"{PACKAGES.get(name, {}).get('label', name)} is not installed") from None


def install(name: str, ask: Optional[Callable[[str], bool]] = None,
            out: Callable[[str], None] = print) -> bool:
    """Install a provider's package into AshCode's folder. True when it can be imported."""
    if available(name):
        return True
    info = PACKAGES[name]
    if sys.version_info < MIN_PYTHON:
        out(f"  {info['label']} needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer; this is "
            f"{sys.version_info[0]}.{sys.version_info[1]}. Install a newer Python (python.org, or "
            "`winget install Python.Python.3.12` on Windows) and start AshCode again.")
        return False
    if ask is not None and not ask(f"AshCode needs {info['label']} to talk to this provider. "
                                   f"Install it now into {lib_dir()}?"):
        return False
    target = lib_dir()
    target.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--quiet",
            "--upgrade", "--target", str(target), info["spec"]]
    out(f"  installing {info['spec']} (about a minute)…")
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.SubprocessError) as error:
        out(f"  pip could not run: {error}")
        return False
    if result.returncode != 0:
        tail = "\n".join((result.stderr or result.stdout).strip().splitlines()[-6:])
        if "No module named pip" in tail:
            tail += f"\n  (this Python has no pip: run `{sys.executable} -m ensurepip --upgrade` once)"
        out("  the install failed:\n  " + tail.replace("\n", "\n  "))
        return False
    importlib.invalidate_caches()
    ok = available(name)
    out("  installed." if ok else "  installed, but it does not import; try starting AshCode again.")
    return ok
