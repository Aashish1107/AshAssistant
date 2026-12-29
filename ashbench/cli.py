"""ashbench run | list | compare

  python -m ashbench list
  python -m ashbench run [--tasks fix-bug,rename] [--repeat 2] [--label baseline] [-- ashcode args...]
  python -m ashbench compare RUN_A.json RUN_B.json

`run` builds each task in a fresh temporary folder, runs `ashcode -p --yolo
--output-format json` there (so nothing outside the folder is touched), checks
the result and writes a report to ~/.ashcode/bench/.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import tasks as task_mod

ROOT = Path(__file__).resolve().parents[1]


def bench_dir() -> Path:
    home = os.environ.get("ASHCODE_HOME")
    base = Path(home).expanduser() if home else Path.home() / ".ashcode"
    return base / "bench"


def run_task(task: task_mod.Task, ashcode_args: List[str], keep: bool = False) -> Dict[str, Any]:
    work = Path(tempfile.mkdtemp(prefix=f"ashbench-{task.id}-"))
    try:
        (work / ".git").mkdir()          # mark the project root for AshCode
        task.setup(work)
        traj = work / ".ashbench-trajectory.jsonl"
        cmd = [sys.executable, "-m", "ashcode", "-p", "--yolo", "--output-format", "json",
               "--log-trajectory", str(traj), *ashcode_args, task.prompt]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        started = time.monotonic()
        try:
            proc = subprocess.run(cmd, cwd=str(work), env=env, capture_output=True, text=True,
                                  timeout=task.timeout, stdin=subprocess.DEVNULL)
            timed_out = False
        except subprocess.TimeoutExpired as error:
            proc = None
            timed_out = True
            out = error.stdout.decode() if isinstance(error.stdout, bytes) else (error.stdout or "")
        seconds = time.monotonic() - started
        result: Dict[str, Any] = {}
        if proc is not None:
            out = proc.stdout
            start = out.find("{")
            if start >= 0:
                try:
                    result = json.loads(out[start:])
                except ValueError:
                    result = {}
        answer = str(result.get("result", ""))
        try:
            passed, detail = task.check(work, answer)
        except Exception as error:  # a crashed check is a failed task, not a crashed bench
            passed, detail = False, f"check failed: {type(error).__name__}: {error}"
        if timed_out:
            passed, detail = False, f"timed out after {task.timeout}s"
        save_trajectory(traj, task, passed, detail)
        usage = dict(result.get("usage") or {})
        for key, value in (result.get("subcall_usage") or {}).items():
            usage[key] = usage.get(key, 0) + value
        return {"task": task.id, "kind": task.kind, "passed": bool(passed), "detail": detail,
                "seconds": round(seconds, 1), "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "error": result.get("error") or ("" if proc is None or proc.returncode == 0
                                                 else (proc.stderr or "")[-300:]),
                "folder": str(work) if keep else ""}
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)


def save_trajectory(path: Path, task: task_mod.Task, passed: bool, detail: str) -> None:
    """Keep the run's conversation, labelled by the task's own check, for ashtrain."""
    if not path.exists():
        return
    out = bench_dir().parent / "trajectories" / "ashbench.jsonl"
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "a", encoding="utf-8") as handle:
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    record = json.loads(line)
                    record["source"] = f"ashbench:{task.id}"
                    record["outcome"] = {"passed": bool(passed), "task": task.id, "detail": str(detail)[:200]}
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except (OSError, ValueError):
        pass


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(rows) or 1
    return {"tasks": len(rows), "passed": sum(r["passed"] for r in rows),
            "pass_rate": round(sum(r["passed"] for r in rows) / n, 3),
            "seconds": round(sum(r["seconds"] for r in rows), 1),
            "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
            "completion_tokens": sum(r["completion_tokens"] for r in rows)}


def print_table(rows: List[Dict[str, Any]]) -> None:
    print(f"{'task':<16}{'pass':<6}{'seconds':>9}{'read':>10}{'written':>9}  detail")
    for r in rows:
        print(f"{r['task']:<16}{'yes' if r['passed'] else 'NO':<6}{r['seconds']:>9.1f}"
              f"{r['prompt_tokens']:>10}{r['completion_tokens']:>9}  {str(r['detail'])[:70]}")
    s = summarize(rows)
    print(f"\n{s['passed']}/{s['tasks']} passed · {s['seconds']:.0f}s · "
          f"{s['prompt_tokens']:,} tokens read · {s['completion_tokens']:,} written")


def cmd_run(a, ashcode_args: List[str]) -> int:
    chosen = task_mod.get([t for t in (a.tasks or "").split(",") if t])
    rows = []
    for rep in range(a.repeat):
        for task in chosen:
            print(f"[{rep + 1}/{a.repeat}] {task.id} ...", flush=True)
            row = run_task(task, ashcode_args, keep=a.keep)
            row["repeat"] = rep
            rows.append(row)
            print(f"    {'pass' if row['passed'] else 'FAIL'} in {row['seconds']}s: {row['detail']}", flush=True)
    print()
    print_table(rows)
    out = bench_dir()
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = out / f"{stamp}-{a.label}.json"
    path.write_text(json.dumps({"label": a.label, "ashcode_args": ashcode_args, "rows": rows,
                                "summary": summarize(rows)}, indent=2), encoding="utf-8")
    print(f"report: {path}")
    return 0 if all(r["passed"] for r in rows) else 1


def cmd_compare(a) -> int:
    runs = [json.loads(Path(p).read_text(encoding="utf-8")) for p in (a.a, a.b)]
    sa, sb = runs[0]["summary"], runs[1]["summary"]
    print(f"{'':<16}{runs[0]['label']:>14}{runs[1]['label']:>14}")
    for key in ("passed", "seconds", "prompt_tokens", "completion_tokens"):
        print(f"{key:<16}{sa[key]:>14}{sb[key]:>14}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    extra: List[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(prog="ashbench", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list", help="the tasks")
    pr = sub.add_parser("run", help="run tasks against the configured model")
    pr.add_argument("--tasks", help="comma-separated task ids (default: all)")
    pr.add_argument("--repeat", type=int, default=1)
    pr.add_argument("--label", default="run", help="a name for this run's report")
    pr.add_argument("--keep", action="store_true", help="keep each task's folder for inspection")
    pc = sub.add_parser("compare", help="two reports side by side")
    pc.add_argument("a")
    pc.add_argument("b")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        for t in task_mod.TASKS:
            print(f"{t.id:<16}{t.kind:<12}{t.prompt[:70]}{'  [' + t.notes + ']' if t.notes else ''}")
        return 0
    if a.cmd == "run":
        return cmd_run(a, extra)
    if a.cmd == "compare":
        return cmd_compare(a)
    ap.print_help()
    return 0
