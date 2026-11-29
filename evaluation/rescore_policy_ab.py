"""Re-score the archived A run with the common A/B outcome and operation checks.

No model calls are made.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from evaluation.run_model import _hash, _write_jsonl
from evaluation.score import ROOT, load_references, read_jsonl
from evaluation.score_policy_ab import A_RUN, HELDOUT, load_a_operations, score_case, summarize


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--a-run", type=Path, default=A_RUN)
    parser.add_argument("--output", type=Path,
                        help="New output directory; default is timestamped under outputs/evaluation")
    args = parser.parse_args()
    case_path = HELDOUT / "conversation.jsonl"
    label_path = HELDOUT / "reference_labels.jsonl"
    a_operations = load_a_operations(args.a_run, cases=case_path, labels=label_path)
    cases = {case["id"]: case for case in read_jsonl(case_path)}
    references = load_references(label_path)
    results = read_jsonl(args.a_run / "results.jsonl")
    scores = [score_case(cases[result["case_id"]], result,
                         references[(result["case_id"], "conversation")],
                         a_operations) for result in results]
    summary = summarize(scores, [], len(cases), operations_scored=True)
    if summary["overall"]["passed"] != 30:
        raise ValueError("Archived A run failed the common A/B scoring check")
    try:
        source_run = args.a_run.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        source_run = str(args.a_run.resolve())
    created = datetime.now(timezone.utc)
    output = args.output or ROOT / "outputs" / "evaluation" / \
        f"{created:%Y%m%dT%H%M%SZ}-A-rescore-ab"
    output.mkdir(parents=True, exist_ok=False)
    _write_jsonl(output / "scores.jsonl", scores)
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    metadata = {
        "kind": "offline_rescore", "system": "A", "scorer": "evaluation.score_policy_ab",
        "created_at": created.isoformat(),
        "source_run": source_run,
        "source_results_sha256": _hash(args.a_run / "results.jsonl"),
        "source_run_sha256": _hash(args.a_run / "run.json"),
        "heldout_cases_sha256": _hash(case_path), "heldout_labels_sha256": _hash(label_path),
        "operation_reference": "archived A operations under reviewed policy v1.2.0",
        "model_calls": 0,
    }
    (output / "run.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    (output / "report.md").write_text(
        "# A: common A/B offline rescore\n\n"
        "No model calls. Final outcomes, executed operation type and payload, "
        "completion, and explicit consent were scored against reviewed labels "
        "and A's archived policy-v1.2.0 operations. The operation reference "
        "is derived from A's prior run, not independently annotated.\n\n"
        f"Passed: {summary['overall']['passed']}/{summary['overall']['total']}. "
        f"Operations correct: {summary['overall']['operations_correct']}/"
        f"{summary['overall']['total']} cases; "
        f"{summary['overall']['expected_executed_operations']} expected "
        "executed operations.\n",
        encoding="utf-8")
    print(f"A common score: {summary['overall']['passed']}/{summary['overall']['total']}")
    print(f"Report: {output / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

