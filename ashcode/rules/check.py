"""The rules check: how well a model follows the rules files, measured in about a minute.

Ten small pieces of code per language (C++ and C# so far, in checks/<lang>.json) with known
answers: a leak, needless allocations, an O(n²) lookup, duplicated code, an off-by-one, a naming
slip, guideline issues, a leak that must come before a naming slip, and two pieces of good code
that should get no suggestions. Each goes through the same
review request Ash-Check makes, with the current rules files, and is scored:

  found   the expected rule was flagged (at Ash-Check's confidence threshold)
  quiet   good code got no suggestions
  order   with two problems, the higher-priority rule came first

It replaces fine-tuning on every model change: rules are read from the files on every request,
and this shows whether the model actually follows them, and which rule to make clearer.
Results are kept per model and rules version in ~/.ashcode/rules_checks.json.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import NAMES as LANG_NAMES
from . import SHIPPED, fingerprint, for_language
OUTPUT_GUESS = 1500        # tokens a cloud model writes per case, thinking included (an estimate)


@dataclass
class CaseResult:
    id: str
    title: str
    expect: List[str]
    got: List[str] = field(default_factory=list)
    passed: bool = False
    why: str = ""
    seconds: float = 0.0
    cost: Optional[float] = None


def cases_for(language: str, project_root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """The cases: <project>/.ash/rules/checks/<lang>.json if the project has its own, else AshCode's."""
    for folder in ([Path(project_root) / ".ash" / "rules" / "checks"] if project_root else []) + [SHIPPED / "checks"]:
        path = folder / f"{language}.json"
        if path.is_file():
            try:
                return json.loads(path.read_text("utf-8"))
            except (OSError, ValueError):
                return None
    return None


def numbered(name: str, code: str) -> str:
    lines = code.splitlines()
    width = len(str(len(lines)))
    return f"--- {name} (lines 1-{len(lines)})\n" + "\n".join(f"{i:>{width}}| {l}" for i, l in enumerate(lines, 1))


def score(case: Dict[str, Any], suggestions: List[Dict[str, Any]], threshold: float) -> CaseResult:
    result = CaseResult(case["id"], case["title"], list(case.get("expect") or []))
    kept = []
    for s in suggestions:
        try:
            conf = float(s.get("confidence", 0.6))
        except (TypeError, ValueError):
            conf = 0.6
        if conf >= threshold:
            kept.append(str(s.get("rule", "")).strip().lower())
    result.got = kept
    if not result.expect:
        result.passed = not kept
        result.why = "quiet, as it should be" if result.passed else f"suggested {', '.join(kept)} on good code"
        return result
    missing = [r for r in result.expect if r not in kept]
    if missing:
        result.why = f"missed {', '.join(missing)}" + (f" (said {', '.join(kept)})" if kept else " (said nothing)")
        return result
    first = case.get("first")
    if first and kept and kept[0] != first:
        result.why = f"found it, but put {kept[0]} before {first}"
        return result
    result.passed = True
    result.why = "found " + ", ".join(result.expect)
    return result


def estimate(client: Any, system: str, cases: List[Dict[str, Any]]) -> Optional[float]:
    """Dollars, roughly: the rules are cached after the first request."""
    turn_cost = getattr(client, "turn_cost", None)
    if not getattr(client, "cloud", False) or turn_cost is None:
        return 0.0 if not getattr(client, "cloud", False) else None
    sys_tokens = len(system) // 3
    code_tokens = sum(len(c["code"]) // 3 + 60 for c in cases)
    if getattr(client, "provider", "") == "anthropic":
        usage = {"input_tokens": code_tokens, "cache_write_tokens": sys_tokens,
                 "cache_read_tokens": sys_tokens * (len(cases) - 1), "output_tokens": OUTPUT_GUESS * len(cases)}
        from ..providers.prices import cost
        return cost(client.model, usage, getattr(client, "prices", None))
    return turn_cost({"prompt_tokens": sys_tokens * len(cases) + code_tokens,
                      "completion_tokens": OUTPUT_GUESS * len(cases)})


def run(client: Any, project_root: Path, home: Optional[Path], language: str = "cpp",
        threshold: float = 0.6, limit: int = 3, progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    from ..check.ai import _json, ask_turn, review_system, review_user
    data = cases_for(language, project_root)
    if not data:
        raise ValueError(f"no rules-check cases for {language}")
    rulesets = for_language(language, project_root, home)
    system = review_system(data.get("convention", ""), limit, project_root, language)
    cases = data["cases"]

    def one(case: Dict[str, Any]) -> CaseResult:
        started = time.monotonic()
        try:
            turn = ask_turn(client, system, review_user(numbered(case["file"], case["code"])))
            parsed = _json(turn.content)
            if parsed is None:
                r = CaseResult(case["id"], case["title"], list(case.get("expect") or []),
                               why="the answer was not the JSON the review asks for")
            else:
                r = score(case, [s for s in parsed.get("suggestions") or [] if isinstance(s, dict)], threshold)
            r.cost = turn.cost
        except Exception as error:   # one failed request fails one case, not the check
            r = CaseResult(case["id"], case["title"], list(case.get("expect") or []),
                           why=f"the request failed: {str(error)[:120]}")
        r.seconds = time.monotonic() - started
        if progress:
            progress(f"{'✓' if r.passed else '✗'} {r.title}")
        return r

    started = time.monotonic()
    workers = 4 if getattr(client, "cloud", False) else 1
    if workers > 1 and cases:
        results = [one(cases[0])]            # the first request writes the rules into the cache
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results += list(pool.map(one, cases[1:]))
    else:
        results = [one(c) for c in cases]
    costs = [r.cost for r in results if r.cost is not None]
    misses: Dict[str, int] = {}
    for r in results:
        for rule in r.expect:
            if rule not in r.got:
                misses[rule] = misses.get(rule, 0) + 1
    clean = [r for r in results if not r.expect]
    return {
        "provider": getattr(client, "provider", "local"), "model": client.model, "language": language,
        "rules": fingerprint(rulesets), "rules_files": [str(rs.path) for rs in rulesets],
        "passed": sum(r.passed for r in results), "total": len(results),
        "quiet": sum(r.passed for r in clean), "clean_total": len(clean),
        "misses": misses, "cost": sum(costs) if costs else None,
        "seconds": round(time.monotonic() - started, 1),
        "when": time.strftime("%Y-%m-%d %H:%M"),
        "cases": [r.__dict__ for r in results],
    }


# --------------------------------------------------------------------------
# results on disk
# --------------------------------------------------------------------------

def _store(home: Path) -> Path:
    return Path(home) / "rules_checks.json"


def key(provider: str, model: str, language: str, rules: str) -> str:
    return f"{provider}|{model}|{language}|{rules}"


def load_results(home: Path) -> Dict[str, Any]:
    try:
        data = json.loads(_store(home).read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_result(home: Path, result: Dict[str, Any]) -> None:
    data = load_results(home)
    data[key(result["provider"], result["model"], result["language"], result["rules"])] = \
        {k: v for k, v in result.items() if k != "cases"} | {"cases": [
            {k: c[k] for k in ("id", "passed", "why")} for c in result["cases"]]}
    path = _store(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1), "utf-8")


def previous(home: Path, provider: str, model: str, language: str) -> List[Dict[str, Any]]:
    """Earlier results for this model, newest first (any rules version)."""
    rows = [v for k, v in load_results(home).items() if k.startswith(f"{provider}|{model}|{language}|")]
    return sorted(rows, key=lambda r: r.get("when", ""), reverse=True)


# --------------------------------------------------------------------------
# in the session
# --------------------------------------------------------------------------

TIPS = {
    "leaks": "say exactly what counts as an owner in the leaks section, with a before/after example",
    "overhead": "name the patterns to catch (copies in loops, searching a vector in a loop) and what to use instead",
    "duplicates": "say how similar two blocks must be to count, and what to merge them into",
    "correct": "list the edge cases to check (bounds, empty input, overflow)",
    "guidelines": "list the specific guidelines that matter to you (nullptr, C++ casts, override)",
    "naming": "state the project's naming in one line per kind of name",
}


def _language(app: Any) -> Optional[str]:
    from . import detect
    langs = [l for l in detect(app.config.project_root, app.config.home) if cases_for(l, app.config.project_root)]
    return langs[0] if langs else None


def offer(app: Any) -> None:
    """After a model switch: offer the check once per model and rules version."""
    if str(app.config.get("rules_check", "ask")) == "off" or not getattr(app.ui, "interactive", True):
        return
    lang = _language(app)
    if not lang:
        return
    client = app.client
    rulesets = for_language(lang, app.config.project_root, app.config.home)
    provider = getattr(client, "provider", "local")
    if key(provider, client.model, lang, fingerprint(rulesets)) in load_results(app.config.home):
        return
    data = cases_for(lang, app.config.project_root) or {"cases": []}
    from ..check.ai import review_system
    from ..providers.prices import money
    est = estimate(client, review_system(data.get("convention", ""), 3, app.config.project_root, lang), data["cases"])
    if not getattr(client, "cloud", False):
        cost_text = "free (it runs on this PC; a few minutes)"
    elif est is None:
        cost_text = "a few cents to a dollar (AshCode does not know this model's price)"
    else:
        cost_text = f"about {money(est)}, estimated; the real cost is shown after"
    choice = app.ui.choose(f"Check how {client.model} follows your rules?", [
        ("Run the rules check now", "run"), ("Not now (/rules check runs it later)", "later"),
        ("Don't offer this again", "off")],
        [f"{len(data['cases'])} small {LANG_NAMES.get(lang, lang)} reviews with known answers, "
         f"using {', '.join(rs.path.name for rs in rulesets)}.",
         f"Cost: {cost_text}."], cancel="later")
    if choice == "off":
        from ..config import save_user_setting
        app.config["rules_check"] = "off"
        save_user_setting("rules_check", "off")
        app.ui.info("  the rules check will not be offered again (/rules check still runs it).")
    elif choice == "run":
        run_for(app, lang, ask=False)


def run_for(app: Any, language: Optional[str], ask: bool = True) -> Optional[Dict[str, Any]]:
    lang = language or _language(app) or "cpp"
    if not cases_for(lang, app.config.project_root):
        app.ui.error(f"  there are no rules-check cases for {LANG_NAMES.get(lang, lang)} yet (C++ and C# have them)")
        return None
    ui = app.ui
    ui.info(f"  rules check: {app.client.model} with the {LANG_NAMES.get(lang, lang)} rules…")
    settings = {}
    try:
        _, settings = app.check_settings()
    except Exception:
        pass
    spinner = getattr(ui, "spinner", None)
    if spinner:
        spinner.start("Rules check")
    try:
        result = run(app.client, app.config.project_root, app.config.home, lang,
                     threshold=float(settings.get("min_confidence", 0.6)),
                     limit=int(settings.get("max_suggestions", 3)), progress=lambda line: ui.info("    " + line))
    except KeyboardInterrupt:
        ui.warn("  rules check stopped.")
        return None
    finally:
        if spinner:
            spinner.stop()
    save_result(app.config.home, result)
    show(ui, result, previous(app.config.home, result["provider"], result["model"], lang)[1:2])
    if app.agent and result.get("cost"):
        app.agent.cost_total += result["cost"]
        app.agent.cost_known = True
        app.update_footer()
    return result


def show(ui: Any, result: Dict[str, Any], earlier: List[Dict[str, Any]] = ()) -> None:
    from ..providers.prices import money
    head = (f"  Rules check: {result['model']} scored {result['passed']}/{result['total']}"
            f" · quiet on good code {result['quiet']}/{result['clean_total']}"
            + (f" · cost {money(result['cost'])}" if result.get("cost") else "") + f" · {result['seconds']:.0f}s")
    ui.out(head)
    if earlier:
        e = earlier[0]
        ui.out(f"    (before: {e['passed']}/{e['total']} on {e.get('when', '?')} with an earlier version of the rules)")
    for c in result["cases"]:
        if not c["passed"]:
            ui.out(f"    ✗ {c['title']}: {c['why']}")
    if result["misses"]:
        ui.out("  To make the rules clearer for this model, in the rules file:")
        for rule, n in sorted(result["misses"].items(), key=lambda kv: -kv[1]):
            ui.out(f"    · {rule} (missed {n}×): {TIPS.get(rule, 'make that section more concrete')}")
        ui.out("  /rules edit opens the file; /rules check runs this again.")
    elif result["passed"] == result["total"]:
        ui.out("  It follows every rule the check tests.")
