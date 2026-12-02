#!/usr/bin/env python3
"""Assemble the append-only Monte Carlo controls record (issue #19) from collected `klt sim` runs.

Usage: make_controls_record.py --id <id> --out <record.md> --evidence <dir> --base-record <baseline.md>
         --base-reports <write-mc report> [<rerun>...] --det-ref <45-corner write report>
         --det <report> --neg <report>
         [--neg-read <artifacts-dir> <report> --neg-hold <artifacts-dir> <report>]

Also writes the baseline lower-bound trip voltages as a `klt yield` sample-set document next to the record
evidence and runs `klt yield` on it; if klt reports an error (e.g. the missing native extension), the record quotes it
and carries no yield numbers -- nothing is hand-computed in its place.

Detection criterion (fixed before any control result was read; applied per point, never tuned):
  a negative-control point is DETECTED as degraded iff
    (a) sigma(control) >= 2 x sigma(baseline)   AND
    (b) sigmas-to-failure(control) <= 0.5 x sigmas-to-failure(baseline),
  sigmas-to-failure = mean / sigma against the 0 limit (write: lower-bound trip voltage; read/hold: eye SNM).
  The mismatch sigma is scaled by NEG_SCALE, so (a) and (b) both expect a ratio of about NEG_SCALE; the 2x / 0.5x
  thresholds leave room for nonlinearity and the 9 % / 16 % sampling error of sigma at n = 60 / 20.
Determinism criterion: with mismatch switched off every sample at a point has the same highest flipping level k*,
and it equals k* of the matching deterministic (non-`_mm`) corner in the 45-corner write table.
"""
import argparse
import json
import pathlib
import re
import statistics
import subprocess
import sys

here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from make_tb import DET_N, NEG_N, NEG_SCALE, NEG_SEED  # noqa: E402
from make_write_mc_record import display_path, merge, sampling_error, stats  # noqa: E402
from record_common import LADDER, git_short_sha, klt_version_local, klt_version_of, load, mc_stats, save_gz_json, write_ladder  # noqa: E402

repo = here.parents[2]
SIGMA_RATIO_MIN = 2.0
Z_RATIO_MAX = 0.5


def lower_bounds(samples, step):
    """Lower-bound trip voltages; a no-flip sample (k* = -1) enters at 0 V, as in the baseline record."""
    return [max(k, 0) * step for k, _ in samples]


def mean_sigma(v):
    return statistics.mean(v), statistics.stdev(v)


def detected(base_sigma, base_z, ctl_sigma, ctl_z):
    return ctl_sigma >= SIGMA_RATIO_MIN * base_sigma and ctl_z <= Z_RATIO_MAX * base_z


def n_span(counts):
    """Per-point sample counts as the record names them: the one count when every point has the same, else 'smallest to largest'."""
    counts = sorted(counts) or [0]
    return str(counts[0]) if counts[0] == counts[-1] else f"{counts[0]} to {counts[-1]}"


def axes(points):
    """'(fs_mm / sf_mm at 1.62 / 1.98 V and -40 / 125 C)': the process, VDD and temperature axes of (process, VDD, T) points."""
    procs, vdds, temps = zip(*points)
    return (f"({' / '.join(sorted(set(procs)))} at {' / '.join(f'{v:.2f}' for v in sorted(set(vdds)))} V and "
            f"{' / '.join(str(t) for t in sorted(set(temps)))} C)")


def snm_point(name):
    """(process, VDD, temperature) of a read/hold point name such as tt_mm_1p620V_125C."""
    m = re.fullmatch(r"([a-z]{2}_mm)_(\d+)p(\d+)V_(-?\d+)C", name)
    return m[1], int(m[2]) + int(m[3]) / 10 ** len(m[3]), int(m[4])


def parse_base_snm(record):
    """{(section, point): (mean, sigma)} from the '### read SNM' / '### hold SNM' MC tables of a margin record."""
    out, sec = {}, None
    for line in pathlib.Path(record).read_text().splitlines():
        m = re.match(r"### (read|hold) SNM", line)
        if m:
            sec = m.group(1)
            continue
        if line.startswith("## "):
            sec = None
        cells = [c.strip() for c in line.strip("|").split("|")]
        if sec and len(cells) >= 5 and re.match(r"[a-z]{2}_mm_\dp\d+V_\d+C$", cells[0]):
            out[(sec, cells[0])] = (float(cells[3]), float(cells[4]))
    return out


def ref_kstar(det_ref):
    """kstar of every corner of the deterministic write reference the determinism control is compared against.

    The reference has to be complete to anchor the control, so a unit with a missing measurement is an
    error here rather than a silently dropped row (a wrong ladder length raises in write_ladder itself).
    """
    out = {}
    for c in det_ref["corners"]:
        s = write_ladder(c)
        if s is None:
            raise ValueError(f"determinism reference corner {c['corner_id']} has a missing write-trip "
                             "measurement, so it cannot anchor the determinism control")
        out[c["corner_id"]] = s[0]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--base-record", required=True)
    ap.add_argument("--base-reports", required=True, nargs="+")
    ap.add_argument("--det-ref", required=True)
    ap.add_argument("--det", required=True)
    ap.add_argument("--neg", required=True)
    ap.add_argument("--job-log", nargs="*", default=[], metavar="NAME=KLT_STDERR_FILE",
                    help="klt stderr of each run; its `batch job <id> submitting` lines give the fleet job ids")
    ap.add_argument("--neg-read", nargs=2)
    ap.add_argument("--neg-hold", nargs=2)
    a = ap.parse_args()

    # Provenance resolves before anything is written: a failed lookup must refuse before any
    # artifact lands, not after the evidence .json.gz files are on disk. klt_version_local covers
    # the `klt yield` step below, which runs on this host (not on the batch fleet).
    git = git_short_sha(repo)
    klt_local = klt_version_local()

    # Every report input is loaded before the evidence directory is created (issues #129 and #168):
    # a missing or unparseable one must refuse before any artifact lands, not after earlier inputs'
    # .json.gz files are already on disk. Hoisted: --det, --neg, the optional --neg-read/--neg-hold
    # reports, --base-reports and --det-ref (#129; those last two used to be read after every
    # write), and --base-record plus the --job-log stderr files (#168; both used to be read after
    # the mkdir). Same shape as make_write_mc_record.py: loads first, mkdir second, writes third.
    det_rep, neg_rep = load(a.det), load(a.neg)
    extra = [("read", a.neg_read), ("hold", a.neg_hold)]
    neg_loaded = [(f"mc_{nm}_snm_neg.report", load(x[1])) for nm, x in extra if x]
    base_reps = [load(r) for r in a.base_reports]
    ref = ref_kstar(load(a.det_ref))
    base_snm = parse_base_snm(a.base_record)
    job_log_text = {nm: pathlib.Path(path).read_text()
                    for nm, path in (spec.split("=", 1) for spec in a.job_log)}

    ev = pathlib.Path(a.evidence)
    ev.mkdir(parents=True, exist_ok=True)
    save_gz_json(ev / "mc_write_trip_det.report.json.gz", det_rep)
    save_gz_json(ev / "mc_write_trip_neg.report.json.gz", neg_rep)
    for name, rep in neg_loaded:
        save_gz_json(ev / f"{name}.json.gz", rep)

    bpts, _, _ = stats(merge(base_reps))
    dpts, dfail, _ = stats(det_rep["corners"])
    npts, nfail, _ = stats(neg_rep["corners"])
    # Everything the prose says about the baseline is read from these inputs, never spelled in: the
    # request's n and seed, and the valid samples per point (a short run lands fewer than requested).
    base_mc = base_reps[-1]["environment"].get("monte_carlo", {})
    base_seed = base_mc.get("seed")
    base_counts = [len(v) for v in bpts.values()]
    base_noflip = sum(1 for v in bpts.values() for k, _ in v if k < 0)
    base_total = sum(base_counts)
    tested = [k for k in bpts if len(npts.get(k, [])) >= 3]  # the points the write detection test actually compares
    ctl_counts, cmp_base_counts = [len(npts[k]) for k in tested], [len(bpts[k]) for k in tested]

    # --- determinism
    drows, dok = [], True
    for k in sorted(bpts):
        proc, vdd, temp = k
        rid = f"{proc.replace('_mm', '')}/{vdd:.3f}V/{temp}C"
        ks = sorted(s for s, _ in dpts.get(k, []))
        same = bool(ks) and len(set(ks)) == 1 and ks[0] == ref.get(rid) and not dfail.get(k)
        dok &= same
        drows.append(f"| {proc} | {vdd:.2f} | {temp} | {len(ks) + dfail.get(k, 0)} | {ks} | {ref.get(rid)} | {'yes' if same else 'NO'} |")

    # --- write-trip negative control
    nrows, ndet = [], {}
    for k in sorted(bpts):
        proc, vdd, temp = k
        step = vdd / (LADDER - 1)
        b = lower_bounds(bpts[k], step)
        c = lower_bounds(npts.get(k, []), step)
        noflip = sum(1 for s, _ in npts.get(k, []) if s < 0)
        nonmono = sum(1 for _, m in npts.get(k, []) if not m)
        if len(c) < 3:
            nrows.append(f"| {proc} | {vdd:.2f} | {temp} | {len(c) + nfail.get(k, 0)} | - | - | - | - | - | - | - | NO (too few valid samples) |")
            ndet[k] = False
            continue
        bm, bs = mean_sigma(b)
        cm, cs = mean_sigma(c)
        bz, cz = bm / bs, (cm / cs if cs > 0 else float("inf"))
        d = detected(bs, bz, cs, cz)
        ndet[k] = d
        nrows.append(f"| {proc} | {vdd:.2f} | {temp} | {len(c) + nfail.get(k, 0)} | {len(c)} | {noflip} | {nonmono} | "
                     f"{bm:.3f} / {bs:.3f} | {cm:.3f} / {cs:.3f} | {bz:.1f} | {cz:.1f} | {'yes' if d else 'NO'} |")

    # --- read / hold negative control
    snm_blocks, snm_det = [], {}
    for nm, x in extra:
        if not x:
            continue
        pts = mc_stats(sorted(pathlib.Path(x[0]).glob("klt-sim-*")))  # one artifacts dir per batch job
        rows = ["| point | n | extract fail | baseline mean / sigma (V) | control mean / sigma (V) | baseline sigmas to 0 | control sigmas to 0 | control min (V) | detected |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---|"]
        for p, v in sorted(pts.items()):
            ok = [e for e, _ in v if e is not None]
            bm, bs = base_snm[(nm, p)]
            if len(ok) < 3:
                rows.append(f"| {p} | {len(v)} | {len(v) - len(ok)} | {bm:.4f} / {bs:.4f} | - | - | - | - | NO (too few valid samples) |")
                snm_det[(nm, p)] = False
                continue
            cm, cs = mean_sigma(ok)
            d = detected(bs, bm / bs, cs, cm / cs)
            snm_det[(nm, p)] = d
            rows.append(f"| {p} | {len(v)} | {len(v) - len(ok)} | {bm:.4f} / {bs:.4f} | {cm:.4f} / {cs:.4f} | {bm / bs:.1f} | {cm / cs:.1f} | "
                        f"{min(ok):.4f} | {'yes' if d else 'NO'} |")
        snm_blocks += [f"### {nm} SNM", ""] + rows + [""]

    # --- klt yield on the baseline: sample-set document (lower-bound trip V per point, limit trip > 0 V)
    ydoc = {"measurements": [
        {"name": f"write_trip_lb_V/{p}/{v:.2f}V/{t}C",
         "samples": [round(x, 6) if k >= 0 else -(v / (LADDER - 1)) for (k, _), x in
                     zip(bpts[(p, v, t)], lower_bounds(bpts[(p, v, t)], v / (LADDER - 1)))],
         "limits": {"min": 0.0}} for (p, v, t) in sorted(bpts)]}
    ypath = ev / "write_trip_baseline.samples.json"
    ypath.write_text(json.dumps(ydoc, indent=1) + "\n")
    yr = subprocess.run(["klt", "yield", str(ypath), "--format", "json"], capture_output=True, text=True)
    yout = {"error": {"message": (yr.stderr or yr.stdout).strip()[-400:]}}
    for txt in (yr.stdout, yr.stderr):  # klt writes its JSON envelope to either stream
        try:
            yout = json.loads(txt)
            break
        except ValueError:
            pass
    ydesc = (f"the {len(ydoc['measurements'])} points x {len(ydoc['measurements'][0]['samples'])} lower-bound trip voltages "
             f"of the baseline, seed {base_seed}, limit min 0 V")
    if "error" in yout:
        yield_note = (f"`klt yield` did not run: `{yout['error']['message']}` (klt `{klt_local}`). No yield, interval or Cpk is "
                      "reported here and none is hand-computed in its place. "
                      f"The input is committed (`{ev.name}/{ypath.name}`: {ydesc}; a no-flip sample enters as -VDD/{LADDER - 1}: "
                      f"{base_noflip} of {base_total} baseline samples) so the report can be produced where the extension is installed: "
                      f"`klt yield {ev.name}/{ypath.name} --format json`. Known related: klayout-tools#2909 (quantised sample sets, "
                      "relevant here because the ladder values take few distinct levels).")
    else:
        keep_yield = ev / "write_trip_baseline.yield.json"
        keep_yield.write_text(json.dumps(yout, indent=1) + "\n")
        yield_note = (f"`klt yield` (klt `{klt_local}`) ran on `{ev.name}/{ypath.name}` ({ydesc}); "
                      f"full output in `{ev.name}/{keep_yield.name}`:\n\n```json\n{json.dumps(yout, indent=1)[:6000]}\n```")

    klt = klt_version_of(det_rep)
    base_record = display_path(a.base_record)
    reports = ", ".join(f"`{display_path(r)}`" for r in a.base_reports)
    merge_note = (", merged by `corner_id` with the first valid ladder kept (rule of `make_write_mc_record.py`)"
                  if len(base_reps) > 1 else "")
    snm_ctls = [nm for nm, x in extra if x]
    det_result = (f"all {len(drows)} points reproduce the deterministic k*" if dok
                  else "AT LEAST ONE POINT DOES NOT REPRODUCE the deterministic k* (see NO rows)")
    # The sampling error is stated at the smallest n valid of each side (the larger error), over the
    # compared points; a short run leaves fewer valid samples than requested, so the counts come from
    # the reports, not NEG_N.
    ctl_err, base_err = sampling_error(min(ctl_counts, default=0)), sampling_error(min(cmp_base_counts, default=0))
    uniform = len(set(ctl_counts)) <= 1 and len(set(cmp_base_counts)) <= 1
    compare = ""
    if tested:
        compare = (f" The write-trip detection test compares the control's sigma (n = {n_span(ctl_counts)} valid samples) against "
                   f"the baseline's (n = {n_span(cmp_base_counts)}), relative sampling error about 1/sqrt(2(n-1))"
                   + (f" = {ctl_err:.0f} % and {base_err:.0f} %{'' if uniform else ' at the smallest n of each'}."
                      if ctl_err and base_err else "."))
    snm_limit = ""
    if snm_det:
        snm_limit = (f", and the read/hold controls cover {len(snm_det)} of the baseline's read/hold MC points "
                     f"{axes(snm_point(p) for p in {p for _, p in snm_det})}.")
    L = [f"# Bitcell Monte Carlo controls record {a.id} ({git})", "",
         "Issue: 2AMLogic/sky130-sram-compiler#19 (follows #14, #7). Append-only: add a new dated record, never edit this one. "
         f"The baseline record `{base_record}` is not edited; this record supplies the controls its Limits section says are missing.", "",
         "## Provenance", "",
         f"- klt: {klt}; backend: batch fleet; models staged from the repo-pinned PDK (`options.stage_model_inputs`)",
         f"- determinism control: request `sim/bitcell/requests/mc_write_trip_det.request.json`, testbench `tb/mc_write_trip_det.sp` "
         f"(the baseline ladder with `.param mc_mm_switch=0` after the `_mm` library section), n={DET_N} per point, "
         f"report `{ev.name}/mc_write_trip_det.report.json.gz`",
         f"- write negative control: request `mc_write_trip_neg.request.json`, testbench `tb/mc_write_trip_neg.sp`, n={NEG_N} per point, "
         f"seed {NEG_SEED} (baseline seed {base_seed}), mismatch sigma x{NEG_SCALE}, report `{ev.name}/mc_write_trip_neg.report.json.gz`"]
    if snm_ctls:
        L.append(f"- {' / '.join(snm_ctls)} negative control: requests "
                 f"{' / '.join(f'`mc_{nm}_snm_neg`' for nm in snm_ctls)}, n={NEG_N} per point, seed {NEG_SEED}, "
                 f"mismatch sigma x{NEG_SCALE}, at {len(snm_det)} of the baseline's read/hold MC points")
    L += [f"- mismatch scaling mechanism: the sky130 `_mm` sections sample `param = nominal + MC_MM_SWITCH * AGAUSS(0,1,1) * "
          f"(<device>__<param>_slope / sqrt(l*w*mult))`; the negative-control testbenches multiply every non-zero slope of "
          f"nfet_01v8 and pfet_01v8 (pinned open_pdks f6eeac7 `*__mismatch.corner.spice`) by `mm_scale = {NEG_SCALE}` with `.param` "
          "lines placed after the klt-injected `.lib`. klt has no first-class knob for this (filed as 2AMLogic/klayout-tools#3942).",
          f"- baseline: n={base_mc.get('n')} per point write-trip Monte Carlo (seed {base_seed}) from {reports}{merge_note}, "
          f"and the read/hold MC tables of `{base_record}`; neither was re-run.", ""]
    for nm, text in job_log_text.items():
        ids = sorted(set(re.findall(r"batch job (klt-sim-[0-9a-f]+) submitting", text)))
        L.append(f"- fleet jobs, {nm} ({len(ids)}): " + ", ".join(f"`{i}`" for i in ids))
    L += ["",
          "## Grading bar (by reference, not redesigned)", "",
          "gf180-sram `spec/statistical-treatment-decision.md` (read in a local checkout at `8d5a317`; the pinned commit "
          "`74ba8a621c9e` was not re-read) asks for a determinism control (mismatch off reproduces the deterministic corner), a "
          "negative control (an independently seeded, known-bad variant detected as degraded at every point) and a `klt yield` "
          "report with recorded seed and sample count. No numeric detection threshold is ratified there, so the one below is "
          "this record's own, stated before any control result was read.", "",
          "## Criteria (fixed before looking at results)", "",
          f"- Determinism: at every point all {DET_N} mismatch-off samples have the same highest flipping level k*, equal to k* of the "
          "matching deterministic corner in the 45-corner write table.",
          f"- Negative control: a point is *detected* iff sigma(control) >= {SIGMA_RATIO_MIN:g} x sigma(baseline) AND "
          f"sigmas-to-failure(control) <= {Z_RATIO_MAX:g} x sigmas-to-failure(baseline). Scaling sigma by {NEG_SCALE} predicts a ratio of "
          f"about {NEG_SCALE} on both. Any undetected point is reported as such and the factor is not changed afterwards.", "",
          "## Determinism control (write trip, mismatch off)", "",
          "| process | VDD (V) | T (C) | units | k* of each sample | k* of deterministic corner (45-corner record) | identical and equal |",
          "|---|---:|---:|---:|---|---:|---|"] + drows + ["",
          f"Result: {det_result}.", "",
          f"## Negative control, write trip (sigma x{NEG_SCALE}, n={NEG_N}, seed {NEG_SEED})", "",
          "Mean / sigma are of the lower-bound trip voltage (V); sigmas-to-failure = mean/sigma against 0 V; no-flip samples enter at 0 V and are counted.", "",
          "| process | VDD (V) | T (C) | units | n valid | no-flip | non-monotone | baseline mean / sigma | control mean / sigma | baseline sigmas | control sigmas | detected |",
          "|---|---:|---:|---:|---:|---:|---:|---|---|---:|---:|---|"] + nrows + ["",
          f"Result: detected at {sum(ndet.values())} of {len(ndet)} points.", ""]
    if snm_blocks:
        L += [f"## Negative control, read / hold SNM (sigma x{NEG_SCALE}, n={NEG_N}, seed {NEG_SEED})", ""] + snm_blocks
        L += [f"Result: detected at {sum(snm_det.values())} of {len(snm_det)} read/hold points.", ""]
    L += ["## klt yield (baseline write trip)", "", yield_note, ""]
    L += ["## Limits of this record", "",
          f"- n = {NEG_N} per point for the negative controls and {DET_N} for the determinism control (baseline: n = {n_span(base_counts)} "
          f"valid samples per point).{compare}",
          "- The scaled variant changes mismatch sigma only through the pinned model's slope parameters; it does not change the process corner, the nominal parameters or the topology. A single factor was run, so no sensitivity curve is claimed.",
          "- Under the larger sigma the lower-bound mean can rise rather than fall (fs points): no-flip samples enter at 0 V and the lower bound floors there, so a heavy lower tail is invisible to the mean. Detection is therefore by sigma and sigmas-to-failure, as the criterion says, and the no-flip counts are reported beside them.",
          "- The pass/fail thresholds are this record's own (gf180-sram ratifies none); they are not a yield claim about the bitcell.",
          f"- Write controls cover the same {len(bpts)} points as the baseline {axes(bpts)}{snm_limit or '.'}",
          "- No layout parasitics (no PEX). The fleet image PDK is open_pdks c6d73a3; `options.stage_model_inputs` ships the repo-pinned models.", ""]
    pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(a.out).write_text("\n".join(L) + "\n")
    print("wrote", a.out, "| determinism ok:", dok, "| write detected:", f"{sum(ndet.values())}/{len(ndet)}",
          "| snm detected:", f"{sum(snm_det.values())}/{len(snm_det)}" if snm_det else "-")


if __name__ == "__main__":
    main()
