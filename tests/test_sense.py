import hashlib
import json
import math
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ashai.sense import pick_asset  # noqa: E402
from ashcode.sense import CodeIndex, Embedder, Watcher, tokenize  # noqa: E402
from ashcode.tools import ToolContext, ToolRegistry, default_tools  # noqa: E402

SYNONYMS = {"backoff": "delay", "wait": "delay", "pause": "delay", "sleep": "delay",
            "credentials": "login", "password": "login", "signin": "login"}


def fake_vector(text, dims=64):
    """A stand-in embedding: hashed words with synonyms folded together, so
    similarity follows meaning a little beyond the literal words."""
    v = [0.0] * dims
    for word in tokenize(text):
        word = SYNONYMS.get(word, word)
        h = int(hashlib.md5(word.encode()).hexdigest(), 16)
        v[h % dims] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class FakeEmbeddings:
    def __init__(self):
        self.calls = 0
        owner = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.calls += 1
                data = [{"index": i, "embedding": fake_vector(t)} for i, t in enumerate(body["input"])]
                out = json.dumps({"data": data}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class SenseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        files = {
            "net/transport.py": "RETRY_DELAY_SECONDS = 2.75\n\ndef send(req):\n    return req\n",
            "auth/session.py": "def check_login(user, pw):\n    return user.login_ok(pw)\n",
            "util/strings.py": "def slugify(text):\n    return text.lower()\n",
        }
        for i in range(30):
            files[f"misc/mod_{i}.py"] = f"def helper_{i}(x):\n    return x + {i}\n"
        for name, text in files.items():
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        self.emb = FakeEmbeddings()

    def tearDown(self):
        self.emb.close()
        self.tmp.cleanup()

    def test_tokenize_splits_identifiers(self):
        self.assertIn("retry", tokenize("RETRY_DELAY_SECONDS"))
        self.assertIn("parse", tokenize("parseConfigFile"))

    def test_meaning_finds_what_keywords_miss(self):
        index = CodeIndex(self.root, Embedder(self.emb.url, dims=64))
        stats = index.refresh()
        self.assertEqual(stats["files"], 33)
        self.assertGreater(stats["embedded"], 0)
        # "backoff" never appears in the code; the embedding folds it into "delay".
        hits = index.search("retry backoff in seconds", k=3)
        self.assertEqual(hits[0]["path"], "net/transport.py")
        hits = CodeIndex(self.root, None).search("retry backoff in seconds", k=3)  # cache, keywords only
        self.assertEqual(hits[0]["path"], "net/transport.py")                      # "retry" still matches
        self.assertEqual(CodeIndex(self.root, None).search("password credentials"), [])
        dense = index.search("password credentials", k=2)
        self.assertEqual(dense[0]["path"], "auth/session.py")

    def test_incremental_refresh_and_cache(self):
        index = CodeIndex(self.root, Embedder(self.emb.url, dims=64))
        index.refresh()
        calls = self.emb.calls
        again = CodeIndex(self.root, Embedder(self.emb.url, dims=64)).refresh()
        self.assertEqual(again["changed"], 0)
        self.assertEqual(again["embedded"], 0)
        (self.root / "util" / "strings.py").write_text("def slugify(text):\n    return '-'.join(text.split())\n")
        third = index.refresh()
        self.assertEqual(third["changed"], 1)
        self.assertGreater(self.emb.calls, calls)

    def test_search_tool_works_without_embedder(self):
        ctx = ToolContext(cwd=self.root, project_root=self.root)
        ctx.make_code_index = lambda: CodeIndex(self.root, Embedder("http://127.0.0.1:9/v1"))
        tool = ToolRegistry(default_tools(search=True)).get("search_code")
        result = tool.run({"query": "slugify text"}, ctx)
        self.assertIn("util/strings.py:1-", result.output)
        self.assertIn("keywords only", result.output)

    def test_watcher_wakes_on_change_and_errors(self):
        watcher = Watcher(Embedder(self.emb.url, dims=64), z=3.0, warmup=3)
        steady = "GET /api/items 200 12ms\nGET /api/items 200 11ms\nheartbeat ok"
        reasons = [watcher.judge(steady) for _ in range(8)]
        self.assertTrue(all(r is None for r in reasons))
        self.assertIsNotNone(watcher.judge("database migration started: altering table users add column email"))
        self.assertIsNotNone(watcher.judge("Traceback: KeyError in handler, request failed"))
        plain = Watcher(None)
        self.assertIsNone(plain.judge("all good"))
        self.assertIsNotNone(plain.judge("fatal: something broke"))

    def test_watcher_runs_a_command(self):
        woke = []
        code = Watcher(None, window_lines=5, quiet_seconds=0.3).run(
            f'{sys.executable} -c "import time\nfor i in range(12): print(\'tick\', i)\nprint(\'ERROR boom\')"',
            self.root, lambda text, reason: woke.append(text))
        self.assertEqual(code, 0)
        self.assertTrue(any("ERROR boom" in t for t in woke))

    def test_pick_llama_cpp_asset(self):
        assets = [{"name": n} for n in (
            "llama-b7000-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip",
            "llama-b7000-bin-win-cpu-x64.zip", "llama-b7000-bin-win-vulkan-x64.zip",
            "llama-b7000-bin-ubuntu-x64.zip", "llama-b7000-bin-ubuntu-vulkan-x64.zip",
            "llama-b7000-bin-macos-arm64.zip")]
        self.assertEqual(pick_asset(assets, "Windows", "AMD64")["name"], "llama-b7000-bin-win-cpu-x64.zip")
        self.assertEqual(pick_asset(assets, "Linux", "x86_64")["name"], "llama-b7000-bin-ubuntu-x64.zip")
        self.assertEqual(pick_asset(assets, "Darwin", "arm64")["name"], "llama-b7000-bin-macos-arm64.zip")


if __name__ == "__main__":
    unittest.main()
