"""ashai: set up and run the local AI behind AshCode (colibri + an open MoE model).

  ashai doctor              what this PC has, what is installed, what runs
  ashai models [--all]      the tool-calling models colibri can run here, with speed estimates
  ashai install             download colibri, pick the best model for this PC, install it
  ashai start [--memory lean|balanced|speed]   start the model server (OpenAI API on :8000)
  ashai stop | status | logs | plan | tune | update
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import List, Optional

from . import catalog
from .colibri import Colibri, ColibriError, ash_home, read_setup_config, server_ready
from .hardware import detect
from .memory import PROFILE_TEXT, build_plan


def _settings() -> dict:
    try:
        from ashcode.config import load_config
        return load_config().data
    except Exception:
        return {}


def _local_ai(settings: dict) -> dict:
    return dict(settings.get("local_ai") or {})


def _save_ashcode(key: str, value) -> None:
    try:
        from ashcode.config import save_user_setting
        save_user_setting(key, value)
    except Exception as error:
        print(f"(could not save AshCode settings: {error})")


def _table(rows: List[List[str]], header: List[str]) -> str:
    widths = [max(len(str(r[i])) for r in rows + [header]) for i in range(len(header))]
    lines = ["  ".join(str(h).ljust(w) for h, w in zip(header, widths)),
             "  ".join("-" * w for w in widths)]
    lines += ["  ".join(str(c).ljust(w) for c, w in zip(r, widths)) for r in rows]
    return "\n".join(lines)


def _candidates(mgr: Colibri, hw, offline: bool = False):
    if not offline and mgr.installed():
        try:
            rows = mgr.list_models()
            cands = catalog.candidates_from_colibri(rows)
            if cands:
                return cands, "colibri's estimator (measured on this machine)"
        except (ColibriError, OSError, Exception) as error:  # noqa: BLE001 - fall back, say why
            print(f"(colibri's estimator failed: {error}; using AshAI's built-in estimates)")
    return catalog.candidates_offline(hw), "AshAI's built-in estimates (from colibri's published measurements)"


def _print_models(cands, chosen, source: str, show_all: bool) -> None:
    rows = []
    for c in sorted(cands, key=lambda c: (-int(c.fits), -c.rank)):
        if not show_all and not c.fits:
            continue
        mark = "→" if chosen and c.model_id == chosen.model_id else " "
        speed = f"{c.tok_s:.1f} tok/s" if c.tok_s else "-"
        rows.append([mark, c.model_id, c.name, f"{c.download_gb:.0f} GB", speed, c.tier or "-",
                     "yes" if c.fits else c.reason])
    if rows:
        print(_table(rows, [" ", "id", "model", "download", "est. speed", "tier", "fits"]))
    else:
        print("No tool-calling model fits this machine (see `ashai models --all`).")
    print(f"\nSpeeds: {source}. tier: gpu = all on the card, hybrid = card + RAM, "
          "ram = from RAM, ssd = experts streamed from the disk.")


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_doctor(a) -> int:
    settings = _settings()
    local = _local_ai(settings)
    hw = detect(local.get("models_dir") or None)
    mgr = Colibri.from_settings(local)
    print("Machine:   " + hw.describe())
    print(f"Python:    {sys.version.split()[0]} ({sys.executable})")
    print(f"git:       {shutil.which('git') or 'missing (needed to download colibri)'}")
    compiler = shutil.which("gcc") or shutil.which("clang") or shutil.which("cc") or shutil.which("cl")
    print(f"Compiler:  {compiler or 'none (colibri then uses its prebuilt engine, CPU and Vulkan)'}")
    print(f"colibri:   {'installed at ' + str(mgr.root) if mgr.installed() else 'not installed (ashai install)'}")
    cfg = read_setup_config()
    if cfg:
        model = (cfg.get("model") or {}).get("name") or cfg.get("model_dir")
        print(f"Model:     {model} [{cfg.get('status')}] backend {cfg.get('backend')} · {cfg.get('model_dir')}")
    else:
        print("Model:     none set up yet")
    base = settings.get("base_url") or (mgr.base_url() if cfg else "http://127.0.0.1:8000/v1")
    print(f"Server:    {base} -> {'running' if server_ready(base) else 'not running'}")
    print(f"Memory:    profile {local.get('memory_profile', 'balanced')} ({PROFILE_TEXT.get(local.get('memory_profile', 'balanced'), '')[:90]}...)")
    if hw.wsl and str(hw.disk_path).startswith("/mnt/"):
        print("Warning:   models under /mnt/<drive> stream many times slower on WSL; use the Linux disk.")
    return 0


def cmd_models(a) -> int:
    local = _local_ai(_settings())
    hw = detect(a.dir or local.get("models_dir") or None)
    mgr = Colibri.from_settings(local)
    print("Machine: " + hw.describe() + "\n")
    cands, source = _candidates(mgr, hw, offline=a.offline)
    chosen = catalog.pick(cands, a.profile)
    _print_models(cands, chosen, source, a.all)
    if chosen:
        print(f"\nBest for AshCode here ({a.profile} profile): {chosen.name} [{chosen.model_id}]")
    if a.json:
        print(json.dumps([c.__dict__ for c in cands], indent=2, default=str))
    return 0


def cmd_install(a) -> int:
    settings = _settings()
    local = _local_ai(settings)
    models_dir = a.dir or local.get("models_dir") or None
    hw = detect(models_dir)
    mgr = Colibri.from_settings(local)
    print("Machine: " + hw.describe() + "\n")
    try:
        mgr.ensure_checkout(update=a.update)
    except ColibriError as error:
        print(f"error: {error}")
        return 1
    cands, source = _candidates(mgr, hw)
    if a.model:
        chosen = next((c for c in cands if c.model_id == a.model), None)
        if chosen is None:
            known = catalog.by_id(a.model)
            if not known:
                print(f"error: unknown model id {a.model!r}; see `ashai models --all`")
                return 1
            chosen = catalog.Candidate(known.id, known.name, known.download_gb, known.ram_min_gb,
                                       known.rank, True, "", 0.0, "")
        if not catalog.supports_tools(chosen.model_id):
            print(f"warning: {chosen.name} has no tool calling in colibri; AshCode will use text tool calls.")
    else:
        chosen = catalog.pick(cands, a.profile)
        if chosen is None:
            _print_models(cands, None, source, True)
            print("\nNo tool-calling model fits this machine's RAM and disk. Free disk space "
                  "(or pass --dir with a bigger disk) and try again.")
            return 1
    _print_models(cands, chosen, source, False)
    where = models_dir or "~/colibri-models"
    print(f"\nSelected: {chosen.name} [{chosen.model_id}], {chosen.download_gb:.0f} GB download into {where}")
    if chosen.tier == "ssd":
        print("Note: this model streams its experts from the disk here; expect slow agent turns. "
              "A fast NVMe drive helps most.")
    if not a.yes:
        try:
            answer = input("Download and install it? [Y/n] ").strip().lower()
        except EOFError:
            answer = "n"
        if answer not in ("", "y", "yes"):
            print("Cancelled. Choose another with `ashai install --model <id>`.")
            return 1
    rc = mgr.install(chosen.model_id, models_dir, a.backend, a.ctx, reconfigure=bool(a.model) or a.reconfigure)
    if rc != 0:
        print(f"\ncolibri's setup stopped (exit {rc}). Rerun the same command: it resumes where it stopped. "
              "`ashai logs --install` shows the setup log.")
        return rc
    _save_ashcode("local_ai", {"colibri_dir": str(mgr.root), "memory_profile": a.memory or local.get("memory_profile", "balanced"),
                               **({"models_dir": models_dir} if models_dir else {})})
    _save_ashcode("base_url", mgr.base_url())
    print(f"\n✓ {chosen.name} is installed. Start coding with:  ashcode")
    print("  (AshCode starts the model by itself; or run `ashai start` first.)")
    return 0


def cmd_start(a) -> int:
    settings = _settings()
    local = _local_ai(settings)
    mgr = Colibri.from_settings(local)
    if not read_setup_config():
        print("No model is set up yet. Run: ashai install")
        return 1
    base = mgr.base_url()
    if server_ready(base):
        print(f"colibri is already running at {base}. (`ashai stop` first to change the memory profile.)")
        return 0
    profile = a.memory or local.get("memory_profile", "balanced")
    hw = detect(local.get("models_dir") or None)
    slots = a.kv_slots if a.kv_slots is not None else int(local.get("kv_slots", 4) or 1)
    from .mini import core_vram_budget
    vram = a.vram if a.vram is not None else core_vram_budget(hw.best_vram_gb, settings.get("mini") or {})
    plan = build_plan(profile, hw, ram_gb=a.ram, cap=a.cap, pin_gb=a.pin_gb,
                      prefetch=a.prefetch, direct=a.direct, kv_slots=slots, vram_gb=vram)
    print(f"Starting colibri · {plan.describe()}")
    print(f"  {PROFILE_TEXT[plan.profile]}")
    if a.save:
        _save_ashcode("local_ai", {"memory_profile": profile})
    try:
        proc = mgr.start(plan, ctx=a.ctx, foreground=a.foreground)
    except ColibriError as error:
        print(f"error: {error}")
        return 1
    if a.foreground:
        try:
            return proc.wait()
        except KeyboardInterrupt:
            return 130

    def tick(elapsed: float) -> None:
        sys.stdout.write(f"\r  loading the model... {elapsed:.0f}s")
        sys.stdout.flush()

    ok = mgr.wait_ready(base, proc, timeout=a.timeout, on_tick=tick)
    print()
    if not ok:
        print("colibri did not come up. Last log lines:\n" + mgr.logs(30))
        return 1
    print(f"✓ ready: OpenAI API {base}  ·  Anthropic API {base[:-3] if base.endswith('/v1') else base}")
    print(f"  log: {ash_home() / 'logs' / 'colibri-serve.log'}  ·  stop: ashai stop")
    return 0


def cmd_stop(a) -> int:
    mgr = Colibri.from_settings(_local_ai(_settings()))
    try:
        return mgr.stop()
    except ColibriError as error:
        print(f"error: {error}")
        return 1


def cmd_status(a) -> int:
    local = _local_ai(_settings())
    mgr = Colibri.from_settings(local)
    if not mgr.installed():
        print("colibri is not installed. Run: ashai install")
        return 1
    status = mgr.status()
    if a.json:
        print(json.dumps(status, indent=2))
        return 0
    server = status.get("server") or {}
    install = status.get("install") or {}
    cfg = read_setup_config() or {}
    print(f"model:    {(cfg.get('model') or {}).get('name') or cfg.get('model_dir') or 'none'}")
    print(f"backend:  {cfg.get('backend', '-')}")
    state = server.get("state") or ("ready" if server_ready(mgr.base_url()) else "stopped")
    print(f"server:   {state}  {server.get('model_id') or ''}")
    urls = server.get("urls") or cfg.get("urls") or {}
    if urls:
        print(f"api:      {urls.get('openai_base_url', mgr.base_url())}")
    if server.get("tokens_per_second"):
        print(f"speed:    {server['tokens_per_second']} tok/s (last answer)")
    if install.get("phase") and install.get("phase") not in ("ready", "started"):
        done, total = install.get("done"), install.get("total")
        progress = f" {done / total * 100:.1f}%" if done and total else ""
        print(f"install:  {install.get('phase')}{progress} {install.get('message') or ''}")
    print(f"memory:   profile {local.get('memory_profile', 'balanced')}")
    return 0


def cmd_logs(a) -> int:
    mgr = Colibri.from_settings(_local_ai(_settings()))
    if a.install:
        return mgr.run("logs", "--install", "-n", str(a.lines)).returncode
    print(mgr.logs(a.lines))
    return 0


def cmd_plan(a) -> int:
    mgr = Colibri.from_settings(_local_ai(_settings()))
    try:
        return mgr.plan(a.json)
    except ColibriError as error:
        print(f"error: {error}")
        return 1


def cmd_tune(a) -> int:
    mgr = Colibri.from_settings(_local_ai(_settings()))
    try:
        return mgr.tune()
    except ColibriError as error:
        print(f"error: {error}")
        return 1


def cmd_update(a) -> int:
    mgr = Colibri.from_settings(_local_ai(_settings()))
    try:
        mgr.ensure_checkout(update=True)
    except ColibriError as error:
        print(f"error: {error}")
        return 1
    print("Updated. The engine rebuilds itself on the next start when its sources changed.")
    return 0


def cmd_sense(a) -> int:
    from .sense import Sense, SenseError
    settings = _settings()
    sense = Sense(settings.get("sense") or {})
    try:
        if a.action == "install":
            sense.install()
            print(f"✓ Ash-Sense installed: {sense.server_exe()} with {sense.model_path()}")
            return 0
        if a.action == "start":
            ok = sense.start()
            print(f"✓ Ash-Sense running at {sense.base_url} (CPU)" if ok else
                  f"Ash-Sense did not start; see {ash_home() / 'logs' / 'sense.log'}")
            return 0 if ok else 1
        if a.action == "stop":
            print("stopped" if sense.stop() else "not running (started by AshAI)")
            return 0
        print(f"server:  {sense.server_exe() or 'not installed (ashai sense install)'}")
        print(f"model:   {sense.model_path() or 'not downloaded'}  [{sense.model_id}]")
        print(f"api:     {sense.base_url} -> {'running' if sense.running() else 'not running'}")
        return 0
    except (SenseError, OSError, ValueError) as error:
        print(f"error: {error}")
        return 1


def cmd_mini(a) -> int:
    from .mini import DEFAULT_QUANT, DEFAULT_REPO, Mini
    settings = _settings()
    mini_settings = dict(settings.get("mini") or {})
    mgr = Colibri.from_settings(_local_ai(settings))
    mini = Mini(mini_settings, mgr)
    try:
        if a.action in ("install", "use"):
            if not mgr.installed():
                print("colibri is not installed yet: run `ashai install` first")
                return 1
            gguf = Path(a.gguf) if a.action == "use" else mini.download_base(a.repo or DEFAULT_REPO,
                                                                            a.quant or DEFAULT_QUANT)
            folder = mini.use(gguf)
            _save_ashcode("mini", {"enabled": True, "model_dir": str(folder), "base_url": mini.base_url})
            print(f"✓ Ash-mini is {gguf.name} ({folder}); AshCode's sub-calls go to it from now on.")
            if mini.running():
                print("  restart it to load the new model: ashai mini stop && ashai mini start")
            return 0
        if a.action == "start":
            ok = mini.start()
            print(f"✓ Ash-mini ready at {mini.base_url}" if ok else
                  f"Ash-mini did not start; see {ash_home() / 'logs' / 'mini-serve.log'}")
            return 0 if ok else 1
        if a.action == "stop":
            return mini.stop()
        if a.action == "off":
            _save_ashcode("mini", {"enabled": False})
            print("Ash-mini is off: sub-calls go back to Ash-Core's spare KV slots.")
            return 0
        print(f"enabled: {bool(mini_settings.get('enabled'))}")
        print(f"model:   {mini.model_dir() or 'not installed (ashai mini install)'}")
        print(f"api:     {mini.base_url} -> {'running' if mini.running() else 'not running'}")
        print(f"VRAM:    {mini_settings.get('vram_gb', 3)} GB of the card for Ash-mini, the rest for Ash-Core")
        return 0
    except (ColibriError, OSError, ValueError) as error:
        print(f"error: {error}")
        return 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ashai", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("doctor", help="check this machine and the installation")

    pm = sub.add_parser("models", help="list the models that fit, with speed estimates")
    pm.add_argument("--all", action="store_true", help="also those that do not fit")
    pm.add_argument("--profile", choices=list(catalog.PROFILES), default="balanced")
    pm.add_argument("--dir", help="where models would be downloaded (for the disk check)")
    pm.add_argument("--offline", action="store_true", help="do not ask colibri; use built-in estimates")
    pm.add_argument("--json", action="store_true")

    for name in ("install", "setup"):
        pi = sub.add_parser(name, help="install colibri and the best model for this PC")
        pi.add_argument("--model", help="a model id from `ashai models` (default: the best fit)")
        pi.add_argument("--profile", choices=list(catalog.PROFILES), default="balanced",
                        help="fast: >=20 tok/s · balanced: >=8 tok/s from RAM/GPU · max: most capable that fits")
        pi.add_argument("--dir", help="folder for the model (default ~/colibri-models)")
        pi.add_argument("--backend", choices=("auto", "cpu", "vulkan", "cuda"), default="auto")
        pi.add_argument("--ctx", type=int, help="context length in tokens (default: automatic)")
        pi.add_argument("--memory", choices=list(PROFILE_TEXT), help="memory profile to save for `start`")
        pi.add_argument("--yes", "-y", action="store_true", help="do not ask before downloading")
        pi.add_argument("--update", action="store_true", help="git pull colibri first")
        pi.add_argument("--reconfigure", action="store_true", help="choose again even if set up")

    ps = sub.add_parser("start", help="start the local model server")
    ps.add_argument("--memory", choices=list(PROFILE_TEXT),
                    help="lean: only the experts in use stay in RAM · balanced (default) · speed")
    ps.add_argument("--ram", type=int, help="RAM budget in GB for the expert working set")
    ps.add_argument("--cap", type=int, help="expert-cache slots per layer")
    ps.add_argument("--pin-gb", type=float, help="GB of hottest experts to pin in RAM")
    ps.add_argument("--prefetch", action="store_true", help="router-lookahead expert prefetch (PILOT=1)")
    ps.add_argument("--direct", action="store_true", help="O_DIRECT expert reads (DIRECT=1); measure on your disk")
    ps.add_argument("--ctx", type=int, help="context length in tokens")
    ps.add_argument("--kv-slots", type=int, help="conversations decoded together (default 4; 1 = off)")
    ps.add_argument("--vram", type=float, help="VRAM budget in GB (default: the card minus Ash-mini's share)")
    ps.add_argument("--foreground", action="store_true", help="run in this terminal")
    ps.add_argument("--save", action="store_true", help="remember --memory for next time")
    ps.add_argument("--timeout", type=float, default=1800, help="seconds to wait for the model to load")

    sub.add_parser("stop", help="stop the local model server")
    pst = sub.add_parser("status", help="what runs, its URL and speed")
    pst.add_argument("--json", action="store_true")
    pl = sub.add_parser("logs", help="the server log")
    pl.add_argument("-n", "--lines", type=int, default=50)
    pl.add_argument("--install", action="store_true", help="colibri's install log instead")
    pp = sub.add_parser("plan", help="where the model lives: VRAM, RAM, disk (colibri's planner)")
    pp.add_argument("--json", action="store_true")
    sub.add_parser("tune", help="measure and save this machine's fastest safe settings")
    sub.add_parser("update", help="update colibri (git pull)")
    pmi = sub.add_parser("mini", help="Ash-mini: the small model that answers the python tool's sub-calls")
    pmi.add_argument("action", nargs="?", default="status",
                     choices=("install", "use", "start", "stop", "status", "off"))
    pmi.add_argument("gguf", nargs="?", help="with `use`: a GGUF to serve as Ash-mini (from ashtrain export)")
    pmi.add_argument("--repo", help=f"with `install`: Hugging Face repo (default Qwen/Qwen3-4B-GGUF)")
    pmi.add_argument("--quant", help="with `install`: quantization (default Q4_K_M)")
    pse = sub.add_parser("sense", help="Ash-Sense: the small embedding model for code search and /watch")
    pse.add_argument("action", nargs="?", default="status", choices=("install", "start", "stop", "status"))
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    try:
        from ashcode.ui import setup_console
        setup_console()
    except Exception:
        pass
    ap = build_parser()
    a = ap.parse_args(argv)
    handlers = {"doctor": cmd_doctor, "models": cmd_models, "install": cmd_install, "setup": cmd_install,
                "start": cmd_start, "stop": cmd_stop, "status": cmd_status, "logs": cmd_logs,
                "plan": cmd_plan, "tune": cmd_tune, "update": cmd_update, "sense": cmd_sense,
                "mini": cmd_mini}
    if not a.cmd:
        ap.print_help()
        return 0
    try:
        return handlers[a.cmd](a) or 0
    except KeyboardInterrupt:
        print("\ninterrupted")
        return 130
