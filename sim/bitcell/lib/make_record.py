#!/usr/bin/env python3
"""Assemble an append-only bitcell margin record from collected `klt sim` runs.

Usage: make_record.py --id <record-id> --out <record.md> --evidence <dir>
         --read <reportA.json> <artifacts-dir> --hold <reportB.json> <artifacts-dir>
         --write <reportC.json>
         [--mc-read <artifacts-dir> ...] [--mc-hold <artifacts-dir> ...]
         [--mc-report-read <report.json> ...] [--mc-report-hold <report.json> ...]

Reports are copied gzip-compressed into <evidence>; the record carries tables only. Read/hold
margins are `eye_snm` (largest inscribed square); `pinned_snm` is the gf180-sram extractor's
number, shown beside it. Write margin is the write trip voltage from the tb_common.LADDER-level ladder.
"""
import argparse
import hashlib
import json
import pathlib
import sys

here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import snm_from_artifacts as sa  # noqa: E402
from record_common import LADDER, dirname, fmt_mc, git_short_sha, klt_version_of, mc_stats, save_gz_json, write_ladder  # noqa: E402

repo = here.parents[2]


def snm_table(rep, art):
    rows = {}
    for c in rep["corners"]:
        d = pathlib.Path(art) / dirname(c["corner_id"])
        (plo, phi), (elo, ehi) = sa.snm_for(d / "waveform.raw.json", False)
        rows[c["corner_id"]] = (min(elo, ehi), min(plo, phi))
    return rows


def write_table(rep):
    rows = {}
    for c in rep["corners"]:
        vdd = c["supply_v"]["vvdd"]
        w = write_ladder(c)
        if w is None:  # missing measurement: a failure row, not a lower trip
            rows[c["corner_id"]] = (None, None, False, len(c["measurements"]))
            continue
        k, mono, n = w
        rows[c["corner_id"]] = (k, vdd * k / (n - 1) if k >= 0 else None, mono, n)
    return rows


def sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--read", nargs=2, required=True)
    ap.add_argument("--hold", nargs=2, required=True)
    ap.add_argument("--write", required=True)
    ap.add_argument("--mc-read", nargs="*", default=[])
    ap.add_argument("--mc-hold", nargs="*", default=[])
    ap.add_argument("--mc-report-read", nargs="*", default=[])
    ap.add_argument("--mc-report-hold", nargs="*", default=[])
    a = ap.parse_args()

    # Provenance resolves before anything is written: a failed lookup must refuse before any
    # artifact lands, not after the evidence .json.gz files are on disk.
    git = git_short_sha(repo)

    # Render from the same inputs we archive. Finish all input reads and calculations before
    # creating the evidence directory so a malformed report cannot leave partial evidence.
    archives = [(a.read[0], "read_snm_corners.report"), (a.hold[0], "hold_snm_corners.report"),
                (a.write, "write_trip_corners.report")]
    archives += [(p, f"mc_read_snm.report{i}") for i, p in enumerate(a.mc_report_read)]
    archives += [(p, f"mc_hold_snm.report{i}") for i, p in enumerate(a.mc_report_hold)]
    reports = {}
    for src, _ in archives:
        if src not in reports:
            with open(src) as f:
                reports[src] = json.load(f)
    with (repo / "design/bitcell/sizing.json").open() as f:
        sizing = json.load(f)
    request_sha = {req: sha(repo / f"sim/bitcell/requests/{req}.request.json")[:16]
                   for req in ("read_snm_corners", "hold_snm_corners", "write_trip_corners")}

    rrep, hrep, wrep = reports[a.read[0]], reports[a.hold[0]], reports[a.write]
    rread = snm_table(rrep, a.read[1])
    rhold = snm_table(hrep, a.hold[1])
    rwrite = write_table(wrep)
    ev = pathlib.Path(a.evidence)

    def remote(rep):
        r = rep["environment"].get("remote", {})
        w = r.get("worker_environment", {})
        return r.get("job_id"), r.get("instance_type"), w.get("pdk", {}).get("stamp_text"), \
            (w.get("simulator", {}).get("version_banner", "").split("\n")[1:2] or [""])[0].strip("* ")

    L = [f"# Bitcell margin record {a.id} ({git})", "",
         "Issue: 2AMLogic/sky130-sram-compiler#7 (part of #2). Append-only: add a new dated record, never edit this one.", "",
         "## Provenance", "",
         f"- sizing (drawn W/L, um): PD {sizing['pd']['w']}/{sizing['pd']['l']} {sizing['pd']['model']}, "
         f"AX {sizing['ax']['w']}/{sizing['ax']['l']} {sizing['ax']['model']}, "
         f"PU {sizing['pu']['w']}/{sizing['pu']['l']} {sizing['pu']['model']} (design/bitcell/sizing.json)",
         f"- klt: {klt_version_of(rrep)}",
         "- backend: batch fleet (`KLT_SIM_BACKEND=batch`); models staged from the repo-pinned PDK (`options.stage_model_inputs`)",
         "- margin extractor: gf180-sram `sim/lib/snm_extract.py` @ `74ba8a621c9e` (sha256 checked by `fetch_pinned.sh`) plus the inscribed-square `eyes()` in `sim/bitcell/lib/snm_from_artifacts.py`", ""]
    for nm, rep, req in (("read SNM", rrep, "read_snm_corners"), ("hold SNM", hrep, "hold_snm_corners"),
                         ("write trip", wrep, "write_trip_corners")):
        job, inst, pdk, eng = remote(rep)
        L.append(f"- {nm}: job `{job}`, {inst}, worker `{eng}`, worker image PDK `{pdk}`; "
                 f"request `sim/bitcell/requests/{req}.request.json` sha256 `{request_sha[req]}`; "
                 f"report `{ev.name}/{req}.report.json.gz` (host paths scrubbed)")
    L += ["", "## Deterministic corners (45)", "",
          "`eye_snm` = largest inscribed square (graded). `pinned` = gf180-sram extractor output (vertical gap), shown for comparison. "
          f"Write trip = highest BL level (V) that still flipped the cell within the 2 ns pulse (ladder step VDD/{LADDER - 1}, "
          f"so the true trip lies in the next {1.8 / (LADDER - 1) * 1000:.0f} mV-class step above); "
          "`k` is the ladder index of that level.", "",
          "| corner | read eye SNM | read pinned | hold eye SNM | hold pinned | write trip V (k) |", "|---|---:|---:|---:|---:|---:|"]
    order = list(rread)
    for cid in order:
        r, h = rread[cid], rhold[cid]
        w = rwrite.get(cid)
        wtxt = f"{w[1]:.3f} ({w[0]})" if w and w[1] is not None else "NONE"
        L.append(f"| {cid} | {r[0]:.4f} | {r[1]:.4f} | {h[0]:.4f} | {h[1]:.4f} | {wtxt} |")
    rmin = min(rread.items(), key=lambda kv: kv[1][0])
    hmin = min(rhold.items(), key=lambda kv: kv[1][0])
    wmin = min((kv for kv in rwrite.items() if kv[1][1] is not None), key=lambda kv: kv[1][1])
    bad_w = [c for c, v in rwrite.items() if v[1] is None or not v[2]]
    L += ["", "## Summary", "",
          f"- corners with a row in each table: read {len(rread)}, hold {len(rhold)}, write {len(rwrite)} (expected 45)",
          f"- read SNM minimum {rmin[1][0]:.4f} V at {rmin[0]}; all > 0: {all(v[0] > 0 for v in rread.values())}",
          f"- hold SNM minimum {hmin[1][0]:.4f} V at {hmin[0]}; all > 0: {all(v[0] > 0 for v in rhold.values())}",
          f"- write trip minimum {wmin[1][1]:.3f} V at {wmin[0]}; corners with no flip or a non-monotone ladder: {bad_w or 'none'}", ""]

    def mc_params(paths):
        return [reports[p]["environment"].get("monte_carlo", {}) for p in paths]

    # Archive-only MC reports still need valid metadata, even when there are no MC tables.
    mc_read, mc_hold = mc_params(a.mc_report_read), mc_params(a.mc_report_hold)
    if a.mc_read or a.mc_hold:
        L += ["## Monte Carlo (per-instance mismatch, `_mm` sections, two independent half cells, pair extraction)", ""]
        for nm, dirs, params, det in (("read SNM", a.mc_read, mc_read, rread),
                                      ("hold SNM", a.mc_hold, mc_hold, rhold)):
            if dirs:
                detk = {}
                for cid, v in det.items():
                    proc, vdd, temp = cid.split("/")
                    detk[f"{proc}_mm_{vdd.replace('.', 'p')}_{temp}"] = v[0]
                L += [f"### {nm}", ""] + fmt_mc(mc_stats(dirs), detk) + [""]
                L.append("jobs: " + ", ".join(sorted({pathlib.Path(d).name for d in dirs})))
                L.append("")
            for mc in params:
                L.append(f"- n={mc.get('n')} samples per point, seed={mc.get('seed')}, vary={mc.get('vary')}, "
                         f"k_sigma={mc.get('k_sigma')}; merged report `{ev.name}/` (gz)")
            L.append("")
    L += ["## Limits of this record", "",
          "- Graded margin is `eye_snm`. The pinned extractor over-reads (filed as 2AMLogic/gf180-sram#213); at tt / 1.98 V / 25 C read, "
          "`eye_snm` 0.4419 V matches an independent series-noise-source SPICE probe (0.4410 V, single local ngspice run) while the pinned script says 0.572 V.",
          f"- Write margin is the 2 ns write-trip ladder (resolution VDD/{LADDER - 1}), not gf180-sram's bisection (`klt sim` owns the `.control` block). "
          "The worst corner is the thinnest margin in the set.",
          "- Monte Carlo covers read and hold SNM only. "
          "The \"deterministic corner\" column is the matching non-mismatch corner, a consistency check, not gf180-sram's exact mismatch-off rerun.",
          "- Read/hold use decoupled half-cell fixtures whose sizes come from the same `sizing.json` as the schematic and layout; they model no layout parasitics (no PEX).",
          "- The fleet image PDK is open_pdks c6d73a3; requests set `options.stage_model_inputs` so the models are shipped from the repo-pinned f6eeac7 install (worker `pdk.models_staged` is reported in the gz reports).",
          ""]
    record = "\n".join(L) + "\n"
    ev.mkdir(parents=True, exist_ok=True)
    for src, name in archives:
        save_gz_json(ev / f"{name}.json.gz", reports[src])
    pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(a.out).write_text(record)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
