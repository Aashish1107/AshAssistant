"""Double-click start: recent projects, the picker, the Windows Terminal profile, the exe's presence."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ashcode import launcher  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class PickerUI:
    """Answers the picker's questions from a script."""

    def __init__(self, answers, text=None):
        self.answers = list(answers)
        self.text = text
        self.asked = []
        self.warnings = []

    def choose(self, title, options, body=(), selected=0, cancel=None, on_change=None):
        self.asked.append((title, [o[1] for o in options]))
        return self.answers.pop(0)

    def ask_text(self, title, prompt, initial=""):
        return self.text

    def warn(self, text):
        self.warnings.append(text)

    def info(self, text):
        pass


class RecentTests(unittest.TestCase):
    def test_remember_and_order(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as a, \
                tempfile.TemporaryDirectory() as b, mock.patch.dict(os.environ, {"ASHCODE_HOME": home}):
            launcher.remember_project(Path(a))
            launcher.remember_project(Path(b))
            launcher.remember_project(Path(a))
            self.assertEqual([p.resolve() for p in launcher.recent_projects()],
                             [Path(a).resolve(), Path(b).resolve()])
            launcher.remember_project(Path.home())          # the home folder is not a project
            self.assertEqual(len(launcher.recent_projects()), 2)

    def test_repo_path_for_the_exe(self):
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"ASHCODE_HOME": home, "ASHCODE_REPO": "C:\\AshAssistant"}):
            launcher.remember_repo()
            self.assertEqual((Path(home) / "repo_path.txt").read_text(), "C:\\AshAssistant")


class PickerTests(unittest.TestCase):
    def test_choices(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as proj, \
                mock.patch.dict(os.environ, {"ASHCODE_HOME": home}):
            launcher.remember_project(Path(proj))
            ui = PickerUI([str(Path(proj).resolve())])
            self.assertEqual(launcher.pick_project(ui), str(Path(proj).resolve()))
            self.assertEqual(ui.asked[0][1][0], str(Path(proj).resolve()))     # recent projects come first
            self.assertIn("demo", ui.asked[0][1])
            self.assertIsNone(launcher.pick_project(PickerUI(["quit"])))
            self.assertEqual(launcher.pick_project(PickerUI(["demo"])), "demo")
            # a typed path that does not exist brings the picker back
            ui = PickerUI(["type", "type"], text=proj)
            ui.text = "/no/such/folder"
            ui.answers = ["type", "quit"]
            self.assertIsNone(launcher.pick_project(ui))
            self.assertTrue(ui.warnings)
            self.assertEqual(launcher.pick_project(PickerUI(["type"], text=proj)), proj)
            with mock.patch.object(launcher, "browse_folder", return_value=proj):
                self.assertEqual(launcher.pick_project(PickerUI(["browse"])), proj)


class WindowsSetupTests(unittest.TestCase):
    def test_terminal_profile_in_ashcode_colours(self):
        frag = launcher.terminal_fragment("C:\\AshAssistant\\AshCode.exe", "C:\\AshAssistant\\windows\\ashcode.ico")
        profile = frag["profiles"][0]
        self.assertEqual(profile["commandline"], '"C:\\AshAssistant\\AshCode.exe"')
        self.assertEqual(profile["colorScheme"], "AshCode Ember")
        ember = next(s for s in frag["schemes"] if s["name"] == "AshCode Ember")
        self.assertEqual(ember["background"], "#0A0A0A")       # black
        self.assertTrue(ember["red"].startswith("#E0"))        # red
        day = next(s for s in frag["schemes"] if s["name"] == "AshCode Daylight")
        self.assertEqual(day["background"], "#FFFFFF")
        self.assertEqual(launcher.terminal_fragment("x", "y", dark=False)["profiles"][0]["colorScheme"],
                         "AshCode Daylight")
        json.dumps(frag)

    def test_install_writes_the_terminal_fragment(self):
        with tempfile.TemporaryDirectory() as local, mock.patch.dict(os.environ, {"LOCALAPPDATA": local}), \
                mock.patch.object(launcher, "windows_terminal_installed", return_value=True), \
                mock.patch.object(launcher.subprocess, "run", side_effect=OSError("no powershell here")):
            notes = []
            done = launcher.install_windows("C:\\A\\AshCode.exe", "C:\\A", notes.append)
            frag = Path(local) / "Microsoft" / "Windows Terminal" / "Fragments" / "AshCode" / "ashcode.json"
            self.assertTrue(frag.exists())
            self.assertTrue(any("Windows Terminal" in d for d in done))
            self.assertTrue(any("shortcuts" in n for n in notes))    # reported, not raised
            launcher.remove_windows(notes.append)
            self.assertFalse(frag.exists())

    def test_setup_offer_only_from_the_exe_on_windows(self):
        ui = PickerUI(["yes"])
        with mock.patch.object(launcher.sys, "platform", "linux"):
            launcher.offer_windows_setup(ui, {})
        self.assertEqual(ui.asked, [])
        with mock.patch.object(launcher.sys, "platform", "win32"), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ASHCODE_LAUNCHER", None)
            launcher.offer_windows_setup(ui, {})
        self.assertEqual(ui.asked, [])
        with tempfile.TemporaryDirectory() as home, mock.patch.object(launcher.sys, "platform", "win32"), \
                mock.patch.dict(os.environ, {"ASHCODE_LAUNCHER": "C:\\A\\AshCode.exe", "ASHCODE_HOME": home}), \
                mock.patch.object(launcher, "install_windows", return_value=["shortcut: desktop"]) as inst:
            launcher.offer_windows_setup(PickerUI(["yes"]), {})
            inst.assert_called_once()
            self.assertEqual(json.loads((Path(home) / "settings.json").read_text())["windows_setup"], "done")
            launcher.offer_windows_setup(PickerUI([]), {"windows_setup": "done"})   # asked once only


class ExeTests(unittest.TestCase):
    def test_the_exe_is_a_windows_console_program_with_the_icon(self):
        exe = ROOT / "AshCode.exe"
        self.assertTrue(exe.is_file(), "AshCode.exe is missing (windows/build.sh builds it)")
        data = exe.read_bytes()
        self.assertEqual(data[:2], b"MZ")
        pe = int.from_bytes(data[0x3C:0x40], "little")
        self.assertEqual(data[pe:pe + 4], b"PE\0\0")
        optional = pe + 24
        self.assertEqual(int.from_bytes(data[optional:optional + 2], "little"), 0x20B)      # 64-bit
        subsystem = int.from_bytes(data[optional + 68:optional + 70], "little")
        self.assertEqual(subsystem, 3)                                                      # console
        self.assertIn("AshCode".encode("utf-16-le"), data)                                  # version info
        self.assertIn(b"ashcode", data.lower().replace(b"\0", b""))

    def test_the_icon(self):
        ico = (ROOT / "windows" / "ashcode.ico").read_bytes()
        self.assertEqual(ico[:4], b"\0\0\1\0")
        self.assertGreaterEqual(int.from_bytes(ico[4:6], "little"), 4)


if __name__ == "__main__":
    unittest.main()
