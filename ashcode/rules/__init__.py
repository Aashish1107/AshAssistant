"""Coding rules as Markdown files, given to whichever model AshCode uses.

Where a rules file comes from (the first that exists wins, file by file):
    <project>/.ash/rules/<lang>.md     this project (commit it to share it)
    ~/.ashcode/rules/<lang>.md         all your projects
    ashcode/rules/<lang>.md            the defaults that ship with AshCode

general.md applies to every language; <lang>.md (cpp.md, python.md, …) adds what the rules mean
in that language. A file starts with a small header between --- lines:
    language, title, extensions (which files are this language), markers (files that say a
    project uses it, e.g. CMakeLists.txt), priority (the rule ids in order, used by Ash-Check),
    max_suggestions.
The body is plain Markdown, written for the model: it goes into AshCode's instructions and into
Ash-Check's reviews, every request, for every model. /rules shows, edits and checks them.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

SHIPPED = Path(__file__).resolve().parent
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "build", "dist", "out", "target", ".venv", "venv",
             "__pycache__", ".ash", ".idea", ".vscode", "third_party", "external", "vendor", "cmake-build-debug",
             "cmake-build-release"}
MAX_CHARS = 16000
# what people type -> the file's name (a "#" in a file name breaks links and some shells)
ALIASES = {"c#": "csharp", "cs": "csharp", "c-sharp": "csharp", "c++": "cpp", "cxx": "cpp", "cc": "cpp"}
NAMES = {"cpp": "C++", "csharp": "C#", "python": "Python", "rust": "Rust", "javascript": "JavaScript",
         "typescript": "TypeScript", "java": "Java", "go": "Go", "general": "general"}


def normalize(language: str) -> str:
    language = (language or "").strip().lower()
    return ALIASES.get(language, language)


def display_name(language: str) -> str:
    return NAMES.get(language, language)


@dataclass
class Ruleset:
    language: str
    path: Path
    source: str                      # "project" | "user" | "built-in"
    header: Dict[str, str] = field(default_factory=dict)
    body: str = ""

    @property
    def title(self) -> str:
        return self.header.get("title") or self.language

    def describe(self) -> str:
        return self.path.name + ("" if self.source == "built-in" else f" ({self.source})")

    def list(self, key: str) -> List[str]:
        raw = self.header.get(key, "")
        return [x.strip() for x in raw.replace(",", " ").split() if x.strip()]

    @property
    def priority(self) -> List[str]:
        return [x.strip() for x in self.header.get("priority", "").split(",") if x.strip()]

    def setting(self, key: str, default: Any = None) -> Any:
        value = self.header.get(key)
        if value is None:
            return default
        if isinstance(default, int):
            try:
                return int(value)
            except ValueError:
                return default
        return value


def parse(text: str) -> tuple:
    """(header dict, body) of a rules file."""
    header: Dict[str, str] = {}
    body = text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            for line in text[3:end].splitlines():
                key, sep, value = line.partition(":")
                if sep and key.strip():
                    header[key.strip().lower()] = value.strip()
            body = text[end + 4:].lstrip("\n")
    return header, body.strip()


def folders(project_root: Optional[Path], home: Optional[Path]) -> List[tuple]:
    out = []
    if project_root is not None:
        out.append(("project", Path(project_root) / ".ash" / "rules"))
    if home is not None:
        out.append(("user", Path(home) / "rules"))
    out.append(("built-in", SHIPPED))
    return out


def load(language: str, project_root: Optional[Path] = None, home: Optional[Path] = None) -> Optional[Ruleset]:
    language = normalize(language)
    for source, folder in folders(project_root, home):
        path = folder / f"{language}.md"
        if path.is_file():
            try:
                text = path.read_text("utf-8", "replace")
            except OSError:
                continue
            header, body = parse(text)
            if len(body) > MAX_CHARS:
                body = body[:MAX_CHARS] + "\n…[the rest of this rules file was cut: keep rules files short]"
            return Ruleset(language, path, source, header, body)
    return None


def languages(project_root: Optional[Path], home: Optional[Path]) -> Dict[str, Ruleset]:
    """Every language that has a rules file anywhere (general excluded)."""
    found: Dict[str, Ruleset] = {}
    for _, folder in folders(project_root, home):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.md")):
            lang = path.stem
            if lang != "general" and lang not in found:
                rs = load(lang, project_root, home)
                if rs:
                    found[lang] = rs
    return found


_detected: Dict[str, List[str]] = {}


def detect(project_root: Path, home: Optional[Path] = None, limit: int = 4000) -> List[str]:
    """The project's languages that have rules: by marker files, then by counting source files."""
    key = str(project_root)
    if key in _detected:
        return _detected[key]
    known = languages(project_root, home)
    counts: Dict[str, int] = {}
    ext_map: Dict[str, str] = {}
    for lang, rs in known.items():
        for ext in rs.list("extensions"):
            ext_map.setdefault(ext.lower(), lang)
        for marker in rs.list("markers"):
            # a marker may be a pattern: *.csproj (C# projects are named after themselves)
            found = any(project_root.glob(marker)) if any(ch in marker for ch in "*?[") else \
                (project_root / marker).exists()
            if found:
                counts[lang] = counts.get(lang, 0) + 1000
    seen = 0
    for dirpath, dirnames, filenames in os.walk(project_root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for name in filenames:
            lang = ext_map.get(os.path.splitext(name)[1].lower())
            if lang:
                counts[lang] = counts.get(lang, 0) + 1
            seen += 1
        if seen > limit:
            break
    # a language counts when it has a marker or a few files (one stray .h is not a C++ project)
    result = sorted((l for l, n in counts.items() if n >= 3), key=lambda l: -counts[l])
    _detected[key] = result
    return result


def forget_detection() -> None:
    _detected.clear()


def active(project_root: Path, home: Optional[Path]) -> List[Ruleset]:
    """general.md plus the project's languages' files, in that order."""
    out = []
    general = load("general", project_root, home)
    if general:
        out.append(general)
    for lang in detect(project_root, home):
        rs = load(lang, project_root, home)
        if rs:
            out.append(rs)
    return out


def for_language(language: str, project_root: Path, home: Optional[Path]) -> List[Ruleset]:
    """general.md and <language>.md (Ash-Check's review of that language)."""
    out = [r for r in (load("general", project_root, home), load(language, project_root, home)) if r]
    return out


def prompt_section(rulesets: List[Ruleset]) -> str:
    """The rules as they go into the model's instructions."""
    if not rulesets:
        return ""
    parts = ["# Coding rules\nFollow these when you write or review code. They come from the user's rules files."]
    for rs in rulesets:
        parts.append(f"## {rs.title} ({rs.path})\n{_demote(rs.body)}")
    return "\n\n".join(parts)


def _demote(body: str) -> str:
    """Headings one level down, so the rules sit under AshCode's own sections."""
    return "\n".join(("##" + line) if line.startswith("#") else line for line in body.splitlines())


def fingerprint(rulesets: List[Ruleset]) -> str:
    h = hashlib.sha256()
    for rs in rulesets:
        h.update(rs.language.encode())
        h.update(b"\0")
        h.update(rs.body.encode())
        h.update(b"\0")
    return h.hexdigest()[:12]


# --------------------------------------------------------------------------
# /rules
# --------------------------------------------------------------------------

def command(app: Any, rest: str) -> None:
    ui = app.ui
    root, home = app.config.project_root, app.config.home
    words = rest.split()
    verb = words[0] if words else ""
    forget_detection()
    if verb in ("", "list", "show"):
        rulesets = active(root, home)
        if not rulesets:
            ui.out("  No rules files apply to this project.")
        for rs in rulesets:
            ui.out(f"  {rs.title}: {rs.path}  [{rs.source}]")
        other = [l for l in languages(root, home) if l not in {r.language for r in rulesets}]
        if other:
            ui.out(f"  also available: {', '.join(other)} (used when the project has those files)")
        ui.out("  /rules edit [lang] makes your own copy to edit · /rules check tests the current model with them")
        return
    if verb == "edit":
        lang = normalize(words[1]) if len(words) > 1 else (detect(root, home) or ["general"])[0]
        where = ui.choose(f"Edit the {lang} rules for…", [
            ("This project only (.ash/rules/; commit it to share it)", "project"),
            ("All my projects (~/.ashcode/rules/)", "user"), ("Cancel", None)], cancel=None)
        if not where:
            return
        folder = (Path(root) / ".ash" / "rules") if where == "project" else (Path(home) / "rules")
        target = folder / f"{lang}.md"
        if not target.exists():
            current = load(lang, root, home)
            folder.mkdir(parents=True, exist_ok=True)
            if current:
                shutil.copyfile(current.path, target)
            else:
                target.write_text(f"---\nlanguage: {lang}\ntitle: {lang} rules\nextensions: \n---\n# {lang}\n\n", "utf-8")
            ui.info(f"  copied the current {lang} rules to {target}")
        app.hand_over(_editor_command(target))
        if app.agent:
            app.agent.rebuild_system_prompt()
        ui.info(f"  {target.name} is in use from the next message. /rules check tests the model with it.")
        return
    if verb == "check":
        from . import check
        lang = normalize(words[1]) if len(words) > 1 else ""
        check.run_for(app, lang or None, ask=False)
        return
    ui.error("  /rules · /rules edit [lang] · /rules check [lang]")


def _editor_command(path: Path) -> str:
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    quoted = f'"{path}"'
    if editor:
        return f"{editor} {quoted}"
    if os.name == "nt":
        return f"notepad {quoted}"
    for name in ("nano", "vim", "vi"):
        if shutil.which(name):
            return f"{name} {quoted}"
    return f"vi {quoted}"
