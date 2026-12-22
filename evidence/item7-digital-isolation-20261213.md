# T1 item 7 (digital): isolation of the first failing controller SDF vector — record of 2026-12-13

Append-only follow-on to [`evidence/item7-digital-record-20261120.md`](item7-digital-record-20261120.md)
(Part of #5, issue #313). Historical evidence (`evidence/item7-digital.json`,
`evidence/item7-digital-ss-n40C-1v28.json`, `evidence/item7-digital-unannotated.json`,
and `evidence/item7-digital-record-20261120.md`) is left untouched, the spec and
tool pins are unchanged, and `7.digital` remains `unmet / check_failed` (**14 of 22**
rows met in `manifests/sky130-sram-compiler.signoff.json`).

## Starting state (`f9ccf5b4e255`)

In `manifests/sky130-sram-compiler.signoff.json`, `7.digital` cites two annotated
reports:

- `evidence/item7-digital.json` (`tt_025C_1v80`): **pass** (5/5 tests)
- `evidence/item7-digital-ss-n40C-1v28.json` (`ss_n40C_1v28`): **fail** (1/5 tests;
  grades `unmet / check_failed`)

First failing stage, test, corner, and vector:

- **Stage:** SDF-annotated functional vector execution (`klt functional-verification`
  elaboration and `$sdf_annotate` succeed; `reset_state` passes at `25.0 ns`).
- **Test:** `test_sram_ctrl.write_read_walk` (`rtl/tb/cocotb/test_sram_ctrl.py:82`,
  failing at `access()` line 53: `assert not int(dut.ready.value), "ready must drop on acceptance"`).
- **Timing corner:** `ss_n40C_1v28` (`1.28 V`, `-40 °C`, `layout/control/sdf/sram_ctrl.ss_n40C_1v28.sdf`).
- **First failing vector:** first write of `write_read_walk`: `we=1`, `addr=0x00`,
  `din=0x5A5A5A5A` (`((0 * 0x9E3779B1) ^ 0x5A5A5A5A) & 0xFFFFFFFF`), driven at the
  falling clock edge `t = 25.0 ns` (after async reset release at `23.0 ns`), clocked at
  `t = 30.0 ns`, sampled and deasserted (`ce=0, we=0`) at `t = 31.0 ns`.

## Run inputs and delay mode

| Field | Value |
|---|---|
| Routed netlist | `layout/control/sram_ctrl_routed.v` (256 × 32, `-DSYNTH_NETLIST`) |
| Harness & model | `rtl/tb/cocotb/tb_top.v`, `rtl/sram_behav.v` |
| Standard-cell Verilog | `sky130A` `sky130_fd_sc_hd/verilog/{primitives.v,sky130_fd_sc_hd.v}` (`open_pdks` `f6eeac7dad085ffcc829ccfd721f7b4ce39edcf7`) |
| Full bench / reduced bench | `rtl/tb/cocotb/test_sram_ctrl.py` / `layout/control/sdf/test_first_divergence.py` |
| SDF files | `layout/control/sdf/sram_ctrl.ss_n40C_1v28.sdf`, `layout/control/sdf/sram_ctrl.tt_025C_1v80.sdf` |
| Delay mode | `options.sdf.corner: "typ"`, `options.sdf.scope: "dut"`, `entries: "all"`, `timescale: ["1ns", "1ps"]` |
| Clock period & seeds | `10 ns` (`Clock(dut.clk, 10, unit="ns")`), `random_seed: 20261120`, `SRAM_WORDS=256`, `SRAM_BITS=32`, `SRAM_SEED=20261027` |
| Tool versions | `klayout-tools==0.9.0` (`klt functional-verification`, `cocotb 2.1.0`), `iverilog 13.0` (also verified identically on host `klt 0.10.3.dev41`) |
| SDF partial annotation | `partial: true`; `timingcheck: 81` dropped (Icarus does not implement SDF `TIMINGCHECK`) and `zero_delay_bus_port_source_interconnect: 40` dropped (zero-delay only) |

## Reduced replay: annotated vs unannotated first divergence

Reproduce without modifying historical evidence:

```console
source sim/env.sh
python3 -I layout/control/sdf/replay_first_divergence.py \
    --klt 'uvx --from klayout-tools[functional-verification]==0.9.0 klt' \
    --out-dir sim/build/fv-sdf-first-divergence-090
```

Comparison of the identical single-vector stimulus (`we=1, addr=0x00, din=0x5A5A5A5A`,
driven at `25 ns`, clocked at `30 ns`, sampled and `ce`/`we` dropped at `31 ns`):

| Mode | `environment.sdf` | Result | `t = 31.0 ns` sample (`ready,pch,wl_en,sae,wen,ph`) | `clknet_3_4` rise | `clknet_3_3` rise | `ready` fall | `t = 61.0 ns` (`ready,ph`) |
|---|---|---|---|---|---|---|---|
| `ss_n40C_1v28` (annotated, `typ`, `dut`) | `annotated: true`, `sram_ctrl.ss_n40C_1v28.sdf` | **fail** (`sim_time_ns: 31.0`, `AssertionError: ready must drop on acceptance`) | `1, 1, 0, 0, 0, 0001` | `31875 ps` | `31954 ps` | `33640 ps` | `0, 1001` (wedged) |
| Unannotated (zero-delay) | `null` | **pass** (`sim_time_ns: 65.0`) | `0, 0, 1, 0, 1, 0100` | `30000 ps` | `30000 ps` | `30000 ps` | `1, 0001` (IDLE) |
| `tt_025C_1v80` (annotated, `typ`, `dut`) | `annotated: true`, `sram_ctrl.tt_025C_1v80.sdf` | **pass** (`sim_time_ns: 65.0`) | `0, 0, 1, 0, 1, 0100` | `30335 ps` | `30347 ps` | `30687 ps` | `1, 0001` (IDLE) |

### Measured physical mechanism at `ss_n40C_1v28`

1. **First divergence at `t = 31.000 ns` (clock-tree insertion + clock-to-Q exceeds the `1.000 ns` sample offset):**
   At `ss_n40C_1v28`, the two-stage CTS buffer delay (`clkbuf_0_clk` `0.772 ns` + leaf
   buffer `clkbuf_3_4__f_clk` `1.103 ns` = `1.875 ns`; `clkbuf_3_3__f_clk` `1.182 ns` =
   `1.954 ns`) delays the rising clock edge past `31.000 ns`. At `t = 31.000 ns`, **no
   leaf flip-flop has received the rising clock edge yet**, so every output stays in its
   idle state (`ready=1, pch=1, wl_en=0, sae=0, wen=0, din_q=0`). The `ready` flop
   (`_207_`, `dfstp_2`, `CLK->Q` fall `1.765 ns`) does not drop until `33.640 ns`
   (`+3.640 ns` after `clk` rise). By contrast, at `tt_025C_1v80`, `clkbuf_0_clk`
   (`0.152 ns`) + `clkbuf_3_4__f_clk` (`0.183 ns`) + `_207_` fall (`0.352 ns`) = `0.687 ns`,
   so `ready` drops at `30.687 ns`, ahead of `31.000 ns`.
2. **Immediate cascading hold-race corruption when `ce=0, we=0` drops at `31.000 ns` (`0.954 ns` before `clknet_3_3__leaf_clk` arrives at `31.954 ns`):**
   - `ce` falling at `31.000 ns` propagates through `_102_` (`inv_1`, `+0.169 ns`) ->
     `_103_` (`a21o_1`, `+0.460 ns`) to `_276_.D` (`_001_`, the `ph[0]` flop's `D` input)
     at **`31.629 ns`** — `0.325 ns` before `clknet_3_3__leaf_clk` arrives at `31.954 ns`.
     `_276_` therefore re-latches `ph[0]=1`, while `_278_` (`ph[2]`, gated by the slower
     `_099_` -> `_100_` `inv_2` path) latches `ph[2]=1`, corrupting the one-hot state
     from `0001` to **`0101`** (`t = 34.084 ns`, still `0101` at `t = 41 ns`).
   - `ce`/`we` falling at `31.000 ns` propagates through `_185_` (`nand3_1`, `+0.457 ns`) ->
     `_186_` (`o22ai_1`, `+0.456 ns`) to `_273_.D` (`_070_`, the `wen` flop's `D` input)
     at **`31.913 ns`** — `0.041 ns` before `clknet_3_3__leaf_clk` arrives at `31.954 ns`,
     so **`wen` stays `0`** throughout the write.
   - With `ph[0]` stuck at `1`, `_170_` (`nor3_1`) keeps `_092_=0` and `_178_` (`mux2_2`,
     `S=ph[0]=1`) selects `ce=0`, permanently wedging `ready=0, pch=0, wl_en=1` even after
     the secondary token finishes shifting (`ph`: `0101 -> 0011 -> 1001 -> 0001`). This
     directly explains why `random_mix_vs_model` (`check_phases=False`, which skips the
     `t = 31 ns` assertion) fails at `t = 61.0 ns` on `ready must be back after the REST phase`.
3. **Separate internal setup failure at `10 ns` period (observed with inputs held to `t = 35 ns`):**
   Even when `ce`/`we` are held past clock insertion to the falling edge (`t = 35 ns`)
   and outputs are sampled at `+9 ns`, a write-then-read pair at `10 ns` period completes
   the 4-phase strobe sequence (`ready=1` returns) but reads back `dout=0x00000000 != 0x5A5A5A5A`:
   during `EVAL`, the `dout` capture mux-select path (`_277_` `ph[1]` `CLK->Q` `2.572 ns` ->
   `_104_` `nor2b_4` `B_N->Y` `7.840 ns` -> `_107_`.. `mux2_4` `S->X` `4.847..5.603 ns`)
   exceeds the `10 ns` cycle, consistent with OpenSTA's `-8.90752 ns` worst setup slack
   (78 setup violations). Timing closure remains with #40.

## Missing and mismatched annotation verification

Two layers ensure missing or mismatched annotation cannot yield a passing record:

1. **Runner gate (`layout/control/sdf/run_functional_sdf.sh`, PDK-free CI suite `layout/control/sdf/test_functional_sdf_gate.py`, 18/18 pass):**
   - Pre-flight validates each annotated template's `options.sdf` (`file`, `corner`, `scope`)
     and SDF file existence before calling `klt`, and requires the zero-delay control
     template to omit `options.sdf`.
   - Post-run rejects missing annotation (`environment.sdf == null` or `annotated != true`),
     mismatched SDF corner file (e.g. `sram_ctrl.tt_025C_1v80.sdf` returned for `fv-sdf-ss`,
     in both `klt 0.9.0` string and `klt 0.10.x` object `file.path` shapes), mismatched
     delay mode (`corner`), mismatched `scope`, non-`{0,3}` exit codes, and annotated
     reports on the zero-delay control — leaving existing `evidence/` files untouched.
2. **Live tool & signoff negative controls (`klayout-tools==0.9.0`):**
   - `klt functional-verification` with a missing SDF file exits `1` (`SDF file not found`).
   - `klt functional-verification` with a wrong `options.sdf.scope` (`wrong_scope`) exits `1`
     (elaboration failure).
   - `klt functional-verification` with a mismatched SDF `CELLTYPE` (`other_block` vs
     `sram_ctrl`) exits `1` (`SDF ERROR: Module ... is not a other_block; it is a sram_ctrl`).
   - `klt signoff` pointing `7.digital` at `evidence/item7-digital-unannotated.json`
     (`environment.sdf: null`, 5/5 pass) exits `3` and grades `7.digital` as
     `unmet / not_post_layout` (14/22 rows met).

## Non-destructive re-run of the full check and remaining failing cases

Command (pinned `klayout-tools[functional-verification]==0.9.0` on `PATH`, writing to
scratch via `--out-dir` so historical `evidence/item7-digital*.json` remain byte-identical):

```console
layout/control/sdf/run_functional_sdf.sh --out-dir sim/build/fv-sdf-rerun-313
```

| Template | Corner / Mode | Result | Failing tests |
|---|---|---|---|
| `fv-sdf-tt` | `tt_025C_1v80` (`typ`, `dut`) | **pass (5/5)** | none |
| `fv-sdf-ss` | `ss_n40C_1v28` (`typ`, `dut`) | **fail (1/5)** | 4 failing cases (table below) |
| `fv-zero-delay-tt` | unannotated (`sdf: null`) | **pass (5/5)** | none (grades `not_post_layout`) |

Remaining failing cases in `fv-sdf-ss` (`ss_n40C_1v28`, 10 ns clock):

| Test | First vector | `sim_time_ns` | Failure (`rtl/tb/cocotb/test_sram_ctrl.py`) |
|---|---|---|---|
| `write_read_walk` | `we=1, addr=0x00, din=0x5A5A5A5A` (`check_phases=True`) | `31.0` | line 53: `AssertionError: ready must drop on acceptance` (`ready == 1`) |
| `random_mix_vs_model` | `we=1, addr=0x00, din=rng(20261027)` (`check_phases=False`) | `61.0` | line 67: `AssertionError: ready must be back after the REST phase` (`ready == 0`, wedged by `ph=0101`) |
| `ce_ignored_while_busy` | `we=1, addr=0x05, din=0x12345678` (`check_phases=True`) | `31.0` | line 53: `AssertionError: ready must drop on acceptance` (`ready == 1`) |
| `reset_mid_access` | `we=1, addr=0x03, din=0xA5A5A5A5` (`check_phases=True`) | `31.0` | line 53: `AssertionError: ready must drop on acceptance` (`ready == 1`) |

### Review follow-up, 2026-12-13

The full runner and the reduced replay (including its observation traces) now
require all SDF entries. Omitting `options.sdf.entries` selects klt’s default
of `all`. Each annotated report must explicitly record `environment.sdf.entries`
as `all`. The PDK-free suite now passes 22 tests, including a passing
interconnect-only report that the runner rejects while preserving the previous
slow-corner evidence.

The replay checks exit 1 and the diagnostic for each injected fault. For the
wrong scope it also reads the Icarus build log to verify the unresolved
`wrong_scope` reference. With a valid slow-corner SDF supplied to the missing-file
control, klt executed the vector and exited 3. The replay recorded
`rejected=False` and exited 1. The pinned full-bench rerun reproduced the counts
above, and the reduced slow-corner vector again failed at 31 ns.

### SDF export validation, 2026-12-13

Both entry points now verify each corner against the SHA-256 digest of its
reviewed SDF export, excluding OpenSTA's generated `DATE` header. With
klt 0.9.0, a same-named slow-corner export containing only interconnect
delays previously yielded 5/5 passing tests. Using the corresponding
replacement at the typical corner made the replay's `ready` edge fall at
30.000 ns, the same as zero delay. Both entry points now reject those
replacements before simulation. The full runner preserved all three prior
reports byte-for-byte.

All 25 PDK-free tests passed. The pinned full-bench rerun reproduced 5/5
typical, 1/5 slow, and 5/5 unannotated. The reduced slow-corner vector again
failed at 31.000 ns, with `ready` falling at 33.640 ns.

### Report path and delay-mode validation, 2026-12-22

Two further cases let a result be recorded under SDF timing it did not use.
Both entry points now apply one check, `layout/control/sdf/check_fv_annotation.py`,
to every request before klt runs and to every report before it is used.

**Delay mode.** klt 0.9.0 passes `-T typ` to Icarus and then the request's
`options.build_args`, and Icarus takes the last `-T`. With only `build_args`
added to `fv.request.json.in`, every report still said `corner: typ`:

| `options.build_args` | slow-corner `dut._070_` (`wen` D input) falls at | reported corner |
|---|---|---|
| none | 31.913 ns | `typ` |
| `["-Tmax"]`, `["-T", "max"]`, `["-vTmax"]` | 31.950 ns | `typ` |
| `["-Tmin"]` | 31.877 ns | `typ` |

With `["-Tmax"]` the previous runner exited 0 and published a 5/5 typical
report, and the previous replay exited 0. Neither the report nor
`build_icarus.log` records the compile command, so an annotated request that
passes any compiler argument is now refused before klt runs; both entry points
exit 1 for the joined and the split form. klt 0.9.0 itself refused
`-gno-specify`, `-gno-interconnect` and a `FUNCTIONAL` define with exit 1 and
no report. The host `klt 0.10.11.dev396` accepts the same `-Tmax` override.

**Report file.** The previous checks compared only the file name. With
klt 0.9.0 the typical export, copied to
`previous-run/sram_ctrl.ss_n40C_1v28.sdf`, gave a 5/5 report naming that
absolute path. Returned for the slow case, it was published as
`item7-digital-ss-n40C-1v28.json` over the previous report. The reported name
is now resolved as its format says — the absolute path klt 0.9.0 reports, or
the repository path later releases report — and must be the reviewed export
itself. A repository path reads the same in every checkout, so that form must
also carry the export's SHA-256. The same report is now rejected with exit 1
and the previous slow-corner report is left byte-identical.

All 33 PDK-free gate tests and 23 request-generator tests passed. With
klt 0.9.0 the full-bench rerun reproduced 5/5 typical, 1/5 slow and 5/5
unannotated, and the reduced slow-corner vector again failed at 31.000 ns with
`ready` falling at 33.640 ns. The full runner gave the same counts with the
host `klt 0.10.11.dev396`, whose reports name the export by repository path
and SHA-256. Under that host build the replay's `wrong_scope` control is not
recognised, at this commit and at the previous one: its elaboration diagnostic
is worded differently from klt 0.9.0's, which the control matches.

### Full-bench coverage and zero-delay metadata, 2026-12-22

At `46a1dd9`, filtering for `reset_state` with the pinned PDK and klt 0.9.0
published a passing slow-corner report containing only that test.

```sh
COCOTB_TEST_FILTER='reset_state$' layout/control/sdf/run_functional_sdf.sh --out-dir sim/build/filtered
```

On rerun with the new check, the command exited 1 at the typical corner,
listed the four missing tests, and preserved all three prior reports
byte-for-byte. With the filter unset, the full bench passed 5/5 typical,
1/5 slow and 5/5 unannotated. The reduced slow-corner vector again failed at
31.000 ns and `ready` fell at 33.640 ns.

Removing `environment.sdf` from the passing typical report previously let it
stand in for the zero-delay control. The runner now requires an explicit JSON
null and preserves the previous control report if the field is absent or the
environment is malformed. The reduced replay and its trace require the same
metadata and an executed `first_write_vector_acceptance` result.
