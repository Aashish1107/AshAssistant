"""Ash-Check reports as terminal rows: the code, the cause, the fix, in the current theme."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

from .. import theme as themes
from ..term import truncate, width, wrap
from .gcc import caret_span, source_line
from .model import RULES, Diagnostic, Fix, Report, Suggestion, rule_title

LABELS = {"error": "error", "warning": "warning", "note": "note"}


def _sev_role(d: Diagnostic) -> str:
    return "error" if d.severity == "error" else "warn"


def _label(d: Diagnostic) -> str:
    if d.kind == "runtime" and d.code == "R0610":
        return "leak"
    if d.tool == "test":
        return "test failed"
    if d.kind == "runtime":
        return "crash" if d.severity == "error" else "warning"
    return LABELS.get(d.severity, d.severity)


def _fix_state(fix: Fix) -> str:
    t = themes.current
    if fix.verified is True:
        return t.style("✓ " + (fix.verify_note or "compiles"), "ok")
    if fix.verified is False:
        return t.style("✗ " + (fix.verify_note or "did not compile"), "error")
    return t.style("· " + (fix.verify_note or "not checked"), "dim")


def _code_rows(d: Diagnostic, cols: int, files: Dict[str, List[str]]) -> List[str]:
    """The source line(s) with a marker under the problem."""
    t = themes.current
    f, l, c = d.where
    path: Optional[Path] = d.extra.get("path")
    lines = files.get(str(path)) if path else None
    if lines is None and path is not None:
        try:
            lines = Path(path).read_text("utf-8", "replace").split("\n")
        except OSError:
            lines = []
        files[str(path)] = lines
    shown: List[tuple] = []
    prev = int(d.extra.get("prev_line", 0) or 0)
    if lines and 0 < l <= len(lines):
        if prev and prev < l and l - prev <= 3 and d.extra.get("syntax"):
            shown.append((prev, lines[prev - 1]))
        shown.append((l, lines[l - 1]))
    elif d.excerpt and source_line(d.excerpt) and not d.user_frame:
        shown.append((l, source_line(d.excerpt)))
    if not shown:
        return []
    numw = max(len(str(n)) for n, _ in shown)
    gutter = lambda s="": t.style(f"{s:>{numw}} │", "accent")   # noqa: E731
    rows = [gutter()]
    for n, text in shown:
        rows.append(gutter(str(n)) + " " + truncate(text.replace("\t", "    "), cols - numw - 4))
    start, span = caret_span(d.excerpt) if not d.user_frame else (0, 0)
    if c or start:
        col = (start - 1) if start else c - 1
        text = shown[-1][1]
        if d.user_frame and c:     # point at the call that led into the library, not just its '('
            ident = re.search(r"[\w:.>-]*\w$", text[:col])
            if ident:
                col, span = ident.start(), len(ident.group(0))
        if not span:
            rest = text[col:]
            word = len(rest) - len(rest.lstrip("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789:"))
            span = max(1, word)
        expanded = text[:col].replace("\t", "    ")
        label = d.message if d.title and d.message != d.title else ""
        marker = " " * len(expanded) + "^" * span
        room = cols - numw - 4 - len(marker) - 1
        lab = (" " + truncate(label, room)) if label and room > 12 else ""
        rows.append(gutter() + " " + t.style(marker + lab, _sev_role(d)))
    rows.append(gutter())
    return rows


def render_diagnostic(d: Diagnostic, cols: int, number: Dict[int, int], files: Dict[str, List[str]],
                      verbose: bool = False) -> List[str]:
    t = themes.current
    role = _sev_role(d)
    head = t.style(_label(d) + (f"[{d.code}]" if d.code else ""), role, bold=True)
    title = d.title or d.message
    rows = wrap(head + " " + t.style(title, bold=True), cols, "", "    ")
    f, l, c = d.where
    if f:
        loc = f + (f":{l}" if l else "") + (f":{c}" if c else "")
        extra = ""
        if d.kind == "link" and d.extra.get("caller"):
            extra = f" (called from {d.extra['caller']})"
        elif d.kind == "runtime" and d.extra.get("function"):
            extra = f" (in {d.extra['function']})"
        rows.append(t.style("  --> ", "accent") + loc + t.style(extra, "dim"))
    rows += _code_rows(d, cols, files)
    bar = t.style("   = ", "accent")
    cont = "     "
    if d.why:
        rows += wrap(t.style("why: ", bold=True) + d.why, cols, bar, cont + "     ")
    if d.fix:
        n = number.get(id(d.fix))
        tag = f"fix {n}: " if n else "fix: "
        rows += wrap(t.style(tag, "ok", bold=True) + d.fix.description + "  " + _fix_state(d.fix), cols, bar,
                     cont + "     ")
    elif d.help:
        rows += wrap(t.style("fix: ", "ok", bold=True) + d.help, cols, bar, cont + "     ")
    if d.rule and d.rule not in ("correct",):
        rows.append(bar + t.style("rule: " + rule_title(d.rule, d.extra.get("lang", "cpp")), "dim"))
    if d.followers:
        k = len(d.followers)
        rows.append(bar + t.style(f"also: {k} more error{'s follow' if k != 1 else ' follows'} from this one "
                                  f"(lines {', '.join(str(x.line) for x in d.followers[:4])}"
                                  f"{'…' if k > 4 else ''})", "dim"))
    if d.notes and (verbose or d.kind == "runtime"):
        for note in d.notes[: 6 if verbose else 2]:
            loc = f" ({note.file}:{note.line})" if note.file else ""
            rows += wrap(t.style("note: ", "dim") + note.message + t.style(loc, "dim"), cols, bar, cont + "      ")
    if verbose and d.message != d.title:
        rows += wrap(t.style("compiler: ", "dim") + t.style(d.message, "dim"), cols, bar, cont + "          ")
    return rows


def render_suggestion(s: Suggestion, cols: int, number: Dict[int, int], index: int, language: str = "cpp") -> List[str]:
    t = themes.current
    role = "leaks" if s.rule == "leaks" else s.rule
    color = {"correct": "error", "leaks": "error", "overhead": "accent2", "duplicates": "warn",
             "guidelines": "accent", "naming": "dim"}.get(role, "accent")
    head = t.style(f"{index}.", color, bold=True) + " " + t.style(rule_title(s.rule, language), color)
    loc = t.style(f"  {s.file}:{s.line}" if s.file else "", "dim")
    rows = wrap(head + loc + "  " + t.style(s.title, bold=True), cols, " ", "     ")
    bar = "     "
    if s.why:
        rows += wrap(t.style("why: ", bold=True) + s.why, cols, bar, bar + "     ")
    if s.gain:
        rows += wrap(t.style("gain: ", bold=True) + s.gain, cols, bar, bar + "      ")
    if s.fix:
        n = number.get(id(s.fix))
        rows += wrap(t.style(f"fix {n}: " if n else "fix: ", "ok", bold=True) + s.fix.description + "  " +
                     _fix_state(s.fix), cols, bar, bar + "       ")
        for e in s.fix.edits[:2]:
            for line in e.old.strip("\n").split("\n")[:4]:
                if line.strip():
                    rows.append(bar + t.style("┆ - ", "error") + truncate(line, cols - 10))
            for line in e.new.strip("\n").split("\n")[:6]:
                if line.strip():
                    rows.append(bar + t.style("┆ + ", "ok") + truncate(line, cols - 10))
    return rows


def summary_line(r: Report) -> str:
    t = themes.current
    errs = r.errors
    causes = [d for d in errs if not d.extra.get("follower")]
    total = len(errs) + sum(len(d.followers) for d in errs)
    warns = len(r.warnings)
    wtxt = f" · {warns} warning{'s' if warns != 1 else ''}" if warns else ""
    if r.phase == "run":
        crash = next((d for d in errs if d.kind == "runtime" and d.code != "R0610"), None)
        leaks = [d for d in r.diagnostics if d.code == "R0610"]
        if leaks and not crash and not r.exit_code:
            return t.style(f"! ran, but leaked memory in {len(leaks)} place{'s' if len(leaks) != 1 else ''}",
                           "warn", bold=True)
        if crash:
            return t.style(f"✗ the program failed: {crash.title or crash.message}", "error", bold=True) + \
                t.style(f" (exit code {r.exit_code})", "dim")
        if r.exit_code:
            return t.style(f"✗ the program exited with code {r.exit_code}", "error", bold=True)
        return t.style("✓ ran ok", "ok", bold=True) + t.style(wtxt, "warn")
    if r.phase == "test":
        failing = [d for d in errs if d.tool == "test"]
        if failing:
            return t.style(f"✗ {len(failing)} failing test{'s' if len(failing) != 1 else ''}", "error", bold=True)
        if not errs and not r.exit_code:
            return t.style("✓ tests passed", "ok", bold=True) + t.style(wtxt, "warn")
    what = {"configure": "configure", "build": "build", "link": "build", "test": "tests", "run": "run"}.get(r.phase, "command")
    if errs or r.exit_code:
        if not errs:
            return t.style(f"✗ {what} failed (exit code {r.exit_code})", "error", bold=True)
        cause = f" from {len(causes)} cause{'s' if len(causes) != 1 else ''}" if total > len(causes) else ""
        return t.style(f"✗ {what} failed · {total} error{'s' if total != 1 else ''}{cause}", "error", bold=True) + \
            t.style(wtxt, "warn")
    return t.style(f"✓ {what} ok", "ok", bold=True) + t.style(wtxt, "warn")


def render_report(r: Report, cols: int, verbose: bool = False, show_warnings: bool = True) -> List[str]:
    t = themes.current
    number: Dict[int, int] = {id(fix): i + 1 for i, (_, fix) in enumerate(r.fixes())}
    files: Dict[str, List[str]] = {}
    rows: List[str] = []
    order = [d for d in r.diagnostics if d.severity == "error"] + \
            ([d for d in r.diagnostics if d.severity == "warning"] if show_warnings else [])
    for d in order:
        rows += render_diagnostic(d, cols, number, files, verbose) + [""]
    if r.explanation:
        rows += wrap(t.style("● ", "accent", bold=True) + r.explanation, cols, "", "  ") + [""]
    if r.intent:
        rows += wrap(t.style("● ", "accent", bold=True) + t.style("What this code does: ", bold=True) + r.intent,
                     cols, "", "  ")
    if r.suggestions:
        rows.append(t.style("Suggestions", "accent", bold=True) +
                    t.style(f"  (only what matters, in rule order: {' → '.join(rule_title(x, r.language) for x in RULES)})",
                            "faint"))
        for i, s in enumerate(r.suggestions, 1):
            rows += render_suggestion(s, cols, number, i, r.language or "cpp")
        if r.hidden_suggestions:
            rows.append(t.style(f"  + {r.hidden_suggestions} smaller one{'s' if r.hidden_suggestions != 1 else ''} "
                                "held back (ashcode check --review --all shows them)", "faint"))
        rows.append("")
    rows.append(summary_line(r))
    fixes = r.fixes()
    if fixes:
        ok = [i + 1 for i, (_, f) in enumerate(fixes) if f.verified is not False]
        if ok:
            rows.append(t.style(f"  apply a fix: /fix {ok[0]}" + (f" (or /fix {ok[0]}-{ok[-1]})" if len(ok) > 1 else "")
                                + " in AshCode · ashcode check --fix asks for each", "faint"))
    for note in r.notes:
        rows += wrap(t.style("· " + note, "faint"), cols, "  ", "    ")
    return rows
