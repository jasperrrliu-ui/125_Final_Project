# Frozen held-out conversations

30 full-conversation cases kept out of development. Use them **once**, for
the final result, after the agent is finished. Do not look at individual
held-out transcripts while still changing the agent.

## What makes them held out

* No order and no customer that appears anywhere in the development cases
  (`evaluation/cases/cp1.jsonl`, `cp2.jsonl`, `conversation.jsonl`) is used:
  114 orders and 87 customers are excluded. Each held-out case has its own
  customer.
* Every opening message uses phrasing written only for this set, including
  lowercase and casual wording; none matches a development message.
* Orders may come from any ABCD split. Nothing is trained on ABCD, so held
  out here means held out from our development loop.

## What they cover

| Request type | Cases | Scenarios |
| --- | ---: | --- |
| Returns (size, color, stain) | 9 | Gold, Silver, Bronze, and Guest; receipt yes and no; refusal; withdrawal; opening without an order number or identity |
| Cancel | 4 | which item (asked), shipped member refund, shipped guest decline, refusal |
| Upgrade | 5 | Gold free, paid refused, paid accepted, already shipped, missing shipping status (handoff) |
| Downgrade | 4 | unshipped, shipped member credit, shipped guest decline, withdrawal |
| Promo code | 5 | Oracle yes, member goodwill after Oracle no, guest decline, refusal, member with no Oracle answer (new code) |
| Two requests | 3 | return + downgrade, cancel + return, return + upgrade (one completed, one declined) |

Final outcomes across the 33 requests: 18 completed, 8 declined by policy,
6 declined or withdrawn by the customer, 1 handed off.

Every case was checked before freezing: the real conversation runner, with the
deterministic customer simulator and an interpreter that reads every message
correctly, completes the case and reaches the expected outcomes, and the
conversation scorer passes it. `evaluation.test_heldout` repeats that check.

## Freezing

`manifest.json` records the SHA-256 of `conversation.jsonl`, and
`evaluation/test_heldout.py` holds the same value. If the file changes, the
test fails and `run_conversations --heldout` refuses to run. Do not rebuild
with `python -m evaluation.build_heldout`; it exists to show how the set was
made. Changing the frozen hash is a deliberate re-freeze and has to be stated
in the pull request.

Re-freezes so far: once, before any held-out run, when policy 1.2.0 changed
the expected outcome of `heldout-27` (a member whose code gets no Oracle
answer now receives a new code instead of a handoff). Only that case changed.

## Steps

1. **Label** (same flow as development; needs OpenAI access):

   ```bash
   .venv/bin/python -m evaluation.label_cases --model gpt-6.2-sol --layers heldout
   ```

   Review `evaluation/labels/gpt-6.2-sol/review-heldout.csv`, then:

   ```bash
   .venv/bin/python -m evaluation.label_cases --apply-review evaluation/labels/gpt-6.2-sol/review-heldout.csv
   ```

   Held-out labels go to `evaluation/heldout/reference_labels.jsonl`, never to
   the development reference file.

2. **Run once**, when development is finished:

   ```bash
   .venv/bin/python -m evaluation.run_conversations --model gpt-5.4-mini --heldout
   ```

   The run is appended to `runs.jsonl` (model, commit, hashes, score), so the
   number of times the held-out set was used is on record. Commit that file
   with the run outputs.

3. **B decision-module ablation**, using the fixed common scorer:

   ```bash
   .venv/bin/python -m evaluation.rescore_policy_ab
   .venv/bin/python -m evaluation.run_prompt_baseline --heldout
   ```

   The B run appends its own `mode: prompt` row to `runs.jsonl`. Commit that
   row and the B output after the run; compare the common A/B final-outcome,
   operation, completion, and consent checks. The operation reference comes
   from A's archived reviewed-policy-v1.2.0 actions.
