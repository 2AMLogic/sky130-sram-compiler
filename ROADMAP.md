# Roadmap

An SRAM compiler on sky130 with a logic-rule 6T bitcell, built as a canary for
the tool surface underneath a memory compiler (see the [README](README.md)):
a generator that turns a word count and a bit width into a DRC/LVS-clean macro
with its abstract and timing views. The deliverable it is driving toward is
T1 (sim-validated) on the klayout-tools evidence checklist for the 256 x 32
reference instance through the compiler path, graded by `klt signoff` against
a ratified spec; the other reference instances (64 x 32, 1024 x 32) and the
per-instance views follow, and every tool gap met on the way is filed on
klayout-tools.

Status as of 2026-12-21, `main` @ `53ce428`. This file orders the work. It is
not evidence: [`WORK_PLAN.md`](WORK_PLAN.md) is the generated snapshot of label
state, and the graded verdict is
[`manifests/sky130-sram-compiler.signoff.json`](manifests/sky130-sram-compiler.signoff.json),
never this file.

## Where it stands

Verdict of record: **not T1, 14 of 22 rows met** (11 T1 items, one row per
partition; block kind `mixed-signal`; graded by klt 0.9.0). The count has not
moved since 2026-11-20. All evidence is for the 256 x 32 reference instance
(`sram_256x32_m4`, 64 rows x 128 columns) and its control block `sram_ctrl`.

| T1 item | State | Evidence |
|---|---|---|
| 1 Design sources | met, both partitions | `design/compiler/evidence/item1.json`, `evidence/item1-digital.json` (#26, #27) |
| 2 Layout | met, both | `layout/sram_256x32_m4.gds` + LEF, `layout/control/` (#30, #31) |
| 3 DRC clean | met, both | `verification/drc/records/`, `design/compiler/evidence/item3.json`, `evidence/item3-digital.json` (#32) |
| 4 LVS clean | met, both | `design/macro/evidence/`, `design/control/evidence/` (#33) |
| 5 Corner verification vs a ratified spec | unmet (`no_evidence`) | no ratified spec (#2, #8) |
| 6 Monte Carlo for statistical rows | unmet (`no_evidence`) | bitcell MC exists (`sim/bitcell/records/`) but grades against no spec |
| 7 Post-layout verification (analog) | unmet (`no_evidence`) | provisional one-corner extracted results only, uncited (below) |
| 7 Post-layout verification (digital) | unmet (`check_failed`) | SDF-annotated cocotb re-run of the routed netlist: 5/5 at `tt_025C_1v80` (`evidence/item7-digital.json`), 1/5 at `ss_n40C_1v28` (`evidence/item7-digital-ss-n40C-1v28.json`) (#206, #313, #40) |
| 8 Characterization report | unmet (`no_evidence`) | follows 5 to 7 |
| 9 Testbenches shipped | met, both | `evidence/item9.json` over `sim/testbench-inventory.json` (#29 part 1, #51) |
| 10 Repo hygiene | met | `manifests/sky130-sram-compiler.item10.attest.json` (#28) |
| 11 Power delivery | met, both | `layout/erc/` with severed-rail controls (#34) |

Also in tree, ahead of the spec:

- The SRAM-marker deck study (`verification/marker/`, #6) and the bitcell with
  DRC, LVS, PVT corners and an n=60 write-trip Monte Carlo with determinism and
  negative controls plus a `klt yield` report (`design/bitcell/`,
  `sim/bitcell/records/`, #7, #14, #19).
- Column benches and a cocotb control bench that run locally at one corner
  (`sim/column/`, `rtl/tb/cocotb/`), with 11 committed grid requests that have
  not been run as a campaign: `sim/column/corners/` does not exist.
- Provisional item-7 analog inputs (#207, closed) include extract-only
  capacity on the bitcell and the full macro (93.6 min, 6.2 GiB
  peak, 51,226 devices / 17,259 nets; `sim/column/records/20261121-3c2d73b.md`,
  #208). Both electrical comparisons used `tt`, 1.8 V, 25 °C. On an LVS-matched
  column slice, the write completion bound moved from 0.35–0.40 ns to
  0.45–0.50 ns (`sim/column/records/20261123-69ff7430.md`, #209). Hold / read
  `eye_snm` on the extracted half-cell column moved from 0.707994 to
  0.707859 V and from 0.429380 to 0.428921 V
  (`sim/column/records/20261124-snm-pex.md`, #210, #228).

Since 2026-11-24 the merged work has been maintenance of the record writers,
runners and their tests (run-specific literals removed, shared helpers,
re-attestations of items 1, 9 and 10); no T1 row changed.

What is **not** there: `spec/` holds two decision records about the simulation
environment and record stamping, and no spec. The README's maturity ladder
still reads "pre-spec" although first-instance DRC/LVS evidence exists
provisionally. Tracker #5 still shows its 2026-10-17 table and is superseded
by the signoff record.

## Now

1. **Land the item-7 digital isolation** (#313, PR #314). The PR isolates the
   first failing SDF-annotated vector at `ss_n40C_1v28`, adds a replayable
   regression and makes the runner refuse missing or mismatched annotation.
   A review of its head completed on 2026-12-13 without a published verdict,
   and the branch has conflicted with `main` since 2026-12-16. Done when: the
   branch is brought up to `main`, reviewed and merged. This does not close
   the row; closure stays with #40.
2. **Reconcile the draft spec in PR #12 with the landed evidence** (#8,
   `loom:very-important`). The PR (`spec/sram-compiler.md`, three decision
   records, `reuse.lock.json`) is one commit dated 2026-10-17, has carried
   `loom:changes-requested` since 2026-10-22 and conflicts with `main`. Its
   decision records are numbered 0001 to 0003, and `main` now holds its own
   0001 and 0002. Done when: PR #12 is rebased onto `main`, the #6/#7
   findings are folded in with their stated limits, the SNM-extractor pin and
   the write-pulse contract each have a decision record, and the PR is back at
   `loom:review-requested`. This is drafting; ratification stays with the
   reviewers and the operator (see Blocked).

## Next

- **Run the 11 column grids and commit the records** (#29, remaining scope).
  Done when `sim/column/corners/` and `sim/column/records/` hold a report and
  a dated record per bench, negative controls included. The over-limit
  requests were regenerated (#71), and one grid, `col_hold_snm`, completed
  45/45 corners in a trial submit on 2026-12-04 (#298). See Blocked.
- **Close item 5 and item 6 for the bitcell and column rows.** Done when the
  signoff record grades both `met`. Blocked on the ratified spec (#8): a
  corner verdict against a draft is provisional.
- **Control-block timing** (#40, `loom:important`). Place-and-route used a
  placeholder 10 ns clock and reports worst setup slack of -7.69 ns at
  `ss_n40C_1v28` (`layout/control/place-and-route.response.json`). Done when
  the clock target comes from the spec, `layout/control/run_pnr.sh` is re-run,
  and the corners in question are either in the ratified PVT set and closed or
  recorded as outside it. A re-route supersedes the item-7 digital evidence.
  Blocked on #8.
- **Post-layout verification, analog** (item 7). Done when the corner grids and
  Monte Carlo re-run on the extracted netlist, multi-corner SNM included, and
  the manifest cites a graded claim. Follows the pre-layout grids (#29) and
  the spec (#8).
- **Characterization report** (item 8). Done when one aggregated report is
  cited in the manifest; follows items 5 to 7.
- **Second reference instance, 64 x 32.** Done when GDS, LEF, DRC and LVS
  records exist for it from the same compiler path. Blocked on the
  legal-combinations decision record in PR #12, which fixes its mux.

## Later

- **1024 x 32 and the row limit.** `gen_layout.py` refuses more than 64 rows,
  and 1024 words needs at least 128. Question first: is the limit the decoder
  lane scheme, the tap-strap plan, or only untested?
- **Liberty and behavioural-model views per instance.** Question first: can
  timing arcs be generated from the column benches and control timing without
  per-instance hand work (open question in #2)?
- **Compiler-range claim.** Question first: what evidence does the spec
  require for sizes other than the reference instances (#2)?
- **1RW1R (stretch)** and the last two ladder rungs: after the views exist.

## Blocked and waiting

- **Spec ratification** (#8, `loom:operator`; tracker #2). Two reviews, then
  the operator. Gates items 5 to 8, #40 and every instance beyond 256 x 32.
  Agents draft (Now 2) and do not ratify.
- **Column grids** (#29, `loom:blocked`): held by the operator since
  2026-12-07 on 2AMLogic/2am#9353. Earlier attempts stopped because the
  session could not submit to the batch fleet.
- **PR #314** carries `loom:blocked`: the merge conflict above is not routed
  to an automatic fix in this repository, so it waits for someone to resolve it.
- **Test-module split** (#273, `loom:blocked`): maintenance, not direction.

## Not planned

- Competing with OpenRAM or reusing its cells; the foundry SRAM bitcell is a comparison case only.
- A relaxed-rule region or an `areaid.ce` marker in the macro.
- Redesigning the margin definitions or the Monte Carlo method (taken from `gf180-sram` by pinned reference).
- Relaxing a spec row to make a result pass, or hand-written `ngspice` loops.

## Open direction questions

1. PR #12 has not moved since 2026-10-17 and conflicts with `main`. The
   operator's current ruling designates PR #12 as the ratification vehicle.
   Should the operator retain that path or authorize a fresh PR under #8 that
   supersedes it and starts from the current tree?
2. What clock target does the control block close timing against? #40 cannot
   start until the spec names one, and nothing in the tree does.
3. The README states the supply as 1.8 V ±10%, yet the two failing control
   corners are at 1.28 V and 1.35 V. Are `ss_n40C_1v28` and `ss_n40C_1v35`
   inside the PVT set the spec will ratify, or recorded as outside it?
4. Tracker #5 is superseded by the signoff record and has sat in
   `loom:triage` since 2026-10-17. Close it, or rewrite it to point at the
   manifest?
