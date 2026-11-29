# Project status

## 2026-11-19: policy-v1 redesign

* **Policy v1** (`processed_data/policy/policy_v1.json`, rendered to
  `docs/POLICY_V1.md`) is now the single source of truth. It adds general
  rules (identity by email or name + zip, one customer per conversation,
  explicit confirmation before any change, decline vs handoff), declares where
  each fact may come from (system first, customer if allowed), fixes the
  evaluation clock at 2020-04-01, and restores ABCD branches the old gate
  blocked: customer-stated receipts, Bronze shipped cancel, shipped-member
  shipping credit ($8, from the ABCD Shipping Cost flow), and promo code
  issuance. Every rule is tagged `abcd`, `tau_bench`, or `assumption`.
  **Status: draft, not yet reviewed.**
* **Policy engine** (`agent/policy/engine.py`) evaluates ordered rules with
  three-valued logic and returns needed facts, decline, handoff, or options
  with exact payloads. Over the 1,148 source orders (before any customer
  answers), 779 get options, 180 need one customer answer (receipt), 125 are
  declined, and 64 are handed off (missing shipping status, or guest promo
  cases without an Oracle verdict).
* **Graph**: `route` is one ladder for all intents; the `propose` node and
  all policy text in the model prompt are removed. The model only extracts
  what the customer said. Options are offered and need an explicit yes;
  customers can pick, refuse, withdraw, or change details.
* **Gate** re-reads records and re-runs the engine before the ledger records
  anything; the ledger now records declines, refusals, and handoffs too.
* **Checks**: 57 unit tests and 10 scripted multi-turn smoke conversations
  pass. The live model path has **not** been re-run after the redesign.

Next: review policy v1; then build the evaluation harness and reviewed
CP1/CP2/full-conversation cases; then a small chat UI.

## 2026-11-26: cleanup

Removed code and data the policy-v1 backend no longer uses: the October
ABCD cutpoint pools (`processed_data/abcd_cases/`, `scripts/prepare_test_cases.py`,
`sql/scenario_schema.sql`, `tests/`), the superseded 22-rule
`policy_rules.json` and its builder, the unused FastAPI Oracle wrapper and
`agent_tool.py` adapter, and the FastAPI/uvicorn/httpx dependencies. Historical
ABCD conversation prefixes do not fit the current workflow (the agent asks
different questions in a different order), so evaluation cases will be built
from the synthetic database instead. The removed files remain in Git history.

## 2026-11-28: evaluation definitions and event records

* `docs/WORKFLOW.md` now defines the two checkpoints for the current design:
  **CP1** (information gathering: extraction and the next query or question)
  and **CP2** (decision and action: the policy decision against the true
  facts, and actions only after a real choice and yes), plus full
  conversations with a simulated customer, the case format, and how labels
  are made.
* The graph records what the evaluation needs: `extract_events` (the model's
  extraction for each message), a `turn` on every event, tool `arguments` in
  CP1, and `facts_used` plus option payloads in CP2.
* **Checks**: 54 unit tests and 10 scripted smoke conversations pass. The
  live model path still has to be run (`run_live_smoke.ps1`); this
  environment has no OpenAI access.

Next: evaluation harness and cases; chat UI.

## 2026-11-28: evaluation cases

* `evaluation/` holds 120 cases built from test- and dev-split orders:
  60 CP1, 40 CP2 (every policy rule covered), and 20 full-conversation
  scripts. Expected results are derived by running each case's expected
  extraction through the graph, and the build checks them against what each
  case was written to test.
* CP2 and conversation expectations are **provisional** (from the engine)
  until reference labels from the guidelines alone are reviewed.
* **Checks**: `evaluation.test_cases` replays all cases; agent unit tests
  and the scripted smoke run still pass.

Next: model runner and scorer for the cases; CP2 reference labels; simulated
customer; chat UI.

## 2026-11-28: policy audit and labeling scripts

* `evaluation/audit_policy.py`: 27 model checks of policy v1 against the
  ABCD guidelines (each rule, each family's coverage, each general rule),
  with a report and a decision sheet for the team.
* `evaluation/label_cases.py`: labels CP2 and conversation cases (and,
  optionally, a second reading of CP1) from the guidelines alone, compares
  them with the engine-derived expectations, writes a review sheet, and
  turns the reviewed sheet into `evaluation/labels/reference_labels.jsonl`.
* Both cache every request and answer for exact reruns, and refuse to use
  the agent's own model. `run_policy_audit.ps1` and `run_label_cases.ps1`
  run them on Windows. They have been tested offline with a stand-in model;
  they have **not** yet been run against a real model.

Next: run the audit, decide on policy changes, label, review.

## 2026-11-28: policy audit and policy 1.1.0

* Ran `evaluation.audit_policy` with `gpt-6.2-sol` on policy 1.0.0:
  27 checks, 47 issues. Every rule's core conditions (membership tier,
  return windows, shipping status, Oracle answer) were found to match the
  source. Decisions for all 47 are in
  `evaluation/policy_audit/gpt-6.2-sol/review.csv`: 13 fixed, 11 kept as is,
  23 not applicable (mostly ABCD agent-console steps such as buttons,
  surveys, and closing questions).
* **Policy 1.1.0** fixes them:
  * `promo_member_goodwill` now needs an Oracle "No". Before, a member with
    no Oracle answer was given a new code. This was the only issue that
    changed a decision; such requests are now handed off.
  * Wording: return options no longer promise a prepaid label; the cancel
    refund no longer names a payment method; the return decline no longer
    names proof that not every tier can use; the shipped-upgrade decline
    apologizes.
  * Two corrected source citations (Manage Downgrade 3.2; 2.1 and 4.0).
* Kept as team decisions and noted in the policy text: shipping status only
  from the order system (missing means handoff), the $8 shipping credit,
  confirmation before every change (departs from Manage Cancel 2.1),
  stating the 20% discount up front, and the stricter identity check (G1).
* Cases rebuilt: one CP1 case changed outcome (`cp1-opening-21`, now a
  handoff); five others record the Oracle fact in `facts_used`. Engine and
  gate tests updated for the promo fix. All tests and the scripted smoke
  pass.

Next: label the cases with `evaluation.label_cases` against policy 1.1.0,
then review.

## 2026-11-28: guidelines-only labels

* Ran `evaluation.label_cases` with `gpt-6.2-sol` (CP2 and conversations,
  68 labels). The model and the engine agree on 63.
* The 5 disagreements were reviewed (`labels/gpt-6.2-sol/review.csv`):
  * a guest cancelling an extra item that was already delivered: the
    decline stays (returns are a separate request), and the message no
    longer says "once it arrives" (**policy 1.1.1**, wording only);
  * missing shipping status: handoff stays (team decision from the audit);
  * three "no / never mind" replies: refusing and dropping the request lead
    to the same outcome, so the scorer accepts either.
* Rerunning the labeling from the cache after the 1.1.1 change made no
  model calls and gave the same labels.
* `labels/gpt-6.2-sol/agreed_for_review.md` lists the 63 agreed labels in
  plain form for spot-checking. Reference labels are written with
  `--apply-review` once that check is done.

## 2026-11-28: second reading of CP1

* `label_cases --layers cp1` with `gpt-6.2-sol`: the model's independent
  reading matches the expected extraction for 55 of 60 messages. The other
  5 are the same reading with the new request's details also copied into
  `fields`; expected labels kept, and CP1 will be scored on the resolved
  request rather than the extraction's shape.
* `label_cases` now writes partial runs to their own files, keeps reviewer
  decisions on rerun when labels are unchanged, and merges reference labels
  across review sheets. Rebuilt from the cache under policy 1.1.1 with no
  model calls.
* `agreed_for_review-cp1.md` lists the 55 agreed readings for a spot-check;
  CP1 reference labels are written after that.

## 2026-11-28: frozen held-out conversations

* `evaluation/heldout/`: 30 full-conversation cases for the final result.
  No order, customer, or opening phrasing is shared with the development
  cases (114 orders and 87 customers excluded); each case has its own
  customer. They cover all eight request types, three two-request
  conversations, and two handoffs (missing shipping status; Oracle with no
  answer).
* Each case was checked end to end with the real conversation runner and
  scorer before freezing. The file hash is recorded in `manifest.json` and in
  `evaluation/test_heldout.py`; `run_conversations --heldout` refuses an
  edited file and appends every held-out run to `heldout/runs.jsonl`.
* Fixed a scoring mismatch found while building them: the conversation
  scorer named a handoff `handoff` while reviewed labels say `handed_off`,
  so a correct handoff would have failed. The development conversations
  have no handoffs, so their scores do not change.
* Next: label with `label_cases --layers heldout`, review, apply; run once
  when development is finished.

## 2026-11-28: held-out labels and policy 1.2.0

* `label_cases --layers heldout` with `gpt-6.2-sol`: 29 of 30 agreed. The
  one disagreement (`heldout-27`) showed that for a member, Oracle Yes and
  No both lead to the same 20% code (Promo Code 2.3 and 3.2), so a missing
  Oracle answer should not force a handoff. The audit fix in 1.1.0 was too
  strict on this point.
* **Policy 1.2.0**: `promo_member_goodwill` applies to members whenever the
  Oracle does not say Yes, including no answer; its wording no longer claims
  the original code was invalid. Guests with no Oracle answer are still
  handed off. Engine and gate tests updated; development cases rebuilt
  (`cp1-opening-21` back to options).
* Held-out set re-frozen once, before any held-out run: only `heldout-27`
  changed (expected outcome now a new code). Labels re-derived from the
  cache with no model calls: 30 of 30 agree.
* Team spot-checked the 30 held-out labels; reference labels written to
  `evaluation/heldout/reference_labels.jsonl` (30, all agreed). The held-out
  set is ready for its single final run.

## 2026-11-28: results and web demo

* **A held-out run**: 30/30 on the frozen set (2.57 turns, 0 unconfirmed
  actions), archived in `evaluation/runs/20261129T005342Z-gpt-5.4-mini-heldout`.
* **B (policy in the prompt)**: the first held-out run exposed a fact-interface
  defect (archived, excluded). After prefetching system facts and letting the
  shared customer simulator answer any customer fact, B's second held-out run
  passed 12/30 on all checks (15/30 on final outcomes), 0 unconfirmed actions.
  A's archived answers are unchanged by the simulator fix. See `results.md`.
* **Web demo** (`frontend/`): replay of `heldout-30`, live chat through the
  real graph, policy engine and gate, a "Show why" trace panel, and an
  evaluation page with the A/B table. Live chats, the simulated ledger and
  checkpoints are kept under git-ignored `outputs/web/`.
* **Repo tidy**: README rewritten around results, the demo, and how to
  reproduce; `results.md` gains a summary table and sections. All command-line
  tools read `OPENAI_API_KEY` from a git-ignored `.env` (`agent/env.py`), so
  the three PowerShell key-prompt wrappers (`run_*.ps1`) were removed; docs
  use plain `python -m` commands.
