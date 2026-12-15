# Work Plan

Backlog snapshot from current GitHub label state, maintained by the Loom Guide role.
The [project roadmap](ROADMAP.md) records the project's direction.

The generated region reflects the label state when the last update was prepared.
Use its timestamp to compare the snapshot with live labels.

<!-- guide:plan-body:start -->
_Generated: 2026-12-15T04:20:27Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

- **#319**: chore(loom): resync installed Loom to v0.20.136 *(held: champion merge-risk hold)*

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#8**: Write spec/sram-compiler.md, inheritance table and ratification request *(held)*

## Important

`loom:important`; taken before unlabelled work.

- **#29**: T1 item 9 (testbenches shipped): array access/write benches, control cocotb bench and --attest 9 *(held)*
- **#40**: Follow-on from PR #39: sram_ctrl P&R timing closure (placeholder 10 ns clock, negative setup slack) *(held)*

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

_None._

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

_None._

## In Progress

Issues currently being built (`loom:building`).

- **#267**: Follow-on from PR #266: make_controls_record.py and short-path Conclusion still carry run-specific literals
- **#313**: T1 item 7 — isolate the first failing controller SDF vector
- **#315**: Generate controller SDF cases from one functional verification request

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#314**: test: isolate first ss_n40C_1v28 SDF failure and gate annotation *(held)*
- **#316**: refactor: derive the controller SDF requests from one base request *(held)*

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

- **#319**: chore(loom): resync installed Loom to v0.20.136 *(held: champion merge-risk hold)*

## Proposed

Issues carrying `loom:curated`.

- **#8**: Write spec/sram-compiler.md, inheritance table and ratification request *(curated)* *(held)*
- **#29**: T1 item 9 (testbenches shipped): array access/write benches, control cocotb bench and --attest 9 *(curated)* *(held)*
- **#267**: Follow-on from PR #266: make_controls_record.py and short-path Conclusion still carry run-specific literals *(curated)*
- **#313**: T1 item 7 — isolate the first failing controller SDF vector *(curated)*

## Proposed (Architect / Hermit)

- **#273**: Split sim/bitcell/lib/test_record_common.py into focused sibling test modules *(hermit)* *(held)*

## Epics

_None._

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 1 |
| Very important | 1 |
| Important | 2 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 0 |
| In Progress (`loom:building`) | 3 |
| Held, no other bucket | 2 |
| PRs awaiting review | 2 |
| Approved PRs awaiting merge | 1 |
| Curated | 4 |
| Architect / Hermit proposals | 1 |
| Active epics | 0 |
<!-- guide:plan-body:end -->
