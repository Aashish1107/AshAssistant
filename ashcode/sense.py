"""Ash-Sense in AshCode: code search by meaning and keywords, and a log watcher.

Both follow VL-JEPA (arXiv 2512.10942): work in an embedding space and spend
decoding (the expensive part on a PC) only when it is needed.

- search: a hybrid of BM25 (keywords, always available) and cosine similarity
  over a small embedding model's vectors (meaning), fused by reciprocal rank.
  Only the best few chunks go back to Ash, not whole files.
- watch: embed each window of a long-running command's output and wake Ash only
  when a window's embedding moves far from the running mean of what came before
  (VL-JEPA's "decode only on significant change"), or when an error appears.

The embedding server is optional: without it, search is BM25 only and the
watcher wakes on errors only.
"""

from __future__ import annotations

import array
import base64
import json
import math
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .tools.search import IGNORED_DIRS, glob_to_regex

INDEX_VERSION = 2
CHUNK_LINES = 48
CHUNK_STEP = 36
MAX_FILE_BYTES = 512 * 1024
MAX_CHUNK_CHARS = 2400
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
ERROR_RE = re.compile(r"\b(error|exception|traceback|failed|failure|fatal|panic|segfault|"
                      r"unhandled|denied|refused|cannot|undefined|not found|assert)\b", re.I)


def tokenize(text: str) -> List[str]:
    out: List[str] = []
    for word in _IDENT.findall(text):
        low = word.lower()
        out.append(low)
        parts = [p.lower() for piece in word.split("_") for p in _CAMEL.findall(piece)]
        if len(parts) > 1:
            out.extend(p for p in parts if len(p) > 1)
    return out


# --------------------------------------------------------------------------
# embeddings
# --------------------------------------------------------------------------

class Embedder:
    """OpenAI-compatible /v1/embeddings client. Vectors are cut to `dims` and
    renormalized (Qwen3-Embedding and EmbeddingGemma are Matryoshka-trained)."""

    def __init__(self, base_url: str, model: str = "", dims: int = 256, query_prefix: str = "",
                 timeout: float = 120):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.dims = dims
        self.query_prefix = query_prefix
        self.timeout = timeout
        self._ok: Optional[bool] = None

    def available(self) -> bool:
        if self._ok is None:
            try:
                self.embed(["ping"])
                self._ok = True
            except Exception:
                self._ok = False
        return bool(self._ok)

    def embed(self, texts: List[str]) -> List[List[float]]:
        body = {"input": texts, "model": self.model or "embedding", "encoding_format": "float"}
        req = urllib.request.Request(self.base_url + "/embeddings", data=json.dumps(body).encode("utf-8"),
                                     method="POST", headers={"Content-Type": "application/json",
                                                             "Authorization": "Bearer local"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        rows = sorted(data.get("data") or [], key=lambda r: r.get("index", 0))
        return [normalize(r["embedding"][: self.dims]) for r in rows]

    def embed_query(self, text: str) -> List[float]:
        return self.embed([self.query_prefix + text])[0]


def normalize(vec: Iterable[float]) -> List[float]:
    v = [float(x) for x in vec]
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def dot(a: List[float], b: List[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _pack(vec: Optional[List[float]]) -> Optional[str]:
    return base64.b64encode(array.array("f", vec).tobytes()).decode("ascii") if vec else None


def _unpack(text: Optional[str]) -> Optional[List[float]]:
    if not text:
        return None
    arr = array.array("f")
    arr.frombytes(base64.b64decode(text))
    return list(arr)


# --------------------------------------------------------------------------
# the code index
# --------------------------------------------------------------------------

class CodeIndex:
    def __init__(self, root: Path, embedder: Optional[Embedder] = None, cache: Optional[Path] = None):
        self.root = root
        self.embedder = embedder
        self.cache = cache or (root / ".ash" / "index" / "chunks.json")
        self.files: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.cache.read_text(encoding="utf-8"))
            if data.get("version") == INDEX_VERSION:
                self.files = data.get("files", {})
        except (OSError, ValueError):
            self.files = {}

    def _save(self) -> None:
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            ignore = self.root / ".ash" / ".gitignore"
            if self.cache.is_relative_to(self.root / ".ash") and not ignore.exists():
                ignore.write_text("# AshCode's local files\nindex/\nsettings.local.json\n", encoding="utf-8")
            tmp = self.cache.with_suffix(".tmp")
            tmp.write_text(json.dumps({"version": INDEX_VERSION, "files": self.files}), encoding="utf-8")
            tmp.replace(self.cache)
        except OSError:
            pass

    def _walk(self) -> Iterable[Path]:
        for folder, dirs, names in os.walk(self.root):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and d != ".ash")
            for name in names:
                yield Path(folder) / name

    @staticmethod
    def _chunks(text: str) -> List[Tuple[int, int, str]]:
        lines = text.splitlines()
        out = []
        start = 0
        while start < len(lines):
            end = min(len(lines), start + CHUNK_LINES)
            out.append((start + 1, end, "\n".join(lines[start:end])))
            if end == len(lines):
                break
            start += CHUNK_STEP
        return out

    def refresh(self, progress: Optional[Callable[[str], None]] = None) -> Dict[str, int]:
        """Index new and changed files (by mtime and size); drop deleted ones."""
        seen = set()
        changed: List[str] = []
        for path in self._walk():
            try:
                st = path.stat()
            except OSError:
                continue
            if st.st_size > MAX_FILE_BYTES or st.st_size == 0:
                continue
            rel = path.relative_to(self.root).as_posix()
            entry = self.files.get(rel)
            seen.add(rel)
            if entry and entry.get("mtime") == st.st_mtime and entry.get("size") == st.st_size:
                continue
            try:
                raw = path.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:4096]:
                continue
            text = raw.decode("utf-8", "replace")
            self.files[rel] = {"mtime": st.st_mtime, "size": st.st_size, "chunks": [
                {"start": a, "end": b, "terms": dict(Counter(tokenize(rel + " " + body))), "vec": None}
                for a, b, body in self._chunks(text)]}
            changed.append(rel)
        for rel in list(self.files):
            if rel not in seen:
                del self.files[rel]
        embedded = self._embed_missing(progress)
        if changed or embedded:
            self._save()
        return {"files": len(self.files), "changed": len(changed), "embedded": embedded}

    def _embed_missing(self, progress: Optional[Callable[[str], None]]) -> int:
        if not self.embedder or not self.embedder.available():
            return 0
        todo: List[Tuple[Dict[str, Any], str]] = []
        for rel, entry in self.files.items():
            missing = [c for c in entry["chunks"] if not c.get("vec")]
            if not missing:
                continue
            try:
                lines = (self.root / rel).read_text("utf-8", "replace").splitlines()
            except OSError:
                continue
            for c in missing:
                body = "\n".join(lines[c["start"] - 1: c["end"]])[:MAX_CHUNK_CHARS]
                todo.append((c, f"{rel}\n{body}"))
        done = 0
        for i in range(0, len(todo), 32):
            batch = todo[i:i + 32]
            try:
                vecs = self.embedder.embed([t for _, t in batch])
            except Exception:
                break
            for (chunk, _), vec in zip(batch, vecs):
                chunk["vec"] = _pack(vec)
            done += len(batch)
            if progress and len(todo) > 64:
                progress(f"embedding code: {done}/{len(todo)} chunks")
        return done

    def search(self, query: str, k: int = 8, path_prefix: str = "", glob: str = "") -> List[Dict[str, Any]]:
        regex = glob_to_regex(glob) if glob else None
        chunks: List[Tuple[str, Dict[str, Any]]] = []
        for rel, entry in self.files.items():
            if path_prefix and not rel.startswith(path_prefix.strip("./")):
                continue
            if regex and not (regex.match(rel) or regex.match(rel.rsplit("/", 1)[-1])):
                continue
            chunks.extend((rel, c) for c in entry["chunks"])
        if not chunks:
            return []
        # BM25 over chunk terms
        q_terms = [t for t in dict.fromkeys(tokenize(query)) if len(t) > 1]
        n = len(chunks)
        avg = sum(sum(c["terms"].values()) for _, c in chunks) / n
        df = Counter(t for _, c in chunks for t in q_terms if t in c["terms"])
        bm25 = []
        for i, (_, c) in enumerate(chunks):
            length = sum(c["terms"].values()) or 1
            score = 0.0
            for t in q_terms:
                tf = c["terms"].get(t, 0)
                if tf:
                    idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                    score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / avg))
            if score > 0:
                bm25.append((score, i))
        bm25.sort(reverse=True)
        ranks: Dict[int, float] = {}
        for rank, (_, i) in enumerate(bm25[:100]):
            ranks[i] = ranks.get(i, 0.0) + 1.0 / (60 + rank)
        # meaning
        dense: List[Tuple[float, int]] = []
        if self.embedder and self.embedder.available():
            try:
                qv = self.embedder.embed_query(query)
                for i, (_, c) in enumerate(chunks):
                    v = _unpack(c.get("vec"))
                    if v:
                        dense.append((dot(qv, v), i))
                dense.sort(reverse=True)
                for rank, (_, i) in enumerate(dense[:100]):
                    ranks[i] = ranks.get(i, 0.0) + 1.0 / (60 + rank)
            except Exception:
                pass
        best = sorted(ranks.items(), key=lambda kv: kv[1], reverse=True)[:k]
        out = []
        for i, score in best:
            rel, c = chunks[i]
            out.append({"path": rel, "start": c["start"], "end": c["end"], "score": round(score, 4)})
        return out

    def snippet(self, hit: Dict[str, Any], query: str, lines: int = 8) -> str:
        try:
            text = (self.root / hit["path"]).read_text("utf-8", "replace").splitlines()
        except OSError:
            return ""
        body = text[hit["start"] - 1: hit["end"]]
        terms = set(tokenize(query))
        marked = [i for i, l in enumerate(body) if terms & set(tokenize(l))]
        first = max(0, (marked[0] if marked else 0) - 2)
        part = body[first: first + lines]
        width = len(str(hit["start"] + first + len(part)))
        return "\n".join(f"{hit['start'] + first + j:>{width}}\t{l[:200]}" for j, l in enumerate(part))


# --------------------------------------------------------------------------
# the watcher
# --------------------------------------------------------------------------

class Watcher:
    """Run a command and report the windows of its output worth Ash's attention."""

    def __init__(self, embedder: Optional[Embedder], window_lines: int = 40, quiet_seconds: float = 2.0,
                 z: float = 3.0, warmup: int = 4):
        self.embedder = embedder if embedder and embedder.available() else None
        self.window_lines = window_lines
        self.quiet_seconds = quiet_seconds
        self.z = z
        self.warmup = warmup
        self.mean: Optional[List[float]] = None
        self.dists: List[float] = []
        self.windows = 0
        self.wakes = 0

    def judge(self, text: str) -> Optional[str]:
        """Why this window should wake Ash, or None."""
        self.windows += 1
        error = ERROR_RE.search(text)
        reason = None
        if self.embedder:
            try:
                v = self.embedder.embed([text[-MAX_CHUNK_CHARS:]])[0]
            except Exception:
                v = None
            if v is not None:
                if self.mean is not None:
                    dist = 1.0 - dot(self.mean, v)
                    if len(self.dists) >= self.warmup:
                        mu = sum(self.dists) / len(self.dists)
                        sd = math.sqrt(sum((d - mu) ** 2 for d in self.dists) / len(self.dists)) or 1e-3
                        if dist > mu + self.z * sd:
                            reason = f"the output changed meaning (distance {dist:.3f}, usual {mu:.3f}±{sd:.3f})"
                    self.dists.append(dist)
                    self.dists = self.dists[-200:]
                    self.mean = normalize([0.9 * a + 0.1 * b for a, b in zip(self.mean, v)])
                else:
                    self.mean = v
        if error and reason is None:
            reason = f"it reported {error.group(0)!r}"
        if reason:
            self.wakes += 1
        return reason

    def run(self, command: str, cwd: Path, on_wake: Callable[[str, str], None],
            on_tick: Optional[Callable[[int, int], None]] = None, stop: Optional[threading.Event] = None) -> int:
        proc = subprocess.Popen(command, shell=True, cwd=str(cwd), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        lines: List[str] = []
        lock = threading.Lock()
        last = [time.monotonic()]

        def reader() -> None:
            assert proc.stdout
            for raw in proc.stdout:
                with lock:
                    lines.append(raw.decode("utf-8", "replace").rstrip("\n"))
                    last[0] = time.monotonic()

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        try:
            while True:
                time.sleep(0.2)
                done = proc.poll() is not None and not thread.is_alive()
                with lock:
                    ready = len(lines) >= self.window_lines or (
                        lines and (time.monotonic() - last[0] > self.quiet_seconds or done))
                    window = lines[: self.window_lines] if ready else []
                    if ready:
                        del lines[: len(window)]
                if window:
                    text = "\n".join(window)
                    reason = self.judge(text)
                    if reason:
                        on_wake(text, reason)
                    if on_tick:
                        on_tick(self.windows, self.wakes)
                if done and not lines:
                    break
                if stop is not None and stop.is_set():
                    break
        finally:
            if proc.poll() is None:
                proc.kill()
            code = proc.wait()
            thread.join(timeout=2)
            if proc.stdout:
                proc.stdout.close()
        return code
