"""Saved conversations: ~/.ashcode/projects/<project>/<session-id>.json"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional


def _project_dir(home: Path, project_root: Path) -> Path:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", project_root.name).strip("-") or "root"
    digest = hashlib.sha1(str(project_root.resolve()).encode("utf-8")).hexdigest()[:8]
    return home / "projects" / f"{slug}-{digest}"


class Session:
    def __init__(self, home: Path, project_root: Path, session_id: Optional[str] = None):
        self.folder = _project_dir(home, project_root)
        self.id = session_id or datetime.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.created = datetime.datetime.now().isoformat(timespec="seconds")

    @property
    def path(self) -> Path:
        return self.folder / f"{self.id}.json"

    def save(self, messages: List[Dict[str, Any]], meta: Dict[str, Any]) -> None:
        if not messages:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        title = next((m["content"] for m in messages
                      if m.get("role") == "user" and isinstance(m.get("content"), str)
                      and not m["content"].startswith(("<tool_response", "[Request", "This session continues"))), "")
        data = {"id": self.id, "created": self.created,
                "updated": datetime.datetime.now().isoformat(timespec="seconds"),
                "title": title[:100], "meta": meta, "messages": messages}
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
        tmp.replace(self.path)

    @staticmethod
    def list(home: Path, project_root: Path) -> List[Dict[str, Any]]:
        folder = _project_dir(home, project_root)
        out = []
        for f in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                with open(f, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                out.append({"id": data.get("id", f.stem), "title": data.get("title", ""),
                            "updated": data.get("updated", ""), "messages": len(data.get("messages", [])),
                            "path": str(f)})
            except (OSError, ValueError):
                continue
        return out

    @staticmethod
    def load(home: Path, project_root: Path, session_id: str) -> Dict[str, Any]:
        folder = _project_dir(home, project_root)
        matches = [f for f in folder.glob("*.json") if f.stem == session_id or f.stem.startswith(session_id)]
        if not matches:
            raise FileNotFoundError(f"no saved session {session_id!r} for this project")
        with open(matches[0], "r", encoding="utf-8") as handle:
            return json.load(handle)
