"""Ash-Check for C#: dotnet build / run / test output captured from .NET 8, the catalog, fixes checked by
building a scratch copy (when dotnet is installed), and the review of changed code."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ashcode.check import catalog, cs_review, dotnet  # noqa: E402
from ashcode.check.analyze import analyze, detect, project_language  # noqa: E402
from ashcode.check.cs_fixes import closest, fix_async, prepare  # noqa: E402
from ashcode.check.fixes import Context, patched_files  # noqa: E402
from ashcode.check.model import Report  # noqa: E402
from ashcode.check.render import render_report, summary_line  # noqa: E402
from ashcode.llm import AssistantTurn  # noqa: E402

F = Path(__file__).parent / "fixtures" / "cs"
HAVE_DOTNET = shutil.which("dotnet") is not None


class Fixture(unittest.TestCase):
    """The fixture projects copied to a temporary folder; {ROOT} in the outputs points there."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "cs"
        shutil.copytree(F, self.root)
        self.env = mock.patch.dict(os.environ, {"ASHCODE_HOME": str(Path(self.tmp.name) / "home"),
                                                "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def output(self, name):
        return (F / f"{name}.txt").read_text().replace("{ROOT}", str(self.root))

    def check(self, name, command, folder, code=1, verify=False):
        return analyze(command, self.output(name), code, self.root / folder, self.root / folder, verify=verify)


class DetectTests(unittest.TestCase):
    def test_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "App.csproj").write_text("<Project Sdk=\"Microsoft.NET.Sdk\" />\n")
            self.assertEqual(detect("dotnet build", "", root), ("csharp", "build"))
            self.assertEqual(detect("dotnet run -- key", "", root), ("csharp", "build+run"))
            self.assertEqual(detect("dotnet test --no-build", "", root), ("csharp", "build+run"))
            self.assertEqual(detect("dotnet bin/Debug/net8.0/App.dll", "", root), ("csharp", "run"))
            self.assertEqual(detect("./bin/Debug/net8.0/App", "", root), ("csharp", "run"))
            self.assertEqual(detect("dotnet --info", "", root), ("", ""))
            self.assertEqual(project_language(root), "csharp")
            self.assertEqual(detect("msbuild App.sln", "Cart.cs(3,5): error CS0103: The name 'x' does not exist", root)[0],
                             "csharp")
            (root / "CMakeLists.txt").write_text("project(x)\n")
            self.assertEqual(project_language(root), "cpp")    # a C++ project with a stray .csproj stays C++

    def test_typos(self):
        self.assertEqual(closest("Nmae", {"Name", "Price"}), "Name")           # swapped letters: one typo
        self.assertEqual(closest("cuont", {"count", "amount"}), "count")
        self.assertEqual(closest("totl", {"Total", "sum"}), "")                  # a local is not a method
        self.assertEqual(closest("total", {"Total"}), "Total")                  # only the case differs
        self.assertEqual(closest("ab", {"abc"}), "")


class ParseTests(Fixture):
    def test_build_errors(self):
        r = self.check("build_semantic", "dotnet build", "shop")
        self.assertEqual((r.language, r.phase, len(r.errors), len(r.warnings)), ("csharp", "build", 7, 1))
        by = {d.flag: d for d in r.diagnostics}
        self.assertEqual(by["CS0246"].code, "S0101")
        self.assertEqual(by["CS0246"].title, "`StringBuilder` needs `using System.Text;`")
        self.assertTrue(by["CS0246"].fix.edits[0].new.startswith("using System.Text;\n"))
        self.assertEqual(by["CS1061"].title, "`(string Name, double Price)` has no member `Nmae`; did you mean `Name`?")
        self.assertEqual(by["CS0103"].code, "S0103")                  # `totl`: no safe suggestion
        self.assertEqual(by["CS4032"].fix.description, "mark `NameAsync` `async`")
        self.assertEqual(len(by["CS4032"].followers), 1)                # the CS0029 it causes
        self.assertEqual(by["CS0266"].title, "`double` does not fit in `int` without a cast")
        self.assertEqual(by["CS1998"].rule, "overhead")
        self.assertEqual(by["CS0161"].file, "src/Cart.cs")
        self.assertEqual(len([d for d in r.diagnostics if d.flag == "CS0246"]), 1)   # the summary repeat is gone

    def test_semicolon(self):
        cart = self.root / "shop" / "src" / "Cart.cs"
        cart.write_text(cart.read_text().replace("_items.Add((name, price));", "_items.Add((name, price))"))
        r = self.check("build_semicolon", "dotnet build", "shop")
        d = r.errors[0]
        self.assertEqual((d.code, d.line, d.col), ("S0201", 9, 34))
        patched = patched_files(d.fix, Context(self.root / "shop", self.root / "shop"))
        self.assertIn("_items.Add((name, price));", list(patched.values())[0])

    def test_crashes(self):
        expect = {"null": ("S0601", "Inventory.cs", 8, "something was null in Inventory.Describe"),
                  "key": ("S0604", "Inventory.cs", 10, "the dictionary has no key 'kiwi'"),
                  "modified": ("S0605", "Inventory.cs", 14, None), "index": ("S0603", "Inventory.cs", 20, None),
                  "format": ("S0608", "Program.cs", 11, None), "first": ("S0606", "Inventory.cs", 22, None),
                  "async": ("S0699", "Inventory.cs", 29, None), "file": ("S0610", "Program.cs", 15, None),
                  "overflow": ("S0612", "Inventory.cs", 24, "endless recursion in Inventory.Depth")}
        for kind, (code, file, line, title) in expect.items():
            r = self.check(f"run_{kind}", f"dotnet run -- {kind}", "crash", code=134)
            d = r.errors[0]
            self.assertEqual((d.code, d.file, d.line), (code, file, line), kind)
            if title:
                self.assertEqual(d.title, title)
            self.assertEqual(r.phase, "run")
        r = self.check("run_null", "dotnet run -- null", "crash", code=134)
        self.assertEqual(r.errors[0].notes[0].message, "called from the top-level code in Program.cs")
        self.assertEqual(r.errors[0].notes[0].file, "Program.cs")
        self.assertIn("the program failed", summary_line(r))

    def test_failing_tests(self):
        r = self.check("test_fail", "dotnet test", "tests")
        self.assertEqual(r.phase, "test")
        codes = {d.code: d for d in r.errors}
        self.assertEqual(set(codes), {"S0620", "S0622"})
        self.assertEqual(codes["S0620"].title, "test Total is rounded to cents failed: expected 0.29999999999999999, "
                                               "got 0.30000000000000004")
        self.assertEqual((codes["S0620"].file, codes["S0620"].line), ("UnitTest1.cs", 14))
        self.assertEqual(codes["S0622"].title, "test Parse reads numbers threw FormatException")
        self.assertEqual(codes["S0622"].line, 6)                         # the code under test, not xunit
        self.assertIn("2 failing tests", summary_line(r))

    def test_project_problems(self):
        self.assertEqual(self.check("build_nuget", "dotnet build", "shop").errors[0].title,
                         "no NuGet package is called `Newtonsofft.Json`")
        self.assertEqual(self.check("build_multi", "dotnet build", "shop").errors[0].code, "S0507")
        self.assertEqual(self.check("build_empty", "dotnet build", "shop").errors[0].code, "S0506")

    def test_warnings_and_analyzers(self):
        r = self.check("build_warnings", "dotnet build", "warn", code=0)
        self.assertEqual([d.code for d in r.warnings], ["S0401", "S0405", "S0407", "S0403"])
        self.assertEqual(sorted({d.flag for d in r.analyzer}), ["CA1051", "CA1822", "CA1829", "CA1854"])
        self.assertTrue(all(not d.extra["url"] or d.extra["url"].startswith("https://") for d in r.analyzer))
        self.assertNotIn("https://", r.analyzer[0].message)
        rows = "\n".join(render_report(r, 100))
        self.assertIn("✓ build ok", rows)

    def test_catalog(self):
        cs = [e for e in catalog.CATALOG if e.lang == "csharp"]
        self.assertGreater(len(cs), 60)
        self.assertEqual(len({e.code for e in catalog.CATALOG}), len(catalog.CATALOG))
        self.assertTrue(catalog.explain("S0310").startswith("S0310: `await` is used"))
        # C++ entries never describe C# diagnostics, and the other way round
        from ashcode.check.model import Diagnostic
        d = Diagnostic("runtime", "error", "System.Exception: boom", flag="Exception")
        d.extra["lang"] = "csharp"
        self.assertEqual(catalog.match(d).code, "S0699")

    def test_async_fix_shapes(self):
        lines = ["class A", "{", "    public void Save()", "    {", "        await Task.Delay(1);", "    }",
                 "    private static int Go(object sender, EventArgs e)", "    {", "    }", "}"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "A.cs"
            path.write_text("\n".join(lines))
            ctx = Context(Path(tmp), Path(tmp))
            from ashcode.check.model import Diagnostic
            d = Diagnostic("compile", "error", "x", file="A.cs", line=5, col=9, flag="CS4033")
            d.extra["lang"] = "csharp"
            fix = fix_async(d, ctx)
            self.assertEqual(fix.description, "make `Save` `async Task`")
            self.assertIn("public async Task Save()", list(patched_files(fix, ctx).values())[0])


class ReviewTests(Fixture):
    def review(self, all_findings=True, client=None):
        root = self.root / "review"
        report = Report(command="dotnet build", exit_code=0, language="csharp", phase="build", cwd=str(root))
        with mock.patch.object(dotnet.Scratch, "prepare", return_value=False):
            return cs_review.run(report, Context(root, root, "dotnet build"), {"max_suggestions": 3,
                                 "min_confidence": 0.6, "duplicates": {}}, client=client, all_findings=all_findings,
                                 explicit=True)

    def test_own_checks_duplicates_and_naming(self):
        r = self.review()
        found = {(s.rule, s.line): s for s in r.suggestions}
        self.assertEqual(found[("leaks", 51)].title, "dispose `reader` with `using`")
        self.assertEqual(found[("leaks", 51)].fix.edits[0].new, "using var")
        self.assertIn(("overhead", 31), found)         # += on a string in a loop
        self.assertIn(("overhead", 41), found)         # List.Contains in a loop
        self.assertTrue(any(s.rule == "duplicates" for s in r.suggestions))
        self.assertEqual(found[("naming", 55)].title, "rename `member_total` to `MemberTotal`")
        self.assertFalse(any(s.title.startswith("rename `Item`") for s in r.suggestions))   # record properties
        self.assertEqual([s.rule for s in r.suggestions], sorted([s.rule for s in r.suggestions],
                         key=["correct", "leaks", "overhead", "duplicates", "guidelines", "naming"].index))
        self.assertIn("methods PascalCase", r.convention)

    def test_more_own_checks(self):
        code = '''using System.Net.Http;
namespace X;
public class C
{
    private double _unitPrice;
    public async void Load() { await Task.Delay(1); }
    public int Get(Dictionary<string, int> d, string k)
    {
        try { var x = Task.Run(() => 1).Result; }
        catch (Exception ex) { throw ex; }
        var client = new HttpClient();
        if (d.ContainsKey(k)) return d[k];
        return new List<int>().Count() > 0 ? 1 : 0;
    }
    public void Swallow() { try { } catch { } }
}
'''
        root = self.root / "own"
        root.mkdir()
        (root / "C.cs").write_text(code)
        ctx = Context(root, root)
        found = cs_review.own_findings(ctx, {"C.cs": set(range(1, 17))})
        checks = {s.check for s in found}
        self.assertEqual(checks, {"money-double", "async-void", "sync-over-async", "throw-ex", "new-httpclient",
                                  "containskey-indexer", "count-any", "empty-catch"})
        fixes = {s.check: s.fix.edits[0] for s in found if s.fix}
        self.assertEqual((fixes["throw-ex"].old, fixes["throw-ex"].new), ("throw ex;", "throw;"))
        self.assertEqual(fixes["count-any"].new, ".Any()")

    def test_convention_is_learned(self):
        text = "\n".join(["class A", "{", "    private int m_count;", "    private int m_total;", "    private int m_size;",
                          "    public void load_all() { }", "    public void save_all() { }",
                          "    public void read_all() { }", "    public void write_all() { }", "}"])
        conv = cs_review.infer_convention([text])
        self.assertEqual(conv["field_marker"], "m_")
        self.assertEqual(conv["method"], "snake_case")
        self.assertEqual(conv["source"]["method"], "project")
        self.assertEqual(conv["source"]["property"], "microsoft")      # too few to learn: Microsoft's

    def test_model_review_in_csharp(self):
        asked = []

        class Model:
            def complete_text(self, messages, options=None):
                asked.append(messages[0]["content"])
                return json.dumps({"intent": "Reports on orders.", "suggestions": [
                    {"rule": "overhead", "title": "build the lines with string.Join", "why": "copies in a loop",
                     "gain": "O(n)", "confidence": 0.9, "file": "OrderBook.cs", "line": 31, "edits": []}]})
        r = self.review(client=Model())
        self.assertTrue(asked[0].startswith("You review a developer's C# changes"))
        self.assertIn("IHttpClientFactory", asked[0])                  # csharp.md went in
        self.assertEqual(r.intent, "Reports on orders.")


@unittest.skipUnless(HAVE_DOTNET, "the .NET SDK is not installed")
class DotnetBuildTests(Fixture):
    """Real builds: fixes are applied to a scratch copy and built with dotnet."""

    def test_fixes_are_built(self):
        r = self.check("build_semantic", "dotnet build", "shop", verify=True)
        checked = {d.flag: d.fix for d in r.diagnostics if d.fix}
        self.assertEqual(set(checked), {"CS0246", "CS1061", "CS4032"})
        self.assertTrue(all(f.verified for f in checked.values()), {k: f.verify_note for k, f in checked.items()})
        # the user's files are untouched
        self.assertIn("var builder = new StringBuilder();", (self.root / "shop" / "src" / "Cart.cs").read_text())
        self.assertNotIn("using System.Text;", (self.root / "shop" / "src" / "Cart.cs").read_text())

    def test_review_on_a_git_repo(self):
        root = self.root / "review"
        (root / "OrderBook.cs").rename(root / "OrderBook.new.cs")
        (root / "OrderBook.base.cs").rename(root / "OrderBook.cs")
        git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(git + ["add", "OrderBook.cs", "Orders.csproj", "Program.cs"], cwd=root, check=True)
        subprocess.run(git + ["commit", "-qm", "base"], cwd=root, check=True)
        (root / "OrderBook.new.cs").replace(root / "OrderBook.cs")
        build = subprocess.run(["dotnet", "build", "-nologo"], cwd=root, capture_output=True, text=True, timeout=300)
        self.assertEqual(build.returncode, 0, build.stdout[-2000:])
        r = analyze("dotnet build", build.stdout, 0, root, root)
        from ashcode.check.review import load_settings, run_review
        run_review(r, Context(root, root, "dotnet build"), load_settings(root, {}, "csharp"))
        self.assertEqual(r.suggestions[0].title, "dispose `reader` with `using`")
        self.assertTrue(r.suggestions[0].fix.verified)
        self.assertEqual([s.rule for s in r.suggestions], ["leaks", "overhead", "overhead"])
        self.assertGreaterEqual(r.hidden_suggestions, 2)               # duplicates and naming held back


class CscTests(Fixture):
    """Programs compiled with csc (Roslyn, as in Visual Studio) or Mono's mcs, and run on .NET or Mono."""

    def csc(self, name, command, code=1, verify=False):
        root = self.root / "csc"
        return analyze(command, self.output(f"csc/{name}"), code, root, root, verify=verify)

    def test_detect(self):
        root = self.root / "csc"
        self.assertEqual(detect("csc Program.cs", "", root), ("csharp", "build"))
        self.assertEqual(detect("mcs -debug Crash.cs -out:Crash.exe", "", root), ("csharp", "build"))
        self.assertEqual(detect("csc /out:app.exe *.cs && app.exe", "", root), ("csharp", "build+run"))
        self.assertEqual(detect("mono --debug Crash.exe", "", root), ("csharp", "run"))
        self.assertEqual(detect("dotnet /sdk/Roslyn/bincore/csc.dll Program.cs", "", root), ("csharp", "build"))
        self.assertEqual(detect("Crash.exe", "", root), ("csharp", "run"))       # loose .cs files: C#
        self.assertEqual(project_language(root), "csharp")
        self.assertEqual(dotnet.csc_step('"C:\\BuildTools\\Roslyn\\csc.exe" /out:a.exe a.cs && a.exe'),
                         '"C:\\BuildTools\\Roslyn\\csc.exe" /out:a.exe a.cs')
        self.assertEqual(dotnet.csc_step("dotnet build"), "")

    def test_csc_and_mcs_errors(self):
        for name, command in (("csc_semantic", "csc Program.cs"), ("mcs_semantic", "mcs Program.cs")):
            r = self.csc(name, command)
            self.assertEqual([d.code for d in r.errors], ["S0101", "S0102"], name)
            self.assertEqual(r.errors[0].title, "`StringBuilder` needs `using System.Text;`")
            self.assertEqual(r.errors[1].title, "`total` does not exist here; did you mean `totl`?")
            self.assertEqual(r.errors[0].file, "Program.cs")
        mcs = self.csc("mcs_semantic", "mcs Program.cs")
        self.assertNotIn("`", mcs.errors[0].message)                  # Mono's `quotes' are normalized
        self.assertFalse(any("Compilation failed" in d.message for d in mcs.diagnostics))
        syntax = self.csc("csc_syntax", "csc -nologo Program.cs")
        self.assertEqual((syntax.errors[0].code, syntax.errors[0].line), ("S0201", 16))

    def test_crashes_on_mono_and_dotnet(self):
        for name, command, code in (("mono_crash", "mono --debug Crash.exe", 1), ("core_crash", "dotnet CrashCore.dll", 134)):
            r = self.csc(name, command, code)
            self.assertEqual(len(r.errors), 1, name)                   # Mono prints it twice: reported once
            d = r.errors[0]
            self.assertEqual((d.code, d.file, d.line), ("S0604", "Crash.cs", 8), name)
            self.assertEqual(d.title, "the dictionary has no key 'kiwi'")
            self.assertEqual(d.notes[0].message, "called from Crash.Main")
            self.assertEqual(d.extra["function"], "Crash.Price")

    def test_warnings(self):
        r = self.csc("csc_warn", "csc -nologo -nullable:enable Warn.cs", code=0)
        self.assertEqual([d.code for d in r.warnings], ["S0401", "S0407"])

    def test_found_csc_is_used(self):
        from ashcode.check import tools
        with mock.patch.object(tools.shutil, "which", return_value=None), \
                mock.patch.object(tools, "find_csc", return_value=r"C:\VS\Roslyn\csc.exe"):
            self.assertEqual(tools.with_csc("csc /out:a.exe a.cs"), r'"C:\VS\Roslyn\csc.exe" /out:a.exe a.cs')
            self.assertEqual(tools.with_csc("dotnet build"), "dotnet build")
        self.assertTrue(tools.csc_is_legacy(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"))
        self.assertFalse(tools.csc_is_legacy(r"C:\VS\MSBuild\Current\Bin\Roslyn\csc.exe"))

    @unittest.skipUnless(shutil.which("mcs") or shutil.which("csc"), "neither csc nor mcs is installed")
    def test_fixes_are_compiled_with_the_same_command(self):
        compiler = "csc" if shutil.which("csc") else "mcs"
        r = self.csc("csc_semantic" if compiler == "csc" else "mcs_semantic", f"{compiler} Program.cs", verify=True)
        self.assertTrue(all(d.fix and d.fix.verified for d in r.errors), [(d.code, d.fix and d.fix.verify_note)
                                                                          for d in r.errors])
        program = self.root / "csc" / "Program.cs"
        program.write_text(program.read_text().replace("builder.Append(item);", "builder.Append(item)"))
        r = self.csc("csc_syntax", f"{compiler} Program.cs", verify=True)
        self.assertTrue(r.errors[0].fix.verified, r.errors[0].fix.verify_note)   # errors it unmasks don't count
        self.assertIn("builder.Append(item)\n", program.read_text())          # the user's file is untouched


class SelfTestTests(Fixture):
    """The self-test with a scripted model: every step runs; builds run where the compilers exist."""

    def test_selftest(self):
        from ashcode.check import selftest
        cases = {}
        for lang in ("cpp", "csharp"):
            for c in json.loads((Path(__file__).parents[1] / "ashcode" / "rules" / "checks" / f"{lang}.json")
                                .read_text())["cases"]:
                cases[c["file"]] = c

        class Model:
            provider = "anthropic"
            cloud = True
            model = "claude-opus-5-6"
            prices = None

            def chat(self, messages, tools=None, options=None, on_event=None):
                system, user = messages[0]["content"], messages[1]["content"]
                if "failed. Explain" in system:
                    answer = {"why": "prices has no key \"kiwi\"." if "KeyNotFound" in user else "find() wants a string.",
                              "fix": {"description": "", "edits": []}}
                else:
                    case = next((c for f, c in cases.items() if f"--- {f} " in user), None)
                    answer = {"intent": "Reports on orders.", "suggestions": [
                        {"rule": r, "title": "t", "confidence": 0.9} for r in (case["expect"] if case else [])]}
                return AssistantTurn(content=json.dumps(answer), cost=0.01)

            def turn_cost(self, usage):
                return None

        lines = []
        report = selftest.run(Model(), Path(os.environ["ASHCODE_HOME"]), lines.append)
        steps = {s["name"]: s for s in report["steps"]}
        self.assertEqual(steps["rules check (C++)"]["status"], "ok")
        self.assertTrue(steps["rules check (C#)"]["detail"].startswith("10/10"))
        for name in ("C#: a crash explained", "C#: changed code reviewed"):
            self.assertEqual(steps[name]["status"], "ok" if HAVE_DOTNET else "skipped", steps[name])
        for name in ("C++: a build error explained", "C++: changed code reviewed"):
            self.assertEqual(steps[name]["status"], "ok" if shutil.which("g++") else "skipped", steps[name])
        self.assertTrue(Path(report["saved"]).is_file())
        self.assertGreater(report["cost"], 0.19)


if __name__ == "__main__":
    unittest.main()
