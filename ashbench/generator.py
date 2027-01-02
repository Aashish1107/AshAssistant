"""Generated tasks: hundreds of seeded, self-checking coding tasks.

They feed `ashbench collect`, which runs Ash on them and keeps the runs that
pass: the local-only training data for ashtrain (the rejection-sampling filter
the RLM paper used, with Ash itself as the only model). Every task is fixed by
its seed, so a collection can stop and resume.

Families:
  bugfix     a small function with one planted bug and failing tests
  feature    implement a specified function and add a test (hidden tests check it)
  rename     rename an identifier across several files, tests must keep passing
  config     precise edits to a JSON settings file, the rest left untouched
  logs       find the root-cause error codes in a large generated log (long input)
  lookup     find which file defines a constant in a generated repository
  aggregate  count things across a whole repository (information-dense, like RLM's OOLONG)
"""

from __future__ import annotations

import json
import random
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Callable, Dict, List, Tuple

from .tasks import Task, _unittest, _write

# --------------------------------------------------------------------------
# bugfix: (name, signature, correct body, [buggy bodies], tests as (call, expected))
# --------------------------------------------------------------------------
BUGS: List[Tuple[str, str, str, List[str], List[Tuple[str, str]]]] = [
    ("clamp", "x, lo, hi", "return max(lo, min(x, hi))",
     ["return min(lo, max(x, hi))", "return max(lo, min(x, lo))"],
     [("{f}(5, 0, 10)", "5"), ("{f}(-3, 0, 10)", "0"), ("{f}(42, 0, 10)", "10")]),
    ("count_vowels", "text", "return sum(1 for c in text.lower() if c in 'aeiou')",
     ["return sum(1 for c in text if c in 'aeiou')", "return sum(1 for c in text.lower() if c in 'aeio')"],
     [("{f}('Hello')", "2"), ("{f}('AEIOU')", "5"), ("{f}('rhythm')", "0"), ("{f}('Queue')", "4")]),
    ("is_palindrome", "text",
     "t = [c.lower() for c in text if c.isalnum()]\n    return t == t[::-1]",
     ["t = [c.lower() for c in text]\n    return t == t[::-1]",
      "t = [c for c in text if c.isalnum()]\n    return t == t[::-1]"],
     [("{f}('A man, a plan, a canal: Panama')", "True"), ("{f}('hello')", "False"), ("{f}('Racecar')", "True")]),
    ("fizzbuzz", "n",
     "out = []\n    for i in range(1, n + 1):\n        if i % 15 == 0:\n            out.append('FizzBuzz')\n"
     "        elif i % 3 == 0:\n            out.append('Fizz')\n        elif i % 5 == 0:\n            out.append('Buzz')\n"
     "        else:\n            out.append(str(i))\n    return out",
     ["out = []\n    for i in range(1, n + 1):\n        if i % 3 == 0:\n            out.append('Fizz')\n"
      "        elif i % 15 == 0:\n            out.append('FizzBuzz')\n        elif i % 5 == 0:\n            out.append('Buzz')\n"
      "        else:\n            out.append(str(i))\n    return out",
      "out = []\n    for i in range(1, n):\n        if i % 15 == 0:\n            out.append('FizzBuzz')\n"
      "        elif i % 3 == 0:\n            out.append('Fizz')\n        elif i % 5 == 0:\n            out.append('Buzz')\n"
      "        else:\n            out.append(str(i))\n    return out"],
     [("{f}(5)", "['1', '2', 'Fizz', '4', 'Buzz']"), ("{f}(15)[-1]", "'FizzBuzz'")]),
    ("median", "values",
     "s = sorted(values)\n    n = len(s)\n    mid = n // 2\n    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2",
     ["s = values\n    n = len(s)\n    mid = n // 2\n    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2",
      "s = sorted(values)\n    n = len(s)\n    mid = n // 2\n    return s[mid] if n % 2 else s[mid]"],
     [("{f}([3, 1, 2])", "2"), ("{f}([4, 1, 3, 2])", "2.5"), ("{f}([7])", "7")]),
    ("chunk", "items, size",
     "return [items[i:i + size] for i in range(0, len(items), size)]",
     ["return [items[i:i + size] for i in range(0, len(items) - size, size)]",
      "return [items[i:i + size] for i in range(1, len(items), size)]"],
     [("{f}([1, 2, 3, 4, 5], 2)", "[[1, 2], [3, 4], [5]]"), ("{f}([1, 2], 2)", "[[1, 2]]"), ("{f}([], 3)", "[]")]),
    ("merge_counts", "a, b",
     "out = dict(a)\n    for k, v in b.items():\n        out[k] = out.get(k, 0) + v\n    return out",
     ["out = dict(a)\n    for k, v in b.items():\n        out[k] = v\n    return out",
      "out = dict(b)\n    for k, v in a.items():\n        out[k] = v\n    return out"],
     [("{f}({{'x': 1}}, {{'x': 2, 'y': 3}})", "{'x': 3, 'y': 3}"), ("{f}({{}}, {{'z': 1}})", "{'z': 1}")]),
    ("safe_div", "a, b, default=0.0",
     "if b == 0:\n        return default\n    return a / b",
     ["if a == 0:\n        return default\n    return a / b",
      "if b == 0:\n        return default\n    return b / a"],
     [("{f}(6, 3)", "2.0"), ("{f}(1, 0)", "0.0"), ("{f}(0, 5)", "0.0"), ("{f}(1, 0, default=-1)", "-1")]),
    ("running_max", "values",
     "out, best = [], None\n    for v in values:\n        best = v if best is None or v > best else best\n"
     "        out.append(best)\n    return out",
     ["out, best = [], 0\n    for v in values:\n        best = v if v > best else best\n        out.append(best)\n    return out"],
     [("{f}([1, 3, 2, 5])", "[1, 3, 3, 5]"), ("{f}([-4, -2, -9])", "[-4, -2, -2]")]),
    ("parse_pairs", "text",
     "out = {}\n    for part in text.split(';'):\n        if part.strip():\n            k, v = part.split('=', 1)\n"
     "            out[k.strip()] = int(v)\n    return out",
     ["out = {}\n    for part in text.split(','):\n        if part.strip():\n            k, v = part.split('=', 1)\n"
      "            out[k.strip()] = int(v)\n    return out",
      "out = {}\n    for part in text.split(';'):\n        if part.strip():\n            k, v = part.split('=', 1)\n"
      "            out[k.strip()] = v\n    return out"],
     [("{f}('a=1; b=22')", "{'a': 1, 'b': 22}"), ("{f}('')", "{}")]),
    ("rot13", "text",
     "out = []\n    for c in text:\n        if 'a' <= c <= 'z':\n            out.append(chr((ord(c) - 97 + 13) % 26 + 97))\n"
     "        elif 'A' <= c <= 'Z':\n            out.append(chr((ord(c) - 65 + 13) % 26 + 65))\n        else:\n"
     "            out.append(c)\n    return ''.join(out)",
     ["out = []\n    for c in text:\n        if 'a' <= c <= 'z':\n            out.append(chr((ord(c) - 97 + 13) % 25 + 97))\n"
      "        elif 'A' <= c <= 'Z':\n            out.append(chr((ord(c) - 65 + 13) % 26 + 65))\n        else:\n"
      "            out.append(c)\n    return ''.join(out)"],
     [("{f}('Hello, World!')", "'Uryyb, Jbeyq!'"), ("{f}({f}('Ash'))", "'Ash'"), ("{f}('xyz')", "'klm'")]),
    ("top_word", "text",
     "counts = {}\n    for w in text.lower().split():\n        counts[w] = counts.get(w, 0) + 1\n"
     "    return max(sorted(counts), key=counts.get) if counts else None",
     ["counts = {}\n    for w in text.split():\n        counts[w] = counts.get(w, 0) + 1\n"
      "    return max(sorted(counts), key=counts.get) if counts else None"],
     [("{f}('the cat The dog THE')", "'the'"), ("{f}('')", "None"), ("{f}('b a b a')", "'a'")]),
]

DISTRACTORS = [
    "def double(x):\n    return x * 2\n",
    "def greet(name):\n    return f'Hello, {name}!'\n",
    "def last(items):\n    return items[-1] if items else None\n",
    "def square_all(values):\n    return [v * v for v in values]\n",
]

FIX_PROMPTS = [
    "The tests in this folder fail. Find the bug and fix it without changing the tests.",
    "Something is broken: the unit tests fail. Fix the code (not the tests) so they pass.",
    "Run the tests, find why they fail, and fix the bug in the source. Leave the test files as they are.",
]


def _bugfix(seed: int) -> Task:
    rng = random.Random(seed)
    name, sig, good, bads, cases = rng.choice(BUGS)
    bad = rng.choice(bads)
    module = rng.choice(["utils", "helpers", "core", "tools", "mathx", "textops"])
    extras = rng.sample(DISTRACTORS, rng.randint(1, 3))
    src = "\n\n".join(extras + [f"def {name}({sig}):\n    {bad}\n"])
    tests = "\n".join(f"        self.assertEqual({call.format(f=name)}, {exp})" for call, exp in cases)
    test_src = f"import unittest\nfrom {module} import {name}\n\n\nclass T(unittest.TestCase):\n    def test_{name}(self):\n{tests}\n"
    test_name = f"test_{module}.py"

    def setup(root: Path) -> None:
        (root / f"{module}.py").write_text(src, encoding="utf-8")
        (root / test_name).write_text(test_src, encoding="utf-8")

    def check(root: Path, answer: str) -> Tuple[bool, str]:
        if (root / test_name).read_text(encoding="utf-8") != test_src:
            return False, "the test file was changed"
        return _unittest(root)

    def solve(root: Path) -> str:
        p = root / f"{module}.py"
        p.write_text(p.read_text(encoding="utf-8").replace(bad, good), encoding="utf-8")
        return f"Fixed {name} in {module}.py."

    return Task(f"bugfix-{seed:05d}", "edit", rng.choice(FIX_PROMPTS), setup, check, notes=f"{name}", solve=solve)


# --------------------------------------------------------------------------
# feature: (name, spec, reference implementation, cases)
# --------------------------------------------------------------------------
FEATURES: List[Tuple[str, str, str, List[Tuple[str, object]]]] = [
    ("slugify", "lowercase the text and join its runs of letters and digits with single hyphens "
     "(\"Hello, World!\" -> \"hello-world\")",
     "import re\ndef slugify(text):\n    return '-'.join(re.findall(r'[a-z0-9]+', text.lower()))",
     [("Hello, World!", "hello-world"), ("  Ash   Code ", "ash-code"), ("C++ & Rust", "c-rust"), ("", "")]),
    ("snake_to_camel", "convert snake_case to camelCase (\"max_retry_count\" -> \"maxRetryCount\")",
     "def snake_to_camel(name):\n    head, *rest = name.split('_')\n    return head + ''.join(p.title() for p in rest)",
     [("max_retry_count", "maxRetryCount"), ("x", "x"), ("http_server", "httpServer")]),
    ("dedupe", "remove duplicates from a list, keeping the first occurrence order",
     "def dedupe(items):\n    seen = set()\n    return [x for x in items if not (x in seen or seen.add(x))]",
     [([3, 1, 3, 2, 1], [3, 1, 2]), ([], []), (["a", "a"], ["a"])]),
    ("roman_to_int", "convert a Roman numeral (I..MMMCMXCIX) to an int (\"XIV\" -> 14)",
     "def roman_to_int(s):\n    v = {'I': 1, 'V': 5, 'X': 10, 'L': 50, 'C': 100, 'D': 500, 'M': 1000}\n"
     "    total = 0\n    for a, b in zip(s, s[1:] + ' '):\n        total += -v[a] if b != ' ' and v[a] < v[b] else v[a]\n"
     "    return total",
     [("XIV", 14), ("MCMXCIV", 1994), ("III", 3), ("CDXLIV", 444)]),
    ("is_ipv4", "return True when the string is a dotted IPv4 address (four numbers 0-255, no leading zeros)",
     "def is_ipv4(s):\n    parts = s.split('.')\n    return len(parts) == 4 and all(p.isdigit() and str(int(p)) == p "
     "and int(p) <= 255 for p in parts)",
     [("192.168.0.1", True), ("256.1.1.1", False), ("1.2.3", False), ("01.2.3.4", False), ("0.0.0.0", True)]),
    ("run_length", "run-length encode a string (\"aaabcc\" -> \"a3b1c2\")",
     "def run_length(s):\n    out, i = [], 0\n    while i < len(s):\n        j = i\n        while j < len(s) and s[j] == s[i]:\n"
     "            j += 1\n        out.append(f'{s[i]}{j - i}')\n        i = j\n    return ''.join(out)",
     [("aaabcc", "a3b1c2"), ("", ""), ("z", "z1")]),
    ("transpose", "transpose a matrix given as a list of equal-length lists",
     "def transpose(m):\n    return [list(r) for r in zip(*m)]",
     [([[1, 2], [3, 4]], [[1, 3], [2, 4]]), ([[1, 2, 3]], [[1], [2], [3]]), ([], [])]),
    ("mask_email", "hide an email's local part except its first letter (\"john@x.com\" -> \"j***@x.com\", always 3 stars)",
     "def mask_email(e):\n    local, domain = e.split('@', 1)\n    return local[0] + '***@' + domain",
     [("john@x.com", "j***@x.com"), ("a@b.org", "a***@b.org")]),
    ("nth_prime", "return the n-th prime number, 1-based (nth_prime(1) == 2)",
     "def nth_prime(n):\n    found, k = 0, 1\n    while found < n:\n        k += 1\n"
     "        if all(k % d for d in range(2, int(k ** 0.5) + 1)):\n            found += 1\n    return k",
     [(1, 2), (5, 11), (10, 29)]),
    ("words_by_initial", "group words by their lowercase first letter into a dict of sorted lists",
     "def words_by_initial(words):\n    out = {}\n    for w in words:\n        out.setdefault(w[0].lower(), []).append(w)\n"
     "    return {k: sorted(v) for k, v in out.items()}",
     [(["apple", "Avocado", "banana"], {"a": ["Avocado", "apple"], "b": ["banana"]}), ([], {})]),
]


def _feature(seed: int) -> Task:
    rng = random.Random(seed)
    name, spec, ref, cases = rng.choice(FEATURES)
    module = rng.choice(["textutil", "lib", "features", "common"])
    existing = rng.choice(DISTRACTORS)
    first = existing.split("(")[0].replace("def ", "")
    prompt = (f"Add a function {name} to {module}.py that does this: {spec}. "
              f"Also add a unit test for it in test_{module}.py.")

    def setup(root: Path) -> None:
        (root / f"{module}.py").write_text(existing, encoding="utf-8")
        (root / f"test_{module}.py").write_text(
            f"import unittest\nfrom {module} import {first}\n\n\nclass T(unittest.TestCase):\n"
            f"    def test_existing(self):\n        self.assertTrue(callable({first}))\n", encoding="utf-8")

    def check(root: Path, answer: str) -> Tuple[bool, str]:
        code = (f"import json, sys\nsys.path.insert(0, '.')\nfrom {module} import {name}\n"
                f"cases = json.loads({json.dumps(json.dumps(cases))})\nbad = []\n"
                f"for arg, want in cases:\n    got = {name}(arg)\n"
                f"    if got != want and not (isinstance(got, tuple) and list(got) == want):\n"
                f"        bad.append((arg, got, want))\nprint('BAD', bad) if bad else print('OK')\n")
        for cache in root.rglob("__pycache__"):
            import shutil
            shutil.rmtree(cache, ignore_errors=True)
        proc = subprocess.run([sys.executable, "-B", "-c", code], cwd=str(root), capture_output=True, text=True,
                              timeout=60)
        if "OK" not in proc.stdout:
            return False, (proc.stdout + proc.stderr).strip()[-300:]
        if name not in (root / f"test_{module}.py").read_text(encoding="utf-8"):
            return False, f"no test for {name} was added"
        return _unittest(root)

    def solve(root: Path) -> str:
        with open(root / f"{module}.py", "a", encoding="utf-8") as h:
            h.write("\n\n" + ref + "\n")
        t = root / f"test_{module}.py"
        t.write_text(t.read_text(encoding="utf-8").replace(f"import {first}", f"import {first}, {name}")
                     + f"\n    def test_{name}(self):\n        self.assertTrue(callable({name}))\n", encoding="utf-8")
        return f"Added {name}."

    return Task(f"feature-{seed:05d}", "feature", prompt, setup, check, notes=name, solve=solve)


# --------------------------------------------------------------------------
# rename
# --------------------------------------------------------------------------
NAMES = [("calc_total", "compute_total"), ("get_user", "fetch_user"), ("load_cfg", "load_config"),
         ("mk_report", "build_report"), ("do_send", "send_message"), ("chk_auth", "check_auth"),
         ("tmp_val", "cached_value"), ("proc_items", "process_items")]


def _rename(seed: int) -> Task:
    rng = random.Random(seed)
    old, new = rng.choice(NAMES)
    pkg = rng.choice(["shop", "app", "svc", "core"])
    n_users = rng.randint(2, 4)
    files = {f"{pkg}/__init__.py": "", f"{pkg}/base.py": f"def {old}(values):\n    return sum(values) * 2\n"}
    for i in range(n_users):
        files[f"{pkg}/user_{i}.py"] = (f"from {pkg}.base import {old}\n\n\ndef step_{i}(xs):\n"
                                       f"    return {old}(xs) + {i}\n")
    files[f"test_{pkg}.py"] = (f"import unittest\nfrom {pkg}.user_0 import step_0\n\n\nclass T(unittest.TestCase):\n"
                               f"    def test_step(self):\n        self.assertEqual(step_0([1, 2]), 6)\n")
    prompt = f"Rename the function {old} to {new} everywhere in this project, and keep the tests passing."

    def setup(root: Path) -> None:
        for k, v in files.items():
            p = root / k
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(v, encoding="utf-8")

    def check(root: Path, answer: str) -> Tuple[bool, str]:
        for path in root.rglob("*.py"):
            if re.search(rf"\b{old}\b", path.read_text(encoding="utf-8")):
                return False, f"{old} still appears in {path.relative_to(root)}"
        if f"def {new}(" not in (root / pkg / "base.py").read_text(encoding="utf-8"):
            return False, f"{new} is not defined in {pkg}/base.py"
        return _unittest(root)

    def solve(root: Path) -> str:
        for path in root.rglob("*.py"):
            path.write_text(re.sub(rf"\b{old}\b", new, path.read_text(encoding="utf-8")), encoding="utf-8")
        return "Renamed."

    return Task(f"rename-{seed:05d}", "refactor", prompt, setup, check, notes=f"{old}->{new}", solve=solve)


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------
def _config(seed: int) -> Task:
    rng = random.Random(seed)
    data = {"server": {"host": "127.0.0.1", "port": rng.choice([8080, 3000, 5000]), "workers": rng.randint(1, 8)},
            "features": {"beta_search": False, "dark_mode": True, "telemetry": rng.choice([True, False])},
            "log_level": rng.choice(["info", "warning"]), "allowed_origins": ["http://localhost"]}
    port = rng.choice([9090, 8443, 7000])
    ops = rng.sample(["port", "beta", "origin", "level", "workers"], rng.randint(2, 3))
    want = json.loads(json.dumps(data))
    words = []
    if "port" in ops:
        want["server"]["port"] = port
        words.append(f"set the server port to {port}")
    if "beta" in ops:
        want["features"]["beta_search"] = True
        words.append("turn beta_search on")
    if "origin" in ops:
        want["allowed_origins"].append("https://ash.example")
        words.append("add https://ash.example to allowed_origins")
    if "level" in ops:
        want["log_level"] = "debug"
        words.append("change log_level to debug")
    if "workers" in ops:
        want["server"]["workers"] = data["server"]["workers"] * 2
        words.append("double the number of server workers")
    prompt = f"In settings.json, {', '.join(words[:-1])} and {words[-1]}. Keep everything else as it is."

    def setup(root: Path) -> None:
        (root / "settings.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def check(root: Path, answer: str) -> Tuple[bool, str]:
        try:
            got = json.loads((root / "settings.json").read_text(encoding="utf-8"))
        except ValueError as error:
            return False, f"settings.json is not valid JSON: {error}"
        return (got == want), ("exact" if got == want else f"got {json.dumps(got)[:200]}")

    def solve(root: Path) -> str:
        (root / "settings.json").write_text(json.dumps(want, indent=2) + "\n", encoding="utf-8")
        return "Done."

    return Task(f"config-{seed:05d}", "config", prompt, setup, check, notes="+".join(ops), solve=solve)


# --------------------------------------------------------------------------
# logs (long input)
# --------------------------------------------------------------------------
CAUSES = ["database connection pool exhausted", "TLS certificate expired", "disk quota exceeded",
          "out of memory in the image resizer", "DNS lookup for the payments host failed",
          "schema migration left a column missing", "rate limit from the mail provider",
          "clock skew broke token validation"]


def _logs(seed: int) -> Task:
    rng = random.Random(seed)
    k = rng.randint(2, 4)
    codes = [f"E{rng.randint(1000, 8999)}" for _ in range(k)]
    causes = rng.sample(CAUSES, k)
    n = rng.randint(4000, 12000)
    at = sorted(rng.sample(range(100, n - 100), k))
    symptom = f"E{rng.randint(9000, 9999)}"

    def setup(root: Path) -> None:
        lines = []
        for i in range(n):
            svc = rng.choice(["api", "worker", "auth", "billing", "search"])
            if i in at:
                j = at.index(i)
                lines.append(f"{i:06d} {svc} ERROR {codes[j]} {causes[j]}")
            elif rng.random() < 0.04:
                lines.append(f"{i:06d} {svc} ERROR {symptom} upstream request failed (caused by an earlier error)")
            else:
                lines.append(f"{i:06d} {svc} INFO ok id={rng.randrange(10 ** 6)}")
        (root / "service.log").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def check(root: Path, answer: str) -> Tuple[bool, str]:
        found = [c for c in codes if c in answer]
        listed_symptom = symptom in answer and not re.search(r"symptom|follow|caused by|not a root", answer, re.I)
        ok = len(found) == k and not listed_symptom
        return ok, f"found {len(found)}/{k}" + (" and listed the symptom as a cause" if listed_symptom else "")

    prompt = ("service.log is a large log. List the distinct ROOT-CAUSE error codes it contains (not follow-on "
              "symptoms), each with its cause in a few words.")
    def solve(root: Path) -> str:
        return "\n".join(f"- {c}: {why}" for c, why in zip(codes, causes))

    return Task(f"logs-{seed:05d}", "long-input", prompt, setup, check, notes=f"{n} lines", solve=solve)


# --------------------------------------------------------------------------
# lookup and aggregate (repository-wide)
# --------------------------------------------------------------------------
CONSTANTS = [("RETRY_BACKOFF_SECONDS", "the retry backoff in seconds", ["2.75", "1.5", "4.0"]),
             ("MAX_UPLOAD_MB", "the maximum upload size in megabytes", ["25", "50", "200"]),
             ("SESSION_TTL_MINUTES", "how many minutes a session lives", ["30", "90", "720"]),
             ("DEFAULT_PAGE_SIZE", "the default page size for listings", ["20", "50", "100"])]
WORDS = ["alpha", "beta", "gamma", "delta", "omega", "sigma", "kappa", "theta", "lambda", "zeta"]


def _repo(rng: random.Random, count: int) -> Dict[str, str]:
    files: Dict[str, str] = {}
    for i in range(count):
        pkg = rng.choice(["core", "net", "store", "util", "jobs"])
        body = [f'"""Module {i}."""', ""]
        for j in range(rng.randint(2, 6)):
            body.append(f"def {rng.choice(WORDS)}_{i}_{j}(x):\n    return x * {rng.randint(2, 9)}\n")
        files[f"{pkg}/{rng.choice(WORDS)}_{i}.py"] = "\n".join(body)
    for pkg in ("core", "net", "store", "util", "jobs"):
        files.setdefault(f"{pkg}/__init__.py", "")
    return files


def _lookup(seed: int) -> Task:
    rng = random.Random(seed)
    const, meaning, values = rng.choice(CONSTANTS)
    value = rng.choice(values)
    files = _repo(rng, rng.randint(40, 120))
    target = rng.choice([k for k in files if not k.endswith("__init__.py")])
    files[target] += f"\n{const} = {value}\n"

    def setup(root: Path) -> None:
        _write(root, files)

    def check(root: Path, answer: str) -> Tuple[bool, str]:
        stem = Path(target).stem
        ok = stem in answer and value in answer
        return ok, "named the file and value" if ok else f"wanted {target} and {value}"

    prompt = f"In this repository, which file defines {meaning}, and what is its value?"
    def solve(root: Path) -> str:
        return f"{target} defines {const} = {value}."

    return Task(f"lookup-{seed:05d}", "retrieval", prompt, setup, check, notes=f"{len(files)} files", solve=solve)


def _aggregate(seed: int) -> Task:
    rng = random.Random(seed)
    owners = rng.sample(["ana", "bo", "chen", "dev", "eli", "fay"], rng.randint(3, 4))
    files = _repo(rng, rng.randint(30, 60))
    counts = {o: 0 for o in owners}
    for path in list(files):
        if path.endswith("__init__.py"):
            continue
        for _ in range(rng.choice([0, 0, 1, 2])):
            o = rng.choice(owners)
            counts[o] += 1
            files[path] += f"\n# TODO({o}): revisit this\n"

    def setup(root: Path) -> None:
        _write(root, files)

    def check(root: Path, answer: str) -> Tuple[bool, str]:
        wrong = []
        segments = re.split(r"[\n;|]|,(?=\s*\D)", answer)
        for o, c in counts.items():
            nums = {int(n) for seg in segments if re.search(rf"\b{o}\b", seg, re.I)
                    for n in re.findall(r"\b\d+\b", seg)}
            if c not in nums:
                wrong.append(f"{o}={c}")
        return (not wrong), ("all counts right" if not wrong else "wrong or missing: " + ", ".join(wrong))

    prompt = "Count the TODO comments in this repository per owner (the name in TODO(name)). Give each owner and their count."
    def solve(root: Path) -> str:
        return "\n".join(f"- {o}: {c}" for o, c in counts.items())

    return Task(f"aggregate-{seed:05d}", "aggregate", prompt, setup, check, notes=json.dumps(counts), solve=solve)


FAMILIES: Dict[str, Callable[[int], Task]] = {
    "bugfix": _bugfix, "feature": _feature, "rename": _rename, "config": _config,
    "logs": _logs, "lookup": _lookup, "aggregate": _aggregate,
}
# how often each family appears in a collection: the everyday edits most
WEIGHTS = {"bugfix": 4, "feature": 4, "rename": 2, "config": 2, "logs": 1, "lookup": 2, "aggregate": 1}


def generate(count: int, seed: int = 0, families: List[str] = None) -> List[Task]:
    names = families or list(FAMILIES)
    unknown = [f for f in names if f not in FAMILIES]
    if unknown:
        raise SystemExit(f"unknown famil{'ies' if len(unknown) > 1 else 'y'}: {', '.join(unknown)}; "
                         f"known: {', '.join(FAMILIES)}")
    rng = random.Random(seed)
    pool = [f for f in names for _ in range(WEIGHTS.get(f, 1))]
    tasks = []
    for i in range(count):
        family = pool[i % len(pool)] if i < len(pool) else rng.choice(pool)
        tasks.append(FAMILIES[family](seed * 100000 + i))
    return tasks
