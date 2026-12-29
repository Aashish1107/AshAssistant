import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ashai import catalog  # noqa: E402
from ashai.colibri import Colibri  # noqa: E402
from ashai.hardware import GPU, Hardware, detect  # noqa: E402
from ashai.memory import build_plan  # noqa: E402


def machine(ram=32, free=None, vram=0, disk=500):
    gpus = [GPU("RTX", "nvidia", vram)] if vram else []
    return Hardware("Linux", "x86_64", 16, ram, free or ram * 0.8, disk, "/models", gpus)


class CatalogTests(unittest.TestCase):
    def test_picks_by_hardware(self):
        # A plain 16 GB laptop: the 3B-active Qwen models are what runs.
        pick = catalog.pick(catalog.candidates_offline(machine(ram=15.6, disk=100)), "balanced")
        self.assertIn(pick.model_id, ("qwen36-35b", "qwen3-coder-30b"))
        # 64 GB + a 24 GB card: Qwen3.8-Flash-Next, half on the card.
        pick = catalog.pick(catalog.candidates_offline(machine(ram=64, vram=24, disk=200)), "balanced")
        self.assertTrue(pick.model_id.startswith("qwen38-flash-next-iq"))
        # "max" takes the most capable model that fits, however slowly it streams.
        pick = catalog.pick(catalog.candidates_offline(machine(ram=32, disk=2000)), "max")
        self.assertEqual(pick.model_id, "kimi-k3.1-pro")
        # Too little disk for anything.
        self.assertIsNone(catalog.pick(catalog.candidates_offline(machine(ram=32, disk=5)), "balanced"))

    def test_colibri_rows_filter_out_models_without_tools(self):
        rows = [
            {"id": "inkling2-mini-iq2", "family": "inkling", "fits": True, "recommended": True,
             "download_gb": 9.1, "estimate": {"tok_s": 11.8, "tier": "ram"}},
            {"id": "qwen36-35b", "family": "qwen36", "fits": True, "download_gb": 23.1,
             "estimate": {"tok_s": 9.5, "tier": "ram"}},
            {"id": "qwen-image-2.1", "family": "qwen_image", "kind": "image", "fits": True},
            {"id": "glm-5.2", "family": "glm", "fits": False, "reason": "needs disk"},
        ]
        cands = catalog.candidates_from_colibri(rows)
        self.assertEqual([c.model_id for c in cands], ["qwen36-35b", "glm-5.2"])
        self.assertEqual(catalog.pick(cands).model_id, "qwen36-35b")
        self.assertTrue(catalog.supports_tools("glm-5.2"))
        self.assertFalse(catalog.supports_tools("x", family="olmoe"))


class MemoryTests(unittest.TestCase):
    def test_profiles(self):
        lean = build_plan("lean")
        self.assertFalse(lean.auto_tier)
        self.assertEqual(lean.env["CAP_RAISE"], "0")
        self.assertEqual(lean.env["AUTOPIN"], "0")
        balanced = build_plan("balanced")
        self.assertTrue(balanced.auto_tier)
        self.assertEqual(balanced.env["PIN"], "auto")
        speed = build_plan("speed", machine(ram=64, free=40))
        self.assertEqual(speed.env["PIN_GB"], "20")
        custom = build_plan("lean", ram_gb=6, cap=4, prefetch=True, direct=True)
        self.assertEqual(custom.args, ["--ram", "6", "--cap", "4"])
        self.assertEqual((custom.env["PILOT"], custom.env["DIRECT"]), ("1", "1"))

    def test_serve_command_from_setup_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["COLI_SETUP_HOME"] = tmp
            try:
                cfg = {"status": "ready", "model_dir": "/m/qwen36", "launcher": "/c/coli",
                       "env": {"COLI_VULKAN": "1", "PIN": "old"},
                       "args": ["web", "--model", "/m/qwen36", "--host", "127.0.0.1", "--port", "8000",
                                "--auto-tier"],
                       "port": 8000, "urls": {"openai_base_url": "http://127.0.0.1:8000/v1"}}
                Path(tmp, "setup.json").write_text(json.dumps(cfg))
                mgr = Colibri(Path(tmp) / "colibri")
                argv, env = mgr.serve_command(build_plan("lean", cap=8), ctx=32768)
                self.assertEqual(argv[1:3], ["/c/coli", "serve"])
                self.assertNotIn("--auto-tier", argv)
                self.assertIn("--cap", argv)
                self.assertEqual(argv[argv.index("--ctx") + 1], "32768")
                self.assertEqual(env["COLI_VULKAN"], "1")
                self.assertEqual(env["CAP_RAISE"], "0")
                argv, env = mgr.serve_command(build_plan("balanced"))
                self.assertIn("--auto-tier", argv)
                self.assertEqual(env.get("PIN"), os.environ.get("PIN", "auto"))
                self.assertEqual(mgr.base_url(), "http://127.0.0.1:8000/v1")
            finally:
                del os.environ["COLI_SETUP_HOME"]


class HardwareTests(unittest.TestCase):
    def test_detect_runs(self):
        hw = detect()
        self.assertGreater(hw.cpu_cores, 0)
        self.assertGreaterEqual(hw.ram_total_gb, 0)
        self.assertIn("RAM", hw.describe())


if __name__ == "__main__":
    unittest.main()


class PatchTests(unittest.TestCase):
    def test_apply_revert_and_conflict(self):
        import subprocess
        import ashai.colibri as colibri_mod
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "colibri"
            (repo / "c").mkdir(parents=True)
            (repo / "c" / "coli").write_text("print('coli')\n")
            (repo / "c" / "engine.c").write_text("int main(void){return 0;}\n")
            run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, check=True)
            run("init", "-q")
            run("-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
            run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")
            patches = Path(tmp) / "patches"
            patches.mkdir()
            (repo / "c" / "engine.c").write_text("int main(void){return 1;}\n")
            diff = subprocess.run(["git", "-C", str(repo), "diff"], capture_output=True, text=True).stdout
            run("checkout", "-q", "--", ".")
            (patches / "0001-test.patch").write_text(diff)
            old = colibri_mod.PATCH_DIR
            colibri_mod.PATCH_DIR = patches
            try:
                mgr = Colibri(repo, out=lambda s: None)
                patch = mgr.patches()[0]
                self.assertEqual(mgr.patch_state(patch), "applicable")
                self.assertEqual(mgr.apply_patches(), {"0001-test.patch": "applied"})
                self.assertIn("return 1", (repo / "c" / "engine.c").read_text())
                self.assertEqual(mgr.apply_patches(), {"0001-test.patch": "applied"})   # idempotent
                mgr.revert_patches()
                self.assertEqual(mgr.patch_state(patch), "applicable")
                (repo / "c" / "engine.c").write_text("int main(void){return 7;}\n")     # upstream moved
                self.assertEqual(mgr.apply_patches(), {"0001-test.patch": "conflict"})
            finally:
                colibri_mod.PATCH_DIR = old

    def test_shipped_patch_is_a_unified_diff(self):
        shipped = sorted((Path(__file__).resolve().parents[1] / "ashai" / "patches").glob("*.patch"))
        self.assertTrue(shipped)
        text = shipped[0].read_text()
        for path in ("c/qwen36.c", "c/openai_server.py", "c/decode_batch.h", "c/serve_codec.h"):
            self.assertIn(f"+++ b/{path}", text)


class HiddenStateClientTests(unittest.TestCase):
    def test_hidden_state(self):
        from ashcode.llm import ChatClient, LLMError
        from tests.fake_server import FakeLLM
        with FakeLLM([]) as server:
            server.subcall = lambda body: ({"content": "x", "hidden": {"pooling": body["x_colibri_hidden"],
                                                                        "dim": 3, "rows": 1,
                                                                        "embedding": [0.1, 0.2, 0.3]}}
                                           if body.get("x_colibri_hidden") else {"content": "x"})
            client = ChatClient(server.base_url)
            h = client.hidden_state([{"role": "user", "content": "hi"}], "mean")
            self.assertEqual((h["pooling"], h["dim"]), ("mean", 3))
            self.assertEqual(server.requests[-1]["max_tokens"], 1)
            server.subcall = lambda body: {"content": "x"}
            with self.assertRaises(LLMError):
                client.hidden_state([{"role": "user", "content": "hi"}])
