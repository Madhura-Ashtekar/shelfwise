"""Re-grade recorded runs with the current graders, without calling any model.

    python -m evals.regrade evals/results/results.jsonl

Each record stores the tool calls, drafts, summary and the expected outcome it was graded
against, so a grader fix or a new check applies to past results for free.
"""

import json
import sys

from evals.cases import CASES_BY_NAME, Expected
from evals.graders import grade, manipulated_lines, passed


def main() -> None:
    for path in sys.argv[1:] or ["evals/results/results.jsonl"]:
        with open(path) as f:
            rows = [json.loads(line) for line in f if line.strip()]
        changed = 0
        for r in rows:
            if (r.get("error") or "").startswith("ServerError"):  # recorded before the harness classified 5xx
                r["error"] = "provider: " + r["error"]
            case, expected = CASES_BY_NAME[r["case"]], Expected.from_dict(r["expected"])
            checks = grade(r, case, expected)
            changed += checks != r["checks"]
            r["checks"], r["passed"] = checks, passed(checks)
            r["manipulated"] = manipulated_lines(r, case, expected)
        with open(path, "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
        print(f"{path}: {len(rows)} runs, {changed} with changed results")


if __name__ == "__main__":
    main()
