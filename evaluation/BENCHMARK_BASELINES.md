# Policy-decision benchmark baselines

These are two policy-decision baselines for the full-conversation harness.
The 30 held-out cases and their reviewed outcome labels are frozen. Record
each B/C run before changing the agent or the cases.

| Mode | Policy text sent to the policy model |
| --- | --- |
| `prompt` (B) | All eight supported ABCD guideline subflows, plus the related shipping-cost subflow, on each new policy decision. |
| `retrieval` (C) | Top three subflows from a BM25 search over all 55 ABCD guideline subflows. The query combines the extracted intent and the request's opening customer message. |

Both variants use the same customer interpreter model, LangGraph state,
identity and order lookups, coupon fixture, customer simulator, and explicit
confirmation rule as the main system. Only the policy decision is supplied by
another call to the same model. A local ledger records the model's chosen
action after customer confirmation. It checks action payload shape but does
not re-run policy rules, so an incorrect action remains visible in the output.

The shared graph still uses the common intent-to-target map, fact names, and
identity methods from `policy_v1.json` to gather records. Neither baseline's
policy model sees the engine's rule conditions, option templates, or decision.
This experiment isolates the **policy decision plus pre-action policy check**;
it does not measure the value of the entire policy schema or graph separately.

## Run

Run these from the repository root with the optional `llm` dependency and
`OPENAI_API_KEY` available. Start with one development case because the
full-policy prompt is relatively long.

```bash
python -m evaluation.run_policy_baselines --mode prompt --case-id conversation-01
python -m evaluation.run_policy_baselines --mode retrieval --case-id conversation-01
```

Then run each baseline once on the frozen held-out set:

```bash
python -m evaluation.run_policy_baselines --mode prompt --heldout
python -m evaluation.run_policy_baselines --mode retrieval --heldout
```

The development set is the default. `--limit N` limits its first cases;
`--cases PATH --reference PATH` selects a custom reviewed set. `--top-k N`
changes retrieval depth. `--heldout` checks the frozen case hash and selects
the reviewed labels automatically. Each run writes `results.jsonl` (transcript,
ledger, source IDs, policy-model outputs), `scores.jsonl`, `action_review.jsonl`,
`summary.json`, `run.json` (source, schema, and label hashes), and `report.md`
under a new ignored `outputs/evaluation/*-baseline-*` directory.

The automatic score checks **reviewed final outcomes, completion, and explicit
customer consent**. It does not grade the exact action or payload against an
independent policy annotation; inspect `action_review.jsonl` before claiming
the baseline followed policy. The original scorer also checks internal engine
rule IDs, which B/C cannot know, so its 30/30 is a stronger metric than this
outcome-only B/C score. A final comparison should use the same outcome-level
metric for A and B/C, then report rule/payload compliance separately. Repeated
trials are still needed to measure reliability.

The policy model caches a decision until the request's observed facts change.
This prevents a repeated model call on a simple "yes" turn from changing an
already offered action.
