#!/usr/bin/env python3
"""Assemble an append-only write-trip Monte Carlo record from a merged `klt sim` report.

Usage: make_write_mc_record.py --id <record-id> --out <record.md> --evidence <dir> --report <report.json[.gz]> [<more>...]

Several reports are merged by (point, sample index), i.e. by `corner_id`: the first report is the base, and a
later report only fills indices that have no valid ladder yet. The same request and seed give the same mismatch
draw for the same index, so a unit re-run in a later report is the same sample, never a new one; none is counted
twice. With more than one report the record also compares each point with the base report alone.

Each Monte Carlo unit is the tb_common.LADDER-level write-trip ladder (tb/mc_write_trip.sp):
BL = VDD*k/(LADDER - 1) for k = 0..LADDER - 1, one 2 ns WL pulse each. A sample's highest flipping
level k* gives the trip voltage as an INTERVAL, VDD*k*/(LADDER - 1) <= trip < VDD*(k*+1)/(LADDER - 1)
(interval-censored; the ladder is not refined). Per point
the record reports the trip estimated three ways -- lower bound, midpoint, and midpoint with the
ladder's quantisation variance removed (Sheppard, step^2/12) -- and sigmas-to-failure against the
gf180-sram limit (write margin must be strictly positive: trip > 0, i.e. the cell must flip with BL
driven to 0 V). Samples that never flip, or whose ladder is non-monotone, are counted, not dropped.
"""
import argparse
import json
import math
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from record_common import LADDER, git_short_sha, klt_version_of, load, save_gz_json, write_ladder  # noqa: E402

repo = pathlib.Path(__file__).resolve().parents[3]


def point_key(c):
    return (c["process"], c["supply_v"]["vvdd"], c["temperature_c"])


def merge(reports):
    """Corners of all reports keyed by corner_id; the first valid ladder wins, else the first (failed) unit."""
    out = {}
    for rep in reports:
        for c in rep["corners"]:
            old = out.get(c["corner_id"])
            if old is None or (write_ladder(old) is None and write_ladder(c) is not None):
                out[c["corner_id"]] = c
    return list(out.values())


def stats(corners):
    """Per point: (units, ladder samples [(kstar, monotone)], failed units)."""
    pts, fail, units = {}, {}, {}
    for c in corners:
        k = point_key(c)
        units[k] = units.get(k, 0) + 1
        s = write_ladder(c)
        if s is None:
            fail[k] = fail.get(k, 0) + 1
            continue
        pts.setdefault(k, []).append(s[:2])
    return pts, fail, units


def display_path(p):
    """A report path as the record names it: repo-relative inside the repo, else the path as given."""
    try:
        return str(pathlib.Path(p).resolve().relative_to(repo.resolve()))
    except ValueError:
        return str(p)


def sampling_error(n):
    """Relative sampling error (in %) of a sigma estimated from n samples, about 1/sqrt(2(n-1)); None below n = 2."""
    return 100 / math.sqrt(2 * (n - 1)) if n >= 2 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--report", required=True, nargs="+")
    a = ap.parse_args()

    reps = [load(r) for r in a.report]
    rep = reps[-1]
    # Every input -- report and repo-tracked constant alike -- is read before the evidence
    # directory is created (issues #129 and #172): a missing or unparseable one must refuse
    # before any artifact lands, not after earlier .json.gz files are already on disk.
    git = git_short_sha(repo)
    sizing = json.load(open(repo / "design/bitcell/sizing.json"))
    if not merge(reps):
        # Zero merged corners would pick the complete-input conclusion and Limits text for a record
        # with no Results rows ("0 of 0 valid samples failed to flip"): refuse before any artifact lands.
        raise ValueError(f"no corners in any input report ({', '.join(a.report)}); refusing to write an empty record")
    ev = pathlib.Path(a.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    for i, r in enumerate(reps[1:], 1):  # the base report is already committed; only the new ones are stored
        save_gz_json(ev / f"mc_write_trip.report{i}.json.gz", r)

    inputs = ", ".join([f"`{display_path(a.report[0])}` (base)"]
                       + [f"`sim/bitcell/corners/{ev.name}/mc_write_trip.report{i}.json.gz`" for i in range(1, len(reps))])
    pts, fail, units = stats(merge(reps))
    bpts, bfail, _ = stats(reps[0]["corners"])

    rows, notes = [], []
    total_valid = total_noflip = 0
    covered = sorted(set(pts) | set(fail), key=lambda t: (t[0], t[1], t[2]))
    for k in covered:
        proc, vdd, temp = k
        step = vdd / (LADDER - 1)
        v = pts.get(k, [])
        n = len(v)
        noflip = sum(1 for s, _ in v if s < 0)
        total_valid += n
        total_noflip += noflip
        nonmono = sum(1 for _, m in v if not m)
        if n - noflip < 2:
            rows.append(f"| {proc} | {vdd:.2f} | {temp} | {n + fail.get(k, 0)} | {n} | {noflip} | {nonmono} | - | - | - | - | - | - |")
            continue
        lo = [max(s, 0) * step for s, _ in v]  # no-flip counted at the 0 V lower edge, flagged separately
        # midpoint of [k*, k*+1] steps = (k* + 0.5) step ; no-flip samples have trip < 0 (below ladder)
        mid = [(s + 0.5) * step for s, _ in v]
        mlo, slo = statistics.mean(lo), statistics.stdev(lo)
        mm, sm = statistics.mean(mid), statistics.stdev(mid)
        sc2 = sm * sm - step * step / 12
        sc = math.sqrt(sc2) if sc2 > 0 else float("nan")
        minlo = min(lo)
        z_lo = mlo / slo if slo > 0 else float("inf")
        z_sh = mm / sc if sc == sc and sc > 0 else float("nan")
        rows.append(f"| {proc} | {vdd:.2f} | {temp} | {n + fail.get(k, 0)} | {n} | {noflip} | {nonmono} | "
                    f"{mlo:.3f} | {slo:.3f} | {minlo:.3f} | {mm:.3f} | {z_lo:.1f} | {z_sh:.1f} |")
        if sc != sc:
            notes.append(f"{proc}/{vdd:.2f} V/{temp} C: midpoint sigma {sm:.4f} V is below the quantisation floor "
                         f"{step / math.sqrt(12):.4f} V (step/sqrt12); the Sheppard-corrected sigma is undefined there and "
                         "the sigma spread of the cell is smaller than the ladder can resolve.")

    cmp_lines = []
    if len(reps) > 1:
        for k in sorted(pts, key=lambda t: (t[0], t[1], t[2])):
            proc, vdd, temp = k
            step = vdd / (LADDER - 1)
            b = [max(s, 0) * step for s, _ in bpts.get(k, [])]
            v = [max(s, 0) * step for s, _ in pts[k]]
            bz = f"{statistics.mean(b) / statistics.stdev(b):.1f}" if len(b) > 2 and statistics.stdev(b) > 0 else "-"
            vz = f"{statistics.mean(v) / statistics.stdev(v):.1f}" if len(v) > 2 and statistics.stdev(v) > 0 else "-"
            cmp_lines.append(
                f"- {proc} / {vdd:.2f} V / {temp} C: n valid {len(b)} -> {len(v)}; lower-bound mean {statistics.mean(b) if b else float('nan'):.3f} -> "
                f"{statistics.mean(v):.3f} V, min {min(b) if b else float('nan'):.3f} -> {min(v):.3f} V, sigmas-to-failure (lower bound) {bz} -> {vz}")

    mc = rep["environment"].get("monte_carlo", {})
    remote = rep["environment"].get("remote", {})
    L = [f"# Bitcell write-trip Monte Carlo record {a.id} ({git})", "",
         "Issue: 2AMLogic/sky130-sram-compiler#14 (follows #7). Append-only: add a new dated record, never edit this one. "
         "The 45-corner deterministic record `20261018-040941-91ba071.md` is not edited; this record adds the mismatch "
         "evidence that record's Limits say is missing.", "",
         "## Provenance", "",
         f"- sizing (drawn W/L, um): PD {sizing['pd']['w']}/{sizing['pd']['l']} {sizing['pd']['model']}, "
         f"AX {sizing['ax']['w']}/{sizing['ax']['l']} {sizing['ax']['model']}, "
         f"PU {sizing['pu']['w']}/{sizing['pu']['l']} {sizing['pu']['model']} (design/bitcell/sizing.json)",
         "- request `sim/bitcell/requests/mc_write_trip.request.json`; testbench `sim/bitcell/tb/mc_write_trip.sp` "
         "(full 6T cell, schematic subckt `bitcell_6t`, per-instance mismatch via the `_mm` library sections)",
         f"- Monte Carlo: n={mc.get('n')} samples per point, seed={mc.get('seed')}, vary={mc.get('vary')}, k_sigma={mc.get('k_sigma')}",
         f"- backend: batch fleet; batch job ids in the input reports {inputs} "
         f"(`environment.remote` carries {', '.join(sorted(remote)) or 'no'} keys; job ids are printed by klt on stderr only); "
         "models staged from the repo-pinned PDK (`options.stage_model_inputs`)",
         f"- klt: {klt_version_of(rep)}", "",
         "## Grading bar (taken by reference from gf180-sram, not redesigned)", "",
         "gf180-sram `spec/sram.md` § Characterization (ratified by `spec/statistical-treatment-decision.md`, "
         "read at commit `74ba8a621c9e`, the same commit the read/hold margin definitions are pinned to): write margin is a "
         "statistical row, graded against the limit **margin > 0 at every corner**; no numeric `target_yield` is ratified there, "
         "so none is invented here. Its recorded statistics are sigma-to-spec (mean/sigma against the limit), the exact "
         "Clopper-Pearson empirical-yield lower bound, a determinism control and a negative control, N = 200 per point. "
         "`reuse.lock.json` is not on `main` yet (PR #12 adds the gf180-sram pin), so this is a by-commit citation. "
         "Here the limit is the trip voltage > 0 V, i.e. the cell flips with the losing bit line driven fully to 0 V "
         "(ladder level k = 0); a sample that does not flip at k = 0 is a write failure.", "",
         "## Interval censoring of the ladder (stated choice)", "",
         "The ladder is **not refined**. Each sample's trip voltage is only known to lie in "
         f"[VDD*k*/{LADDER - 1}, VDD*(k*+1)/{LADDER - 1}), k* the highest flipping level (step VDD/{LADDER - 1} = "
         f"{1.62 / (LADDER - 1) * 1000:.0f} mV at 1.62 V, {1.98 / (LADDER - 1) * 1000:.0f} mV at 1.98 V). Three estimates are "
         f"reported: the *lower bound* (VDD*k*/{LADDER - 1}, the conservative value, equal to the quantity recorded in the 45-corner table), the "
         "*midpoint* (k*+0.5 steps), and sigma of the midpoint with the quantisation variance step^2/12 removed (Sheppard correction; "
         "valid only when the true spread is not small against the step). `sigmas-to-failure` is mean/sigma against 0 V computed from "
         "(a) the lower-bound samples and (b) the Sheppard-corrected midpoint estimate. A sample with no flip at any level has trip < 0 and is "
         "counted in `no-flip`; it enters the lower-bound statistics at 0 V (a bound in the pessimistic direction for the mean only).", "",
         "## Results", "",
         "| process | VDD (V) | T (C) | units requested | n valid | no-flip | non-monotone | mean trip, lower bound (V) | sigma (V) | min (V) | mean trip, midpoint (V) | sigmas-to-failure (lower bound) | sigmas-to-failure (Sheppard midpoint) |",
         "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"] + rows + [""]
    if notes:
        L += ["Notes:"] + [f"- {n}" for n in notes] + [""]
    tot = total_valid + sum(fail.values())
    short = sorted(k for k in units if len(pts.get(k, [])) < (mc.get("n") or 0))
    if cmp_lines:
        later = {c["corner_id"]: write_ladder(c) for c in reps[-1]["corners"]}
        bv = [(c["corner_id"], write_ladder(c)) for c in reps[0]["corners"] if write_ladder(c)]
        nb, ns = len(bv), sum(1 for i, w in bv if later.get(i) == w)
    if not short:
        L += ["## Conclusion", "",
              f"{total_noflip} of {total_valid} valid samples failed to flip. "
              "This record lacks the determinism control, negative control and `klt yield` report required for a graded yield claim.", ""]
    else:
        # A short run used to get no Conclusion at all (issue #267), so an observed no-flip showed only in
        # the table's `no-flip` column. The count is the observed one on every path; a short run says it
        # is partial rather than implying the requested n was reached.
        L += ["## Conclusion", "",
              f"{total_noflip} of {total_valid} valid samples failed to flip. "
              f"The run is partial: {mc.get('n')} samples were requested per point and fewer valid ladders landed at "
              f"{len(short)} of {len(covered)} points, so this count is not a complete result. "
              "This record lacks the determinism control, negative control and `klt yield` report required for a graded yield claim.", ""]
    if cmp_lines:
        bmc = reps[0]["environment"].get("monte_carlo", {})
        seed_note = (f"The request and seed {mc.get('seed')} are unchanged, so a re-run index is the same mismatch draw."
                     if bmc.get("seed") == mc.get("seed") else
                     f"The base report used seed {bmc.get('seed')} and the later report seed {mc.get('seed')}, so a re-run index is not "
                     "the same mismatch draw.")
        L += (["## Compared with base report", "",
              f"Base report: `{display_path(a.report[0])}`. "
              "Merge rule: samples are keyed by (point, sample index) = `corner_id`; the valid ladders of the base report are kept, "
              "units re-run in the later report fill only the indices that had none, and no index is counted twice. "
              + seed_note, ""]
              + [f"Determinism of the draw: of the {nb} indices valid in the base report, {ns} reproduce the identical ladder in the later report.", ""]
              + cmp_lines + [""])
    procs = " / ".join(sorted({k[0] for k in covered}))
    vdds = " / ".join(f"{v:.2f}" for v in sorted({k[1] for k in covered}))
    temps = " / ".join(str(t) for t in sorted({k[2] for k in covered}))
    n_min = min((len(pts.get(k, [])) for k in covered), default=0)
    err = sampling_error(n_min)
    # Rule of three: zero no-flips in n samples bounds the failure rate from above only (p < 3/n at 95 % confidence).
    # Stated only while the count is zero and 3/n < 1 (n > 3); below that 3/n >= 1 is not a useful probability bound,
    # and when no-flips are observed the Conclusion and the no-flip column carry the observed rate.
    rule = ""
    if total_noflip == 0 and n_min > 3:
        rule = (" A zero no-flip count bounds the empirical failure rate only from above (rule of three: at 95 % confidence "
                + (f"p < {3 / n_min:.2f} per point at n = {n_min})." if not short
                   else f"p < 3/n valid per point; {3 / n_min:.2f} at the smallest n valid, {n_min})."))
    L += ["## Limits of this record", "",
          f"- {tot} units over {len(covered)} points ({procs} at {vdds} V and {temps} C); no pooled estimate across points.",
          *([f"- {mc.get('n')} samples were requested per point; fewer valid ladders landed at {len(short)} of {len(covered)} points. "
             "**Units lost to run errors (not to the design) are listed in the table**; the n valid column, not the request, is the "
             "sample size per point (gf180-sram's recipe asks N = 200). "
             f"Sigma has relative sampling error about 1/sqrt(2(n-1)){f' = {err:.0f} % at the smallest n valid, {n_min}' if err else ''}."
             + rule]
            if short else
            [f"- n = {mc.get('n')} valid samples at every point (gf180-sram's recipe asks N = 200). "
             f"Sigma has relative sampling error about 1/sqrt(2(n-1)){f' = {err:.0f} %' if err else ''}." + rule]),
          "- This record covers write-trip Monte Carlo only; this generator runs no determinism or negative control and produces no "
          "`klt yield` report: those are separate records. The deterministic 45-corner table is the consistency reference.",
          "- Fixed 2 ns write pulse, a single write-pulse width; the trip voltage is not a write-time margin. No layout parasitics (no PEX).",
          "- The fleet image PDK is open_pdks c6d73a3; `options.stage_model_inputs` ships the repo-pinned models (worker `pdk.models_staged` in the report).",
          ""]
    pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(a.out).write_text("\n".join(L) + "\n")
    print("wrote", a.out)


if __name__ == "__main__":
    main()
