"""What Ash-Check finds: diagnostics, fixes, suggestions and the report that holds them."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# Rule order decided with the user (first wins when rules conflict).
RULES = ("correct", "leaks", "overhead", "duplicates", "guidelines", "naming")
RULE_TITLES = {"correct": "correctness", "leaks": "no leaks", "overhead": "minimum overhead",
               "duplicates": "no duplicate code", "guidelines": "C++ Core Guidelines",
               "naming": "project style"}
GUIDELINES = {"cpp": "C++ Core Guidelines", "csharp": ".NET guidelines"}


def rule_title(rule: str, language: str = "cpp") -> str:
    if rule == "guidelines":
        return GUIDELINES.get(language, "the language's guidelines")
    return RULE_TITLES.get(rule, rule)


@dataclass
class Edit:
    """Replace `old` with `new` in `file`. With `line`, only on that line (1-based); `old` may be ""
    to insert `new` at the start of that line."""
    file: str
    old: str
    new: str
    line: int = 0
    col: int = 0               # with line: `old` must start at this column (1-based)

    def to_dict(self) -> Dict[str, Any]:
        return {"file": self.file, "old": self.old, "new": self.new, "line": self.line, "col": self.col}


@dataclass
class Fix:
    description: str
    edits: List[Edit]
    verified: Optional[bool] = None        # True: compiles; False: tried, did not; None: not tried
    verify_note: str = ""                  # "compiles", "fixes this error", "rebuild to check"
    source: str = "rule"                   # rule (deterministic) | model

    def to_dict(self) -> Dict[str, Any]:
        return {"description": self.description, "edits": [e.to_dict() for e in self.edits],
                "verified": self.verified, "verify_note": self.verify_note, "source": self.source}


@dataclass
class Note:
    message: str
    file: str = ""
    line: int = 0
    col: int = 0
    excerpt: List[str] = field(default_factory=list)


@dataclass
class Diagnostic:
    kind: str                  # compile | link | build | runtime | lint
    severity: str              # error | warning | note
    message: str
    file: str = ""
    line: int = 0
    col: int = 0
    flag: str = ""             # -Wsign-compare, cppcoreguidelines-owning-memory, missingReturn
    tool: str = "gcc"          # gcc | ld | cmake | make | runtime | asan | ubsan | lsan | valgrind | drmemory
                               # | clang-tidy | cppcheck | ash
    context: List[str] = field(default_factory=list)   # "In function 'int main()'", instantiation chain
    user_frame: Optional[Tuple[str, int, int]] = None  # the user's own line when the error is in a library
    excerpt: List[str] = field(default_factory=list)   # source/caret lines as the tool printed them
    notes: List[Note] = field(default_factory=list)
    followers: List["Diagnostic"] = field(default_factory=list)   # errors that follow from this one
    code: str = ""             # Ash code from the catalog, e.g. C0107
    title: str = ""
    why: str = ""
    help: str = ""
    rule: str = ""             # one of RULES for review findings
    fix: Optional[Fix] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def where(self) -> Tuple[str, int, int]:
        """The location to show: the user's own line when the error is deep in a library."""
        if self.user_frame:
            return self.user_frame
        return self.file, self.line, self.col

    def to_dict(self) -> Dict[str, Any]:
        f, l, c = self.where
        return {"kind": self.kind, "severity": self.severity, "code": self.code, "title": self.title,
                "message": self.message, "file": f, "line": l, "col": c, "flag": self.flag, "tool": self.tool,
                "why": self.why, "help": self.help, "rule": self.rule,
                "notes": [n.message for n in self.notes], "followers": len(self.followers),
                "fix": self.fix.to_dict() if self.fix else None}


@dataclass
class Suggestion:
    """A review finding: style, leaks, overhead, duplicates. Shown only when it matters."""
    rule: str
    title: str
    file: str = ""
    line: int = 0
    why: str = ""
    gain: str = ""
    confidence: float = 0.7
    source: str = "ash"        # ash | clang-tidy | cppcheck | gcc | model | valgrind | drmemory
    check: str = ""            # the tool's check name, for ignoring and mapping
    fix: Optional[Fix] = None
    id: str = ""

    def fingerprint(self, line_text: str = "") -> str:
        import hashlib
        key = f"{self.rule}|{self.check or self.title}|{self.file}|{line_text.strip()}"
        return hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:10]

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "rule": self.rule, "title": self.title, "file": self.file, "line": self.line,
                "why": self.why, "gain": self.gain, "confidence": self.confidence, "source": self.source,
                "check": self.check, "fix": self.fix.to_dict() if self.fix else None}


@dataclass
class Report:
    command: str
    exit_code: int
    language: str = ""                 # "cpp" or "csharp": the pack that recognised the command or output
    phase: str = ""                    # configure | build | link | run | unknown
    diagnostics: List[Diagnostic] = field(default_factory=list)
    suggestions: List[Suggestion] = field(default_factory=list)
    hidden_suggestions: int = 0        # found but below the "only when needed" bar
    intent: str = ""                   # the model's one-line reading of what the code is for
    explanation: str = ""              # the model's explanation of the errors
    convention: str = ""               # the naming convention the review used
    notes: List[str] = field(default_factory=list)     # tool hints ("clang-tidy not installed")
    cwd: str = ""
    analyzer: List[Diagnostic] = field(default_factory=list)   # C# analyzer warnings, for the review

    @property
    def errors(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "error"]

    @property
    def warnings(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "warning"]

    @property
    def failed(self) -> bool:
        return self.exit_code != 0 or bool(self.errors)

    def fixes(self) -> List[Tuple[str, Fix]]:
        """Numbered fixes: errors first, then suggestions (what /fix N applies)."""
        out: List[Tuple[str, Fix]] = []
        for d in self.diagnostics:
            if d.fix:
                out.append((d.code or d.title or d.message[:40], d.fix))
        for s in self.suggestions:
            if s.fix:
                out.append((s.title, s.fix))
        return out

    def to_dict(self) -> Dict[str, Any]:
        return {"command": self.command, "exit_code": self.exit_code, "language": self.language,
                "phase": self.phase, "errors": len(self.errors), "warnings": len(self.warnings),
                "diagnostics": [d.to_dict() for d in self.diagnostics],
                "suggestions": [s.to_dict() for s in self.suggestions],
                "hidden_suggestions": self.hidden_suggestions, "intent": self.intent,
                "explanation": self.explanation, "notes": self.notes}

    def summary_for_model(self, limit: int = 12) -> str:
        """A compact text version for the agent (instead of hundreds of raw lines)."""
        lines = [f"Ash-Check ({self.language or 'unknown language'}, {self.phase or 'run'}): exit code "
                 f"{self.exit_code}, {len(self.errors)} error(s), {len(self.warnings)} warning(s)."]
        for d in self.diagnostics[:limit]:
            f, l, c = d.where
            loc = f"{f}:{l}:{c}" if f else ""
            head = f"- {d.severity} {d.code or ''} {loc}: {d.message}".replace("  ", " ")
            lines.append(head)
            if d.why:
                lines.append(f"  why: {d.why}")
            if d.fix:
                state = {True: "verified: compiles", False: "did not compile", None: "not verified"}[d.fix.verified]
                lines.append(f"  proposed fix ({state}): {d.fix.description}")
            if d.followers:
                lines.append(f"  ({len(d.followers)} more error(s) follow from this one)")
        for s in self.suggestions[:limit]:
            lines.append(f"- suggestion [{s.rule}] {s.file}:{s.line}: {s.title}" + (f" ({s.why})" if s.why else ""))
        return "\n".join(lines)
