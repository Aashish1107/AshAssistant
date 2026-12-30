"""Export a fine-tuned Ash-mini to colibri: merge the LoRA, convert to GGUF, import.

colibri runs Qwen3 dense GGUFs on its qwen36 engine, but loads LoRA adapters only
for GLM-5.2, so the adapter is merged into the base weights first. The GGUF is
written by llama.cpp's own converter (convert_hf_to_gguf.py, from a llama.cpp
source checkout fetched on first use) and, when Ash-Sense's llama.cpp binaries are
installed, quantized to Q4_K_M with llama-quantize so Ash-mini fits its 3 GB share
of the 8 GB card. `deploy` then imports it into colibri and makes it Ash-mini.

An mHC run is refused: by decision, colibri gets mHC support only if
`ashtrain mhc-compare` shows mHC winning, and until then no engine can run it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Optional

LLAMA_CPP_REPO = "https://github.com/ggml-org/llama.cpp"


def _home() -> Path:
    home = os.environ.get("ASHCODE_HOME")
    return Path(home).expanduser() if home else Path.home() / ".ashcode"


def converter_dir(explicit: Optional[str] = None, out: Callable[[str], None] = print) -> Path:
    if explicit:
        path = Path(explicit).expanduser()
        if not (path / "convert_hf_to_gguf.py").exists():
            raise FileNotFoundError(f"no convert_hf_to_gguf.py in {path}")
        return path
    path = _home() / "sense" / "llama.cpp-src"
    if not (path / "convert_hf_to_gguf.py").exists():
        git = shutil.which("git")
        if not git:
            raise RuntimeError("git is needed to fetch llama.cpp's converter (or pass --llama-cpp DIR)")
        out(f"Fetching llama.cpp's GGUF converter into {path} ...")
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([git, "clone", "-q", "--depth", "1", LLAMA_CPP_REPO, str(path)], check=True)
    return path


def find_quantizer() -> Optional[Path]:
    name = "llama-quantize.exe" if sys.platform == "win32" else "llama-quantize"
    folder = _home() / "sense" / "llama.cpp"
    found = sorted(folder.rglob(name)) if folder.exists() else []
    if found:
        return found[0]
    on_path = shutil.which("llama-quantize")
    return Path(on_path) if on_path else None


def merge(base: str, adapter: str, out_dir: Path, dtype: str = "bfloat16", log: Any = print) -> Path:
    log = log or (lambda *_: None)
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    adapter_path = Path(adapter)
    report = adapter_path.parent / "report.json"
    if (adapter_path.parent / "mhc.pt").exists() or (
            report.exists() and json.loads(report.read_text(encoding="utf-8")).get("config", {}).get("mhc")):
        raise ValueError("this run used the mHC retrofit, which colibri cannot run (no engine support yet, by "
                         "decision); export the plain run instead")
    log(f"Merging {adapter} into {base} ...")
    model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=getattr(torch, dtype))
    model = PeftModel.from_pretrained(model, adapter).merge_and_unload()
    out_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(out_dir), safe_serialization=True)
    AutoTokenizer.from_pretrained(adapter if (adapter_path / "tokenizer_config.json").exists() else base) \
        .save_pretrained(str(out_dir))
    return out_dir


def convert(merged: Path, gguf_out: Path, outtype: str, llama_cpp: Path, log: Any = print) -> Path:
    log = log or (lambda *_: None)
    log(f"Converting to GGUF ({outtype}) with llama.cpp's converter ...")
    proc = subprocess.run([sys.executable, str(llama_cpp / "convert_hf_to_gguf.py"), str(merged),
                           "--outfile", str(gguf_out), "--outtype", outtype],
                          capture_output=True, text=True)
    if proc.returncode != 0 or not gguf_out.exists():
        raise RuntimeError("convert_hf_to_gguf.py failed:\n" + (proc.stderr or proc.stdout)[-2000:])
    return gguf_out


def quantize(src: Path, dst: Path, qtype: str, tool: Path, log: Any = print) -> Path:
    log = log or (lambda *_: None)
    log(f"Quantizing to {qtype} ...")
    proc = subprocess.run([str(tool), str(src), str(dst), qtype], capture_output=True, text=True)
    if proc.returncode != 0 or not dst.exists():
        raise RuntimeError("llama-quantize failed:\n" + (proc.stderr or proc.stdout)[-2000:])
    return dst


def export(base: str, adapter: str, out_dir: str, quant: str = "Q4_K_M", deploy: bool = False,
           llama_cpp: Optional[str] = None, name: str = "ash-mini", log: Any = print) -> Dict[str, Any]:
    log = log or (lambda *_: None)
    out = Path(out_dir)
    merged = merge(base, adapter, out / "merged", log=log)
    conv = converter_dir(llama_cpp, out=log)
    direct = quant.lower() in ("f16", "bf16", "q8_0", "f32")
    tool = None if direct else find_quantizer()
    if not direct and tool is None:
        log("llama-quantize not found (it comes with `ashai sense install`): writing Q8_0 instead of "
            f"{quant}; Q8_0 is about twice the size")
        quant, direct = "q8_0", True
    if direct:
        gguf = convert(merged, out / f"{name}-{quant.lower()}.gguf", quant.lower(), conv, log)
    else:
        f16 = convert(merged, out / f"{name}-f16.gguf", "f16", conv, log)
        gguf = quantize(f16, out / f"{name}-{quant}.gguf", quant, tool, log)
        f16.unlink(missing_ok=True)
    result: Dict[str, Any] = {"gguf": str(gguf), "size_gb": round(gguf.stat().st_size / 1024 ** 3, 2),
                              "quant": quant}
    if deploy:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from ashai.mini import Mini
        from ashcode.config import load_config, save_user_setting
        settings = load_config().data.get("mini") or {}
        mini = Mini(settings)
        folder = mini.use(gguf)
        save_user_setting("mini", {"enabled": True, "model_dir": str(folder), "base_url": mini.base_url})
        result["deployed"] = str(folder)
        log(f"Ash-mini is now {gguf.name}. Restart it: ashai mini stop && ashai mini start")
    return result
