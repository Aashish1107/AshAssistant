import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ashcode.permissions import Permissions, is_safe_command, rule_matches, suggest_bash_rule  # noqa: E402
from ashcode.tools import ToolContext, ToolError, ToolRegistry, default_tools  # noqa: E402
from ashcode.tools.search import glob_to_regex  # noqa: E402


class ToolsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ctx = ToolContext(cwd=self.root, project_root=self.root)
        self.reg = ToolRegistry(default_tools())
        (self.root / "src").mkdir()
        (self.root / "src" / "main.py").write_text("import os\n\ndef main():\n    print('hi')\n")
        (self.root / "src" / "util.ts").write_text("export const x = 1;\n")
        (self.root / "README.md").write_text("# demo\n")
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules" / "junk.py").write_text("print('junk')\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, name, **args):
        return self.reg.get(name).run(args, self.ctx)

    def test_read_numbers_lines_and_pages(self):
        out = self.run_tool("read_file", path="src/main.py").output
        self.assertIn("1\timport os", out)
        self.assertIn("4\t    print('hi')", out)
        out = self.run_tool("read_file", path="src/main.py", offset=3, limit=1).output
        self.assertTrue(out.startswith("3\tdef main():"))
        self.assertIn("offset=4", out)

    def test_edit_requires_read_and_unique_match(self):
        with self.assertRaises(ToolError):
            self.run_tool("edit_file", path="src/main.py", old_string="hi", new_string="yo")
        self.run_tool("read_file", path="src/main.py")
        result = self.run_tool("edit_file", path="src/main.py", old_string="print('hi')", new_string="print('yo')")
        self.assertIn("+1 -1", result.summary)
        self.assertIn("print('yo')", (self.root / "src" / "main.py").read_text())
        (self.root / "dup.txt").write_text("a\na\n")
        self.run_tool("read_file", path="dup.txt")
        with self.assertRaises(ToolError) as err:
            self.run_tool("edit_file", path="dup.txt", old_string="a", new_string="b")
        self.assertIn("2 times", str(err.exception))
        self.run_tool("edit_file", path="dup.txt", old_string="a", new_string="b", replace_all=True)
        self.assertEqual((self.root / "dup.txt").read_text(), "b\nb\n")

    def test_edit_detects_external_change(self):
        self.run_tool("read_file", path="README.md")
        p = self.root / "README.md"
        p.write_text("# changed\n")
        os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 5))
        with self.assertRaises(ToolError):
            self.run_tool("edit_file", path="README.md", old_string="changed", new_string="x")

    def test_multi_edit_and_not_found_hint(self):
        self.run_tool("read_file", path="src/main.py")
        self.run_tool("edit_file", path="src/main.py", edits=[
            {"old_string": "import os", "new_string": "import sys"},
            {"old_string": "def main():", "new_string": "def run():"}])
        text = (self.root / "src" / "main.py").read_text()
        self.assertIn("import sys", text)
        self.assertIn("def run():", text)
        with self.assertRaises(ToolError) as err:
            self.run_tool("edit_file", path="src/main.py", old_string="def runn():", new_string="x")
        self.assertIn("closest line", str(err.exception))

    def test_write_creates_dirs_and_preserves_crlf(self):
        self.run_tool("write_file", path="a/b/c.txt", content="hello\n")
        self.assertEqual((self.root / "a" / "b" / "c.txt").read_text(), "hello\n")
        crlf = self.root / "win.txt"
        crlf.write_bytes(b"one\r\ntwo\r\n")
        self.run_tool("read_file", path="win.txt")
        self.run_tool("write_file", path="win.txt", content="one\nthree\n")
        self.assertEqual(crlf.read_bytes(), b"one\r\nthree\r\n")

    def test_glob_skips_ignored_and_falls_back_to_recursive(self):
        out = self.run_tool("glob", pattern="**/*.py").output
        self.assertIn("main.py", out)
        self.assertNotIn("junk.py", out)
        out = self.run_tool("glob", pattern="*.{py,ts}").output
        self.assertIn("util.ts", out)
        self.assertIn("main.py", out)

    def test_grep_modes(self):
        out = self.run_tool("grep", pattern="print").output
        self.assertIn("main.py", out)
        self.assertNotIn("junk", out)
        out = self.run_tool("grep", pattern="PRINT", ignore_case=True, output_mode="files").output
        self.assertIn("main.py", out)
        out = self.run_tool("grep", pattern="nothing_here").output
        self.assertEqual(out, "No matches.")

    def test_list_dir(self):
        out = self.run_tool("list_dir").output
        self.assertIn("src/", out)
        self.assertIn("node_modules/ (skipped)", out)

    def test_bash_exit_code_and_timeout(self):
        result = self.run_tool("bash", command="echo out; echo err 1>&2; exit 3")
        self.assertIn("out", result.output)
        self.assertIn("err", result.output)
        self.assertIn("exit code 3", result.output)
        self.assertTrue(result.is_error)
        result = self.run_tool("bash", command="sleep 5", timeout=1)
        self.assertIn("stopped after 1s", result.output)

    def test_todo(self):
        result = self.run_tool("todo_write", todos=[{"content": "a", "status": "completed"},
                                                    {"content": "b", "status": "in_progress"}])
        self.assertIn("[x] a", result.output)
        self.assertEqual(len(self.ctx.todos), 2)

    def test_aliases(self):
        self.assertEqual(self.reg.get("str_replace").name, "edit_file")
        self.assertEqual(self.reg.get("Shell").name, "bash")


class PermissionsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ctx = ToolContext(cwd=self.root, project_root=self.root)
        self.reg = ToolRegistry(default_tools())

    def tearDown(self):
        self.tmp.cleanup()

    def test_safe_commands(self):
        self.assertTrue(is_safe_command("git status"))
        self.assertTrue(is_safe_command("ls -la src"))
        self.assertFalse(is_safe_command("git status; rm -rf /"))
        self.assertFalse(is_safe_command("ls > out.txt"))
        self.assertFalse(is_safe_command("rm -rf build"))
        self.assertFalse(is_safe_command("git push"))

    def test_rules(self):
        bash = self.reg.get("bash")
        self.assertTrue(rule_matches("bash(npm run test:*)", bash, {"command": "npm run test -- -x"}, self.ctx))
        self.assertFalse(rule_matches("bash(npm run test:*)", bash, {"command": "npm run testing"}, self.ctx))
        self.assertTrue(rule_matches("bash", bash, {"command": "anything"}, self.ctx))
        edit = self.reg.get("edit_file")
        self.assertTrue(rule_matches("edit_file(src/**)", edit, {"path": "src/a/b.py"}, self.ctx))
        self.assertFalse(rule_matches("edit_file(src/**)", edit, {"path": "lib/b.py"}, self.ctx))
        web = self.reg.get("web_fetch")
        self.assertTrue(rule_matches("web_fetch(domain:python.org)", web, {"url": "https://docs.python.org/x"}, self.ctx))
        self.assertEqual(suggest_bash_rule("npm run build --prod"), "bash(npm run:*)")
        self.assertEqual(suggest_bash_rule("python -m pytest -q"), "bash(python -m pytest:*)")

    def test_modes(self):
        p = Permissions("default", [], [])
        edit, bash, read = self.reg.get("edit_file"), self.reg.get("bash"), self.reg.get("read_file")
        self.assertEqual(p.decide(read, {"path": "x"}, self.ctx)[0], "allow")
        self.assertEqual(p.decide(edit, {"path": "x"}, self.ctx)[0], "ask")
        self.assertEqual(p.decide(bash, {"command": "make"}, self.ctx)[0], "ask")
        self.assertEqual(p.decide(bash, {"command": "git diff"}, self.ctx)[0], "allow")
        p.mode = "accept-edits"
        self.assertEqual(p.decide(edit, {"path": "x"}, self.ctx)[0], "allow")
        self.assertEqual(p.decide(edit, {"path": "/etc/passwd"}, self.ctx)[0], "ask")
        p.mode = "plan"
        self.assertEqual(p.decide(edit, {"path": "x"}, self.ctx)[0], "deny")
        p.mode = "yolo"
        self.assertEqual(p.decide(bash, {"command": "make"}, self.ctx)[0], "allow")
        p = Permissions("yolo", [], ["bash(rm:*)"])
        self.assertEqual(p.decide(bash, {"command": "rm -rf x"}, self.ctx)[0], "deny")

    def test_glob_regex(self):
        self.assertTrue(glob_to_regex("**/*.py").match("a/b/c.py"))
        self.assertTrue(glob_to_regex("**/*.py").match("c.py"))
        self.assertFalse(glob_to_regex("*.py").match("a/c.py"))


if __name__ == "__main__":
    unittest.main()
