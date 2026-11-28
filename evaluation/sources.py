"""Read the ABCD guidelines as plain text for audit and labeling prompts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
GUIDELINES = ROOT / "raw_data" / "guidelines.json"
POLICY = ROOT / "processed_data" / "policy" / "policy_v1.json"
CASES = ROOT / "evaluation" / "cases"

# The ABCD subflow that each of the eight intents comes from.
INTENT_SUBFLOW = {
    "return_size": ("Product Defect", "Return Due to Size"),
    "return_color": ("Product Defect", "Return Due to Color"),
    "return_stain": ("Product Defect", "Return Due to Stain"),
    "manage_cancel": ("Order Issue", "Manage Cancel"),
    "manage_upgrade": ("Order Issue", "Manage Upgrade"),
    "manage_downgrade": ("Order Issue", "Manage Downgrade"),
    "promo_code_invalid": ("Purchase Dispute", "Promo Code Invalid"),
    "promo_code_out_of_date": ("Purchase Dispute", "Promo Code Out of Date"),
}

# Extra source text shown with an intent. Manage Downgrade offers a credit
# "for the amount of the shipping fee" but never states the amount; the only
# amount in the guidelines is in Shipping Cost (standard shipping $8.00),
# which Manage Downgrade's own note names as the related flow.
RELATED_SUBFLOWS = {
    "manage_downgrade": [("Shipping Issue", "Shipping Cost")],
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_guidelines() -> dict[str, Any]:
    return json.loads(GUIDELINES.read_text(encoding="utf-8"))


def subflow_text(flow: str, subflow: str, guidelines: dict | None = None) -> str:
    """One subflow as numbered steps; step and line numbers match JSON indexes."""
    g = guidelines or load_guidelines()
    node = g[flow]["subflows"][subflow]
    lines = [f"Source: {flow} > {subflow}"]
    for i, note in enumerate(node.get("instructions", [])):
        lines.append(f"  Note {i}: {note}")
    for i, action in enumerate(node["actions"]):
        button = action.get("button")
        tag = f" [{button}]" if button and button != "N/A" else ""
        lines.append(f"  Step {i}{tag}: {action['text']}")
        for j, sub in enumerate(action.get("subtext", [])):
            lines.append(f"    {i}.{j}: {sub}")
    return "\n".join(lines)


def intent_source_text(intent: str, guidelines: dict | None = None) -> str:
    g = guidelines or load_guidelines()
    parts = [subflow_text(*INTENT_SUBFLOW[intent], g)]
    for flow, subflow in RELATED_SUBFLOWS.get(intent, []):
        parts.append("Related source:\n" + subflow_text(flow, subflow, g))
    return "\n\n".join(parts)


def resolve_provenance(ref: str, guidelines: dict | None = None) -> str | None:
    """Text at an ``abcd:Flow/subflows/Name/actions/i/subtext/j`` path, or None."""
    if not ref.startswith("abcd:"):
        return None
    g = guidelines or load_guidelines()
    node: Any = g
    for part in ref[len("abcd:"):].split("/"):
        if isinstance(node, list):
            node = node[int(part)]
        else:
            node = node[part]
    if isinstance(node, dict) and "actions" in node:  # a whole subflow
        return None
    if isinstance(node, dict):
        return node.get("text")
    return str(node)


def provenance_subflows(refs: list[str]) -> list[tuple[str, str]]:
    seen: list[tuple[str, str]] = []
    for ref in refs:
        if ref.startswith("abcd:"):
            parts = ref[len("abcd:"):].split("/")
            key = (parts[0], parts[2])
            if key not in seen:
                seen.append(key)
    return seen
