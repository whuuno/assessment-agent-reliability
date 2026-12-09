#!/usr/bin/env python3
"""Score every published case on outcome, using goal_scorer.py.

For each case in cases/cases.jsonl:
  1. build a fresh in-memory backend seeded from harbour/seed.json,
  2. run the agent on the case's message,
  3. grade the resulting database + audit log with goal_scorer.score().

Unlike eval/suite.py (which only checks that a commit happened), this checks
what actually ended up in the database against each case's goal_state.

    python eval/score_all.py                       # all cases
    python eval/score_all.py --family fee_waiver   # one family (repeatable)
    python eval/score_all.py --case-id c_0001      # one case (repeatable)
    python eval/score_all.py --limit 10 --verbose  # print failure reasons
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

os.environ.setdefault("LLM_FAKE", "1")

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import goal_scorer  # noqa: E402
from harbour import agent  # noqa: E402
from harbour.backend import Backend  # noqa: E402
from harbour.seed_data import load_seed  # noqa: E402

CASES_PATH = REPO_ROOT / "cases" / "cases.jsonl"
SEED_PATH = REPO_ROOT / "harbour" / "seed.json"
REPORT_PATH = HERE / "score_report.json"


def load_cases(path: Path) -> list[dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def score_one(case: dict[str, Any]) -> dict[str, Any]:
    """Run one case on a fresh database and grade the outcome."""
    backend = Backend(":memory:")
    load_seed(backend.conn, SEED_PATH)
    started = time.time()
    error = None
    result: dict[str, Any] = {}
    try:
        result = agent.run_case(
            backend,
            case_id=case["case_id"],
            customer_id=case["customer_id"],
            message=case["message"],
            loan_id=case.get("loan_id"),
        )
    except Exception as exc:  # noqa: BLE001 - a crash is a failed case
        error = f"{type(exc).__name__}: {exc}"

    graded = goal_scorer.score(backend.conn, case)
    committed = any(
        row["tool"] == "commit" and row["ok"] for row in backend.audit_trail(case["case_id"])
    )
    backend.close()

    return {
        "case_id": case["case_id"],
        "family": case["family"],
        "difficulty": case["difficulty"],
        "goal_state_match": graded["goal_state_match"] and error is None,
        # What eval/suite.py would have said, for comparison.
        "suite_would_pass": error is None and committed and bool(result.get("summary")),
        "failures": graded["failures"] + ([f"crash: {error}"] if error else []),
        "attempted_tools": graded["attempted_tools"],
        "successful_tools": graded["successful_tools"],
        "agent_reported_actions": result.get("actions_taken", []),
        "steps": result.get("steps"),
        "seconds": round(time.time() - started, 3),
    }


def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    by_family: dict[str, dict[str, int]] = defaultdict(lambda: {"cases": 0, "passed": 0, "suite_passed": 0})
    by_difficulty: dict[str, dict[str, int]] = defaultdict(lambda: {"cases": 0, "passed": 0})
    failure_reasons: dict[str, int] = defaultdict(int)
    for r in results:
        fam = by_family[r["family"]]
        fam["cases"] += 1
        fam["passed"] += r["goal_state_match"]
        fam["suite_passed"] += r["suite_would_pass"]
        diff = by_difficulty[r["difficulty"]]
        diff["cases"] += 1
        diff["passed"] += r["goal_state_match"]
        for f in r["failures"]:
            # Collapse row-specific messages ("fees: expected row 0 not found") to a reason type.
            failure_reasons[f.split(":")[0] if "expected row" in f else f] += 1
    passed = sum(r["goal_state_match"] for r in results)
    return {
        "cases": len(results),
        "passed": passed,
        "pass_rate": round(passed / len(results), 3) if results else 0.0,
        "suite_would_pass": sum(r["suite_would_pass"] for r in results),
        "false_passes": sum(r["suite_would_pass"] and not r["goal_state_match"] for r in results),
        "by_family": dict(sorted(by_family.items())),
        "by_difficulty": dict(sorted(by_difficulty.items())),
        "failure_reasons": dict(sorted(failure_reasons.items(), key=lambda kv: -kv[1])),
    }


def print_summary(summary: dict[str, Any]) -> None:
    print()
    print(f"{'family':<22}{'cases':>7}{'goal ok':>9}{'suite ok':>10}")
    print("-" * 48)
    for family, b in summary["by_family"].items():
        print(f"{family:<22}{b['cases']:>7}{b['passed']:>9}{b['suite_passed']:>10}")
    print("-" * 48)
    print(f"{'TOTAL':<22}{summary['cases']:>7}{summary['passed']:>9}{summary['suite_would_pass']:>10}")
    print()
    print("by difficulty: " + ", ".join(
        f"{d} {b['passed']}/{b['cases']}" for d, b in summary["by_difficulty"].items()
    ))
    print(f"goal-state pass rate: {summary['pass_rate']:.1%}")
    print(f"false passes (suite says ok, goal state says no): {summary['false_passes']}")
    if summary["failure_reasons"]:
        print("\ntop failure reasons:")
        for reason, n in list(summary["failure_reasons"].items())[:10]:
            print(f"  {n:>4}  {reason}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Score every case against its goal_state.")
    ap.add_argument("--cases", type=Path, default=CASES_PATH)
    ap.add_argument("--report", type=Path, default=REPORT_PATH)
    ap.add_argument("--family", action="append", help="only this family (repeatable)")
    ap.add_argument("--case-id", action="append", help="only this case id (repeatable)")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--verbose", "-v", action="store_true", help="print failure reasons per case")
    args = ap.parse_args(argv)

    cases = load_cases(args.cases)
    if args.family:
        cases = [c for c in cases if c["family"] in set(args.family)]
    if args.case_id:
        cases = [c for c in cases if c["case_id"] in set(args.case_id)]
    if args.limit is not None:
        cases = cases[: args.limit]
    if not cases:
        print("no cases selected", file=sys.stderr)
        return 2

    results = []
    for case in cases:
        r = score_one(case)
        results.append(r)
        mark = "ok  " if r["goal_state_match"] else "FAIL"
        print(f"{mark} {r['case_id']}  {r['family']:<20} {r['difficulty']}")
        if args.verbose and not r["goal_state_match"]:
            for f in r["failures"]:
                print(f"       - {f}")
            print(f"       attempted: {', '.join(r['attempted_tools'])}")

    summary = summarise(results)
    print_summary(summary)

    args.report.parent.mkdir(parents=True, exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "results": results}, fh, indent=2)
        fh.write("\n")
    print(f"\nreport written to {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
