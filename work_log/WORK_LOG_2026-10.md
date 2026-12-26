# Work Log Archive — 2026-10

Sections moved byte-for-byte from [WORK_LOG.md](../WORK_LOG.md) by `loom-daemon work-docs archive`.

### 2026-10-25

- **Issue #24** (closed): Install the EE-key and market-key ratification reviewer trees (2am#5346 stage 2)

### 2026-10-24

- **PR #25**: ratification: install ee-key and market-key reviewer trees
### 2026-10-21

- **PR #23**: Bump Repo Skills 0.24.3 -> 0.24.7

### 2026-10-20

- **PR #10**: ci: add klt signoff manifest, vendored checklist and verdict check
- **Issue #3** (closed): Add the T1 signoff scaffolding: block manifest, vendored checklist and CI (item 10)

### 2026-10-18

- **PR #13**: feat: add logic-rule 6T bitcell with DRC/LVS-clean layout and PVT margin evidence
- **PR #15**: feat: add write-trip Monte Carlo fixture and partial mismatch record
- **PR #17**: refactor: share write-ladder and scrub helpers between record generators
- **PR #18**: feat: complete write-trip Monte Carlo to n=60 per point
- **PR #20**: feat: add determinism and negative controls for the bitcell Monte Carlo
- **PR #22**: refactor: share git SHA and klt-version helpers across record generators
- **Issue #7** (closed): Size and measure the logic-rule 6T bitcell against the foundry cell
- **Issue #16** (closed): Consolidate duplicated write-ladder and scrub logic in record generators
- **Issue #14** (closed): Bitcell: Monte Carlo on write margin (worst corner 0.203 V, no mismatch evidence)
- **Issue #21** (closed): Consolidate record provenance helpers; drop hardcoded klt version fallback
### 2026-10-17

- **PR #1**: chore(loom): Install Loom 0.19.1181
- **PR #9**: feat: pin sky130 PDK, add env resolver and toolchain smoke bench
- **PR #11**: docs: record sky130 deck treatment of the SRAM core-area marker
- **Issue #4** (closed): Pin the PDK and commit a smoke simulation for both toolchain halves (T1 item 9 bring-up)
- **Issue #6** (closed): Record how klt's sky130 deck treats the SRAM core-area marker
