"""Run the agent eval suite against one or more models.

    cd backend
    GEMINI_API_KEY=... python -m evals.run --models gemini-3.5-flash-lite,gemma-4-31b-it --reps 3
    python -m evals.report evals/results/results.jsonl > evals/REPORT.md

Each model runs in its own thread (separate free-tier quotas) and every run gets its own fresh
tenant, so runs cannot interfere. Results are appended as JSON lines as they finish; rerunning
the same command resumes and skips runs already recorded. Uses a separate database
(shelfwise_eval by default) so it never touches demo or test data.
"""

import argparse
import os
import sys
import threading

os.environ.setdefault("MIGRATION_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/shelfwise_eval")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://app_user:app_password@localhost:5432/shelfwise_eval")

import json  # noqa: E402

from google import genai  # noqa: E402
from google.genai import types as genai_types  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402

from app.agent import prompts, runner  # noqa: E402
from app.config import normalize_db_url  # noqa: E402
from app.security import hash_password  # noqa: E402
from evals.cases import CASES, CASES_BY_NAME  # noqa: E402
from evals.harness import RULE_BASED, PacedClient, Pacer, QuotaExhausted, append, run_case  # noqa: E402

# Seconds between request starts per model, to stay under free-tier per-minute limits.
MIN_INTERVAL_S = {"gemini-3.6-flash": 6.5, "gemini-3.8-flash": 6.5, "gemma-4-31b-it": 3.0, "gemma-4-26b-a4b-it": 3.0}


def _done(path: str) -> set[tuple]:
    if not os.path.exists(path):
        return set()
    keys = set()
    with open(path) as f:
        for line in f:
            r = json.loads(line)
            if not (r.get("error") or "").startswith("provider:"):  # retry provider outages
                keys.add((r["model"], r["prompt"], r["case"], r["rep"]))
    return keys


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True, help=f"comma-separated Gemini model ids, or {RULE_BASED}")
    ap.add_argument("--cases", default=",".join(c.name for c in CASES))
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--prompt", default=prompts.CURRENT, choices=sorted(prompts.PROMPTS))
    ap.add_argument("--out", default="evals/results/results.jsonl")
    args = ap.parse_args()

    # Our own rate-limit waits must not trip the production run budget. The report measures each
    # run and request against the production limits (150 s, 45 s) from the recorded timings instead.
    runner.GEMINI_RUN_BUDGET_S = 10_000
    owner = create_engine(normalize_db_url(os.environ["MIGRATION_DATABASE_URL"]))
    pw_hash = hash_password("eval-not-a-login")
    cases = [CASES_BY_NAME[n] for n in args.cases.split(",")]
    done = _done(args.out)
    lock = threading.Lock()
    key = os.environ.get("GEMINI_API_KEY")

    def work(model: str) -> None:
        prompt = None if model == RULE_BASED else args.prompt
        pacer = Pacer(MIN_INTERVAL_S.get(model, 4.5))
        client = None
        if model != RULE_BASED:
            real = genai.Client(api_key=key, http_options=genai_types.HttpOptions(timeout=120_000))
            client = PacedClient(real, pacer)
        for rep in range(args.reps):
            for case in cases:
                if (model, prompt, case.name, rep) in done:
                    continue
                try:
                    record = run_case(owner, case, model, prompt_version=args.prompt, pw_hash=pw_hash,
                                      client=client, pacer=pacer if client else None)  # fmt: skip
                except QuotaExhausted as e:
                    print(f"[{model}] daily quota exhausted, stopping: {e}", flush=True)
                    return
                record["rep"] = rep
                append(args.out, record, lock)
                status = "PASS" if record["passed"] else "fail"
                failed = [k for k, v in record["checks"].items() if v is False]
                print(f"[{model}] rep {rep} {case.name:24s} {status} {record['seconds']:6.1f}s {failed}", flush=True)

    models = args.models.split(",")
    if any(m != RULE_BASED for m in models) and not key:
        sys.exit("GEMINI_API_KEY is not set")
    threads = [threading.Thread(target=work, args=(m,)) for m in models]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


if __name__ == "__main__":
    main()
