"""What this PC has: RAM, free disk, CPU cores, GPUs. Standard library only."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

GB = 1024 ** 3


@dataclass
class GPU:
    name: str
    vendor: str            # nvidia | amd | intel | apple | unknown
    vram_gb: float = 0.0   # 0 when unknown (or unified memory)
    integrated: bool = False


@dataclass
class Hardware:
    os: str
    arch: str
    cpu_cores: int
    ram_total_gb: float
    ram_available_gb: float
    disk_free_gb: float
    disk_path: str
    gpus: List[GPU] = field(default_factory=list)
    wsl: bool = False

    @property
    def best_vram_gb(self) -> float:
        return max((g.vram_gb for g in self.gpus if g.vendor == "nvidia"), default=0.0)

    @property
    def apple_silicon(self) -> bool:
        return self.os == "macOS" and self.arch in ("arm64", "aarch64")

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["best_vram_gb"] = self.best_vram_gb
        return data

    def describe(self) -> str:
        gpu = ", ".join(f"{g.name}" + (f" ({g.vram_gb:.0f} GB)" if g.vram_gb else "") for g in self.gpus) or "none found"
        return (f"{self.os} {self.arch}{' (WSL)' if self.wsl else ''} · {self.cpu_cores} CPU threads · "
                f"RAM {self.ram_total_gb:.0f} GB ({self.ram_available_gb:.0f} GB free) · "
                f"disk {self.disk_free_gb:.0f} GB free at {self.disk_path} · GPU: {gpu}")


def _run(cmd: List[str], timeout: float = 5) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.stdout if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _memory() -> tuple:
    """(total GB, available GB)."""
    if sys.platform.startswith("linux"):
        try:
            info = {}
            with open("/proc/meminfo", "r") as handle:
                for line in handle:
                    key, _, rest = line.partition(":")
                    info[key] = int(rest.split()[0]) * 1024
            total = info.get("MemTotal", 0)
            avail = info.get("MemAvailable", info.get("MemFree", 0))
            return total / GB, avail / GB
        except (OSError, ValueError, IndexError):
            pass
    if sys.platform == "darwin":
        total = int(_run(["sysctl", "-n", "hw.memsize"]).strip() or 0)
        avail = 0
        vm = _run(["vm_stat"])
        page = 16384 if platform.machine() == "arm64" else 4096
        m = re.search(r"page size of (\d+) bytes", vm)
        if m:
            page = int(m.group(1))
        for key in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
            m = re.search(key + r":\s+(\d+)", vm)
            if m:
                avail += int(m.group(1)) * page
        return total / GB, (avail or total * 0.5) / GB
    if sys.platform == "win32":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))  # type: ignore[attr-defined]
            return stat.ullTotalPhys / GB, stat.ullAvailPhys / GB
        except Exception:
            pass
    return 0.0, 0.0


def _gpus(os_name: str, arch: str) -> List[GPU]:
    gpus: List[GPU] = []
    smi = shutil.which("nvidia-smi")
    if smi:
        out = _run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
        for line in out.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2:
                try:
                    vram = float(parts[1]) / 1024
                except ValueError:
                    vram = 0.0
                gpus.append(GPU(parts[0], "nvidia", round(vram, 1)))
    if os_name == "macOS" and arch in ("arm64", "aarch64"):
        chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip() or "Apple Silicon"
        gpus.append(GPU(f"{chip} GPU (unified memory)", "apple", 0.0, integrated=True))
    elif sys.platform == "win32":
        out = _run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"], timeout=10)
        for name in (l.strip() for l in out.splitlines()):
            if not name or any(name == g.name for g in gpus) or "nvidia" in name.lower() and gpus:
                continue
            vendor = _vendor(name)
            gpus.append(GPU(name, vendor, 0.0, integrated=vendor == "intel" or "radeon(tm) graphics" in name.lower()))
    elif sys.platform.startswith("linux"):
        out = _run(["lspci"])
        for line in out.splitlines():
            if re.search(r"VGA|3D controller|Display controller", line):
                name = line.split(": ", 1)[-1].strip()
                vendor = _vendor(name)
                if vendor == "nvidia" and any(g.vendor == "nvidia" for g in gpus):
                    continue
                gpus.append(GPU(name, vendor, 0.0, integrated=vendor == "intel"))
    return gpus


def _vendor(name: str) -> str:
    low = name.lower()
    if "nvidia" in low or "geforce" in low or "rtx" in low or "quadro" in low:
        return "nvidia"
    if "amd" in low or "radeon" in low or "ati " in low:
        return "amd"
    if "intel" in low:
        return "intel"
    if "apple" in low:
        return "apple"
    return "unknown"


def default_models_dir() -> Path:
    return Path.home() / "colibri-models"


def detect(models_dir: Optional[str] = None) -> Hardware:
    os_name = {"win32": "Windows", "darwin": "macOS"}.get(sys.platform, platform.system() or sys.platform)
    arch = platform.machine().lower() or "unknown"
    total, avail = _memory()
    target = Path(models_dir).expanduser() if models_dir else default_models_dir()
    probe = target
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free = shutil.disk_usage(str(probe)).free / GB
    except OSError:
        free = 0.0
    wsl = False
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/version", "r") as handle:
                wsl = "microsoft" in handle.read().lower()
        except OSError:
            pass
    return Hardware(os=os_name, arch=arch, cpu_cores=os.cpu_count() or 1,
                    ram_total_gb=round(total, 1), ram_available_gb=round(avail, 1),
                    disk_free_gb=round(free, 1), disk_path=str(target),
                    gpus=_gpus(os_name, arch), wsl=wsl)
