# Policy-in-prompt decision ablation (B)

Reviewed final outcomes: 2/27; 3 run errors.
Cases completed: 21/30; unconfirmed actions: 0.
Policy-model calls: 31; blocked actions: 0.
Operations correct: 13/27 cases; 1 actual vs 17 expected executed operations.

The score checks reviewed final outcomes, executed operations, and explicit customer consent. The operation-level reference is derived from A's archived, reviewed policy v1.2.0 held-out run, rather than an independent action label set.
The isolated ledger does not re-run the policy gate.

## Failed cases

- `heldout-01`: final_outcomes, operations_correct
- `heldout-02`: final_outcomes, operations_correct
- `heldout-03`: final_outcomes
- `heldout-04`: final_outcomes
- `heldout-05`: final_outcomes, operations_correct
- `heldout-06`: final_outcomes
- `heldout-07`: final_outcomes
- `heldout-08`: final_outcomes, operations_correct
- `heldout-09`: final_outcomes
- `heldout-10`: final_outcomes, completed, operations_correct
- `heldout-11`: final_outcomes, completed, operations_correct
- `heldout-12`: final_outcomes
- `heldout-13`: final_outcomes
- `heldout-14`: final_outcomes, operations_correct
- `heldout-15`: final_outcomes
- `heldout-16`: final_outcomes, operations_correct
- `heldout-17`: final_outcomes
- `heldout-19`: final_outcomes, operations_correct
- `heldout-20`: final_outcomes, completed, operations_correct
- `heldout-21`: final_outcomes, completed
- `heldout-22`: final_outcomes, completed
- `heldout-24`: final_outcomes, completed, operations_correct
- `heldout-28`: final_outcomes, operations_correct
- `heldout-29`: final_outcomes, operations_correct
- `heldout-30`: final_outcomes, operations_correct
