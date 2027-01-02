"""C# fixes Ash-Check proposes without a model; each is checked by building a scratch copy."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set

from .model import Diagnostic, Edit, Fix

# Namespaces of common types that ImplicitUsings does not cover (and the ones it does, for projects
# that turned it off). The compiler says "are you missing a using directive"; this says which one.
NAMESPACES: Dict[str, str] = {}
for _ns, _names in {
    "System.Text": "StringBuilder Encoding UTF8Encoding Rune",
    "System.Text.RegularExpressions": "Regex Match MatchCollection RegexOptions Group GeneratedRegex",
    "System.Text.Json": "JsonSerializer JsonSerializerOptions JsonDocument JsonElement JsonException",
    "System.Text.Json.Serialization": "JsonPropertyName JsonIgnore JsonConverter JsonStringEnumConverter",
    "System.Globalization": "CultureInfo NumberStyles DateTimeStyles TextInfo",
    "System.Diagnostics": "Stopwatch Debug Trace Process ProcessStartInfo Debugger Activity",
    "System.Diagnostics.CodeAnalysis": "NotNullWhen MaybeNullWhen SetsRequiredMembers DoesNotReturn",
    "System.Collections.Concurrent": "ConcurrentDictionary ConcurrentQueue ConcurrentBag ConcurrentStack BlockingCollection",
    "System.Collections.Immutable": "ImmutableArray ImmutableList ImmutableDictionary ImmutableHashSet",
    "System.Collections.ObjectModel": "ObservableCollection ReadOnlyCollection ReadOnlyDictionary Collection",
    "System.ComponentModel": "INotifyPropertyChanged PropertyChangedEventArgs PropertyChangedEventHandler",
    "System.ComponentModel.DataAnnotations": "Required Range StringLength MaxLength Key ValidationContext",
    "System.Threading.Channels": "Channel ChannelReader ChannelWriter",
    "System.Net": "IPAddress IPEndPoint Dns WebUtility HttpStatusCode",
    "System.Net.Sockets": "Socket TcpClient TcpListener UdpClient NetworkStream",
    "System.Security.Cryptography": "SHA256 SHA1 MD5 Aes RandomNumberGenerator HMACSHA256 RSA",
    "System.Linq.Expressions": "Expression",
    "System.Data": "DataTable DataSet DataRow",
    "System.Xml": "XmlDocument XmlReader XmlWriter XmlNode",
    "System.Xml.Linq": "XDocument XElement XAttribute",
    "System.Runtime.InteropServices": "Marshal DllImport StructLayout LibraryImport",
    "System.Runtime.CompilerServices": "CallerMemberName CallerFilePath CallerLineNumber MethodImpl",
    "System.Numerics": "BigInteger Complex Vector2 Vector3 Vector4 Matrix4x4",
    "System.Buffers": "ArrayPool MemoryPool",
    "System.Buffers.Binary": "BinaryPrimitives",
    "System.IO.Compression": "ZipFile ZipArchive GZipStream DeflateStream",
    "System.Reflection": "Assembly BindingFlags MethodInfo PropertyInfo",
    # covered by ImplicitUsings in new projects
    "System.Collections.Generic": "List Dictionary HashSet Queue Stack SortedDictionary SortedSet LinkedList "
                                  "IEnumerable IList ICollection IDictionary IReadOnlyList IReadOnlyCollection "
                                  "IReadOnlyDictionary KeyValuePair IComparer IEqualityComparer",
    "System.Threading.Tasks": "Task ValueTask Parallel TaskCompletionSource",
    "System.Threading": "CancellationToken CancellationTokenSource Thread Interlocked SemaphoreSlim Monitor Volatile",
    "System.IO": "File Path Directory Stream StreamReader StreamWriter FileStream MemoryStream FileInfo "
                 "DirectoryInfo BinaryReader BinaryWriter TextReader TextWriter FileMode FileAccess",
    "System.Net.Http": "HttpClient HttpResponseMessage HttpRequestMessage HttpMethod StringContent",
    "System.Linq": "Enumerable IQueryable IGrouping ILookup",
}.items():
    for _name in _names.split():
        NAMESPACES[_name] = _ns
LINQ_METHODS = set("""Where Select SelectMany ToList ToArray ToDictionary ToHashSet ToLookup First FirstOrDefault Last
LastOrDefault Single SingleOrDefault Any All Count LongCount Sum Average Min Max MinBy MaxBy OrderBy
OrderByDescending ThenBy ThenByDescending GroupBy Distinct DistinctBy Skip SkipWhile Take TakeWhile Concat Zip
Aggregate Reverse Chunk Except Intersect Union Cast OfType DefaultIfEmpty ElementAt SequenceEqual""".split())
KEYWORDS = set("""abstract as base bool break byte case catch char checked class const continue decimal default
delegate do double else enum event explicit extern false finally fixed float for foreach goto if implicit in int
interface internal is lock long namespace new null object operator out override params private protected public
readonly ref return sbyte sealed short sizeof stackalloc static string struct switch this throw true try typeof
uint ulong unchecked unsafe ushort using virtual void volatile while var async await get set init value record
required file global nameof when where yield dynamic""".split())
IDENT = re.compile(r"@?\b[A-Za-z_]\w*\b")


def _strip(text: str) -> str:
    """Comments and string contents out (same length), so patterns only see code."""
    return re.sub(r"//[^\n]*|/\*.*?\*/|@\"(?:\"\"|[^\"])*\"|\$?\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])'",
                  lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)


def _imported(text: str, ns: str) -> bool:
    return bool(re.search(rf"^\s*(?:global\s+)?using\s+{re.escape(ns)}\s*;", text, re.M))


def _implicit(ctx, ns: str) -> bool:
    """ImplicitUsings on, and this namespace is one of them (so a `using` would change nothing)."""
    implicit = {"System", "System.Collections.Generic", "System.IO", "System.Linq", "System.Net.Http",
                "System.Threading", "System.Threading.Tasks"}
    if ns not in implicit:
        return False
    for p in ctx.project_files():
        if p.suffix == ".csproj":
            text = ctx.text(p) or ""
            if re.search(r"<ImplicitUsings>\s*(?:enable|true)\s*</ImplicitUsings>", text, re.I):
                return True
    return False


def _distance(a: str, b: str) -> int:
    """Edit distance where swapping two neighbouring letters (Nmae/Name) counts as one typo."""
    if abs(len(a) - len(b)) > 2:
        return 9
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def closest(name: str, candidates: Set[str]) -> str:
    """The one close name (one typo, or two for long names), or ''. A local (lowercase) name is not
    turned into a type or method (uppercase) unless only the case differs."""
    if len(name) < 3:
        return ""
    limit = 1 if len(name) < 6 else 2
    scored = []
    for c in candidates:
        if c == name or c in KEYWORDS:
            continue
        dist = _distance(name, c) if c[0].isupper() == name[0].isupper() else \
            (1 if c.lower() == name.lower() else 9)
        if dist <= limit:
            scored.append((dist, c))
    if not scored:
        return ""
    best_dist = min(dist for dist, _ in scored)
    best = [c for dist, c in scored if dist == best_dist]
    return best[0] if len(best) == 1 else ""


def _identifiers(ctx, path: Optional[Path]) -> Set[str]:
    names: Set[str] = set()
    files = [path] if path is not None else []
    files += [p for p in ctx.project_files() if p.suffix == ".cs" and p != path][:200]
    for p in files:
        names.update(m.group(0).lstrip("@") for m in IDENT.finditer(_strip(ctx.text(p) or "")))
    return names


def _locate_method(ctx, method_full: str) -> Optional[tuple]:
    """A frame without a file (Release build, stack overflow): find `Name(` declared in the project."""
    name = re.sub(r"\(.*$", "", method_full).rsplit(".", 1)[-1]
    if not re.match(r"^[A-Za-z_]\w*$", name):
        return None
    pat = re.compile(rf"^\s*(?:(?:public|private|protected|internal|static|virtual|override|async|sealed|new)\s+)+"
                     rf"[\w<>\[\],.? ]+\s+{re.escape(name)}\s*(?:<[^>]*>)?\s*\(", re.M)
    hits = []
    for p in ctx.project_files():
        if p.suffix != ".cs":
            continue
        m = pat.search(_strip(ctx.text(p) or ""))
        if m:
            hits.append((p, (ctx.text(p) or "").count("\n", 0, m.end()) + 1))   # the line with the name
    return hits[0] if len(hits) == 1 else None


# --------------------------------------------------------------------------
# before matching: values the catalog's texts and the strategies use
# --------------------------------------------------------------------------

def prepare(d: Diagnostic, ctx) -> None:
    derive: Dict[str, str] = d.extra.setdefault("derive", {})
    path = ctx.resolve(d.file) if d.file else None
    if path is not None:
        d.extra["path"] = path
    quoted = re.findall(r"'([^']+)'", d.message)
    text = ctx.text(path) if path is not None else None
    if d.kind == "compile" and d.flag in ("CS0246", "CS0103") and quoted:
        name = re.sub(r"<.*$", "", quoted[0]).split(".")[-1]
        ns = NAMESPACES.get(name)
        hint = re.search(r"missing '([\w.]+)' using directive", d.message)     # Mono's mcs names it
        if hint:
            ns = hint.group(1)
        if ns and text is not None and not _imported(text, ns) and not _implicit(ctx, ns):
            derive["ns"] = ns
        elif d.flag == "CS0103":
            suggest = closest(name, _identifiers(ctx, path))
            if suggest:
                derive["suggest"] = suggest
    if d.kind == "compile" and d.flag in ("CS1061", "CS0117") and len(quoted) >= 2:
        member = quoted[1]
        if d.flag == "CS1061" and member in LINQ_METHODS and text is not None and not _imported(text, "System.Linq") \
                and not _implicit(ctx, "System.Linq"):
            derive["ns"] = "System.Linq"
        else:
            suggest = closest(member, _identifiers(ctx, path))
            if suggest:
                derive["suggest"] = suggest
    if d.kind == "runtime":
        what = d.extra.get("what", "")
        derive.update(exception=d.extra.get("exception") or "an exception", what=what or "",
                      function=d.extra.get("function", "the program"), program=d.extra.get("program", ""))
        for k in ("test", "test_short", "expected", "actual", "assertion"):
            if d.extra.get(k):
                derive[k] = d.extra[k]
        key = re.search(r"key '([^']*)'", what)
        derive["key"] = f"'{key.group(1)}'" if key else "it was asked for"
        if not d.file and d.extra.get("method_full"):
            found = _locate_method(ctx, d.extra["method_full"])
            if found:
                d.file, d.line = ctx.rel(found[0]), found[1]
                d.extra["path"] = found[0]
        if d.file and path is None:
            p = ctx.resolve(d.file)
            if p is not None:
                d.extra["path"] = p
    if d.kind == "runtime" and d.flag == "StackOverflow" and not d.file:
        method = d.extra.get("method_full") or d.extra.get("function", "")
        found = _locate_method(ctx, method) if method else None
        if found:
            d.file, d.line = ctx.rel(found[0]), found[1]
            d.extra["path"] = found[0]


# --------------------------------------------------------------------------
# the strategies
# --------------------------------------------------------------------------

def _row(ctx, d: Diagnostic):
    path = d.extra.get("path") or (ctx.resolve(d.file) if d.file else None)
    lines = ctx.lines(path)
    if path is None or not 0 < d.line <= len(lines):
        return None, []
    return path, lines


def fix_using(d: Diagnostic, ctx) -> Optional[Fix]:
    ns = d.extra.get("derive", {}).get("ns")
    path, lines = _row(ctx, d)
    if not ns or path is None:
        return None
    last = max((i for i, t in enumerate(lines) if re.match(r"^\s*(?:global\s+)?using\s+[\w.]+\s*;", t)), default=-1)
    if last >= 0:
        return Fix(f"add `using {ns};`", [Edit(ctx.rel(path), "", f"using {ns};\n", last + 2)])
    first = next((i for i, t in enumerate(lines) if t.strip() and not t.lstrip().startswith(("//", "#"))), 0)
    return Fix(f"add `using {ns};`", [Edit(ctx.rel(path), "", f"using {ns};\n\n", first + 1)])


def fix_rename(d: Diagnostic, ctx) -> Optional[Fix]:
    v = d.extra.get("derive", {})
    quoted = re.findall(r"'([^']+)'", d.message)
    old = quoted[1] if d.flag in ("CS1061", "CS0117") and len(quoted) > 1 else (quoted[0] if quoted else "")
    new = v.get("suggest", "")
    path, lines = _row(ctx, d)
    if not (old and new and path):
        return None
    row = lines[d.line - 1]
    c = d.col
    if c and row[c - 1:c - 1 + len(old)] == old:
        return Fix(f"rename `{old}` to `{new}`", [Edit(ctx.rel(path), old, new, d.line, c)])
    m = re.search(rf"\b{re.escape(old)}\b", row)
    if m:
        return Fix(f"rename `{old}` to `{new}`", [Edit(ctx.rel(path), old, new, d.line, m.start() + 1)])
    return None


def fix_semicolon(d: Diagnostic, ctx) -> Optional[Fix]:
    path, lines = _row(ctx, d)
    if path is None:
        return None
    row = lines[d.line - 1]
    col = d.col if d.col and d.col <= len(row) + 1 else len(row.rstrip()) + 1
    return Fix(f"add `;` on line {d.line}", [Edit(ctx.rel(path), "", ";", d.line, col)])


METHOD_HEAD = re.compile(r"^(?P<indent>\s*)(?P<mods>(?:(?:public|private|protected|internal|static|virtual|override|"
                         r"sealed|new|unsafe|extern|partial)\s+)*)(?P<async>async\s+)?(?P<ret>[\w<>\[\],.? ]+?)\s+"
                         r"(?P<name>[A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\(")


def _enclosing_method(lines: List[str], line: int) -> Optional[int]:
    """0-based index of the header of the method whose body holds `line` (1-based)."""
    for i in range(line - 1, max(-1, line - 400), -1):
        m = METHOD_HEAD.match(_strip(lines[i]))
        if not m or m.group("name") in KEYWORDS or \
                m.group("ret").split()[-1] in ("new", "return", "else", "await", "throw", "yield"):
            continue
        depth, seen, end = 0, False, len(lines) - 1
        for j in range(i, min(len(lines), i + 3000)):
            code = _strip(lines[j])
            if not seen and "=>" in code and "{" not in code.split("=>")[0]:
                end = next((k for k in range(j, len(lines)) if ";" in _strip(lines[k])), j)
                break
            for ch in code:
                if ch == "{":
                    depth, seen = depth + 1, True
                elif ch == "}":
                    depth -= 1
            if seen and depth <= 0:
                end = j
                break
        if end >= line - 1:
            return i
    return None


def fix_async(d: Diagnostic, ctx) -> Optional[Fix]:
    path, lines = _row(ctx, d)
    if path is None:
        return None
    i = _enclosing_method(lines, d.line)
    if i is None:
        return None
    m = METHOD_HEAD.match(lines[i])
    if not m or m.group("async"):
        return None
    ret = m.group("ret").strip()
    col = m.start("ret") + 1
    if ret == "void":
        if m.group("name") != "Main" and re.search(r"\bobject\??\s+\w+\s*,\s*\w*EventArgs\b", lines[i]):
            return Fix("mark the event handler `async`", [Edit(ctx.rel(path), "void", "async void", i + 1, col)])
        return Fix(f"make `{m.group('name')}` `async Task`", [Edit(ctx.rel(path), "void", "async Task", i + 1, col)])
    if re.match(r"^(?:System\.Threading\.Tasks\.)?(?:Task|ValueTask)\b", ret):
        return Fix(f"mark `{m.group('name')}` `async`", [Edit(ctx.rel(path), "", "async ", i + 1, col)])
    return None


def fix_await(d: Diagnostic, ctx) -> Optional[Fix]:
    path, lines = _row(ctx, d)
    if path is None or not d.col:
        return None
    i = _enclosing_method(lines, d.line)
    if i is None or not re.search(r"\basync\b", lines[i]):
        return None
    return Fix("add `await`", [Edit(ctx.rel(path), "", "await ", d.line, d.col)])


STRATEGIES: Dict[str, Callable[[Diagnostic, object], Optional[Fix]]] = {
    "cs_using": fix_using, "cs_rename": fix_rename, "cs_semicolon": fix_semicolon, "cs_async": fix_async,
    "cs_await": fix_await,
}


def propose(d: Diagnostic, ctx, check: bool = True) -> Optional[Fix]:
    strategy = STRATEGIES.get(d.extra.get("fix_strategy", ""))
    if strategy is None:
        return None
    try:
        fix = strategy(d, ctx)
    except Exception:
        return None
    if fix is None:
        return None
    if check:
        from .dotnet import verify
        verify(fix, ctx, d)
    else:
        fix.verified, fix.verify_note = None, "not checked"
    d.fix = fix
    return fix
