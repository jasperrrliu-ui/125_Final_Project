# B: policy decision module ablation

B keeps A's interpreter, LangGraph state, identity and order lookups, coupon
fixture, customer simulator, consent path, and **policy-v1.2.0 fact schema**.
At the decision node, B replaces deterministic policy evaluation with one
model call that sees the nine relevant ABCD guideline subflows in its prompt.
Its simulated action ledger does not perform A's second policy gate check.
This isolates the decision module and pre-action check together; it does not
test removal of the entire policy file or graph.

Before the decision call, B reads an order when an order ID is present and
checks a coupon when a coupon code is present. This read schedule uses only
the presence of identifiers, not policy-rule conditions. Its model sees known
system/customer facts and still-askable customer facts; unavailable system
facts are omitted. A request for any unaskable fact becomes a scored handoff
with reason `model_requested_unaskable_fact`.

## Common A/B score

The frozen 30 held-out cases have independently reviewed **final-outcome**
labels. For **executed operations**, the reference is the actual operations in
A's archived 30/30 run under reviewed policy v1.2.0:
`evaluation/runs/20261129T005342Z-gpt-5.4-mini-heldout/results.jsonl`.
The scorer verifies that archive's case and label hashes, 30 passing original
scores, and ledger policy version before using it. It compares each case's
executed action type, order ID, and full payload; it also detects missing or
extra executed actions. The comparison is intentionally exact. If B chooses
another valid option, such as a different return method, it will fail this
operation check because the observed operation differs from A's. Review such
differences separately before making a policy-compliance claim.

Both A and B use the same scorer for reviewed final outcomes, completion,
operation correctness, and explicit affirmative consent. A's new score is
computed offline from its archived results; no model call is needed. The
operation reference is derived from A and is **not** a separate independent
human action label set.

## Commands

From the repository root with the optional `llm` dependency and
`OPENAI_API_KEY` set:

```bash
python3 -m unittest -q evaluation.test_prompt_baseline
python3 -m evaluation.run_prompt_baseline
```

The second command runs all 20 development conversations and does not score
operations. Inspect the distribution of policy-model `need` requests and
confirm zero run errors before deciding whether to use the held-out set again.
The first B held-out run remains archived; its system-fact request interface
had a defect, so treat its score as diagnostic rather than an effect estimate.
If a second held-out run is approved, keep both runs and record the reason for
the repeat in `results.md`.

The runner checks the frozen case hash and A operation reference before any
held-out model call. It writes
`results.jsonl`, `scores.jsonl`, `action_review.jsonl`, `summary.json`,
`run.json`, and `report.md` under an ignored
`outputs/evaluation/*-baseline-prompt` directory. Each completed held-out invocation,
including a partial selection or one with run errors, appends a provenance row
to `evaluation/heldout/runs.jsonl`.

The original A results and original score remain untouched. Its common-score
rescore is saved in the archived A run's `rescore-ab/` directory. Compare the
A and B `summary.json` and inspect operation mismatches in `scores.jsonl`.

