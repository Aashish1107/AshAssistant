"""Review what changed: leaks, overhead, duplicates, guidelines and project style, only when it matters.

Rule order (decided with you): correct → no leaks → minimum overhead → no duplicate code →
C++ Core Guidelines → the project's own naming. Exceptions are fine. At most a few suggestions
are shown per check, only on code you changed, and ones you dismiss are not repeated.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from . import tools
from .fixes import CPP_EXT, HDR_EXT, Context, verify
from .model import RULES, Edit, Fix, Report, Suggestion

DEFAULTS: Dict[str, Any] = {
    "review": "auto",             # auto: after a build that passed; ask; off
    "max_suggestions": 3,
    "min_confidence": 0.6,
    "offer_installs": True,
    "naming": "project",          # match each project; Google for new projects
    "exceptions": True,
    "tools": {"clang-tidy": True, "cppcheck": True, "valgrind": True, "drmemory": True},
    "duplicates": {"min_tokens": 50, "min_lines": 6},
}


def load_settings(root: Path, user: Optional[Dict[str, Any]] = None, language: str = "cpp") -> Dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULTS))
    for source in (user or {}), _rules_layer(root, language), _read(root / ".ash" / "check.json"):
        for k, v in source.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


def _rules_layer(root: Path, language: str = "cpp") -> Dict[str, Any]:
    """What the language's rules file header sets: the rule order and how many suggestions."""
    try:
        from ..config import ash_home
        from ..rules import load
        rs = load(language, root, ash_home())
    except Exception:
        return {}
    if rs is None:
        return {}
    layer: Dict[str, Any] = {"rules_file": str(rs.path)}
    if rs.header.get("max_suggestions"):
        layer["max_suggestions"] = rs.setting("max_suggestions", 3)
    order = [r for r in rs.priority if r in RULES]
    if order:
        layer["priority"] = order + [r for r in RULES if r not in order]
    return layer


def _read(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


# --------------------------------------------------------------------------
# what changed
# --------------------------------------------------------------------------

def _state_path(root: Path) -> Path:
    return root / ".ash" / "check" / "state.json"


def load_state(root: Path) -> Dict[str, Any]:
    return _read(_state_path(root))


def save_state(root: Path, state: Dict[str, Any]) -> None:
    p = _state_path(root)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        ignore = p.parent / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n", encoding="utf-8")
        p.write_text(json.dumps(state, indent=1), encoding="utf-8")
    except OSError:
        pass


def changed_lines(ctx: Context, exts: Tuple[str, ...] = CPP_EXT + HDR_EXT) -> Optional[Dict[str, Set[int]]]:
    """Changed source lines per file (relative paths). None: no way to tell (no git, no earlier check)."""
    root = ctx.root
    if (root / ".git").exists():
        changes: Dict[str, Set[int]] = defaultdict(set)
        try:
            diff = subprocess.run(["git", "diff", "-U0", "HEAD", "--"], cwd=str(root), capture_output=True,
                                  text=True, timeout=30)
            if diff.returncode != 0:     # no commit yet: everything is new
                diff = subprocess.run(["git", "diff", "-U0", "--cached", "--"], cwd=str(root), capture_output=True,
                                      text=True, timeout=30)
            current = None
            for line in diff.stdout.splitlines():
                if line.startswith("+++ "):
                    name = line[4:].strip()
                    current = name[2:] if name.startswith("b/") else None
                    if current and not current.endswith(exts):
                        current = None
                elif line.startswith("@@") and current:
                    m = re.search(r"\+(\d+)(?:,(\d+))?", line)
                    if m:
                        start, count = int(m.group(1)), int(m.group(2) or 1)
                        changes[current].update(range(start, start + max(count, 1)))
            untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=str(root),
                                       capture_output=True, text=True, timeout=30).stdout.splitlines()
            for name in untracked:
                if name.endswith(exts):
                    n = len(ctx.lines(root / name)) or 1
                    changes[name].update(range(1, n + 1))
        except (OSError, subprocess.TimeoutExpired):
            return None
        return dict(changes)
    state = load_state(root)
    key = "hashes" if exts == CPP_EXT + HDR_EXT else "hashes" + "".join(exts)
    old = state.get(key)
    new: Dict[str, str] = {}
    for p in ctx.project_files():
        if p.suffix in exts:
            text = ctx.text(p) or ""
            new[ctx.rel(p)] = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
    state[key] = new
    save_state(root, state)
    if old is None:
        return None
    changes = {}
    for name, h in new.items():
        if old.get(name) != h:
            n = len(ctx.lines(root / name)) or 1
            changes[name] = set(range(1, n + 1))
    return changes


# --------------------------------------------------------------------------
# duplicate code
# --------------------------------------------------------------------------

KEYWORDS = set("""alignas alignof and asm auto bool break case catch char char8_t char16_t char32_t class concept
const consteval constexpr constinit const_cast continue co_await co_return co_yield decltype default delete do
double dynamic_cast else enum explicit export extern false float for friend goto if inline int long mutable
namespace new noexcept not nullptr operator or private protected public register reinterpret_cast requires
return short signed sizeof static static_assert static_cast struct switch template this thread_local throw true
try typedef typeid typename union unsigned using virtual void volatile wchar_t while override final std""".split())
TOKEN = re.compile(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|^[ \t]*#[^\n]*|"
                   r"[A-Za-z_]\w*|\d[\w.']*|::|->|<<=?|>>=?|&&|\|\||[-+*/%&|^!=<>]=?|\S", re.S | re.M)


def tokenize(text: str) -> List[Tuple[str, str, int]]:
    """(normalized, raw, line) tokens; names become I, numbers N, strings S; comments and #lines dropped."""
    out: List[Tuple[str, str, int]] = []
    line = 1
    pos = 0
    for m in TOKEN.finditer(text):
        line += text.count("\n", pos, m.start())
        pos = m.start()
        tok = m.group(0)
        if tok.startswith(("//", "/*")) or tok.lstrip().startswith("#"):
            continue
        if tok[0] in "\"'":
            norm = "S"
        elif tok[0].isdigit():
            norm = "N"
        elif tok[0].isalpha() or tok[0] == "_":
            norm = tok if tok in KEYWORDS else "I"
        else:
            norm = tok
        out.append((norm, tok, line))
    return out


@dataclass
class Clone:
    file_a: str
    start_a: int
    end_a: int
    file_b: str
    start_b: int
    end_b: int
    tokens: int


def find_clones(texts: Dict[str, str], focus: Optional[Dict[str, Set[int]]] = None, min_tokens: int = 50,
                min_lines: int = 6, limit: int = 8) -> List[Clone]:
    seqs = {name: tokenize(t) for name, t in texts.items()}
    total = sum(len(s) for s in seqs.values())
    if total > 400_000:
        return []
    index: Dict[int, List[Tuple[str, int]]] = defaultdict(list)
    for name, toks in seqs.items():
        norms = [t[0] for t in toks]
        for i in range(0, max(0, len(norms) - min_tokens + 1)):
            index[hash(tuple(norms[i:i + min_tokens]))].append((name, i))
    covered: Dict[Tuple[str, str, int], int] = {}
    clones: List[Clone] = []
    for bucket in index.values():
        if len(bucket) < 2 or len(bucket) > 12:
            continue
        for x in range(len(bucket)):
            for y in range(x + 1, len(bucket)):
                (fa, ia), (fb, ib) = bucket[x], bucket[y]
                if fa == fb and abs(ia - ib) < min_tokens:
                    continue
                diag = (fa, fb, ib - ia)
                if covered.get(diag, -1) >= ia:
                    continue
                A, B = seqs[fa], seqs[fb]
                n = 0
                while ia + n < len(A) and ib + n < len(B) and A[ia + n][0] == B[ib + n][0] and \
                        (fa != fb or ia + n < ib):
                    n += 1
                covered[diag] = ia + n
                if n < min_tokens:
                    continue
                la, lb = (A[ia][2], A[ia + n - 1][2]), (B[ib][2], B[ib + n - 1][2])
                if la[1] - la[0] + 1 < min_lines:
                    continue
                if len({t[1] for t in A[ia:ia + n]}) < 15:
                    continue
                clones.append(Clone(fa, la[0], la[1], fb, lb[0], lb[1], n))
    if focus is not None:
        def touches(f: str, a: int, b: int) -> bool:
            return bool(focus.get(f)) and any(a <= l <= b for l in focus[f])
        clones = [c for c in clones if touches(c.file_a, c.start_a, c.end_a) or touches(c.file_b, c.start_b, c.end_b)]
    clones.sort(key=lambda c: -c.tokens)
    return clones[:limit]


# --------------------------------------------------------------------------
# naming: learn the project's convention
# --------------------------------------------------------------------------

STYLE_PATTERNS = [
    ("kCamel", re.compile(r"^k[A-Z][A-Za-z0-9]*$")),
    ("UPPER_CASE", re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$")),
    ("snake_case", re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")),
    ("camelBack", re.compile(r"^[a-z][a-z0-9]*(?:[A-Z][a-z0-9]*)+$")),
    ("CamelCase", re.compile(r"^[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)*$")),
]
GOOGLE = {"type": "CamelCase", "function": "CamelCase", "variable": "snake_case", "member": "snake_case",
          "constant": "kCamel", "member_marker": "trailing_"}
SKIP_NAMES = {"main", "begin", "end", "size", "empty", "data", "clear", "swap", "push_back", "emplace_back",
              "at", "front", "back", "find", "insert", "erase", "get", "reset", "operator", "hash", "what",
              "cbegin", "cend", "rbegin", "rend", "value", "first", "second", "i", "j", "k", "n", "x", "y"}
DECL_PATTERNS = [
    ("type", re.compile(r"\b(?:class|struct|union|enum(?:\s+class)?)\s+(?:\[\[[^\]]*\]\]\s*)?([A-Za-z_]\w*)\s*"
                        r"(?:final\s*)?[:{]")),
    ("function", re.compile(r"^[ \t]*(?:template\s*<[^>]*>\s*)?(?:(?:static|inline|virtual|constexpr|explicit|"
                            r"friend|extern|\[\[nodiscard\]\])\s+)*[\w:<>,*&~ \t]+?[\s*&]+(?:\w+::)?"
                            r"([A-Za-z_]\w*)\s*\([^;{}()]*\)\s*(?:const\s*)?(?:noexcept\s*)?(?:override\s*|final\s*)*"
                            r"(?:\{|;|$)", re.M)),
    ("constant", re.compile(r"\b(?:const|constexpr)\s+(?:static\s+)?[\w:<>]+\s+([A-Za-z_]\w*)\s*(?:=|\{)")),
    ("variable", re.compile(r"(?:^|[;{(,]\s*)(?:const\s+)?(?:unsigned\s+)?(?:int|long|short|double|float|bool|char|"
                            r"auto|size_t|std::size_t|std::string|std::vector<[^;>]*>|std::map<[^;]*?>|"
                            r"std::unordered_map<[^;]*?>)\s*[&*]?\s+([A-Za-z_]\w*)\s*(?=[=;{),])", re.M)),
]
CONTROL = {"if", "for", "while", "switch", "return", "sizeof", "catch", "decltype", "alignof", "static_assert"}


def style_of(name: str) -> str:
    for style, pat in STYLE_PATTERNS:
        if pat.match(name):
            return style
    return ""      # one lowercase word, or something unusual: says nothing about the convention


def _strip_code(text: str) -> str:
    return re.sub(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"", lambda m: " " * len(m.group(0))
                  if "\n" not in m.group(0) else re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)


def declarations(text: str) -> List[Tuple[str, str, int]]:
    """(category, name, line) for the declarations naming cares about."""
    code = _strip_code(text)
    types = set(m.group(1) for m in DECL_PATTERNS[0][1].finditer(code))
    out: List[Tuple[str, str, int]] = []
    for cat, pat in DECL_PATTERNS:
        for m in pat.finditer(code):
            name = m.group(1)
            if name in CONTROL or name in KEYWORDS or name in SKIP_NAMES or name.startswith("operator"):
                continue
            if cat == "function" and (name in types or name.startswith("~")):
                continue
            line = code.count("\n", 0, m.start(1)) + 1
            if cat == "variable" and (name.endswith("_") or name.startswith("m_")):
                cat = "member"
            out.append((cat, name, line))
    # class data members: `Type name_;` / `m_name`
    for m in re.finditer(r"^[ \t]+[\w:<>,*& ]+?\s+((?:m_)?[A-Za-z]\w*_?)\s*(?:=[^;]*)?;", code, re.M):
        name = m.group(1)
        if name.endswith("_") or name.startswith("m_"):
            out.append(("member", name, code.count("\n", 0, m.start(1)) + 1))
    return out


def infer_convention(texts: Iterable[str]) -> Dict[str, Any]:
    counts: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    examples: Dict[Tuple[str, str], str] = {}
    markers: Dict[str, int] = defaultdict(int)
    for text in texts:
        for cat, name, _ in declarations(text):
            if cat == "member":
                markers["trailing_" if name.endswith("_") else "m_" if name.startswith("m_") else "none"] += 1
                name = name[2:] if name.startswith("m_") else name.rstrip("_")
            st = style_of(name)
            if st:
                counts[cat][st] += 1
                examples.setdefault((cat, st), name)
    conv: Dict[str, Any] = {"source": {}}
    for cat in ("type", "function", "variable", "member", "constant"):
        total = sum(counts[cat].values())
        best = max(counts[cat].items(), key=lambda kv: kv[1], default=(None, 0))
        if total >= 4 and best[1] / total >= 0.7:
            conv[cat] = best[0]
            conv["source"][cat] = "project"
            conv.setdefault("examples", {})[cat] = examples.get((cat, best[0]), "")
        else:
            conv[cat] = GOOGLE[cat]
            conv["source"][cat] = "google"
    if sum(markers.values()) >= 3:
        conv["member_marker"] = max(markers.items(), key=lambda kv: kv[1])[0]
    else:
        conv["member_marker"] = GOOGLE["member_marker"]
    return conv


def convert(name: str, style: str) -> str:
    words = re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|\d+|[A-Z]+", name.strip("_"))
    if name.startswith("k") and len(name) > 1 and name[1].isupper():
        words = words[1:] if words and words[0] == "k" else words
    words = [w.lower() for w in words if w]
    if not words:
        return name
    if style == "snake_case":
        return "_".join(words)
    if style == "camelBack":
        return words[0] + "".join(w.capitalize() for w in words[1:])
    if style == "CamelCase":
        return "".join(w.capitalize() for w in words)
    if style == "UPPER_CASE":
        return "_".join(w.upper() for w in words)
    if style == "kCamel":
        return "k" + "".join(w.capitalize() for w in words)
    return name


def describe_convention(conv: Dict[str, Any]) -> str:
    parts = []
    for cat in ("type", "function", "variable", "member", "constant"):
        src = conv["source"].get(cat)
        ex = conv.get("examples", {}).get(cat)
        parts.append(f"{cat}s {conv[cat]}" + (f" (like {ex})" if ex else "") + ("" if src == "project" else " [Google]"))
    marker = conv.get("member_marker")
    parts.append(f"members marked {'with a trailing _' if marker == 'trailing_' else 'm_' if marker == 'm_' else 'without a marker'}")
    return "; ".join(parts)


def naming_findings(ctx: Context, conv: Dict[str, Any], focus: Dict[str, Set[int]]) -> List[Suggestion]:
    out: List[Suggestion] = []
    all_text = {ctx.rel(p): (ctx.text(p) or "") for p in ctx.project_files() if p.suffix in CPP_EXT + HDR_EXT}
    for rel, lines in focus.items():
        text = all_text.get(rel)
        if text is None:
            continue
        for cat, name, line in declarations(text):
            if line not in lines:
                continue
            raw = name
            if cat == "member":
                name = name[2:] if name.startswith("m_") else name.rstrip("_")
            st = style_of(name)
            want = conv.get(cat)
            if not st or not want or st == want:
                continue
            new = convert(name, want)
            if cat == "member":
                marker = conv.get("member_marker")
                new = ("m_" + new) if marker == "m_" else (new + "_") if marker == "trailing_" else new
            if new == raw:
                continue
            where = "this project's" if conv["source"].get(cat) == "project" else "Google's"
            ex = conv.get("examples", {}).get(cat)
            s = Suggestion("naming", f"rename `{raw}` to `{new}`", rel, line,
                           why=f"{where} {cat} names are {want}" + (f" (like `{ex}`)" if ex else "") + ".",
                           source="ash", check=f"naming-{cat}", confidence=0.7)
            uses_elsewhere = sum(len(re.findall(rf"\b{re.escape(raw)}\b", t)) for f, t in all_text.items() if f != rel)
            if not uses_elsewhere:
                edits = []
                for i, row in enumerate(text.split("\n"), 1):
                    for m in re.finditer(rf"\b{re.escape(raw)}\b", row):
                        edits.append(Edit(rel, raw, new, i, m.start() + 1))
                if edits and len(edits) <= 40:
                    s.fix = Fix(f"rename `{raw}` to `{new}` ({len(edits)} place{'s' if len(edits) != 1 else ''})",
                                edits)
            out.append(s)
    return out


# --------------------------------------------------------------------------
# quick checks of our own (clang-tidy covers more when it is installed)
# --------------------------------------------------------------------------

CHEAP_ELEMENT = r"(?:int|long|short|char|bool|float|double|size_t|std::size_t|unsigned|uint\d+_t|int\d+_t)"
HEAVY_PARAM = re.compile(r"^\s*(?:std::)?(string|vector\s*<.*>|map\s*<.*>|set\s*<.*>|unordered_map\s*<.*>|"
                         r"unordered_set\s*<.*>|function\s*<.*>|list\s*<.*>|deque\s*<.*>)\s+(\w+)\s*$")


def _loop_depths(lines: List[str]) -> List[int]:
    """How many loops enclose each line (by braces)."""
    depth_stack: List[bool] = []
    out: List[int] = []
    pending_loop = False
    for row in lines:
        code = re.sub(r"//.*", "", row)
        out.append(sum(depth_stack) + (1 if pending_loop else 0))
        if re.search(r"\b(?:for|while)\s*\(", code) or re.match(r"\s*do\b", code):
            pending_loop = True
        for ch in code:
            if ch == "{":
                depth_stack.append(pending_loop)
                pending_loop = False
            elif ch == "}" and depth_stack:
                depth_stack.pop()
        if pending_loop and code.rstrip().endswith(";") and not re.search(r"\b(?:for|while)\s*\([^)]*$", code):
            pending_loop = False
    return out


def heuristic_findings(ctx: Context, focus: Dict[str, Set[int]]) -> List[Suggestion]:
    out: List[Suggestion] = []
    for rel, changed in focus.items():
        path = ctx.resolve(rel)
        lines = ctx.lines(path)
        if not lines:
            continue
        is_header = rel.endswith(HDR_EXT)
        loops = _loop_depths(lines)
        text = "\n".join(lines)
        for n in sorted(changed):
            if not 0 < n <= len(lines):
                continue
            row = lines[n - 1]
            code = _strip_code(row)
            if re.search(r"(?<![\w.>])new\s+[\w:<>]+\s*(?:\[|\(|\{|;)", code) and "make_unique" not in code:
                out.append(Suggestion("leaks", "let a smart pointer or container own this `new`", rel, n,
                                      why="a raw new needs a delete on every path (including exceptions); one "
                                          "missed path leaks (Core Guidelines R.11)",
                                      gain="no leak possible: the memory is freed when the owner goes out of scope",
                                      source="ash", check="raw-new", confidence=0.75))
            if re.search(r"\b(?:malloc|calloc|realloc)\s*\(|\bfree\s*\(", code) and rel.endswith(CPP_EXT + HDR_EXT):
                out.append(Suggestion("leaks", "replace malloc/free with a container or smart pointer", rel, n,
                                      why="malloc/free do not run constructors or destructors and are easy to leak "
                                          "(Core Guidelines R.10)", source="ash", check="malloc", confidence=0.7))
            m = re.search(r"for\s*\(\s*(auto|std::string|[A-Z]\w*(?:<[^()]*>)?)\s+(\w+)\s*:\s*([\w.>-]+)\s*\)", code)
            if m:
                container = m.group(3).split(".")[-1].split(">")[-1]
                decl = re.search(rf"([\w:<>, ]+?)\s+{re.escape(container)}\s*[;={{(]", text)
                cheap = decl and re.search(rf"<\s*{CHEAP_ELEMENT}\s*>|\b{CHEAP_ELEMENT}\s*\[", decl.group(1) + " ")
                if not cheap:
                    old = m.group(0)
                    new = old.replace(f"{m.group(1)} {m.group(2)}", f"const {m.group(1)}& {m.group(2)}", 1)
                    s = Suggestion("overhead", f"loop over `{container}` by reference", rel, n,
                                   why=f"`{m.group(1)} {m.group(2)}` copies every element of `{container}`",
                                   gain="no copy per iteration", source="ash", check="range-copy", confidence=0.7)
                    s.fix = Fix(f"use `const {m.group(1)}& {m.group(2)}`", [Edit(rel, old, new, n)])
                    out.append(s)
            sig = re.search(r"\b(\w+)\s*\(([^()]*)\)\s*(?:const\s*)?\{", code)
            if sig and sig.group(1) not in CONTROL:
                for param in sig.group(2).split(","):
                    pm = HEAVY_PARAM.match(param)
                    if not pm:
                        continue
                    body_end = min(len(lines), n + 80)
                    body = "\n".join(lines[n - 1:body_end])
                    if re.search(rf"std::move\(\s*{pm.group(2)}\s*\)", body):
                        continue
                    old = param.strip()
                    new = f"const {old.rsplit(' ', 1)[0].strip()}& {pm.group(2)}"
                    s = Suggestion("overhead", f"pass `{pm.group(2)}` by const reference", rel, n,
                                   why=f"`{old}` copies the whole {pm.group(1).split('<')[0].strip()} on every call",
                                   gain="no copy (or allocation) per call", source="ash", check="by-value-param",
                                   confidence=0.7)
                    s.fix = Fix(f"take `{new}`", [Edit(rel, old, new, n)])
                    out.append(s)
            if "std::endl" in code and loops[n - 1] > 0:
                s = Suggestion("overhead", "use '\\n' instead of std::endl inside the loop", rel, n,
                               why="std::endl flushes the stream every time, which is slow when repeated",
                               gain="one flush at the end instead of one per line", source="ash", check="endl-loop",
                               confidence=0.65)
                s.fix = Fix("replace std::endl with '\\n'", [Edit(rel, "std::endl", "'\\n'", n)])
                out.append(s)
            pb = re.search(r"\b(\w+)\s*\.\s*push_back\s*\(", code)
            if pb and loops[n - 1] > 0:
                vec = pb.group(1)
                head = next((lines[k] for k in range(n - 2, max(-1, n - 6), -1)
                             if re.search(r"\bfor\s*\(", lines[k])), "")
                bound = re.search(r"<\s*([\w.]+(?:\(\))?)\s*;", head) or re.search(r":\s*(\w+)\s*\)", head)
                if head and bound and not re.search(rf"\b{re.escape(vec)}\s*\.\s*reserve\s*\(", text) and \
                        re.search(rf"std::vector<[^;]*>\s+{re.escape(vec)}\b", text):
                    size = bound.group(1)
                    if re.fullmatch(r"\w+", size) and ":" in head:
                        size = f"{size}.size()"
                    k = next(k for k in range(n - 2, max(-1, n - 6), -1) if re.search(r"\bfor\s*\(", lines[k]))
                    indent = re.match(r"\s*", lines[k]).group(0)
                    s = Suggestion("overhead", f"reserve `{vec}` before the loop", rel, n,
                                   why=f"`{vec}` grows one element at a time, reallocating and copying as it goes",
                                   gain="one allocation instead of about log2(n)", source="ash", check="reserve",
                                   confidence=0.65)
                    s.fix = Fix(f"add `{vec}.reserve({size});` before the loop",
                                [Edit(rel, "", f"{indent}{vec}.reserve({size});\n", k + 1)])
                    out.append(s)
            if is_header and re.match(r"\s*using\s+namespace\s+\w+", code):
                out.append(Suggestion("guidelines", "remove `using namespace` from the header", rel, n,
                                      why="it leaks into every file that includes this header (Core Guidelines SF.7)",
                                      source="ash", check="using-namespace-header", confidence=0.8))
    return out


# --------------------------------------------------------------------------
# putting it together
# --------------------------------------------------------------------------

def _includer(ctx: Context, header: Path) -> Optional[Path]:
    for p in ctx.project_files():
        if p.suffix in CPP_EXT and re.search(rf'#include\s+"[^"]*{re.escape(header.name)}"', ctx.text(p) or ""):
            return p
    return None


def verify_suggestion(s: Suggestion, ctx: Context) -> None:
    if not s.fix:
        return
    path = ctx.resolve(s.file) if s.file else None
    tu = path if path is not None and path.suffix in CPP_EXT else (_includer(ctx, path) if path else None)
    verify(s.fix, tu, ctx)
    if s.fix.verified is False:
        s.fix = None
        s.confidence -= 0.25


def run_review(report: Report, ctx: Context, settings: Dict[str, Any], client: Any = None, all_findings: bool = False,
               explicit: bool = False, ask: Optional[Callable[[str], bool]] = None,
               out: Optional[Callable[[str], None]] = None) -> Report:
    if report.language == "csharp":
        from . import cs_review
        return cs_review.run(report, ctx, settings, client=client, all_findings=all_findings, explicit=explicit,
                             out=out)
    out = out or (lambda *_: None)
    focus = changed_lines(ctx)
    if focus is None:
        if not explicit:
            report.notes.append("review: no earlier state to compare with; next build reviews what you change "
                                "(or run ashcode check --review --all now)")
            return report
        focus = {ctx.rel(p): set(range(1, len(ctx.lines(p)) + 1)) for p in ctx.project_files()
                 if p.suffix in CPP_EXT + HDR_EXT}
    if all_findings:
        focus = {ctx.rel(p): set(range(1, len(ctx.lines(p)) + 1)) for p in ctx.project_files()
                 if p.suffix in CPP_EXT + HDR_EXT}
    focus = {f: l for f, l in focus.items() if l and ctx.resolve(f) is not None}
    if not focus:
        report.notes.append("review: no C++ changes since the last check")
        return report
    files = [ctx.resolve(f) for f in focus]
    files = [f for f in files if f is not None][:12]
    found: List[Suggestion] = []
    want = settings.get("tools", {})
    if settings.get("offer_installs", True) and ask is not None:
        for tool in ("clang-tidy", "cppcheck"):
            if want.get(tool, True):
                tools.offer_install(tool, ask, out)
    ctx.compile_db()
    build_dir = ctx.db_path.parent if getattr(ctx, "db_path", None) else None
    sources = [f for f in files if f.suffix in CPP_EXT]
    if want.get("clang-tidy", True) and tools.find("clang-tidy") and sources:
        found += tools.run_clang_tidy(sources, build_dir, ctx.root)
    elif not tools.find("clang-tidy"):
        report.notes.append("clang-tidy is not installed: leaks, overhead and guideline checks are limited "
                            "(ashcode check --doctor installs it)")
    if want.get("cppcheck", True) and tools.find("cppcheck"):
        includes = sorted({i for e in ctx.compile_db() for i in re.findall(r"-I\s*(\S+)", e.get("command", "") or
                                                                           " ".join(e.get("arguments", [])))})
        found += tools.run_cppcheck(files, includes, ctx.root)
    found += heuristic_findings(ctx, focus)
    texts = {ctx.rel(p): ctx.text(p) or "" for p in ctx.project_files() if p.suffix in CPP_EXT + HDR_EXT}
    dcfg = settings.get("duplicates", {})
    for c in find_clones(texts, focus, int(dcfg.get("min_tokens", 50)), int(dcfg.get("min_lines", 6))):
        same = c.file_a == c.file_b
        found.append(Suggestion("duplicates", f"lines {c.start_b}–{c.end_b} repeat lines {c.start_a}–{c.end_a}"
                                + ("" if same else f" of {c.file_a}"), c.file_b, c.start_b,
                                why=f"{c.end_b - c.start_b + 1} lines of the same logic in two places: a fix in one "
                                    "copy is easy to miss in the other",
                                gain="one copy to maintain and test", source="ash", check="duplicate",
                                confidence=0.8))
    conv = infer_convention(texts.values())
    report_conv = describe_convention(conv)
    found += naming_findings(ctx, conv, focus)
    if client is not None:
        try:
            from .ai import model_review
            intent, extra = model_review(client, ctx, report, focus, found, report_conv, settings)
            report.intent = intent
            found = extra + found
        except Exception as error:   # the model is optional
            report.notes.append(f"review: the model did not answer ({type(error).__name__})")
    return finish(report, ctx, settings, found, focus, all_findings, report_conv,
                  verify_one=lambda s: verify_suggestion(s, ctx))


def finish(report: Report, ctx: Context, settings: Dict[str, Any], found: List[Suggestion],
           focus: Dict[str, Set[int]], all_findings: bool, convention: str,
           verify_one: Callable[[Suggestion], None]) -> Report:
    """Every language's last step: one finding per place and rule, ignored ones out, the rule order,
    fixes checked, and only what clears the bar (at most max_suggestions)."""
    # the same place and rule once; what was already reported as a warning is not repeated
    shown = {(d.where[0], d.where[1]) for d in report.diagnostics}
    state = load_state(ctx.root)
    ignored = set(state.get("ignored", []))
    best: Dict[Tuple[str, int, str], Suggestion] = {}
    for s in found:
        if (s.file, s.line) in shown and s.source != "model":
            continue
        line_text = ctx.lines(ctx.resolve(s.file))[s.line - 1] if s.file and ctx.resolve(s.file) and \
            0 < s.line <= len(ctx.lines(ctx.resolve(s.file))) else ""
        s.id = s.fingerprint(line_text)
        if s.id in ignored:
            continue
        if not all_findings and s.file in focus and s.line and not any(abs(s.line - l) <= 2 for l in focus[s.file]):
            continue
        key = (s.file, s.line, s.rule)
        if key not in best or (s.fix and not best[key].fix) or s.confidence > best[key].confidence:
            best[key] = s
    # the model and Ash's own checks often see the same problem a line or two apart: keep the one with an edit
    with_edit = [s for s in best.values() if s.source == "model" and s.fix]
    for key, s in list(best.items()):
        if s.source != "model" and not s.fix and any(m.rule == s.rule and m.file == s.file and
                                                     abs(m.line - s.line) <= 3 for m in with_edit):
            del best[key]
    order = list(settings.get("priority") or RULES)
    ranked = sorted(best.values(), key=lambda s: (order.index(s.rule) if s.rule in order else 99, -s.confidence))
    threshold = float(settings.get("min_confidence", 0.6))
    for s in ranked[: 8 if not all_findings else 40]:
        if s.confidence >= threshold or all_findings:
            verify_one(s)
    keep = [s for s in ranked if s.confidence >= threshold or all_findings]
    limit = 100 if all_findings else int(settings.get("max_suggestions", 3))
    report.suggestions = keep[:limit]
    report.hidden_suggestions = max(0, len(keep) - limit) + (len(ranked) - len(keep))
    report.convention = convention
    return report


def ignore(root: Path, fingerprint: str) -> None:
    state = load_state(root)
    ignored = set(state.get("ignored", []))
    ignored.add(fingerprint)
    state["ignored"] = sorted(ignored)
    save_state(root, state)
