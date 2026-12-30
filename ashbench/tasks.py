"""The tasks. Each builds a small project in a fresh folder, gives AshCode one
request, and checks the result itself (tests, file contents or the answer)."""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

Check = Callable[[Path, str], Tuple[bool, str]]


@dataclass
class Task:
    id: str
    kind: str                     # edit | feature | refactor | long-input | retrieval | config
    prompt: str
    setup: Callable[[Path], None]
    check: Check
    timeout: int = 900
    notes: str = ""
    # A reference solution (applies the fix, returns the expected answer). Used to
    # prove every generated task can be solved and that its check tells right from wrong.
    solve: Optional[Callable[[Path], str]] = None


def _write(root: Path, files: Dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")


def _unittest(root: Path) -> Tuple[bool, str]:
    # Stale bytecode can survive a same-size edit made within the same second as an
    # earlier test run (the .pyc check is mtime + size): drop it and write none.
    import shutil
    for cache in root.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"],
                          cwd=str(root), capture_output=True, text=True, timeout=120, env=env)
    tail = (proc.stdout + proc.stderr).strip().splitlines()[-3:]
    return proc.returncode == 0, " | ".join(tail)


# --------------------------------------------------------------------------

def _fix_setup(root: Path) -> None:
    _write(root, {
        "stats.py": '''
            def moving_average(values, window):
                """Average of each run of `window` consecutive values."""
                if window <= 0:
                    raise ValueError("window must be positive")
                out = []
                for i in range(len(values) - window):
                    chunk = values[i:i + window]
                    out.append(sum(chunk) / window)
                return out
        ''',
        "test_stats.py": '''
            import unittest
            from stats import moving_average

            class T(unittest.TestCase):
                def test_basic(self):
                    self.assertEqual(moving_average([1, 2, 3, 4], 2), [1.5, 2.5, 3.5])
                def test_whole(self):
                    self.assertEqual(moving_average([2, 4], 2), [3.0])
                def test_bad(self):
                    with self.assertRaises(ValueError):
                        moving_average([1], 0)

            if __name__ == "__main__":
                unittest.main()
        ''',
    })


def _fix_check(root: Path, answer: str) -> Tuple[bool, str]:
    original = "self.assertEqual(moving_average([1, 2, 3, 4], 2), [1.5, 2.5, 3.5])"
    if original not in (root / "test_stats.py").read_text(encoding="utf-8"):
        return False, "the test file was changed"
    return _unittest(root)


def _feature_setup(root: Path) -> None:
    _write(root, {
        "textutil.py": '''
            def word_count(text):
                return len(text.split())
        ''',
        "test_textutil.py": '''
            import unittest
            from textutil import word_count

            class T(unittest.TestCase):
                def test_count(self):
                    self.assertEqual(word_count("a b  c"), 3)
        ''',
    })


def _feature_check(root: Path, answer: str) -> Tuple[bool, str]:
    code = textwrap.dedent('''
        import sys
        sys.path.insert(0, ".")
        from textutil import slugify
        cases = {"Hello, World!": "hello-world", "  Ash   Code  ": "ash-code",
                 "C++ & Rust": "c-rust", "already-slug": "already-slug", "": ""}
        bad = {k: (slugify(k), v) for k, v in cases.items() if slugify(k) != v}
        print("BAD", bad) if bad else print("OK")
    ''')
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(root), capture_output=True, text=True, timeout=60)
    if "OK" not in proc.stdout:
        return False, (proc.stdout + proc.stderr).strip()[-300:]
    tests = (root / "test_textutil.py").read_text(encoding="utf-8")
    if "slugify" not in tests:
        return False, "no test for slugify was added"
    return _unittest(root)


def _refactor_setup(root: Path) -> None:
    _write(root, {
        "shop/__init__.py": "",
        "shop/pricing.py": '''
            def calc_total(items, tax_rate):
                subtotal = sum(price * qty for price, qty in items)
                return round(subtotal * (1 + tax_rate), 2)
        ''',
        "shop/cart.py": '''
            from shop.pricing import calc_total

            class Cart:
                def __init__(self):
                    self.items = []
                def add(self, price, qty=1):
                    self.items.append((price, qty))
                def total(self, tax_rate=0.0):
                    return calc_total(self.items, tax_rate)
        ''',
        "shop/report.py": '''
            from shop import pricing

            def summary(items):
                return f"Total: {pricing.calc_total(items, 0.1):.2f}"
        ''',
        "test_shop.py": '''
            import unittest
            from shop.cart import Cart
            from shop.report import summary

            class T(unittest.TestCase):
                def test_cart(self):
                    c = Cart(); c.add(10.0, 2); c.add(5.0)
                    self.assertEqual(c.total(0.1), 27.5)
                def test_summary(self):
                    self.assertEqual(summary([(10.0, 1)]), "Total: 11.00")
        ''',
    })


def _refactor_check(root: Path, answer: str) -> Tuple[bool, str]:
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "calc_total" in text:
            return False, f"calc_total still appears in {path.relative_to(root)}"
    if "def compute_total" not in (root / "shop" / "pricing.py").read_text(encoding="utf-8"):
        return False, "compute_total is not defined in shop/pricing.py"
    return _unittest(root)


LOG_CODES = ("E4012", "E7330", "E1209")


def _log_setup(root: Path) -> None:
    rng = random.Random(7)
    services = ["api", "worker", "scheduler", "auth", "billing", "search"]
    lines = []
    root_causes = {
        "E4012": "database connection pool exhausted (max=20)",
        "E7330": "TLS certificate for payments.internal expired",
        "E1209": "disk quota exceeded on /var/spool/queue",
    }
    noise = ["request served", "cache hit", "heartbeat ok", "retrying after backoff", "job queued",
             "user login", "metrics flushed", "config reloaded"]
    for i in range(9000):
        ts = f"2026-12-01T{(i // 3600) % 24:02d}:{(i // 60) % 60:02d}:{i % 60:02d}Z"
        svc = rng.choice(services)
        if i in (1200, 4100, 7777):
            code = LOG_CODES[(1200, 4100, 7777).index(i)]
            lines.append(f"{ts} {svc} ERROR {code} {root_causes[code]}")
        elif rng.random() < 0.05:
            # follow-on errors that are symptoms, not causes
            lines.append(f"{ts} {svc} ERROR E9001 upstream request failed (caused by an earlier error)")
        else:
            lines.append(f"{ts} {svc} INFO {rng.choice(noise)} id={rng.randrange(10**6)}")
    (root / "service.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _log_check(root: Path, answer: str) -> Tuple[bool, str]:
    found = [c for c in LOG_CODES if c in answer]
    wrong = "E9001" in answer and "symptom" not in answer.lower() and "follow" not in answer.lower()
    ok = len(found) == len(LOG_CODES) and not wrong
    return ok, f"found {found}" + (" (listed the follow-on E9001 as a cause)" if wrong else "")


def _repo_setup(root: Path) -> None:
    rng = random.Random(11)
    files = {}
    words = ["alpha", "beta", "gamma", "delta", "omega", "sigma", "kappa", "theta"]
    for i in range(60):
        pkg = rng.choice(["core", "net", "store", "util", "jobs"])
        name = f"{pkg}/{rng.choice(words)}_{i}.py"
        body = [f'"""Module {i} of the demo service."""', ""]
        for j in range(rng.randint(3, 8)):
            body.append(f"def {rng.choice(words)}_{i}_{j}(x):\n    return x * {rng.randint(2, 9)}\n")
        files[name] = "\n".join(body)
    files["net/transport_41.py"] = (
        '"""HTTP transport with retries."""\n\nRETRY_BACKOFF_SECONDS = 2.75\nMAX_RETRIES = 6\n\n'
        "def send(req):\n    return req\n")
    for pkg in ("core", "net", "store", "util", "jobs"):
        files.setdefault(f"{pkg}/__init__.py", "")
    _write(root, files)


def _repo_check(root: Path, answer: str) -> Tuple[bool, str]:
    ok = "transport_41" in answer and "2.75" in answer
    return ok, "named the file and value" if ok else "missing net/transport_41.py or 2.75"


def _config_setup(root: Path) -> None:
    (root / "settings.json").write_text(json.dumps({
        "server": {"host": "127.0.0.1", "port": 8080, "workers": 2},
        "features": {"beta_search": False, "dark_mode": True},
        "log_level": "info"}, indent=2) + "\n", encoding="utf-8")


def _config_check(root: Path, answer: str) -> Tuple[bool, str]:
    try:
        data = json.loads((root / "settings.json").read_text(encoding="utf-8"))
    except ValueError as error:
        return False, f"settings.json is not valid JSON: {error}"
    ok = (data["server"]["port"] == 9090 and data["features"]["beta_search"] is True
          and data["server"]["workers"] == 2 and data["log_level"] == "info")
    return ok, "port 9090, beta_search on, rest kept" if ok else f"got {data}"


TASKS: List[Task] = [
    Task("fix-bug", "edit", "The tests in this folder fail. Find the bug and fix it without changing the tests.",
         _fix_setup, _fix_check),
    Task("add-feature", "feature",
         "Add a function slugify(text) to textutil.py: lowercase, words of letters and digits joined by "
         "single hyphens, everything else dropped (\"Hello, World!\" -> \"hello-world\"). Add a unit test for it.",
         _feature_setup, _feature_check),
    Task("rename", "refactor",
         "Rename the function calc_total to compute_total everywhere in this project, and keep the tests passing.",
         _refactor_setup, _refactor_check),
    Task("log-triage", "long-input",
         "service.log is a large log. List the distinct ROOT-CAUSE error codes it contains (not follow-on "
         "symptoms), each with its cause in a few words.",
         _log_setup, _log_check, notes="~500 KB of log: exercises Ash-Context (RLM)"),
    Task("find-constant", "retrieval",
         "In this repository, which file defines the retry backoff in seconds, and what is its value?",
         _repo_setup, _repo_check, notes="60 files: exercises search (Ash-Sense)"),
    Task("edit-config", "config",
         "In settings.json set the server port to 9090 and turn beta_search on. Keep everything else as it is.",
         _config_setup, _config_check),
]


def get(ids: List[str]) -> List[Task]:
    if not ids:
        return list(TASKS)
    known = {t.id: t for t in TASKS}
    missing = [i for i in ids if i not in known]
    if missing:
        raise SystemExit(f"unknown task(s): {', '.join(missing)}; known: {', '.join(known)}")
    return [known[i] for i in ids]
