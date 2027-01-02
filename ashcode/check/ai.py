"""The model's part: read what the code is for, then suggest only what clearly matters.

Everything it proposes is checked: edits must apply to the current file and compile before
they are shown as fixes. Without a model, Ash-Check still works from compilers and checkers.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .fixes import CPP_EXT, HDR_EXT, Context, verify
from .model import RULES, Diagnostic, Edit, Fix, Report, Suggestion

# Used only when no rules file can be read: the order agreed with the user.
FALLBACK_RULES = """When rules conflict, the first one wins:
1. correct behaviour
2. no leaks: every resource has one owner (RAII, containers, std::unique_ptr); no naked new/delete
3. minimum overhead: no needless copies, allocations or repeated work; a better algorithm or data structure when the gain is real
4. no duplicate code: shared logic lives in one place
5. the C++ Core Guidelines
6. the project's own naming and formatting
Exceptions are fine for error handling. Do not restyle code that works and follows the rules."""

RULE_IDS = {"correct": "correct", "leaks": "no leaks", "overhead": "minimum overhead",
            "duplicates": "no duplicate code", "guidelines": "the language's guidelines", "naming": "the project's style"}

REVIEW_FRAME = """You review a developer's {language} changes. First work out what the code is for. Then suggest changes only where they clearly matter under the rules below, judged in their priority order.

{rules}

The project's naming and formatting, as AshCode found them in its code: {convention}

Do not comment on unchanged code unless the change depends on it. At most {limit} suggestions; none is a good answer when nothing matters. Each suggestion needs a concrete reason and, when you can, an exact edit.

Answer with JSON only:
{{"intent": "<one sentence: what this code is for>",
 "suggestions": [{{"rule": "<one of: {rule_ids}>",
   "title": "<imperative, under 70 characters>", "why": "<the concrete problem>",
   "gain": "<the measurable benefit, e.g. O(n^2) -> O(n), one allocation instead of n>",
   "confidence": 0.0, "file": "<path>", "line": 0,
   "edits": [{{"file": "<path>", "old": "<exact current text, unique in the file>", "new": "<replacement>"}}]}}]}}
Rule ids: {rule_meanings}."""


def review_system(convention: str, limit: int, root: Optional[Path] = None, language: str = "cpp",
                  priority: Optional[List[str]] = None) -> str:
    """The review instructions: AshCode's frame around the user's rules files (general.md and
    <language>.md), so every model reviews by the same, editable rules."""
    rules_text = ""
    try:
        from ..config import ash_home
        from ..rules import for_language
        rulesets = for_language(language, root or Path.cwd(), ash_home())
        rules_text = "\n\n".join(f"# {rs.title}\n{rs.body}" for rs in rulesets)
    except Exception:
        rules_text = ""
    order = [r for r in (priority or RULES) if r in RULES]
    from ..rules import display_name
    fallback = FALLBACK_RULES if language == "cpp" else ""
    return REVIEW_FRAME.format(language=display_name(language), rules=rules_text or fallback,
                               convention=convention or "none found", limit=limit,
                               rule_ids="|".join(order),
                               rule_meanings=", ".join(f"{r} = {RULE_IDS[r]}" for r in order))


EXPLAIN_SYSTEM = """A {language} build, test or run failed. Explain the cause to the developer in one or two plain sentences, then give the smallest fix as exact edits. Answer with JSON only:
{"why": "<cause>", "fix": {"description": "<what to change>", "edits": [{"file": "<path>", "old": "<exact current text>", "new": "<replacement>"}]}}
Leave "edits" empty when the fix cannot be written as an edit."""


def _json(text: str) -> Optional[Dict[str, Any]]:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    blob = text[start:end + 1]
    for attempt in (blob, re.sub(r",\s*([}\]])", r"\1", blob)):
        try:
            data = json.loads(attempt)
            return data if isinstance(data, dict) else None
        except ValueError:
            continue
    return None


def ask_turn(client: Any, system: str, user: str, max_tokens: int = 1800):
    """One review request; the whole turn (text, usage, cost)."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if getattr(client, "cloud", False):
        # Cloud models think before they answer and the thinking counts toward the limit.
        options = {"max_tokens": 16000, "compaction": False}
    else:
        options = {"temperature": 0.2, "max_tokens": max_tokens, "enable_thinking": False}
    if not hasattr(client, "chat"):          # anything with complete_text() will do
        from ..llm import AssistantTurn
        return AssistantTurn(content=client.complete_text(messages, options=options))
    return client.chat(messages, tools=None, options=options)


def _ask(client: Any, system: str, user: str, max_tokens: int = 1800) -> str:
    return ask_turn(client, system, user, max_tokens).content


def _numbered(lines: List[str], start: int, end: int) -> str:
    width = len(str(end))
    return "\n".join(f"{i:>{width}}| {lines[i - 1]}" for i in range(start, end + 1))


def _function_span(lines: List[str], n: int) -> Tuple[int, int]:
    """The enclosing function (or a window) around line n, 1-based inclusive."""
    start = n
    for i in range(n, max(0, n - 80), -1):
        row = lines[i - 1]
        if re.match(r"^\S.*\)\s*(?:const\s*)?(?:noexcept\s*)?(?:override\s*)?\{?\s*$", row) and \
                not re.match(r"^\s*(?:if|for|while|switch)\b", row):
            start = i
            break
    else:
        start = max(1, n - 15)
    depth, seen, end = 0, False, min(len(lines), n + 15)
    for i in range(start, min(len(lines), start + 200) + 1):
        for ch in re.sub(r"//.*", "", lines[i - 1]):
            if ch == "{":
                depth, seen = depth + 1, True
            elif ch == "}":
                depth -= 1
        if seen and depth <= 0 and i >= n:
            end = i
            break
    return start, max(end, n)


def changed_code(ctx: Context, focus: Dict[str, Set[int]], budget: int = 260) -> str:
    parts: List[str] = []
    used = 0
    for rel, changed in sorted(focus.items()):
        path = ctx.resolve(rel)
        lines = ctx.lines(path)
        if not lines:
            continue
        spans: List[Tuple[int, int]] = []
        for n in sorted(changed):
            if n > len(lines) or any(a <= n <= b for a, b in spans):
                continue
            spans.append(_function_span(lines, n))
        for a, b in spans:
            if used + (b - a + 1) > budget:
                b = a + max(0, budget - used) - 1
            if b < a:
                break
            parts.append(f"--- {rel} (lines {a}-{b})\n{_numbered(lines, a, b)}")
            used += b - a + 1
        if used >= budget:
            break
    return "\n\n".join(parts)


def _edits(items: Any, default_file: str) -> List[Edit]:
    out: List[Edit] = []
    for e in items or []:
        if isinstance(e, dict) and isinstance(e.get("old"), str) and isinstance(e.get("new"), str) and e["old"]:
            out.append(Edit(str(e.get("file") or default_file), e["old"], e["new"]))
    return out


def _tu_for(ctx: Context, rel: str) -> Optional[Path]:
    p = ctx.resolve(rel)
    if p is None:
        return None
    if p.suffix in CPP_EXT:
        return p
    for q in ctx.project_files():
        if q.suffix in CPP_EXT and re.search(rf'#include\s+"[^"]*{re.escape(p.name)}"', ctx.text(q) or ""):
            return q
    return None


def model_review(client: Any, ctx: Context, report: Report, focus: Dict[str, Set[int]],
                 findings: List[Suggestion], convention: str, settings: Dict[str, Any], language: str = "cpp",
                 verify_fn: Optional[Callable[[Fix], Any]] = None) -> Tuple[str, List[Suggestion]]:
    code = changed_code(ctx, focus)
    if not code.strip():
        return "", []
    limit = int(settings.get("max_suggestions", 3))
    listed = "\n".join(f"- [{s.rule}] {s.file}:{s.line} {s.title} ({s.source})" for s in findings[:25]) or "- none"
    user = review_user(code, listed)
    system = review_system(convention, limit, ctx.root, language, settings.get("priority"))
    answer = _ask(client, system, user)
    data = _json(answer) or {}
    intent = str(data.get("intent") or "").strip()
    out: List[Suggestion] = []
    for item in data.get("suggestions") or []:
        if not isinstance(item, dict):
            continue
        rule = str(item.get("rule", "")).strip().lower()
        if rule not in RULES:
            continue
        try:
            conf = max(0.0, min(1.0, float(item.get("confidence", 0.6))))
            line = int(item.get("line") or 0)
        except (TypeError, ValueError):
            conf, line = 0.6, 0
        rel = str(item.get("file") or "")
        s = Suggestion(rule, str(item.get("title", "")).strip()[:90], rel, line, why=str(item.get("why", "")).strip(),
                       gain=str(item.get("gain", "")).strip(), confidence=conf, source="model",
                       check="model-" + rule)
        edits = _edits(item.get("edits"), rel)
        if edits:
            s.fix = Fix(s.title, edits, source="model")
            if verify_fn is not None:
                verify_fn(s.fix)
            else:
                verify(s.fix, _tu_for(ctx, rel), ctx)
            if s.fix.verified is False:
                s.fix = None
                s.confidence -= 0.3
        if s.title:
            out.append(s)
    return intent, out


def review_user(code: str, findings: str = "- none") -> str:
    return (f"Changed code:\n\n{code}\n\nFindings from the compiler and checkers (keep, drop or improve them; "
            f"do not repeat them unless you add an edit):\n{findings}")


def model_explain(client: Any, ctx: Context, report: Report, limit: int = 2) -> None:
    """For errors the catalog does not cover (or could not fix): a plain cause and a checked fix."""
    from ..rules import display_name
    language = report.language or "cpp"
    system = EXPLAIN_SYSTEM.replace("{language}", display_name(language))
    todo = [d for d in report.errors if not d.extra.get("follower") and (not d.code or not d.fix)][:limit]
    for d in todo:
        f, l, c = d.where
        path = ctx.resolve(f) if f else None
        lines = ctx.lines(path)
        context = _numbered(lines, max(1, l - 8), min(len(lines), l + 8)) if lines and l else ""
        notes = "\n".join(f"note: {n.message}" for n in d.notes[:4])
        user = (f"Command: {report.command}\nError at {f}:{l}:{c}: {d.message}\n{notes}\n"
                f"{('Catalog hint: ' + d.why) if d.why else ''}\n\n{('--- ' + f) if context else ''}\n{context}")
        try:
            data = _json(_ask(client, system, user, max_tokens=900)) or {}
        except Exception:
            return
        why = str(data.get("why") or "").strip()
        if why and (not d.code or d.kind == "runtime"):
            d.why = why          # a crash or a failed test: the model's reading of this case beats the generic text
        fix = data.get("fix") if isinstance(data.get("fix"), dict) else None
        if fix and not d.fix:
            edits = _edits(fix.get("edits"), f)
            if edits:
                proposal = Fix(str(fix.get("description") or "apply the model's fix"), edits, source="model")
                if language == "csharp":
                    from .dotnet import verify as verify_dotnet
                    verify_dotnet(proposal, ctx, d)
                else:
                    verify(proposal, _tu_for(ctx, f) if f else None, ctx, d)
                if proposal.verified is not False:
                    d.fix = proposal
            elif fix.get("description") and not d.help:
                d.help = str(fix["description"])
    if language == "csharp":
        from .dotnet import close_scratch
        close_scratch(ctx)
