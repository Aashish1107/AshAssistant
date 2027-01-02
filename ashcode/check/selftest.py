"""`ashcode check --selftest`: Ash-Check's model parts against the model AshCode is set to use.

Meant for trying a cloud model (Claude, OpenAI) before relying on it. It uses AshCode's own sample code,
never the user's, asks before it spends anything, and saves a report (~/.ashcode/selftest-*.json):

  1. the rules check for C++ and C# (10 reviews each, with known answers)
  2. C#: a crash explained (dotnet run), and changed code reviewed (the model's edits built first)
  3. C++: a build error explained, and changed code reviewed (edits compiled first)

Steps whose compiler is missing (dotnet, g++) are skipped, not failed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

CS_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net{tfm}</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
  </PropertyGroup>
</Project>
"""
CS_CRASH = """var prices = new Dictionary<string, decimal> { ["apple"] = 1.2m, ["pear"] = 0.5m };
var basket = new[] { "apple", "kiwi" };
decimal total = 0;
foreach (var item in basket)
{
    total += prices[item];
}
Console.WriteLine(total);
"""
CS_BASE = """namespace Shop;

public record Order(string Item, int Quantity, decimal UnitPrice);

public sealed class OrderBook
{
    private readonly List<Order> _orders = new();

    public void Add(Order order) => _orders.Add(order);

    public IReadOnlyList<Order> All => _orders;
}
"""
CS_CHANGED = CS_BASE + """
public static class OrderReport
{
    public static string Lines(IReadOnlyList<Order> orders)
    {
        string text = "";
        foreach (var order in orders)
        {
            text += order.Item + " x" + order.Quantity + "\\n";
        }
        return text;
    }

    public static string FirstLine(string path)
    {
        var reader = new StreamReader(path);
        return reader.ReadLine() ?? "";
    }
}
"""
CS_MAIN = """using Shop;

var book = new OrderBook();
book.Add(new Order("apple", 2, 1.5m));
Console.Write(OrderReport.Lines(book.All));
"""
CPP_ERROR = """#include <map>
#include <string>

int main() {
    std::map<std::string, int> stock{{"apple", 3}};
    auto it = stock.find(1);
    return it == stock.end() ? 1 : 0;
}
"""
CPP_BASE = """#include <string>
#include <vector>

struct Order {
    std::string item;
    int quantity;
};

int main() {
    std::vector<Order> orders{{"apple", 2}};
    return orders.empty() ? 1 : 0;
}
"""
CPP_CHANGED = """#include <string>
#include <vector>

struct Order {
    std::string item;
    int quantity;
};

std::string report(std::vector<Order> orders) {
    std::string text;
    for (auto order : orders) {
        text += order.item + "\\n";
    }
    return text;
}

int main() {
    std::vector<Order> orders{{"apple", 2}};
    return report(orders).empty() ? 1 : 0;
}
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.email=selftest@ashcode", "-c", "user.name=ashcode", *args], cwd=root,
                   capture_output=True, timeout=60, check=True)


def _dotnet_tfm() -> str:
    try:
        out = subprocess.run(["dotnet", "--version"], capture_output=True, text=True, timeout=60).stdout.strip()
        return out.split(".")[0] + ".0" if out else "8.0"
    except (OSError, subprocess.SubprocessError):
        return "8.0"


class Step:
    def __init__(self, name: str):
        self.name = name
        self.status = "skipped"
        self.detail = ""
        self.seconds = 0.0
        self.cost: Optional[float] = None
        self.data: Dict[str, Any] = {}

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "status": self.status, "detail": self.detail, "seconds": round(self.seconds, 1),
                "cost": self.cost, **self.data}


class Metered:
    """Wraps the client to add up what the self-test's requests cost."""

    def __init__(self, client: Any):
        self.client = client
        self.cost = 0.0
        self.known = False
        self.requests = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.client, name)

    def chat(self, *args: Any, **kwargs: Any):
        turn = self.client.chat(*args, **kwargs)
        self.requests += 1
        if turn.cost is not None:
            self.cost += turn.cost
            self.known = True
        return turn

    def complete_text(self, messages, options=None) -> str:
        return self.chat(messages, tools=None, options=options).content


def run(client: Any, home: Path, out: Callable[[str], None] = print) -> Dict[str, Any]:
    from ..rules import check as rules_check
    meter = Metered(client)
    steps: List[Step] = []
    started = time.monotonic()
    work = Path(tempfile.mkdtemp(prefix="ashcode-selftest-"))
    try:
        for lang in ("cpp", "csharp"):
            step = Step(f"rules check ({'C++' if lang == 'cpp' else 'C#'})")
            steps.append(step)
            t0, c0 = time.monotonic(), meter.cost
            try:
                result = rules_check.run(meter, work, home, lang, progress=lambda line: out("    " + line))
                rules_check.save_result(home, result)      # switching to this model later will not ask again
                step.status = "ok"
                step.detail = f"{result['passed']}/{result['total']} (quiet on good code {result['quiet']}/" \
                              f"{result['clean_total']})" + (f"; missed {result['misses']}" if result["misses"] else "")
                step.data["cases"] = [{k: c[k] for k in ("id", "passed", "why")} for c in result["cases"]]
            except Exception as error:
                step.status, step.detail = "failed", f"{type(error).__name__}: {error}"
            step.seconds, step.cost = time.monotonic() - t0, meter.cost - c0
            out(f"  {step.name}: {step.status} · {step.detail}")
        steps += _csharp(meter, work, out)
        steps += _cpp(meter, work, out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    report = {"when": time.strftime("%Y-%m-%d %H:%M"), "provider": getattr(client, "provider", "local"),
              "model": client.model, "seconds": round(time.monotonic() - started, 1), "requests": meter.requests,
              "cost": round(meter.cost, 4) if meter.known else None, "steps": [s.to_dict() for s in steps]}
    path = Path(home) / f"selftest-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=1), "utf-8")
    report["saved"] = str(path)
    return report


def _timed(step: Step, meter: Metered, fn: Callable[[], None], out: Callable[[str], None]) -> None:
    t0, c0 = time.monotonic(), meter.cost
    try:
        fn()
    except Exception as error:
        step.status, step.detail = "failed", f"{type(error).__name__}: {error}"
    step.seconds, step.cost = time.monotonic() - t0, meter.cost - c0
    out(f"  {step.name}: {step.status} · {step.detail}")


def _csharp(meter: Metered, work: Path, out: Callable[[str], None]) -> List[Step]:
    from . import cs_review  # noqa: F401  (the C# review is reached through run_review)
    from .analyze import analyze
    from .ai import model_explain
    from .fixes import Context
    from .review import load_settings, run_review
    explain, review = Step("C#: a crash explained"), Step("C#: changed code reviewed")
    if not shutil.which("dotnet"):
        explain.detail = review.detail = "dotnet is not installed"
        return [explain, review]
    tfm = _dotnet_tfm()

    def do_explain() -> None:
        root = work / "cs-crash"
        root.mkdir()
        (root / "Crash.csproj").write_text(CS_PROJECT.format(tfm=tfm))
        (root / "Program.cs").write_text(CS_CRASH)
        proc = subprocess.run(["dotnet", "run"], cwd=root, capture_output=True, text=True, timeout=600)
        r = analyze("dotnet run", proc.stdout + proc.stderr, proc.returncode, root, root)
        crash = next((d for d in r.errors if d.kind == "runtime"), None)
        if crash is None:
            explain.status, explain.detail = "failed", "the sample did not crash as expected"
            return
        generic = crash.why
        model_explain(meter, Context(root, root, "dotnet run"), r)
        explain.data.update(code=crash.code, why=crash.why, fix=crash.fix.description if crash.fix else "",
                            fix_verified=crash.fix.verified if crash.fix else None)
        explained = crash.why and crash.why != generic
        explain.status = "ok" if explained else "failed"
        explain.detail = (f"{crash.code}: {crash.why[:140]}" if explained else "no explanation came back") + \
            (f" · fix {'builds' if crash.fix.verified else crash.fix.verify_note}" if crash.fix else "")

    def do_review() -> None:
        root = work / "cs-review"
        root.mkdir()
        (root / "Shop.csproj").write_text(CS_PROJECT.format(tfm=tfm))
        (root / "Program.cs").write_text(CS_MAIN.replace("Console.Write(OrderReport.Lines(book.All));",
                                                         "Console.Write(book.All.Count);"))
        (root / "OrderBook.cs").write_text(CS_BASE)
        _git(root, "init", "-q")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "base")
        (root / "OrderBook.cs").write_text(CS_CHANGED)
        (root / "Program.cs").write_text(CS_MAIN)
        proc = subprocess.run(["dotnet", "build", "-nologo"], cwd=root, capture_output=True, text=True, timeout=600)
        r = analyze("dotnet build", proc.stdout, proc.returncode, root, root)
        if r.failed:
            review.status, review.detail = "failed", "the sample did not build"
            return
        run_review(r, Context(root, root, "dotnet build"), load_settings(root, {}, "csharp"), client=meter)
        _review_result(review, r)

    _timed(explain, meter, do_explain, out)
    _timed(review, meter, do_review, out)
    return [explain, review]


def _cpp(meter: Metered, work: Path, out: Callable[[str], None]) -> List[Step]:
    from .analyze import analyze
    from .ai import model_explain
    from .fixes import Context
    from .review import load_settings, run_review
    explain, review = Step("C++: a build error explained"), Step("C++: changed code reviewed")
    gpp = shutil.which("g++")
    if not gpp:
        explain.detail = review.detail = "g++ is not installed"
        return [explain, review]

    def do_explain() -> None:
        root = work / "cpp-error"
        root.mkdir()
        (root / "main.cpp").write_text(CPP_ERROR)
        cmd = "g++ -std=c++17 -c main.cpp -o main.o"
        proc = subprocess.run(cmd.split(), cwd=root, capture_output=True, text=True, timeout=300)
        r = analyze(cmd, proc.stdout + proc.stderr, proc.returncode, root, root)
        err = next((d for d in r.errors if not d.extra.get("follower")), None)
        if err is None:
            explain.status, explain.detail = "failed", "the sample compiled (it should not)"
            return
        had_fix = err.fix is not None
        model_explain(meter, Context(root, root, cmd), r)
        explain.data.update(code=err.code, why=err.why, fix=err.fix.description if err.fix else "",
                            fix_verified=err.fix.verified if err.fix else None)
        if err.fix is not None and not had_fix:
            explain.status = "ok"
            explain.detail = f"fix: {err.fix.description[:100]} · {err.fix.verify_note or 'not checked'}"
        else:
            explain.status = "ok" if err.why else "failed"
            explain.detail = f"{err.code or 'no code'}: {err.why[:140]}"

    def do_review() -> None:
        root = work / "cpp-review"
        root.mkdir()
        (root / "shop.cpp").write_text(CPP_BASE)
        _git(root, "init", "-q")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "base")
        (root / "shop.cpp").write_text(CPP_CHANGED)
        cmd = "g++ -std=c++17 -Wall -c shop.cpp -o shop.o"
        proc = subprocess.run(cmd.split(), cwd=root, capture_output=True, text=True, timeout=300)
        r = analyze(cmd, proc.stdout + proc.stderr, proc.returncode, root, root)
        if r.failed:
            review.status, review.detail = "failed", "the sample did not compile"
            return
        settings = load_settings(root, {"tools": {"clang-tidy": False, "cppcheck": False}}, "cpp")
        run_review(r, Context(root, root, cmd), settings, client=meter)
        _review_result(review, r)

    _timed(explain, meter, do_explain, out)
    _timed(review, meter, do_review, out)
    return [explain, review]


def _review_result(step: Step, r: Any) -> None:
    model = [s for s in r.suggestions if s.source == "model"]
    step.data.update(intent=r.intent, suggestions=[{"rule": s.rule, "title": s.title, "source": s.source,
                                                    "fix_verified": s.fix.verified if s.fix else None}
                                                   for s in r.suggestions], notes=r.notes)
    if not r.intent:
        step.status, step.detail = "failed", "the model gave no reading of the code" + \
            (f" ({r.notes[-1]})" if r.notes else "")
        return
    step.status = "ok"
    built = [s for s in model if s.fix and s.fix.verified]
    step.detail = f"“{r.intent[:90]}” · {len(r.suggestions)} suggestions, {len(model)} from the model" + \
        (f", {len(built)} with edits that build" if model else "")


def estimate(client: Any) -> Optional[float]:
    from ..rules import check as rules_check
    from .ai import review_system
    total = 0.0
    for lang in ("cpp", "csharp"):
        data = rules_check.cases_for(lang) or {"cases": []}
        e = rules_check.estimate(client, review_system(data.get("convention", ""), 3, None, lang), data["cases"])
        if e is None:
            return None
        total += e
    return total * 1.3       # the explain and review steps: a few more requests


def main(config: Any, out: Callable[[str], None] = print, ask: Optional[Callable[[str], bool]] = None,
         provider: Optional[str] = None, model: Optional[str] = None) -> int:
    from .. import providers
    from ..llm import LLMError
    from ..providers.prices import money
    try:
        client = providers.make_client(config, provider, model)
        client.resolve_model()
        if getattr(client, "cloud", False) and not client.reachable(timeout=20):
            client.list_models(timeout=20)
    except providers.sdk.SDKMissing as error:
        out(f"{error}: connect the provider first (ashcode connect claude).")
        return 1
    except LLMError as error:
        out(f"Cannot use the model: {error}")
        return 1
    est = estimate(client)
    where = providers.where(client)
    out(f"Ash-Check self-test with {client.model} ({providers.label(getattr(client, 'provider', 'local'))}).")
    out("It sends AshCode's own sample code, not yours" + (f", to {where}." if providers.is_cloud(client) else "."))
    out("About 24 requests: the rules check for C++ and C# (10 each), then a crash or error explained and "
        "changed code reviewed in each language.")
    if providers.is_cloud(client):
        out(f"Cost: {'about ' + money(est) + ' (estimated)' if est is not None else 'unknown for this model'}; "
            "the real cost is shown at the end.")
    if ask is not None and not ask("Run it?"):
        return 0
    report = run(client, Path(config.home), out)
    ok = sum(1 for s in report["steps"] if s["status"] == "ok")
    failed = [s for s in report["steps"] if s["status"] == "failed"]
    skipped = [s for s in report["steps"] if s["status"] == "skipped"]
    out("")
    out(f"Self-test: {ok} ok, {len(failed)} failed, {len(skipped)} skipped · {report['requests']} requests · "
        f"{report['seconds']:.0f}s" + (f" · {money(report['cost'])}" if report["cost"] is not None else ""))
    for s in skipped:
        out(f"  skipped {s['name']}: {s['detail']}")
    out(f"Saved to {report['saved']} (send that file if something looks wrong).")
    return 1 if failed else 0
