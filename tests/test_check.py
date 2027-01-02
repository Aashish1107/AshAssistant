"""Ash-Check: parsing real GCC/ld/CMake/runtime output, the catalog, checked fixes and the review."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ashcode import theme as themes  # noqa: E402
from ashcode.check import catalog, review  # noqa: E402
from ashcode.check.analyze import analyze, detect  # noqa: E402
from ashcode.check.fixes import Context, apply_edits  # noqa: E402
from ashcode.check.gcc import exit_reason, parse_all, parse_compiler, parse_runtime  # noqa: E402
from ashcode.check.model import Edit, Report  # noqa: E402
from ashcode.check.render import render_report  # noqa: E402
from ashcode.term import strip_ansi  # noqa: E402

F = Path(__file__).parent / "fixtures" / "cpp"
HAS_GXX = shutil.which("g++") is not None


def fixture(name):
    return (F / f"{name}.txt").read_text(encoding="utf-8")


def project(tmp):
    """The fixture sources laid out as they were when the outputs were captured (src/...)."""
    root = Path(tmp)
    (root / "src").mkdir()
    for f in F.glob("*.cpp"):
        shutil.copy(f, root / "src" / f.name)
    return root


class ParserTests(unittest.TestCase):
    def test_gcc_errors_notes_and_quotes(self):
        diags = parse_all(fixture("missing_include"), 1, "build")
        self.assertEqual(len(diags), 3)
        first = diags[0]
        self.assertEqual((first.file, first.line, first.col), ("src/missing_include.cpp", 4, 10))
        self.assertIn("is defined in header '<vector>'", first.notes[0].message)
        curly = fixture("missing_include").replace("'vector'", "\u2018vector\u2019")
        self.assertEqual(parse_all(curly, 1, "build")[0].message, "'vector' is not a member of 'std'")

    def test_template_error_points_at_user_line(self):
        d = parse_all(fixture("template"), 1, "build")[0]
        self.assertTrue(d.file.startswith("/usr/include"))
        self.assertEqual(d.where, ("src/template.cpp", 6, 14))

    def test_linker_and_cmake(self):
        diags = parse_all(fixture("cmake_ninja_link"), 1, "build")
        msgs = sorted(d.message for d in diags)
        self.assertEqual(msgs, ["multiple definition of `helper()'", "undefined reference to `tax(double)'"])
        undef = next(d for d in diags if "undefined" in d.message)
        self.assertEqual((undef.file, undef.extra["caller"]), ("main.cpp", "main"))
        cm = parse_all(fixture("cmake_configure_err"), 1, "configure")[0]
        self.assertEqual((cm.file, cm.line, cm.extra["command"]), ("CMakeLists.txt", 4, "find_package"))

    def test_runtime_reports(self):
        self.assertEqual(exit_reason(139)[1], "SIGSEGV")
        self.assertEqual(exit_reason(-11)[1], "SIGSEGV")
        self.assertEqual(exit_reason(3221225477)[1], "STATUS_ACCESS_VIOLATION")
        self.assertEqual(exit_reason(-1073741819)[1], "STATUS_ACCESS_VIOLATION")
        uaf = parse_runtime(fixture("run_asan_uaf").splitlines(), 1)[0]
        self.assertEqual((uaf.message, uaf.file, uaf.line), ("heap-use-after-free", "src/crash.cpp", 12))
        self.assertEqual(len(uaf.notes), 2)
        leak = parse_runtime(fixture("run_lsan").splitlines(), 1)[0]
        self.assertEqual((leak.extra["function"], leak.line, leak.rule), ("make_buffer(int)", 3, "leaks"))
        vg = parse_runtime(fixture("run_valgrind").splitlines(), 0)[0]
        self.assertEqual((vg.file, vg.line), ("leak.cpp", 3))
        throw = parse_runtime(fixture("run_throw").splitlines(), 134)[0]
        self.assertEqual(throw.extra["exception"], "std::out_of_range")
        drm = ("~~Dr.M~~ Error #1: LEAK 40 direct bytes 0x02a0 - 0x02c8 + 0 indirect bytes\n"
               "~~Dr.M~~ # 0 replace_operator_new_array  [d:\\drmemory\\common\\alloc_replace.c:2928]\n"
               "~~Dr.M~~ # 1 make_buffer                 [C:/Users/me/shop/src/leak.cpp:3]\n"
               "~~Dr.M~~ # 2 main                        [C:/Users/me/shop/src/leak.cpp:6]\n")
        d = parse_runtime(drm.splitlines(), 0)[0]
        self.assertEqual((d.tool, d.rule, d.line, d.extra["function"]), ("drmemory", "leaks", 3, "make_buffer"))

    def test_lint_tools_share_the_format(self):
        tidy = parse_compiler(fixture("tidy").splitlines(), tool="clang-tidy")
        self.assertEqual(tidy[0].flag, "cppcoreguidelines-owning-memory")
        cpp = parse_compiler(fixture("cppcheck").splitlines(), tool="cppcheck")
        self.assertEqual([d.flag for d in cpp][:2], ["missingReturn", "virtualDestructor"])

    def test_detect(self):
        self.assertEqual(detect("cmake --build build", ""), ("cpp", "build"))
        self.assertEqual(detect("cmake -S . -B build", ""), ("cpp", "configure"))
        self.assertEqual(detect("g++ main.cpp -o app && ./app", ""), ("cpp", "build+run"))
        self.assertEqual(detect("python app.py", ""), ("", ""))


class CatalogTests(unittest.TestCase):
    CASES = {"missing_include": "C0101", "typo": "C0102", "semicolon": "C0201", "nomatch": "C0301",
             "template": "C0307", "constness": "C0304", "deleted": "C0305"}

    def test_codes(self):
        for name, code in self.CASES.items():
            d = parse_all(fixture(name), 1, "build")[0]
            catalog.match(d)
            self.assertEqual(d.code, code, name)
            self.assertTrue(d.title and d.why and d.help, name)
        warn = {d.flag: d for d in parse_all(fixture("warnings"), 0, "build")}
        for flag, code in (("-Wsign-compare", "W0702"), ("-Wreturn-type", "W0703"),
                           ("-Wdelete-non-virtual-dtor", "W0705"), ("-Wunused-variable", "W0701")):
            catalog.match(warn[flag])
            self.assertEqual(warn[flag].code, code)
        self.assertEqual(warn["-Wdelete-non-virtual-dtor"].rule, "leaks")

    def test_explain(self):
        self.assertIn("semicolon", catalog.explain("c0201").lower())
        self.assertIsNone(catalog.explain("X9999"))


class FixTests(unittest.TestCase):
    def test_apply_edits(self):
        text = "a = 1\nb = 2\n"
        self.assertEqual(apply_edits(text, [Edit("f", "", "#include <x>\n", 1)]), "#include <x>\na = 1\nb = 2\n")
        self.assertEqual(apply_edits(text, [Edit("f", "2", "3", 2, 5)]), "a = 1\nb = 3\n")
        self.assertIsNone(apply_edits(text, [Edit("f", "zz", "y", 1)]))

    @unittest.skipUnless(HAS_GXX, "g++ not installed")
    def test_real_fixes_compile(self):
        themes.use(themes.Theme(name="dark", depth=0))
        expected = {"missing_include": "#include <vector>", "semicolon": ";", "template": "values.sort()",
                    "constness": "const", "deleted": "std::move(p)", "typo": "cout"}
        with tempfile.TemporaryDirectory() as tmp:
            root = project(tmp)
            for name, text in expected.items():
                cmd = f"g++ -std=c++17 -Wall -Wextra -c src/{name}.cpp -o {os.devnull}"
                p = subprocess.run(cmd, shell=True, cwd=root, capture_output=True, text=True)
                r = analyze(cmd, p.stdout + p.stderr, p.returncode, root, root)
                fix = r.errors[0].fix
                self.assertIsNotNone(fix, name)
                self.assertTrue(fix.verified, f"{name}: {fix.verify_note}")
                self.assertIn(text, json.dumps([e.new for e in fix.edits]), name)
            # cascades fold into their cause
            p = subprocess.run(f"g++ -c src/missing_include.cpp -o {os.devnull}", shell=True, cwd=root,
                               capture_output=True, text=True)
            r = analyze("g++ -c src/missing_include.cpp", p.stderr, 1, root, root)
            self.assertEqual(len(r.errors), 1)
            self.assertEqual(len(r.errors[0].followers), 2)
            out = "\n".join(strip_ansi(x) for x in render_report(r, 100))
            self.assertIn("error[C0101]", out)
            self.assertIn("✓ compiles", out)
            self.assertIn("build failed · 3 errors from 1 cause", out)

    def test_link_fixes_from_project_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "shop"
            shutil.copytree(F / "proj", root)
            r = analyze("cmake --build build", fixture("cmake_ninja_link"), 1, root, root, verify=False)
            multi = next(d for d in r.errors if d.code == "L0403")
            undef = next(d for d in r.errors if d.code == "L0402")
            self.assertEqual(multi.fix.edits[0].new, "inline ")
            self.assertIn("declared in src/cart.h:4", undef.why)
            (root / "src" / "tax.cpp").write_text('#include "cart.h"\ndouble tax(double a) { return a; }\n')
            r = analyze("cmake --build build", fixture("cmake_ninja_link"), 1, root, root, verify=False)
            undef = next(d for d in r.errors if d.code == "L0402")
            self.assertIn("src/tax.cpp", undef.fix.edits[0].new)


class ReviewTests(unittest.TestCase):
    def test_duplicates(self):
        block = "\n".join(f"    total += values[{i}] * weights[{i}] + offset_{i % 3};" for i in range(12))
        a = f"double f(const double* values, const double* weights) {{\n    double total = 0;\n{block}\n    return total;\n}}\n"
        b = a.replace("double f(", "double g(")
        clones = review.find_clones({"a.cpp": a, "b.cpp": b}, focus={"b.cpp": {5}}, min_tokens=40, min_lines=6)
        self.assertEqual(len(clones), 1)
        self.assertEqual((clones[0].file_a, clones[0].file_b), ("a.cpp", "b.cpp"))
        self.assertEqual(review.find_clones({"a.cpp": a, "b.cpp": b}, focus={"b.cpp": {40}}), [])

    def test_naming_convention(self):
        llvm = "class OrderBook {\n  int Count;\n};\nint computeTotal(int a) {\n  return a;\n}\n" \
               "void applyDiscount(int x);\nvoid printReport(int y);\nvoid loadOrders(int z);\n"
        conv = review.infer_convention([llvm])
        self.assertEqual(conv["function"], "camelBack")
        self.assertEqual(conv["source"]["function"], "project")
        google = review.infer_convention(["int x;"])
        self.assertEqual(google["function"], "CamelCase")   # new project: Google style
        self.assertEqual(review.convert("average_due", "camelBack"), "averageDue")
        self.assertEqual(review.convert("averageDue", "snake_case"), "average_due")
        self.assertEqual(review.convert("max_size", "kCamel"), "kMaxSize")

    def test_review_on_changed_code_with_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            (root / "main.cpp").write_text(
                "#include <string>\n#include <vector>\n\nint total_len(std::vector<std::string> names) {\n"
                "    int n = 0;\n    for (auto name : names) n += name.size();\n    return n;\n}\n")
            ctx = Context(root, root)
            calls = []

            class Model:
                def complete_text(self, messages, options=None):
                    calls.append(messages)
                    return json.dumps({"intent": "Counts characters in a list of names.", "suggestions": [
                        {"rule": "overhead", "title": "use std::size_t for the count", "why": "size() is unsigned",
                         "gain": "no conversion", "confidence": 0.8, "file": "main.cpp", "line": 5, "edits": []}]})
            with mock.patch.object(review, "changed_lines", return_value={"main.cpp": set(range(1, 9))}):
                r = Report(command="", exit_code=0, language="cpp", phase="build")
                settings = review.load_settings(root)
                settings["tools"] = {"clang-tidy": False, "cppcheck": False}
                review.run_review(r, ctx, settings, client=Model(), explicit=True)
            self.assertEqual(r.intent, "Counts characters in a list of names.")
            titles = [s.title for s in r.suggestions]
            self.assertIn("pass `names` by const reference", titles)
            self.assertIn("loop over `names` by reference", titles)
            self.assertLessEqual(len(r.suggestions), 3)
            self.assertIn("minimum overhead", calls[0][0]["content"])
            self.assertIn("Exceptions are fine", calls[0][0]["content"])
            # a dismissed suggestion does not come back
            review.ignore(root, r.suggestions[0].id)
            with mock.patch.object(review, "changed_lines", return_value={"main.cpp": set(range(1, 9))}):
                r2 = Report(command="", exit_code=0, language="cpp", phase="build")
                review.run_review(r2, ctx, settings, client=None, explicit=True)
            self.assertNotIn(r.suggestions[0].id, [s.id for s in r2.suggestions])


class CommandLineTests(unittest.TestCase):
    def test_explain_command(self):
        from ashcode.check.cli import explain_main
        with mock.patch("sys.stdout") as out:
            self.assertEqual(explain_main(["L0403"]), 0)
        self.assertIn("inline", "".join(str(c.args[0]) for c in out.write.call_args_list))

    @unittest.skipUnless(HAS_GXX, "g++ not installed")
    def test_check_json(self):
        from ashcode.check import cli
        with tempfile.TemporaryDirectory() as tmp:
            root = project(tmp)
            cwd = os.getcwd()
            os.chdir(root)
            try:
                with mock.patch.dict(os.environ, {"ASHCODE_HOME": tmp}), mock.patch("builtins.print") as pr:
                    code = cli.main(["--json", "--no-ai", "--", "g++", "-c", "src/semicolon.cpp", "-o", os.devnull])
            finally:
                os.chdir(cwd)
            self.assertEqual(code, 1)
            data = json.loads(next(c.args[0] for c in pr.call_args_list if c.args and str(c.args[0]).startswith("{")))
            self.assertEqual(data["diagnostics"][0]["code"], "C0201")
            self.assertTrue(data["diagnostics"][0]["fix"]["verified"])


if __name__ == "__main__":
    unittest.main()
