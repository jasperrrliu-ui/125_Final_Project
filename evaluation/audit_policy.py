"""Check policy_v1.json against the ABCD guidelines it was transcribed from.

Three kinds of check, one model call each:

* rule: one family rule against the source text it cites and the full source
  subflow(s): wrong condition, missing condition, or a condition the source
  does not support;
* coverage: all rules of one family against the source subflows: a branch of
  the source that no rule handles, or two rules that contradict the source;
* general: one general rule (identity, confirmation, ...) for conflicts with
  the source. These are project or tau-bench rules, so the model can only
  report conflicts, not confirm them; they are listed for the reviewer to decide.

Outputs go to evaluation/policy_audit/<model>/: audit.jsonl (all answers),
report.md (for reading), review.csv (one row per issue, with a column for the
reviewer's decision), run.json (model, prompt version, input hashes), and
cache.jsonl (exact requests and answers, for reproduction).

    python -m evaluation.audit_policy --model <model different from the agent's>
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from evaluation.llm import CachedLLM, check_model, model_dir, run_metadata
from evaluation.sources import (GUIDELINES, INTENT_SUBFLOW, POLICY, ROOT, RELATED_SUBFLOWS,
                                load_guidelines, provenance_subflows, resolve_provenance,
                                sha256, subflow_text)
from agent.env import load_dotenv

PROMPT_VERSION = "audit-2026-11-28"
OUT_ROOT = ROOT / "evaluation" / "policy_audit"

SYSTEM = (
    "You audit a project's machine-readable transcription of a customer-service policy "
    "against the source guidelines it was written from. Be concrete and conservative.\n"
    "- Judge only against the source text you are given. Do not propose business ideas "
    "the source does not support.\n"
    "- Cite source lines by subflow and number, for example 'Manage Upgrade 3.1'.\n"
    "- The source was written for human agents who ask the customer for facts such as "
    "shipping status or membership level. The project reads these from system records "
    "when they exist and asks the customer only when a record has no value. Treat "
    "'ask the customer for X' as 'determine X'; do not report this difference itself.\n"
    "- Rules in a family are checked in order and the first rule whose condition holds "
    "decides. A condition can rely on earlier rules having failed.\n"
    "- The project fixes today's date (evaluation_date) so date windows can be computed.\n"
    "- If the rule matches the source, say so and list no issues."
)


class Issue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["wrong_condition", "missing_condition", "unsupported_condition",
                  "wrong_outcome", "missing_branch", "conflict", "unclear_source", "other"]
    explanation: str = Field(description="What is wrong, in one or two sentences.")
    source_refs: list[str] = Field(default_factory=list, description="e.g. 'Manage Upgrade 3.1'")
    suggested_change: str = Field(description="The smallest change to the rule that fixes it.")


class RuleAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Literal["matches_source", "has_issues", "source_unclear"]
    issues: list[Issue] = Field(default_factory=list)
    summary: str = Field(description="One sentence.")


class CoverageAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Literal["complete", "has_gaps"]
    issues: list[Issue] = Field(default_factory=list)
    summary: str


class GeneralAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Literal["no_conflict", "conflicts_with_source", "not_addressed_by_source"]
    issues: list[Issue] = Field(default_factory=list)
    summary: str


def _facts_in(condition: Any, found: set[str]) -> set[str]:
    if isinstance(condition, dict):
        if "fact" in condition:
            found.add(condition["fact"])
        for value in condition.values():
            _facts_in(value, found)
    elif isinstance(condition, list):
        for value in condition:
            _facts_in(value, found)
    return found


def build_units(policy: dict, guidelines: dict) -> list[dict[str, Any]]:
    units = []
    families = policy["intent_families"]
    for family, spec in policy["families"].items():
        intents = families[family]
        source = "\n\n".join(subflow_text(*INTENT_SUBFLOW[i], guidelines) for i in intents)
        related_keys = [fs for i in intents for fs in RELATED_SUBFLOWS.get(i, [])]
        related = [subflow_text(f, s, guidelines) for f, s in related_keys]
        shown = {INTENT_SUBFLOW[i] for i in intents} | set(related_keys)
        for index, rule in enumerate(spec["rules"]):
            cited = [{"ref": ref, "text": resolve_provenance(ref, guidelines)}
                     for ref in rule.get("provenance", [])]
            extra = [subflow_text(f, s, guidelines) for f, s in provenance_subflows(
                rule.get("provenance", [])) if (f, s) not in shown]
            facts = sorted(_facts_in(rule.get("when"), set()))
            payload = {
                "family": family, "intents": intents,
                "rule": rule,
                "rules_before_this_one": [{"id": r["id"], "when": r.get("when")}
                                          for r in spec["rules"][:index]],
                "cited_source": cited,
                "facts": {f: policy["facts"][f] for f in facts},
                "constants": policy["constants"],
                "option_templates": policy.get("option_templates", {}),
                "evaluation_date": {"date": policy["as_of"], "note": policy["as_of_note"]},
            }
            text = (f"Project rule to check:\n{json.dumps(payload, indent=2, ensure_ascii=False)}"
                    f"\n\nSource subflow(s):\n{source}"
                    + ("\n\nOther source cited by the rule:\n" + "\n\n".join(extra) if extra else "")
                    + ("\n\nRelated source:\n" + "\n\n".join(related) if related else ""))
            units.append({"unit_id": f"rule:{rule['id']}", "kind": "rule", "family": family,
                          "rule_id": rule["id"], "schema": RuleAudit, "user": text})
        payload = {"family": family, "intents": intents, "rules_in_order": spec["rules"],
                   "facts": policy["facts"], "constants": policy["constants"],
                   "evaluation_date": {"date": policy["as_of"], "note": policy["as_of_note"]}}
        units.append({
            "unit_id": f"coverage:{family}", "kind": "coverage", "family": family, "rule_id": None,
            "schema": CoverageAudit,
            "user": ("Check whether these rules, taken together, handle every branch of the "
                     "source subflow(s), and whether any two rules contradict the source.\n\n"
                     f"Project rules:\n{json.dumps(payload, indent=2, ensure_ascii=False)}\n\n"
                     f"Source subflow(s):\n{source}"
                     + ("\n\nRelated source:\n" + "\n\n".join(related) if related else "")),
        })
    all_sources = "\n\n".join(subflow_text(*fs, guidelines) for fs in INTENT_SUBFLOW.values())
    for rule in policy["general_rules"]:
        units.append({
            "unit_id": f"general:{rule['id']}", "kind": "general", "family": None,
            "rule_id": rule["id"], "schema": GeneralAudit,
            "user": ("This general rule applies to all eight request types. It is a project "
                     "or tau-bench rule, not transcribed from the source. Report only whether "
                     "it conflicts with the source, or whether the source does not address it."
                     f"\n\nGeneral rule:\n{json.dumps(rule, indent=2, ensure_ascii=False)}\n\n"
                     f"Source subflows for the eight request types:\n{all_sources}"),
        })
    return units


def write_outputs(out_dir: Path, results: list[dict], model: str) -> None:
    with open(out_dir / "audit.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for r in results:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    lines = [f"# Policy audit ({model})", "",
             "Generated by `python -m evaluation.audit_policy`. Record decisions in "
             "`review.csv`, then edit `processed_data/policy/policy_v1.json`.", ""]
    for kind, title in (("rule", "Rules"), ("coverage", "Coverage by family"),
                        ("general", "General rules")):
        lines += [f"## {title}", "", "| Unit | Verdict | Summary |", "| --- | --- | --- |"]
        for r in (x for x in results if x["kind"] == kind):
            summary = r["output"]["summary"].replace("|", "\\|")
            lines.append(f"| `{r['unit_id']}` | {r['output']['verdict']} | {summary} |")
        lines.append("")
    lines += ["## Issues", ""]
    for r in results:
        for i, issue in enumerate(r["output"]["issues"], 1):
            refs = ", ".join(issue["source_refs"]) or "none cited"
            lines += [f"### {r['unit_id']} #{i}: {issue['kind']}", "",
                      issue["explanation"], "", f"Source: {refs}", "",
                      f"Suggested change: {issue['suggested_change']}", ""]
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    with open(out_dir / "review.csv", "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["unit_id", "rule_id", "verdict", "issue_no", "kind", "explanation",
                         "source_refs", "suggested_change", "decision", "note"])
        for r in results:
            for i, issue in enumerate(r["output"]["issues"], 1):
                writer.writerow([r["unit_id"], r["rule_id"] or "", r["output"]["verdict"], i,
                                 issue["kind"], issue["explanation"],
                                 "; ".join(issue["source_refs"]), issue["suggested_change"],
                                 "", ""])


def run(model: str, transport=None, out_root: Path = OUT_ROOT) -> list[dict]:
    check_model(model)
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    guidelines = load_guidelines()
    out_dir = model_dir(out_root, model)
    llm = CachedLLM(model, out_dir, transport)
    results = []
    for unit in build_units(policy, guidelines):
        output = llm.ask(unit["unit_id"], SYSTEM, unit["user"], unit["schema"])
        results.append({k: unit[k] for k in ("unit_id", "kind", "family", "rule_id")}
                       | {"output": output})
    write_outputs(out_dir, results, model)
    meta = run_metadata(model, PROMPT_VERSION,
                        {"guidelines.json": sha256(GUIDELINES), "policy_v1.json": sha256(POLICY)},
                        units=len(results), new_model_calls=llm.calls,
                        issues=sum(len(r["output"]["issues"]) for r in results))
    (out_dir / "run.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("units", "new_model_calls", "issues")}))
    return results


def main() -> None:
    load_dotenv()  # OPENAI_API_KEY etc. from a local .env, if present
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    run(args.model)


if __name__ == "__main__":
    main()
