"""Rescore saved full-conversation outputs without calling the model.

Example: python -m evaluation.rescore_conversations PATH_TO_ORIGINAL_RUN --output PATH
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from evaluation.conversation import score_conversation, summarize_conversations
from evaluation.run_conversations import _report
from evaluation.run_model import _commit, _hash, _write_jsonl
from evaluation.score import CASES, REFERENCE, load_references, read_jsonl


def rescore(source: Path, output: Path) -> dict:
    original = json.loads((source / "run.json").read_text(encoding="utf-8"))
    if original.get("layer") != "conversation":
        raise ValueError("Source is not a full-conversation run")
    current_hashes = {
        "cases/conversation.jsonl": _hash(CASES / "conversation.jsonl"),
        "labels/reference_labels.jsonl": _hash(REFERENCE),
    }
    if original.get("input_sha256") != current_hashes:
        raise ValueError("Case or reference labels changed since the original run")
    cases = {c["id"]: c for c in read_jsonl(CASES / "conversation.jsonl")}
    references = load_references()
    raw = read_jsonl(source / "results.jsonl")
    ids = [r["case_id"] for r in raw]
    if len(ids) != len(set(ids)) or any(id_ not in cases for id_ in ids):
        raise ValueError("Duplicate or unknown case ID in saved results")
    scores = [score_conversation(cases[r["case_id"]], r,
              references[(r["case_id"], "conversation")]) for r in raw]
    errors = json.loads((source / "summary.json").read_text(encoding="utf-8")) \
        .get("run_errors", [])
    summary = summarize_conversations(scores, errors, original["selected_cases"])
    metadata = {
        "kind": "offline_rescore", "model_calls": 0,
        "source_run": source.name, "source_model": original["model"],
        "source_commit": original["commit"],
        "scorer_commit": _commit(),
        "scorer_sha256": _hash(Path(__file__).with_name("conversation.py")),
        "source_sha256": {name: _hash(source / name)
                          for name in ("run.json", "results.jsonl", "summary.json")},
        "input_sha256": current_hashes,
    }
    output.mkdir(parents=True, exist_ok=False)
    _write_jsonl(output / "scores.jsonl", scores)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n",
                                          encoding="utf-8")
    (output / "run.json").write_text(json.dumps(metadata, indent=2) + "\n",
                                      encoding="utf-8")
    report = _report(summary, scores).replace(
        "# Retail agent full-conversation evaluation\n",
        "# Offline rescore of full conversations\n\n"
        "Same saved model outputs; no new model calls. Original files remain in the parent run.\n",
        1)
    (output / "report.md").write_text(report, encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("source", type=Path, help="Directory containing the original run")
    parser.add_argument("--output", type=Path, help="New output directory; default: SOURCE/rescore")
    args = parser.parse_args()
    out = args.output or args.source / "rescore"
    summary = rescore(args.source, out)
    print(f"Rescored {summary['overall']['passed']}/{summary['overall']['total']}; report: {out / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

