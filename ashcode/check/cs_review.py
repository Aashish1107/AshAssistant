"""Reviewing changed C# code: the .NET analyzers, Ash's own checks, duplicates, the project's naming,
and the model (with csharp.md), in the rule order of the rules files. Fixes are built before they show."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from . import dotnet
from .cs_fixes import KEYWORDS, METHOD_HEAD, _strip
from .model import Diagnostic, Edit, Fix, Report, Suggestion
from .review import convert, find_clones, style_of

CS_EXT = (".cs",)

# .NET analyzer ids -> (rule, confidence). Unknown analyzers count as guidelines at 0.5.
ANALYZERS: Dict[str, Tuple[str, float]] = {
    **{c: ("correct", 0.7) for c in ("CA1304", "CA1305", "CA1307", "CA1309", "CA1310", "CA1311", "CA2016",
                                     "CA1806", "CA2011", "CA2013", "CA2017", "CA2018", "CA2019", "CA2021")},
    "CA2200": ("correct", 0.85), "CA2012": ("correct", 0.8), "CA2014": ("correct", 0.8), "CA1062": ("correct", 0.55),
    **{c: ("leaks", 0.8) for c in ("CA2000", "CA2213", "CA1001", "CA2215")},
    "CA1816": ("leaks", 0.55), "CA1063": ("leaks", 0.55),
    **{c: ("overhead", 0.75) for c in ("CA1854", "CA1829", "CA1827", "CA1860", "CA1869", "CA1862", "CA1864",
                                       "CA1868", "CA1870")},
    **{c: ("overhead", 0.6) for c in ("CA1826", "CA1834", "CA1845", "CA1846", "CA1847", "CA1858", "CA1865",
                                      "CA1866", "CA1867", "CA1850", "CA1859", "CA1861", "CA1825", "CA1841")},
    "CA1822": ("overhead", 0.35),
    **{c: ("guidelines", 0.75) for c in ("CA1051", "CA1507", "CA2201")},
    **{c: ("guidelines", 0.5) for c in ("CA1031", "CA1050", "CA1052", "CA1069", "CA1018", "CA1041", "CA1510",
                                        "CA1511", "CA1512", "CA1513", "CA1716", "CA1805", "CA1848")},
    "CA2007": ("guidelines", 0.4),
    **{c: ("naming", 0.7) for c in ("CA1707", "CA1708", "CA1710", "CA1711", "CA1712", "CA1715", "CA1720",
                                    "CA1725", "IDE1006")},
}
GAIN = {"correct": "the code does what it says in every case", "leaks": "the resource is released on every path",
        "overhead": "less work or fewer allocations at run time", "guidelines": "follows the .NET design guidelines",
        "naming": "consistent names across the project"}


def analyzer_findings(diags: Iterable[Diagnostic], ctx, focus: Dict[str, Set[int]], all_findings: bool) -> List[Suggestion]:
    out: List[Suggestion] = []
    for d in diags:
        path = ctx.resolve(d.file) if d.file else None
        if path is None:
            continue
        rel = ctx.rel(path)
        lines = focus.get(rel)
        if not all_findings and (not lines or not any(abs(d.line - l) <= 2 for l in lines)):
            continue
        rule, conf = ANALYZERS.get(d.flag, ("guidelines" if d.flag.startswith(("CA", "IDE")) else "correct", 0.5))
        title = re.sub(r"'([^']+)'", r"`\1`", d.message)
        title = (title[:87] + "…") if len(title) > 88 else title
        out.append(Suggestion(rule, title, rel, d.line, why=f"the .NET analyzers flag this ({d.flag})",
                              gain=GAIN.get(rule, ""), confidence=conf, source="analyzer", check=d.flag))
    return out


# --------------------------------------------------------------------------
# Ash's own checks on changed lines
# --------------------------------------------------------------------------

LOOP = re.compile(r"\b(?:for|foreach|while)\s*\(|^\s*do\b")
DISPOSABLE = ("StreamReader", "StreamWriter", "FileStream", "BinaryReader", "BinaryWriter", "SqlConnection",
              "SqlCommand", "NpgsqlConnection", "MySqlConnection", "SqliteConnection", "HttpResponseMessage",
              "Process", "CancellationTokenSource", "MemoryStream", "GZipStream", "ZipArchive", "Timer",
              "SemaphoreSlim", "StringReader", "StringWriter", "XmlReader", "XmlWriter")
MONEY = re.compile(r"\b(?:double|float)\s+(\w*(?:[Pp]rice|[Aa]mount|[Tt]otal|[Cc]ost|[Bb]alance|[Ss]alary|[Tt]ax|"
                   r"[Dd]iscount|[Ff]ee)\w*)\b")


def loop_depths(lines: List[str]) -> List[int]:
    stack: List[bool] = []
    out: List[int] = []
    pending = False
    for row in lines:
        code = _strip(row)
        out.append(sum(stack) + (1 if pending else 0))
        if LOOP.search(code):
            pending = True
        for ch in code:
            if ch == "{":
                stack.append(pending)
                pending = False
            elif ch == "}" and stack:
                stack.pop()
        if pending and code.rstrip().endswith(";") and not LOOP.search(code.split(";")[0] + ";"):
            pending = False
    return out


def _declared(text: str, name: str) -> str:
    """The declared type of `name` in this file ('' when unknown)."""
    m = re.search(rf"(?:^|[\s(,])([\w<>\[\],.?]+)\s+{re.escape(name)}\s*(?:=|;|\)|,)", text, re.M)
    if not m:
        return ""
    decl = m.group(1)
    if decl == "var":
        rhs = re.search(rf"\bvar\s+{re.escape(name)}\s*=\s*(new\s+[\w<>\[\],.?]+|\"|string\.Empty|\$\")", text)
        return (rhs.group(1) if rhs else "var").replace("new ", "")
    return decl


def own_findings(ctx, focus: Dict[str, Set[int]]) -> List[Suggestion]:
    out: List[Suggestion] = []
    for rel, changed in focus.items():
        path = ctx.resolve(rel)
        lines = ctx.lines(path)
        if not lines:
            continue
        text = "\n".join(lines)
        code_lines = _strip(text).split("\n")
        depths = loop_depths(lines)
        for n in sorted(changed):
            if not 0 < n <= len(lines):
                continue
            row, code = lines[n - 1], code_lines[n - 1]

            def add(rule, title, why, gain="", conf=0.7, check="", fix=None):
                s = Suggestion(rule, title, rel, n, why=why, gain=gain, confidence=conf, source="ash", check=check)
                s.fix = fix
                out.append(s)

            m = re.search(r"\b(\w+)\s*\+=", code)
            if m and depths[n - 1] > 0 and _declared(text, m.group(1)) in ("string", "\"", "string.Empty", "$\""):
                add("overhead", f"build `{m.group(1)}` with a StringBuilder (or string.Join)",
                    "each += on a string copies the whole string so far, inside a loop",
                    "O(n²) copying becomes O(n): one buffer instead of a new string per iteration",
                    0.75, "string-concat-loop")
            m = re.search(r"\b(\w+)\.Contains\(", code)
            if m and depths[n - 1] > 0 and re.match(r"(?:List|IList|ICollection|Collection)<", _declared(text, m.group(1))):
                add("overhead", f"use a HashSet for `{m.group(1)}`",
                    f"List.Contains searches the whole list, and it runs on every pass of the loop",
                    "O(1) lookups instead of O(n): O(n²) becomes O(n)", 0.75, "list-contains-loop")
            if re.search(r"\.(?:Result\b|Wait\(\)|GetAwaiter\(\)\.GetResult\(\))", code):
                add("correct", "await the task instead of blocking on it",
                    ".Result, .Wait() and GetResult() block the thread; with a synchronization context "
                    "(UI, old ASP.NET) they deadlock, and exceptions come wrapped", conf=0.75, check="sync-over-async")
            m = re.search(r"\basync\s+void\s+(\w+)\s*\(([^)]*)", code)
            if m and not re.search(r"\bobject\??\s+\w+\s*,\s*\w*EventArgs\b", m.group(2)):
                add("correct", f"return Task from `{m.group(1)}` instead of async void",
                    "exceptions in an async void method crash the program, and callers cannot await it",
                    conf=0.8, check="async-void",
                    fix=Fix(f"make `{m.group(1)}` return Task", [Edit(rel, "async void", "async Task", n)]))
            if re.search(r"\bnew\s+HttpClient\s*\(", code):
                add("leaks", "share one HttpClient instead of creating one here",
                    "each HttpClient holds its own connections; creating them per call exhausts sockets",
                    "one connection pool for the whole program (or IHttpClientFactory)", 0.7, "new-httpclient")
            if re.search(r"\bcatch\b[^{]*\{\s*\}", code) or (re.search(r"\bcatch\b", code) and n < len(lines) and
                                                            re.match(r"^\s*\{\s*\}\s*$", code_lines[n])):
                add("correct", "don't swallow the exception", "an empty catch hides failures; the program goes on "
                    "with bad state and nothing says why", conf=0.75, check="empty-catch")
            m = re.search(r"\bthrow\s+(\w+)\s*;", code)
            if m and re.search(rf"catch\s*\([\w.]+\s+{re.escape(m.group(1))}\s*\)", "\n".join(code_lines[max(0, n - 30):n])):
                add("correct", "rethrow with `throw;`", f"`throw {m.group(1)};` resets the stack trace to this line, "
                    "so the real origin of the error is lost", conf=0.85, check="throw-ex",
                    fix=Fix("rethrow with `throw;`", [Edit(rel, f"throw {m.group(1)};", "throw;", n)]))
            m = re.match(rf"^(\s*)var\s+(\w+)\s*=\s*new\s+(?:System\.IO\.)?({'|'.join(DISPOSABLE)})\s*\(", code)
            if m and not re.search(r"\busing\b", code):
                name = m.group(2)
                rest = "\n".join(code_lines[n:n + 60])
                # handed on (returned, stored in a field, passed to a constructor that keeps it): not a leak here
                returned = re.search(rf"\breturn\s+{re.escape(name)}\s*;|\b_\w+\s*=\s*{re.escape(name)}\s*;|"
                                     rf"\bthis\.\w+\s*=\s*{re.escape(name)}\s*;|\bnew\s+\w+\([^)]*\b{re.escape(name)}\b",
                                     rest)
                if not returned and not re.search(rf"\b{re.escape(name)}\.Dispose\(\)", rest):
                    add("leaks", f"dispose `{name}` with `using`",
                        f"{m.group(3)} holds a file, connection or handle until it is disposed; here nothing "
                        "disposes it, so it stays open until the garbage collector runs",
                        "released at the end of the scope, on every path", 0.8, "undisposed",
                        fix=Fix(f"`using var {name} = …`", [Edit(rel, "var", "using var", n, len(m.group(1)) + 1)]))
            m = re.search(r"\.Count\(\)\s*(?:>\s*0|!=\s*0|>=\s*1)", code)
            if m:
                add("overhead", "use `.Any()` instead of `.Count() > 0`",
                    "Count() enumerates everything to answer a yes/no question", "stops at the first element",
                    0.7, "count-any", fix=Fix("use `.Any()`", [Edit(rel, m.group(0), ".Any()", n)]))
            m = re.search(r"\b(\w+)\.ContainsKey\(([^()]+)\)", code)
            if m and any(f"{m.group(1)}[{m.group(2)}]" in code_lines[k] for k in range(n - 1, min(len(lines), n + 3))):
                add("overhead", f"use `{m.group(1)}.TryGetValue` instead of ContainsKey + indexer",
                    "the key is looked up twice", "one lookup instead of two", 0.7, "containskey-indexer")
            m = MONEY.search(code)
            if m:
                add("correct", f"use decimal for `{m.group(1)}`",
                    "double cannot represent most cents exactly (0.1 + 0.2 = 0.30000000000000004)",
                    "exact amounts", 0.6, "money-double")
            if re.search(r"\block\s*\(\s*this\s*\)", code):
                add("guidelines", "lock on a private object, not `this`",
                    "code outside the class can lock the same object and deadlock it", conf=0.6, check="lock-this")
    return out


# --------------------------------------------------------------------------
# naming: learn the project's convention
# --------------------------------------------------------------------------

MICROSOFT = {"type": "CamelCase", "method": "CamelCase", "property": "CamelCase", "constant": "CamelCase",
             "parameter": "camelBack", "local": "camelBack", "field": "camelBack", "field_marker": "_"}
WORDS = {"CamelCase": "PascalCase", "camelBack": "camelCase"}
TYPE_DECL = re.compile(r"\b(?:class|struct|record|interface|enum)\s+(?:class\s+|struct\s+)?@?([A-Za-z_]\w*)")
PROPERTY = re.compile(r"^\s*(?:(?:public|private|protected|internal|static|virtual|override|abstract|sealed|required|"
                      r"new|readonly)\s+)+[\w<>\[\],.? ]+?\s+([A-Za-z_]\w*)\s*(?:\{\s*(?:get|set|init)|=>)")
FIELD = re.compile(r"^\s*(?:(?:private|protected|internal|static|readonly|volatile)\s+)+(?!const\b)[\w<>\[\],.?]+\s+"
                   r"([A-Za-z_]\w*)\s*(?:=[^>=]|;)")
CONST = re.compile(r"\bconst\s+[\w<>?.]+\s+([A-Za-z_]\w*)\s*=")
LOCAL = re.compile(r"^\s{8,}(?:var|[\w<>\[\],.?]+)\s+([A-Za-z_]\w*)\s*=(?!=)")
NOT_A_TYPE = {"return", "await", "throw", "yield", "else", "new", "using", "case", "goto", "in", "out", "ref"}


def declarations(text: str) -> List[Tuple[str, str, int]]:
    out: List[Tuple[str, str, int]] = []
    for i, row in enumerate(_strip(text).split("\n"), 1):
        types = [m.group(1) for m in TYPE_DECL.finditer(row)]
        for name in types:
            out.append(("type", name, i))
        if types:
            continue      # `record Order(string Item, …)`: those are properties, not parameters
        m = METHOD_HEAD.match(row)
        if m and m.group("name") not in KEYWORDS and m.group("ret").split()[-1] not in NOT_A_TYPE \
                and (m.group("mods") or m.group("async")) and not re.search(r"\bdelegate\b", row):
            out.append(("method", m.group("name"), i))
            params = row[m.end():].split(")")[0]
            for part in params.split(","):
                words = re.findall(r"[A-Za-z_]\w*", part.split("=")[0])
                if len(words) >= 2 and words[-1] not in KEYWORDS:
                    out.append(("parameter", words[-1], i))
            continue
        m = CONST.search(row)
        if m:
            out.append(("constant", m.group(1), i))
            continue
        m = PROPERTY.match(row)
        if m and "(" not in row.split("=>")[0].split("{")[0]:
            out.append(("property", m.group(1), i))
            continue
        m = FIELD.match(row)
        if m:
            out.append(("field", m.group(1), i))
            continue
        m = LOCAL.match(row)
        if m and row.split()[0] not in NOT_A_TYPE and not re.match(r"^\s*(?:public|private|protected|internal)\b", row):
            out.append(("local", m.group(1), i))
    return [(c, n, l) for c, n, l in out if len(n) > 2 or c == "type"]


def infer_convention(texts: Iterable[str]) -> Dict[str, Any]:
    counts: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    examples: Dict[Tuple[str, str], str] = {}
    markers: Dict[str, int] = defaultdict(int)
    for text in texts:
        for cat, name, _ in declarations(text):
            if cat == "field":
                markers["_" if name.startswith("_") else "m_" if name.startswith("m_") else "none"] += 1
                name = name[2:] if name.startswith("m_") else name.lstrip("_")
            st = style_of(name)
            if st:
                counts[cat][st] += 1
                examples.setdefault((cat, st), name)
    conv: Dict[str, Any] = {"source": {}, "examples": {}}
    for cat in ("type", "method", "property", "constant", "parameter", "local", "field"):
        total = sum(counts[cat].values())
        best = max(counts[cat].items(), key=lambda kv: kv[1], default=(None, 0))
        if total >= 4 and best[1] / total >= 0.7:
            conv[cat], conv["source"][cat] = best[0], "project"
            conv["examples"][cat] = examples.get((cat, best[0]), "")
        else:
            conv[cat], conv["source"][cat] = MICROSOFT[cat], "microsoft"
    conv["field_marker"] = max(markers.items(), key=lambda kv: kv[1])[0] if sum(markers.values()) >= 3 \
        else MICROSOFT["field_marker"]
    if conv["field_marker"] == "none":
        conv["field_marker"] = ""
    return conv


def describe_convention(conv: Dict[str, Any]) -> str:
    parts = []
    for cat in ("type", "method", "property", "parameter", "local", "field", "constant"):
        ex = conv["examples"].get(cat)
        parts.append(f"{cat}s {WORDS.get(conv[cat], conv[cat])}" + (f" (like {ex})" if ex else "") +
                     ("" if conv["source"].get(cat) == "project" else " [Microsoft]"))
    parts.append("private fields marked with " + (f"`{conv['field_marker']}`" if conv["field_marker"] else "no prefix"))
    return "; ".join(parts)


def rename_fix(rel: str, text: str, raw: str, new: str, all_text: Dict[str, str]) -> Optional[Fix]:
    """Rename in this file when no other file uses the name (otherwise the editor's rename is safer)."""
    if any(re.search(rf"\b{re.escape(raw)}\b", t) for f, t in all_text.items() if f != rel):
        return None
    edits = [Edit(rel, raw, new, i, m.start() + 1) for i, row in enumerate(text.split("\n"), 1)
             for m in re.finditer(rf"(?<![\w.]){re.escape(raw)}\b", row)]
    if not edits or len(edits) > 40:
        return None
    return Fix(f"rename `{raw}` to `{new}` ({len(edits)} place{'s' if len(edits) != 1 else ''})", edits)


def naming_findings(ctx, conv: Dict[str, Any], focus: Dict[str, Set[int]], all_text: Dict[str, str]) -> List[Suggestion]:
    out: List[Suggestion] = []
    for rel, changed in focus.items():
        text = all_text.get(rel)
        if text is None:
            continue
        for cat, raw, line in declarations(text):
            if line not in changed or raw.startswith("@"):
                continue
            name = (raw[2:] if raw.startswith("m_") else raw.lstrip("_")) if cat == "field" else raw
            want = conv.get(cat)
            st = style_of(name)
            fits = st == want or (not st and name.islower() and want == "camelBack")
            new = name if fits else convert(name, want)
            if cat == "field":
                new = conv["field_marker"] + new
            if cat == "type" and re.match(r"^\s*(?:(?:public|internal|partial)\s+)*interface\b",
                                          _strip(text).split("\n")[line - 1]) and not re.match(r"^I[A-Z]", new):
                new = "I" + new
            if new == raw:
                continue
            where = "this project's" if conv["source"].get(cat) == "project" else "Microsoft's"
            ex = conv["examples"].get(cat)
            s = Suggestion("naming", f"rename `{raw}` to `{new}`", rel, line,
                           why=f"{where} {cat} names are {WORDS.get(want, want)}" + (f" (like `{ex}`)" if ex else "") + ".",
                           source="ash", check=f"naming-{cat}", confidence=0.7)
            s.fix = rename_fix(rel, text, raw, new, all_text)
            out.append(s)
    return out


# --------------------------------------------------------------------------
# the review
# --------------------------------------------------------------------------

def run(report: Report, ctx, settings: Dict[str, Any], client: Any = None, all_findings: bool = False,
        explicit: bool = False, out: Optional[Callable[[str], None]] = None) -> Report:
    from .review import changed_lines, finish
    files = [p for p in ctx.project_files() if p.suffix in CS_EXT]
    focus = changed_lines(ctx, CS_EXT)
    if focus is None:
        if not explicit:
            report.notes.append("review: no earlier state to compare with; next build reviews what you change "
                                "(or run ashcode check --review --all now)")
            return report
        focus = {ctx.rel(p): set(range(1, len(ctx.lines(p)) + 1)) for p in files}
    if all_findings:
        focus = {ctx.rel(p): set(range(1, len(ctx.lines(p)) + 1)) for p in files}
    focus = {f: l for f, l in focus.items() if l and ctx.resolve(f) is not None and f.endswith(CS_EXT)}
    if not focus:
        report.notes.append("review: no C# changes since the last check")
        return report
    ctx._dotnet_budget = 4
    analyzers = list(getattr(report, "analyzer", []) or [])
    if not analyzers and explicit:
        scratch = dotnet.scratch_for(ctx)            # no build ran: the scratch build gives the analyzers
        if scratch.prepare():
            analyzers = [d for d in scratch.baseline if d.kind == "lint"]
    found = analyzer_findings(analyzers, ctx, focus, all_findings)
    found += own_findings(ctx, focus)
    texts = {ctx.rel(p): ctx.text(p) or "" for p in files}
    dcfg = settings.get("duplicates", {})
    for c in find_clones(texts, focus, int(dcfg.get("min_tokens", 50)), int(dcfg.get("min_lines", 6))):
        same = c.file_a == c.file_b
        found.append(Suggestion("duplicates", f"lines {c.start_b}–{c.end_b} repeat lines {c.start_a}–{c.end_a}"
                                + ("" if same else f" of {c.file_a}"), c.file_b, c.start_b,
                                why=f"{c.end_b - c.start_b + 1} lines of the same logic in two places: a fix in one "
                                    "copy is easy to miss in the other",
                                gain="one copy to maintain and test", source="ash", check="duplicate", confidence=0.8))
    conv = infer_convention(texts.values())
    convention = describe_convention(conv)
    found += naming_findings(ctx, conv, focus, texts)
    if client is not None:
        try:
            from .ai import model_review
            intent, extra = model_review(client, ctx, report, focus, found, convention, settings,
                                         language="csharp", verify_fn=lambda fix: dotnet.verify(fix, ctx))
            report.intent = intent
            found = extra + found
        except Exception as error:   # the model is optional
            report.notes.append(f"review: the model did not answer ({type(error).__name__})")
    try:
        return finish(report, ctx, settings, found, focus, all_findings, convention,
                      verify_one=lambda s: _verify_suggestion(s, ctx))
    finally:
        dotnet.close_scratch(ctx)


def _verify_suggestion(s: Suggestion, ctx) -> None:
    if not s.fix:
        return
    dotnet.verify(s.fix, ctx)
    if s.fix.verified is False:
        s.fix = None
        s.confidence -= 0.25
