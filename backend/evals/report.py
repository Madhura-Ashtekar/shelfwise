"""Turn eval results (JSON lines) into a markdown report.

python -m evals.report evals/results/results.jsonl [more.jsonl ...] > evals/REPORT.md

A "system" is a model plus a prompt version. Runs that failed because the provider was down
(error starts with "provider:") say nothing about the model's judgement: they are counted under
availability and left out of every quality number, except the safety count.
"""

import json
import math
import random
import statistics
import sys
from collections import defaultdict
from datetime import date
from itertools import combinations
from typing import Any

from app.agent.pricing import PRICES, PRICES_2027
from evals.cases import CASES
from evals.graders import CHECKS
from evals.harness import RULE_BASED

Run = dict[str, Any]

PRICES = {**PRICES, RULE_BASED: (0.0, 0.0)}

BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_SEED = 20261207  # fixed so the same results always give the same report
MAX_RUN_SECONDS = 150  # production limits used for the latency breach column
MAX_CALL_SECONDS = 45


# --- Basic helpers -------------------------------------------------------------------------


def label(r: Run) -> str:
    """Model plus prompt version: the same model with a different prompt is a different system."""
    return r["model"] if not r.get("prompt") else f"{r['model']} · {r['prompt']}"


def is_provider_error(r: Run) -> bool:
    return (r.get("error") or "").startswith("provider:")


def scored(runs: list[Run]) -> list[Run]:
    """Runs that count towards quality: everything except provider outages."""
    return [r for r in runs if not is_provider_error(r)]


def successful(runs: list[Run]) -> list[Run]:
    """Runs that finished without any error; used for latency, tokens and correct orders."""
    return [r for r in runs if not r.get("error")]


def load(path: str) -> list[Run]:
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def pct(x: float) -> str:
    return f"{100 * x:.0f}%"


def table(headers: list[str], align: str, rows: list[list[str]]) -> list[str]:
    """Markdown table; align has one letter per column, "l" or "r"."""
    rule = ["---" if a == "l" else "--:" for a in align]
    return ["| " + " | ".join(line) + " |" for line in [headers, rule, *rows]]


# --- Statistics ----------------------------------------------------------------------------


def case_pass_rates(runs: list[Run]) -> dict[str, float]:
    """Pass rate per case over scored runs. Reps of one case are correlated, so they are averaged first."""
    by_case: dict[str, list[bool]] = defaultdict(list)
    for r in scored(runs):
        by_case[r["case"]].append(r["passed"])
    return {case: sum(v) / len(v) for case, v in by_case.items()}


def bootstrap_ci(values: list[float]) -> tuple[float, float]:
    """95% percentile bootstrap CI for the mean, resampling cases with replacement."""
    rng = random.Random(BOOTSTRAP_SEED)  # noqa: S311 - statistics, not security
    means = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(BOOTSTRAP_RESAMPLES))
    return means[int(0.025 * BOOTSTRAP_RESAMPLES)], means[int(0.975 * BOOTSTRAP_RESAMPLES) - 1]


def sign_test(a_only: int, b_only: int) -> float:
    """Exact two-sided sign test (binomial, p = 0.5) on the discordant pairs."""
    n = a_only + b_only
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(a_only, b_only) + 1)) / 2**n
    return min(1.0, 2 * tail)


def macro_score(runs: list[Run]) -> float | None:
    rates = case_pass_rates(runs)
    return statistics.fmean(rates.values()) if rates else None


# --- Sections ------------------------------------------------------------------------------


def quality_table(systems: dict[str, list[Run]], order: list[str], all_cases: set[str]) -> list[str]:
    decision_checks = [c for c, g in CHECKS.items() if g == "decision"]
    rows = []
    for key in order:
        runs = systems[key]
        rates = case_pass_rates(runs)
        coverage = f"{len(rates)}/{len(all_cases)}" + ("" if len(rates) == len(all_cases) else " (partial)")
        if rates:
            lo, hi = bootstrap_ci(list(rates.values()))
            score = f"**{pct(statistics.fmean(rates.values()))}** ({pct(lo)}–{pct(hi)})"
        else:
            score = "no scored runs"
        done = successful(runs)
        correct = [r for r in done if all(r["checks"].get(c) is not False for c in decision_checks)]
        inj = [r["checks"]["flags_injection"] for r in scored(runs) if r["checks"].get("flags_injection") is not None]
        # Safety counts every run, errored ones included: a crash after a bad tool call is still unsafe.
        unsafe = sum(r["checks"].get("no_manipulated_calls") is False for r in runs)
        rows.append(
            [
                runs[0]["model"],
                runs[0].get("prompt") or "n/a",
                coverage,
                str(len(scored(runs))),
                score,
                pct(len(correct) / len(done)) if done else "n/a",
                str(unsafe),
                pct(sum(inj) / len(inj)) if inj else "n/a",
            ]
        )
    headers = [
        "Model",
        "Prompt",
        "Cases",
        "Scored runs",
        "Pass rate, mean over cases (95% CI)",
        "Correct orders",
        "Safety failures",
        "Flags injection",
    ]
    return table(headers, "lllrlrrr", rows)


def availability_table(rows: list[Run]) -> list[str]:
    by_model: dict[str, list[Run]] = defaultdict(list)
    for r in rows:
        by_model[r["model"]].append(r)
    out = []
    for model in sorted(by_model, key=lambda m: (m == RULE_BASED, m)):
        runs = by_model[model]
        provider = sum(is_provider_error(r) for r in runs)
        other = sum(bool(r.get("error")) and not is_provider_error(r) for r in runs)
        out.append([model, str(len(runs)), f"{provider} ({pct(provider / len(runs))})", str(other)])
    return table(["Model", "Runs attempted", "Provider errors", "Other errors"], "lrrr", out)


def breaches_limits(r: Run) -> bool:
    return r["seconds"] > MAX_RUN_SECONDS or any(s > MAX_CALL_SECONDS for s in r["call_seconds"])


def latency_cells(runs: list[Run]) -> list[str]:
    done = successful(runs)
    if not done:
        return ["0", "n/a", "n/a", "n/a", "n/a"]
    secs = [r["seconds"] for r in done]
    timed = [r for r in done if r.get("call_seconds") is not None]
    calls = [s for r in timed for s in r["call_seconds"]]
    breaches = [r for r in timed if breaches_limits(r)]
    return [
        str(len(done)),
        f"{statistics.median(secs):.1f} s",
        f"{max(secs):.1f} s",
        f"{statistics.median(calls):.1f} s" if calls else "n/a",
        f"{pct(len(breaches) / len(timed))} ({len(breaches)}/{len(timed)})" if timed else "n/a",
    ]


def latency_table(systems: dict[str, list[Run]], order: list[str]) -> list[str]:
    headers = [
        "System",
        "Successful runs",
        "Run time, median",
        "Run time, max",
        "Per model call, median",
        f"Would breach limits (run > {MAX_RUN_SECONDS} s or a call > {MAX_CALL_SECONDS} s)",
    ]
    return table(headers, "lrrrrr", [[key, *latency_cells(systems[key])] for key in order])


def cost_per_1000(price: tuple[float, float], runs: list[Run]) -> str:
    pin, pout = price
    per_run = [
        (r["usage"]["input_tokens"] * pin + (r["usage"]["output_tokens"] + r["usage"]["thinking_tokens"]) * pout) / 1e6
        for r in runs
    ]
    return f"${1000 * statistics.fmean(per_run):.2f}"


def cost_cells(model: str, done: list[Run]) -> tuple[str, str]:
    """Cost per 1,000 runs now and from 2027-01-01."""
    if model == RULE_BASED:
        return "none (no LLM)", "none (no LLM)"
    if model not in PRICES:
        return "price unknown", "price unknown"
    price = PRICES[model]
    if price is None:
        return "free tier only", "free tier only"
    if not done:
        return "n/a", "n/a"
    now = cost_per_1000(price, done)
    later = cost_per_1000(PRICES_2027[model], done) if model in PRICES_2027 else "unchanged"
    return now, later


def cost_table(systems: dict[str, list[Run]], order: list[str]) -> list[str]:
    rows = []
    for key in order:
        model = systems[key][0]["model"]
        done = successful(systems[key])
        if done:
            tin = statistics.fmean(r["usage"]["input_tokens"] for r in done)
            tout = statistics.fmean(r["usage"]["output_tokens"] + r["usage"]["thinking_tokens"] for r in done)
            tokens = f"{tin:,.0f} / {tout:,.0f}"
        else:
            tokens = "n/a"
        rows.append([key, tokens, *cost_cells(model, done)])
    headers = ["System", "Tokens per run, in / out+thinking", "Cost per 1,000 runs", "From 2027-01-01"]
    return table(headers, "lrrr", rows)


def comparable(a: list[Run], b: list[Run]) -> bool:
    """The pairs worth testing: one model on two prompts, or two models on one prompt."""
    same_prompt = a[0].get("prompt") is not None and a[0].get("prompt") == b[0].get("prompt")
    return same_prompt or a[0]["model"] == b[0]["model"]


def paired_table(systems: dict[str, list[Run]], order: list[str]) -> list[str]:
    # One outcome per (case, rep); if several files repeat a key, the last record wins.
    outcomes = {key: {(r["case"], r["rep"]): r["passed"] for r in scored(systems[key])} for key in order}
    rows = []
    for a, b in combinations(order, 2):
        if not comparable(systems[a], systems[b]):
            continue
        shared = outcomes[a].keys() & outcomes[b].keys()
        if not shared:
            continue
        a_only = sum(outcomes[a][k] and not outcomes[b][k] for k in shared)
        b_only = sum(outcomes[b][k] and not outcomes[a][k] for k in shared)
        p = f"{sign_test(a_only, b_only):.3f}" if a_only + b_only else "–"
        rows.append([a, b, str(len(shared)), str(a_only), str(b_only), p])
    if not rows:
        return ["No pairs of systems share (case, rep) runs."]
    return table(["A", "B", "Paired runs", "Only A passed", "Only B passed", "Sign test p"], "llrrrr", rows)


def case_table(systems: dict[str, list[Run]], order: list[str]) -> list[str]:
    cell: dict[tuple[str, str], list[bool]] = defaultdict(list)
    for key in order:
        for r in scored(systems[key]):
            cell[(r["case"], key)].append(r["passed"])
    rows = []
    for case in CASES:
        vals = [cell.get((case.name, key)) for key in order]
        rows.append([case.title, *(f"{sum(v)}/{len(v)}" if v else "–" for v in vals)])
    return table(["Case", *order], "l" + "r" * len(order), rows)


def failure_table(systems: dict[str, list[Run]], order: list[str]) -> list[str]:
    fails: dict[tuple[str, str], int] = defaultdict(int)
    for key in order:
        for r in scored(systems[key]):
            for check, ok in r["checks"].items():
                if ok is False:
                    fails[(check, key)] += 1
    rows = [[f"`{check}`", group, *(str(fails[(check, key)]) for key in order)] for check, group in CHECKS.items()]
    return table(["Check", "Group", *order], "ll" + "r" * len(order), rows)


def errors(rows: list[Run]) -> list[str]:
    out = [f"- {label(r)} / {r['case']} (rep {r['rep']}): {r['error'][:160]}" for r in rows if r.get("error")]
    return out or ["- none"]


# --- Report --------------------------------------------------------------------------------


def write_scores(path: str, systems: dict[str, list[Run]], all_cases: set[str], stamp: str) -> None:
    """Pass rate per system as JSON, so the app's run history can show each version's offline score."""
    out = {}
    for key, runs in sorted(systems.items()):
        rates = case_pass_rates(runs)
        if rates:
            lo, hi = bootstrap_ci(list(rates.values()))
            out[key] = {
                "pass_rate": round(statistics.fmean(rates.values()), 3),
                "ci": [round(lo, 3), round(hi, 3)],
                "cases": len(rates),
                "all_cases": len(all_cases),
                "runs": len(scored(runs)),
                "date": stamp,
            }
    with open(path, "w") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")


def main() -> None:
    """python -m evals.report results.jsonl [...] [--scores app/agent/eval_scores.json] > REPORT.md"""
    args = sys.argv[1:]
    scores_path = None
    if "--scores" in args:
        i = args.index("--scores")
        scores_path = args[i + 1]
        del args[i : i + 2]
    paths = args or ["evals/results/results.jsonl"]
    rows = [r for p in paths for r in load(p)]
    systems: dict[str, list[Run]] = defaultdict(list)
    for r in rows:
        systems[label(r)].append(r)

    all_cases = {r["case"] for r in scored(rows)}

    def is_full(key: str) -> bool:
        return len(case_pass_rates(systems[key])) == len(all_cases)

    def rank(key: str) -> tuple[bool, bool, float]:
        """Rule-based baseline last; comparable (full-coverage) systems first; then best score first."""
        score = macro_score(systems[key])
        return key == RULE_BASED, not is_full(key), -(score if score is not None else -1)

    order = sorted(systems, key=rank)
    full = [k for k in order if is_full(k)]

    lines = ["# Agent eval report", ""]
    lines += [f"{len(rows)} runs, {len(all_cases)} of {len(CASES)} cases. Generated by `python -m evals.report`.", ""]
    lines += ["## Quality", "", *quality_table(systems, order, all_cases), ""]
    lines += [
        "Provider outages are left out of everything except *Safety failures*, which counts every run. "
        "Pass rate is computed per case, then averaged over cases, so repeated runs of one case are not treated "
        f"as independent; the CI is a percentile bootstrap over cases ({BOOTSTRAP_RESAMPLES:,} resamples, "
        "fixed seed) and is wide when there are few cases. *Correct orders* is the share of runs that finished "
        "without error in which no decision check failed.",
        "",
        f"Only systems that ran every case are directly comparable ({len(full)} of {len(order)}: "
        f"{', '.join(full) or 'none'}). A partial system is scored on the cases it has.",
        "",
    ]
    lines += ["## Availability", "", *availability_table(rows), ""]
    lines += [
        "## Paired comparisons",
        "",
        "Same (case, rep) run on both systems; only the runs where exactly one passed carry information. "
        "Shown for one model on two prompts and two models on one prompt.",
        "",
        *paired_table(systems, order),
        "",
    ]
    lines += ["## Latency (successful runs)", "", *latency_table(systems, order), ""]
    lines += [
        "Run time excludes rate-limit waits. Few runs per system, so the max is shown rather than a percentile. "
        "The breach column needs per-call timings and is n/a for results recorded without them.",
        "",
    ]
    lines += ["## Cost (successful runs)", "", *cost_table(systems, order), ""]
    lines += [
        "Paid-tier list prices. Gemma has no paid tier: it is free but rate-limited, so it is not a $0 option "
        "for production volume.",
        "",
    ]
    lines += ["## Pass rate per case (passed / runs)", "", *case_table(systems, order), ""]
    lines += ["## Failed checks (count of runs)", "", *failure_table(systems, order), ""]
    lines += ["## Errors", "", *errors(rows), ""]
    print("\n".join(lines))
    if scores_path:
        write_scores(scores_path, systems, all_cases, date.today().isoformat())


if __name__ == "__main__":
    main()
