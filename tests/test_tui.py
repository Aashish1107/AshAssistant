"""The live terminal UI: keys, the editor, menus, dialogs, streaming, themes, custom commands."""

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ashcode import theme as themes  # noqa: E402
from ashcode import tui as tui_mod  # noqa: E402
from ashcode.markdown import Markdown  # noqa: E402
from ashcode.term import Key, decode_posix, decode_windows, strip_ansi, truncate, width, wrap  # noqa: E402
from ashcode.tui import REWIND, TUI, Choice, Editor, diff_rows  # noqa: E402


class FakeRaw:
    active = False

    def enter(self):
        self.active = True

    def leave(self):
        self.active = False

    def read(self, timeout=0.05):
        time.sleep(timeout)
        return []


def make_tui(cols=100, rows=30):
    out = []
    patches = [mock.patch.object(tui_mod, "write", lambda s: out.append(s)),
               mock.patch.object(tui_mod, "size", lambda: (cols, rows))]
    for p in patches:
        p.start()
    ui = TUI(raw=FakeRaw(), animate=False)
    ui._started = True
    ui.show_input = True
    ui.idle = True
    return ui, out, patches


def screen_text(out):
    return strip_ansi("".join(out))


class KeyDecodingTests(unittest.TestCase):
    def test_posix_keys(self):
        keys, rest = decode_posix("ab\x1b[A\x1b[Z\r\x1b\r\x7f\x03\x1b[1;5C\x1b[3~")
        self.assertEqual(rest, "")
        self.assertEqual([k.name for k in keys], ["char", "up", "shift+tab", "enter", "newline", "backspace",
                                                  "ctrl+c", "word-right", "delete"])
        self.assertEqual(keys[0].text, "ab")

    def test_paste_and_partial(self):
        keys, rest = decode_posix("\x1b[200~line1\r\nline2\x1b[201~x")
        self.assertEqual(keys[0].name, "paste")
        self.assertEqual(keys[0].text, "line1\nline2")
        self.assertEqual(keys[1].text, "x")
        keys, rest = decode_posix("hi\x1b")
        self.assertEqual(rest, "\x1b")
        keys, rest = decode_posix("\x1b[200~unfinished")
        self.assertEqual(keys, [])
        self.assertTrue(rest.startswith("\x1b[200~"))

    def test_shift_enter_variants(self):
        self.assertEqual(decode_posix("\x1b[13;2u")[0][0].name, "newline")
        self.assertEqual(decode_posix("\x1b[27;2;13~")[0][0].name, "newline")
        self.assertEqual(decode_posix("\x1b\x1b")[0][0].name, "esc")

    def test_windows_keys(self):
        seq = iter(["\xe0", "H", "\x00", "\x0f", "\r", "a", "\x08", "\x1b", "\xe0", "t"])
        nxt = lambda: next(seq)  # noqa: E731
        names = [decode_windows(nxt, lambda: False).name for _ in range(7)]
        self.assertEqual(names, ["up", "shift+tab", "enter", "char", "backspace", "esc", "word-right"])
        # an Enter with more keys right behind it (a paste) is a new line, not a submit
        seq2 = iter(["\r"])
        self.assertEqual(decode_windows(lambda: next(seq2), lambda: True).name, "newline")


class TextLayoutTests(unittest.TestCase):
    def test_width_and_truncate(self):
        self.assertEqual(width("\x1b[31mab\x1b[0m"), 2)
        self.assertEqual(width("漢字"), 4)
        self.assertEqual(width(truncate("hello world", 6)), 6)

    def test_wrap_keeps_indent_and_style(self):
        rows = wrap("\x1b[1mone two three four five six\x1b[0m", 12, "● ", "  ")
        self.assertGreater(len(rows), 1)
        for row in rows:
            self.assertLessEqual(width(row), 12)
        self.assertTrue(strip_ansi(rows[0]).startswith("● one"))
        self.assertTrue(strip_ansi(rows[1]).startswith("  "))
        self.assertIn("\x1b[1m", rows[1])       # bold reopened on the next row


class EditorTests(unittest.TestCase):
    def test_editing(self):
        ed = Editor()
        ed.insert("hello world")
        ed.word_backspace()
        self.assertEqual(ed.text, "hello ")
        ed.home()
        ed.insert(">")
        self.assertEqual(ed.text, ">hello ")
        ed.end()
        ed.kill_back()
        self.assertEqual(ed.text, "")

    def test_lines_and_history(self):
        ed = Editor(["first", "second"])
        ed.insert("draft")
        ed.up()
        self.assertEqual(ed.text, "second")
        ed.up()
        self.assertEqual(ed.text, "first")
        ed.down()
        ed.down()
        self.assertEqual(ed.text, "draft")
        ed.set("a\nbc")
        ed.up()
        self.assertEqual(ed.cursor, 1)            # moved to the first line, same column
        self.assertEqual(ed.text, "a\nbc")

    def test_big_paste_is_a_token(self):
        ed = Editor()
        ed.insert("see ")
        ed.paste("\n".join(f"line {i}" for i in range(20)))
        self.assertIn("[Pasted text #1 +20 lines]", ed.text)
        self.assertIn("line 19", ed.expanded())
        ed.backspace()                             # deletes the whole token
        self.assertEqual(ed.text, "see ")


class ChoiceTests(unittest.TestCase):
    def test_digits_arrows_and_feedback(self):
        c = Choice("t", [("Yes", "yes"), ("Always", "always"), ("No", "no")], feedback="no", cancel="no")
        c.key(Key("down"))
        c.key(Key("enter"))
        self.assertEqual(c.result, ("always", ""))
        c = Choice("t", [("Yes", "yes"), ("No", "no")], feedback="no", cancel="no")
        c.key(Key("char", "2"))
        self.assertEqual(c.stage, "feedback")
        c.key(Key("char", "use pytest"))
        c.key(Key("enter"))
        self.assertEqual(c.result, ("no", "use pytest"))
        c = Choice("t", [("A", 1), ("B", 2)], cancel=None)
        c.key(Key("esc"))
        self.assertEqual(c.result, (2, ""))       # no cancel value: the last option


class MarkdownTests(unittest.TestCase):
    def setUp(self):
        self.saved = themes.current
        themes.use(themes.Theme(name="dark", depth=24))

    def tearDown(self):
        themes.use(self.saved)

    def test_blocks(self):
        md = Markdown()
        rows = md.render("# Title\n- item with `code`\n```python\ndef f():\n```\nafter", 60)
        plain = [strip_ansi(r) for r in rows]
        self.assertEqual(plain[0], "Title")
        self.assertEqual(plain[1], "• item with code")
        self.assertIn("python", plain[2])
        self.assertEqual(plain[3], "│ def f():")
        self.assertEqual(plain[-1], "after")
        self.assertIsNone(md.code_lang)

    def test_no_colour(self):
        themes.use(themes.Theme(name="dark", depth=0))
        rows = Markdown().render("**bold** and [a link](http://x)", 60)
        self.assertEqual(rows, ["bold and a link (http://x)"])


class ThemeTests(unittest.TestCase):
    def test_palettes(self):
        dark = themes.Theme(name="dark", depth=24)
        light = themes.Theme(name="light", depth=24)
        self.assertEqual(dark.rgb("accent")[0] > 200 and dark.rgb("accent")[2] < 100, True)   # red
        self.assertTrue(light.rgb("accent")[2] > 200)                                          # blue
        self.assertTrue(light.rgb("accent2")[1] > 120 and light.rgb("accent2")[2] > 150)       # cyan
        self.assertIn("38;2;", dark.style("x", "accent"))
        self.assertIn("38;5;", themes.Theme(name="dark", depth=8).style("x", "accent"))
        self.assertEqual(themes.Theme(name="dark", depth=0).style("x", "accent"), "x")
        self.assertIn("\033]11;#0a0a0a", themes.Theme(name="dark", depth=24, paint=True).paint_sequence())
        self.assertIn("\033]11;#ffffff", themes.Theme(name="light", depth=24, paint=True).paint_sequence())

    def test_detection(self):
        self.assertEqual(themes.parse_osc11("\033]11;rgb:ffff/ffff/ffff\007"), (255, 255, 255))
        self.assertEqual(themes.parse_osc11("\033]11;rgb:1e/1e/1e\033\\"), (30, 30, 30))
        with mock.patch.dict(os.environ, {"ASHCODE_THEME": "light"}):
            self.assertEqual(themes.resolve("dark"), "light")
        with mock.patch.dict(os.environ, {"COLORFGBG": "0;15"}, clear=False):
            os.environ.pop("ASHCODE_THEME", None)
            self.assertIs(themes.detect_dark(), False)


class TUITests(unittest.TestCase):
    def setUp(self):
        self.saved = themes.current
        themes.use(themes.Theme(name="dark", depth=24))
        self.ui, self.out, self.patches = make_tui()
        self.ui.commands = [("/help", "", "commands and keys"), ("/clear", "", "start over"),
                            ("/model", "[id]", "switch model")]

    def tearDown(self):
        for p in self.patches:
            p.stop()
        themes.use(self.saved)

    def type(self, text):
        self.ui.handle_key(Key("char", text))

    def test_slash_menu_and_submit(self):
        self.type("/cl")
        self.assertIn("/clear", screen_text(self.out[-1:]))
        self.ui.handle_key(Key("enter"))
        self.assertEqual(self.ui._submitted.get_nowait(), "/clear")

    def test_command_with_args_completes_first(self):
        self.type("/mo")
        self.ui.handle_key(Key("enter"))
        self.assertEqual(self.ui.editor.text, "/model ")
        self.assertTrue(self.ui._submitted.empty())

    def test_file_mentions(self):
        self.ui.file_source = lambda: ["src/app.py", "src/util.py", "README.md"]
        self.type("look at @app")
        self.assertIn("src/app.py", screen_text(self.out[-1:]))
        self.ui.handle_key(Key("tab"))
        self.assertEqual(self.ui.editor.text, "look at @src/app.py ")

    def test_type_ahead_while_busy_and_esc_interrupts(self):
        self.ui.busy = True
        self.type("then run the tests")
        self.ui.handle_key(Key("enter"))
        self.assertEqual(self.ui.queued, ["then run the tests"])
        self.assertIn("queued", screen_text(self.out[-1:]))
        with mock.patch.object(self.ui, "_interrupt") as interrupt:
            self.ui.handle_key(Key("esc"))
            interrupt.assert_called_once()
        self.ui.busy = False
        self.assertEqual(self.ui.read_line(), "then run the tests")

    def test_esc_esc_rewinds_and_ctrl_c_twice_quits(self):
        self.ui.handle_key(Key("esc"))
        self.ui.handle_key(Key("esc"))
        self.assertEqual(self.ui._submitted.get_nowait(), REWIND)
        self.ui.handle_key(Key("ctrl+c"))
        self.assertTrue(self.ui._submitted.empty())
        self.ui.handle_key(Key("ctrl+c"))
        self.assertIsNone(self.ui._submitted.get_nowait())

    def test_shift_tab_cycles_mode(self):
        modes = iter(["accept-edits", "plan"])
        current = {"m": "default"}

        def cycle():
            current["m"] = next(modes)
            return current["m"]
        self.ui.on_cycle_mode = cycle
        self.ui.mode_getter = lambda: current["m"]
        self.ui.handle_key(Key("shift+tab"))
        self.assertEqual(current["m"], "accept-edits")
        self.ui.notice = None
        self.ui.handle_key(Key("right"))
        self.assertIn("accept edits", screen_text(self.out[-1:]))

    def test_streaming_markdown_and_tools(self):
        for chunk in ["## Plan\n", "Fix `total`", " now.\n"]:
            self.ui.on_event("text", chunk)
        self.ui.end_turn()
        self.ui.tool_call("edit_file(app.py)")
        diff = "--- a/app.py\n+++ b/app.py\n@@ -5,1 +5,1 @@\n-    return s\n+    return round(s, 2)"
        self.ui.tool_result("Edited app.py (+1 -1)", display=diff)
        text = screen_text(self.out)
        self.assertIn("● Plan", text)
        self.assertIn("Fix total now.", text)
        self.assertIn("● Update(app.py)", text)
        self.assertIn("⎿  Edited app.py (+1 -1)", text)
        self.assertIn("5 +     return round(s, 2)", text)

    def test_permission_dialog(self):
        result = {}
        t = threading.Thread(target=lambda: result.update(a=self.ui.ask_permission(
            "bash(pytest -q)", "pytest -q", "don't ask again for pytest:* in this project")))
        t.start()
        for _ in range(100):
            if self.ui.modal is not None:
                break
            time.sleep(0.01)
        self.assertIn("Bash command", screen_text(self.out[-1:]))
        self.assertIn("don't ask again for pytest", screen_text(self.out[-1:]))
        self.ui.handle_key(Key("char", "2"))
        t.join(2)
        self.assertEqual(result["a"], ("always", ""))
        self.assertIsNone(self.ui.modal)

    def test_working_summary(self):
        self.ui.usage_source = lambda: 0
        with mock.patch.object(tui_mod.time, "monotonic", side_effect=[100.0] + [110.0] * 50):
            with self.ui.working():
                pass
        self.assertIn("∙ 10s", screen_text(self.out[-1:]))

    def test_diff_rows_number_lines(self):
        rows = diff_rows("@@ -10,2 +10,2 @@\n ctx\n-old\n+new", 80)
        plain = [strip_ansi(r) for r in rows]
        self.assertIn("10", plain[0])
        self.assertIn("- old", plain[1])
        self.assertIn("+ new", plain[2])


class FolderDisplayTests(unittest.TestCase):
    def setUp(self):
        self.saved = themes.current
        themes.use(themes.Theme(name="dark", depth=0))
        self.ui, self.out, self.patches = make_tui(cols=60)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        themes.use(self.saved)

    def test_folder_on_the_input_box_and_in_the_title(self):
        where = {"cwd": "C:\\Users\\Aashi\\Stuff\\shop"}
        self.ui.cwd_getter = lambda: where["cwd"]
        self.ui.handle_key(Key("char", "x"))
        frame = "".join(self.out)
        self.assertIn("╭─ C:\\Users\\Aashi\\Stuff\\shop ─", strip_ansi(frame))
        self.assertIn("\033]0;AshCode · shop\007", frame)
        where["cwd"] = "C:\\Users\\Aashi\\Stuff\\shop\\src\\engine\\render\\backends\\vulkan"
        self.out.clear()
        self.ui.handle_key(Key("char", "y"))
        frame = "".join(self.out)
        top = next(l for l in strip_ansi(frame).split("\n") if "╭─" in l)
        self.assertIn("…\\", top)                      # long paths keep their last folders
        self.assertTrue(top.rstrip().endswith("╮"))
        self.assertIn("vulkan", top)
        self.assertIn("AshCode · vulkan", frame)

    def test_fit_path(self):
        self.assertEqual(tui_mod.fit_path("/home/a/b", 40), "/home/a/b")
        self.assertEqual(tui_mod.fit_path("/home/aashi/projects/shop/src", 14), "…/shop/src")


class ShellModeTests(unittest.TestCase):
    KNOWN = {"git", "cmake", "python", "g++", "npm", "make", "find", "code", "sort", "start", "type"}

    def classify(self, text):
        from ashcode import shellmode
        return shellmode.classify(text, lambda n: n if n in self.KNOWN else None, lambda p: p in ("cart.py", "."))

    def test_classify(self):
        commands = ["dir", "cd src", "ls -la", "git status", 'git commit -m "fix the bug in the cart"',
                    "cmake --build build", "g++ main.cpp -o app", "./build/shop", "make clean", "make -j8",
                    "find . -name x", "code .", "type cart.py", "Get-ChildItem -Recurse", "dir | findstr x",
                    "mkdir engine && cd engine", "!anything"]
        messages = ["make the total round to cents", "fix the failing test", "explain cart.py", "why is it slow?",
                    "git push my changes to github please", "code a parser for the config file", "hello",
                    "find where discounts are applied", "sort the list by price", "type the function name",
                    "the build is broken", "write a long answer"]
        for c in commands:
            self.assertEqual(self.classify(c), "command", c)
        for m in messages:
            self.assertEqual(self.classify(m), "message", m)
        self.assertEqual(self.classify("exit"), "exit")
        self.assertEqual(self.classify("/help"), "slash")

    def setUp(self):
        self.saved = themes.current
        themes.use(themes.Theme(name="dark", depth=0))
        self.ui, self.out, self.patches = make_tui()
        self.ui.classifier = self.classify
        self.ui.shell_glyph = "PS>"
        self.ui.commands = [("/help", "", "commands and keys")]

    def tearDown(self):
        for p in self.patches:
            p.stop()
        themes.use(self.saved)

    def typed(self, text):
        self.ui.handle_key(Key("char", text))

    def test_commands_need_no_bang_and_tab_flips(self):
        self.typed("git status")
        self.assertIn("PS> runs as a command", strip_ansi(self.out[-1]))
        self.ui.handle_key(Key("enter"))
        self.assertEqual(self.ui._submitted.get_nowait(), "!git status")
        self.typed("git status")
        self.ui.handle_key(Key("tab"))
        self.assertIn("sends to AshCode", strip_ansi(self.out[-1]))
        self.ui.handle_key(Key("enter"))
        self.assertEqual(self.ui._submitted.get_nowait(), "\x01git status")
        self.typed("fix the failing test")
        self.ui.handle_key(Key("enter"))
        self.assertEqual(self.ui._submitted.get_nowait(), "fix the failing test")

    def test_sticky_shell_mode(self):
        self.typed("!")
        self.ui.handle_key(Key("enter"))
        self.assertTrue(self.ui.shell_sticky)
        self.assertTrue(self.ui._submitted.empty())
        self.typed("hello there")                   # a sentence, but shell mode runs every line
        self.ui.handle_key(Key("enter"))
        self.assertEqual(self.ui._submitted.get_nowait(), "!hello there")
        self.typed("/help")                          # AshCode's own commands still work
        self.ui.handle_key(Key("enter"))
        self.assertEqual(self.ui._submitted.get_nowait(), "/help")
        self.ui.handle_key(Key("esc"))               # Esc on an empty line leaves shell mode
        self.assertFalse(self.ui.shell_sticky)


class HandOverTests(unittest.TestCase):
    def test_detects_programs_that_need_the_keyboard(self):
        from ashcode.shellmode import is_interactive
        for c in ["vim cart.py", "python", "py -3", "node", "ssh me@host", "git commit", "git rebase -i HEAD~2",
                  "npm init", "docker run -it ubuntu", "powershell", "cmd /k", "sqlite3 shop.db", "less log.txt"]:
            self.assertTrue(is_interactive(c), c)
        for c in ["python main.py", "python -m pytest", 'git commit -m "x"', 'git commit -am "x"', "git log",
                  "npm init -y", "cmake --build build", "powershell -Command dir", "cmd /c dir", "dir"]:
            self.assertFalse(is_interactive(c), c)

    def test_footer_says_it_opens_in_the_window(self):
        saved = themes.current
        themes.use(themes.Theme(name="dark", depth=0))
        ui, out, patches = make_tui()
        try:
            from ashcode.shellmode import is_interactive
            ui.classifier = lambda t: "command"
            ui.interactive_check = is_interactive
            ui.handle_key(Key("char", "python"))
            self.assertIn("opens in this window", strip_ansi(out[-1]))
            ui.editor.clear()
            ui.handle_key(Key("char", "!!mytool --wizard"))
            self.assertIn("opens in this window", strip_ansi(out[-1]))
        finally:
            for p in patches:
                p.stop()
            themes.use(saved)

    def test_app_hands_over_and_tells_the_model(self):
        from types import SimpleNamespace
        from ashcode.cli import App
        from ashcode.config import load_config
        from ashcode.ui import QuietUI
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"ASHCODE_HOME": tmp}):
            app = App(load_config(cwd=Path(tmp)), SimpleNamespace(log_trajectory=None), QuietUI())
            calls = []
            with mock.patch("ashcode.tools.shell.run_interactive", side_effect=lambda c, cwd, sh: calls.append(c) or 0), \
                    mock.patch("ashcode.ui.setup_console"):
                self.assertTrue(app.run_user_command("vim notes.txt"))
                self.assertTrue(app.run_user_command("!mytool --wizard"))      # from !!mytool
            self.assertEqual(calls, ["vim notes.txt", "mytool --wizard"])
            self.assertIn("interactively", app.pending_notes[0])
            with mock.patch.object(app, "shell_shortcut") as captured:
                app.run_user_command("git status")
                captured.assert_called_once_with("git status")


class CustomCommandTests(unittest.TestCase):
    def test_load_and_expand(self):
        from ashcode.cli import expand_command, load_custom_commands
        with tempfile.TemporaryDirectory() as tmp:
            root, home = Path(tmp) / "proj", Path(tmp) / "home"
            (root / ".ash" / "commands" / "git").mkdir(parents=True)
            (home / "commands").mkdir(parents=True)
            (root / ".ash" / "commands" / "audit.md").write_text(
                "---\ndescription: Review a file\nargument-hint: <file>\n---\nReview $ARGUMENTS carefully.")
            (root / ".ash" / "commands" / "git" / "msg.md").write_text("# Write a commit message\nfor $1")
            (home / "commands" / "help.md").write_text("cannot replace a built-in")
            found = load_custom_commands(root, home)
            self.assertEqual(set(found), {"/audit", "/git:msg"})
            self.assertEqual(found["/audit"]["args"], "<file>")
            self.assertIn("Review a file", found["/audit"]["description"])
            self.assertEqual(expand_command(found["/audit"]["body"], "app.py"), "Review app.py carefully.")
            self.assertIn("for main", expand_command(found["/git:msg"]["body"], "main"))
            self.assertTrue(expand_command("Summarize.", "the diff").endswith("the diff"))


class RewindTests(unittest.TestCase):
    def test_rewind_truncates_and_prefills(self):
        from ashcode.cli import App
        from ashcode.config import load_config
        from ashcode.ui import QuietUI

        class PickUI(QuietUI):
            prefilled = None

            def choose(self, title, options, body=(), selected=0, cancel=None, on_change=None):
                return options[1][1]          # the second newest message

            def prefill(self, text):
                self.prefilled = text

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"ASHCODE_HOME": tmp}):
                config = load_config(cwd=Path(tmp))
                ui = PickUI()
                app = App(config, SimpleNamespace(log_trajectory=None), ui)
                app.agent = SimpleNamespace(messages=[
                    {"role": "user", "content": "first question\n\n<file path=\"a.py\">\nx\n</file>"},
                    {"role": "assistant", "content": "answer one"},
                    {"role": "user", "content": "second question"},
                    {"role": "assistant", "content": "answer two"}])
                app.save = lambda: None
                app.update_footer = lambda: None
                app.rewind()
                self.assertEqual(app.agent.messages, [])
                self.assertEqual(ui.prefilled, "first question")


class DemoTests(unittest.TestCase):
    def test_demo_fixes_the_sample_project(self):
        import io
        from contextlib import redirect_stdout
        from ashcode import cli
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"ASHCODE_HOME": home, "ASHCODE_DEMO_SPEED": "0"}):
            out = io.StringIO()
            try:
                with redirect_stdout(out):
                    code = cli.main(["demo", "-p", "fix the failing test", "--yolo"])
                folder = Path(os.getcwd())
            finally:
                os.environ.pop("ASHCODE_DEMO", None)
                os.chdir(cwd)
            self.assertEqual(code, 0)
            self.assertIn("return round(result, 2)", (folder / "cart.py").read_text())
            self.assertIn("3 tests pass", out.getvalue())

    def test_brain_moves(self):
        from ashcode.demo import MOVES, Brain
        brain = Brain()
        self.assertEqual(brain.reply([{"role": "user", "content": "hello there"}])["content"], MOVES)
        first = brain.reply([{"role": "user", "content": "explain cart.py"}])
        self.assertEqual(first["tool_calls"][0]["name"], "read_file")
        rejected = brain.reply([{"role": "user", "content": "fix the failing test"},
                                {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
                                {"role": "tool", "content": "The user rejected this call and said: not now"}])
        self.assertIn("not now", rejected["content"])


if __name__ == "__main__":
    unittest.main()
