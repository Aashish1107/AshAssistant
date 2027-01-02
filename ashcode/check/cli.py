"""`ashcode check [options] -- <command>`: run a build or a program, then explain and fix what went wrong.

    ashcode check -- cmake --build build        errors explained, fixes proposed; a clean build is reviewed
    ashcode check -- dotnet build               the same for C# (dotnet run and dotnet test too)
    ashcode check --leaks -- ./build/shop       run under Dr. Memory (Windows) or valgrind (Linux)
    ashcode check --review --all                review the whole project now
    ashcode check --doctor                      which checkers are installed; offers to install the rest
    ashcode check --selftest --provider claude  try the model parts with Claude on sample code (asks first)
    ashcode explain C0201                       the long explanation of an error code (S0101 for C#)
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import theme as themes
from ..term import size
from . import catalog, review, tools
from .analyze import analyze, detect, find_root, project_language
from .fixes import Context, patched_files
from .model import Fix, Report
from .render import render_report

SHELL_OPS = ("&&", "||", "|", ";", ">", "<")


def command_text(args: List[str]) -> str:
    if len(args) == 1:
        return args[0]
    return subprocess.list2cmdline(args) if sys.platform == "win32" else shlex.join(args)


def run_live(args: List[str], cwd: Path, echo: Callable[[str], None] = lambda s: (sys.stdout.write(s),
                                                                                   sys.stdout.flush())) -> Tuple[int, str]:
    """Run the command, showing its output as it comes, and return (exit code, output)."""
    text = command_text(args)
    use_shell = len(args) == 1 or any(op in args for op in SHELL_OPS)
    try:
        proc = subprocess.Popen(text if use_shell else args, shell=use_shell, cwd=str(cwd), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    except OSError as error:
        return 127, f"{args[0]}: {error}\n"
    chunks: List[str] = []
    assert proc.stdout is not None
    try:
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace")
            chunks.append(line)
            echo(line)
        code = proc.wait()
    except KeyboardInterrupt:
        proc.kill()
        proc.wait()
        raise
    finally:
        proc.stdout.close()
    return code, "".join(chunks)


def model_client(config: Any) -> Optional[Any]:
    """The model AshCode is set to use (the local AI, Claude, OpenAI or a server), only if it answers
    right away: Ash-Check never waits for a model to start, and works without one."""
    try:
        from .. import providers
        provider = providers.normalize(config.get("provider") or "local")
        client = providers.make_client(config, provider)
        if provider == "local" or getattr(client, "provider", "") == "server":
            if not client.reachable(timeout=2):
                return None
        elif not client.reachable(timeout=8):
            return None
        if getattr(client, "cloud", False) and getattr(client, "provider", "") in ("anthropic", "openai") \
                and client.provider not in (config.get("cloud_ok") or []):
            return None      # never send code to a cloud provider the user has not agreed to in AshCode
        client.resolve_model()
        return client
    except Exception:
        return None


def apply_fix(fix: Fix, ctx: Context) -> List[Path]:
    patched = patched_files(fix, ctx)
    if patched is None:
        return []
    for path, text in patched.items():
        path.write_text(text, encoding="utf-8")
    return list(patched)


def parse_selection(text: str, count: int) -> List[int]:
    text = text.strip().lower()
    if text in ("all", "a"):
        return list(range(1, count + 1))
    picked: List[int] = []
    for part in text.replace(" ", ",").split(","):
        if "-" in part:
            a, _, b = part.partition("-")
            if a.isdigit() and b.isdigit():
                picked += list(range(int(a), int(b) + 1))
        elif part.isdigit():
            picked.append(int(part))
    return [n for n in picked if 1 <= n <= count]


def check(args: List[str], cwd: Path, config: Any, opts: argparse.Namespace,
          out: Callable[[str], None] = print, ask: Optional[Callable[[str], bool]] = None) -> Tuple[int, Report]:
    root = find_root(cwd)
    command = command_text(args) if args else ""
    language = detect(command, "", cwd)[0] if args else project_language(root)
    settings = review.load_settings(root, (config.get("check") or {}) if config is not None else {}, language or "cpp")
    code, output = 0, ""
    if args:
        run_args = args
        if args[0].lower() in ("csc", "csc.exe") and not shutil.which(args[0]):
            found = tools.find_csc()
            if found and not Path(found).name.lower().startswith("mcs"):
                run_args = [found] + args[1:]          # Visual Studio's csc, found with vswhere
                if tools.csc_is_legacy(found):
                    out(f"(using {found}: the .NET Framework's compiler, C# 5 only)")
        if opts.leaks:
            wrapped = tools.leak_wrapper(args)
            if wrapped is None and ask is not None and settings.get("offer_installs", True):
                tools.offer_install("drmemory" if sys.platform == "win32" else "valgrind", ask, out)
                wrapped = tools.leak_wrapper(args)
            if wrapped is None:
                out("(no leak checker installed: running normally. On Linux, building with -fsanitize=address "
                    "also finds leaks; on Windows, Dr. Memory does: ashcode check --doctor)")
            else:
                out(f"(running under {wrapped[0]})")
                run_args = wrapped[1]
        if opts.quiet_run:
            code, output = _run_quiet(run_args, cwd)
        elif getattr(opts, "json", False):      # keep stdout for the JSON report
            code, output = run_live(run_args, cwd, echo=lambda s: (sys.stderr.write(s), sys.stderr.flush()))
        else:
            code, output = run_live(run_args, cwd)
    report = analyze(command, output, code, cwd, root, fix=True, verify=not opts.no_verify) if args else \
        Report(command="", exit_code=0, language=language or "cpp", phase="build", cwd=str(cwd))
    client = None if opts.no_ai else model_client(config) if config is not None else None
    if client is not None and report.errors:
        try:
            from .ai import model_explain
            model_explain(client, Context(root, cwd, command), report)
        except Exception as error:
            report.notes.append(f"the model did not answer ({type(error).__name__})")
    wants_review = opts.review or (not opts.no_review and settings.get("review", "auto") == "auto"
                                   and report.language in REVIEWED and report.phase in ("build", "build+run")
                                   and not report.failed)
    if wants_review and (report.language in REVIEWED or not args):
        review.run_review(report, Context(root, cwd, command), settings, client=client,
                          all_findings=opts.all, explicit=opts.review or not args, ask=ask, out=out)
    if client is None and not opts.no_ai and (report.errors or report.suggestions or wants_review):
        report.notes.append("connect a model (the local AI with `ashai start`, or Claude with `ashcode connect "
                            "claude`) for explanations of unusual errors and suggestions based on what your code is for")
    return code, report


REVIEWED = ("cpp", "csharp")


def _run_quiet(args: List[str], cwd: Path) -> Tuple[int, str]:
    return run_live(args, cwd, echo=lambda s: None)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ashcode check", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("command", nargs=argparse.REMAINDER, help="the build or program to run (after --)")
    ap.add_argument("--review", action="store_true", help="review the changed code even if the build failed or "
                                                           "review is off")
    ap.add_argument("--no-review", action="store_true", help="only errors, no suggestions")
    ap.add_argument("--all", action="store_true", help="review every file and show every suggestion")
    ap.add_argument("--leaks", action="store_true", help="run the program under a leak checker")
    ap.add_argument("--fix", action="store_true", help="ask about each proposed fix and apply the ones you accept")
    ap.add_argument("--no-ai", action="store_true", help="do not use the local model")
    ap.add_argument("--no-verify", action="store_true", help="do not compile fixes to check them")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--doctor", action="store_true", help="show the checkers and offer to install missing ones")
    ap.add_argument("--ignore", metavar="ID", help="stop showing the suggestion with this id")
    ap.add_argument("--selftest", action="store_true", help="try Ash-Check's model parts with the model AshCode "
                                                             "uses (sample code, asks before it spends)")
    ap.add_argument("--provider", help="with --selftest: local, claude, openai or server:<name>")
    ap.add_argument("--model", help="with --selftest: the model id")
    ap.add_argument("--yes", action="store_true", help="with --selftest: do not ask before running")
    ap.add_argument("--quiet-run", action="store_true", help=argparse.SUPPRESS)
    return ap


def _ask_tty(question: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def doctor(out: Callable[[str], None], ask: Callable[[str], bool]) -> int:
    t = themes.current
    out(t.style("Ash-Check tools", "accent", bold=True))
    for name, path in tools.status().items():
        mark = t.style("✓", "ok") if path else t.style("✗", "error")
        purpose = tools.TOOLS.get(name, {}).get("purpose", "builds your code" if name in ("g++", "cmake") else
                                                 "builds and checks C# (the .NET analyzers come with it)"
                                                 if name == "dotnet" else
                                                 ("compiles C# directly" + (" (C# 5 only: the .NET Framework's)"
                                                                            if path and tools.csc_is_legacy(path) else ""))
                                                 if name == "csc" else "")
        out(f"  {mark} {name:<13} {path or 'not installed'}" + (t.style(f"  · {purpose}", "dim") if purpose else ""))
    missing = [n for n, p in tools.status().items() if not p and n in tools.TOOLS]
    if missing:
        tools.forget_answers()
        for name in missing:
            tools.offer_install(name, ask, out)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    from ..config import load_config
    from ..ui import setup_console
    setup_console()
    opts = build_parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    config = load_config()
    themes.configure(config.get("theme") or "auto", detect=sys.stdout.isatty())
    cwd = Path.cwd()
    if opts.doctor:
        return doctor(print, _ask_tty)
    if opts.selftest:
        from .selftest import main as selftest_main
        return selftest_main(config, print, ask=None if opts.yes else _ask_tty, provider=opts.provider,
                             model=opts.model)
    if opts.ignore:
        review.ignore(find_root(cwd), opts.ignore)
        print(f"  suggestion {opts.ignore} will not be shown again")
        return 0
    args = opts.command[1:] if opts.command[:1] == ["--"] else opts.command
    if not args and not opts.review:
        build_parser().print_help()
        return 2
    code, report = check(args, cwd, config, opts, out=print, ask=_ask_tty)
    if opts.json:
        print(json.dumps(report.to_dict(), indent=2))
        return code
    cols = max(60, min(size()[0] - 1, 110))
    if args:
        print()
    for row in render_report(report, cols):
        print(row)
    fixes = report.fixes()
    usable = [(i + 1, f) for i, (_, f) in enumerate(fixes) if f.verified is not False]
    if usable and (opts.fix or sys.stdin.isatty()):
        ctx = Context(find_root(cwd), cwd, report.command)
        if opts.fix:
            chosen = [n for n, f in usable if _ask_tty(f"Apply fix {n} ({f.description})?")]
        else:
            try:
                reply = input(f"\nApply fixes? (e.g. 1 or 1-{len(fixes)} or all; Enter to skip) ")
            except EOFError:
                reply = ""
            chosen = parse_selection(reply, len(fixes))
        for n in chosen:
            changed = apply_fix(fixes[n - 1][1], ctx)
            print(f"  fix {n}: " + (f"changed {', '.join(ctx.rel(p) for p in changed)}" if changed
                                    else "could not be applied (the file changed?)"))
        if chosen and args:
            print(f"  run it again: ashcode check -- {report.command}")
    return code


def explain_main(argv: List[str]) -> int:
    from ..ui import setup_console
    setup_console()
    if not argv:
        print("usage: ashcode explain <code>   e.g. ashcode explain C0201")
        print("codes: " + ", ".join(e.code for e in catalog.CATALOG))
        return 2
    text = catalog.explain(argv[0])
    if text is None:
        print(f"no such code: {argv[0]}")
        return 1
    print(text)
    return 0
