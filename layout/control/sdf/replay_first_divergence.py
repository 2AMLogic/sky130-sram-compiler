#!/usr/bin/env python3
"""Replay the reduced first-divergence vector under SDF and zero-delay timing.

Runs layout/control/sdf/test_first_divergence.py through the repository's
approved `klt functional-verification` path against the committed routed
control netlist (layout/control/sram_ctrl_routed.v) in three modes:
  - ss_n40C_1v28 SDF (corner: typ, scope: dut) -> reproduces the exact t=31 ns failure
  - unannotated zero-delay (no options.sdf)    -> exact same vector passes
  - tt_025C_1v80 SDF (corner: typ, scope: dut) -> exact same vector passes

Also runs an observation trace of the same stimulus to report exact picosecond
transition timestamps, and verifies live against `klt functional-verification`
that missing SDF files, mismatched scopes, and mismatched CELLTYPE SDFs cannot
yield a passing record. Writes only into --out-dir (never modifies evidence/).

Usage:
  source sim/env.sh
  python3 -I layout/control/sdf/replay_first_divergence.py [--out-dir <dir>]
"""
import argparse
import json
import os
import pathlib
import shlex
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # -I drops the script directory
from check_sdf_exports import require_reviewed_exports

REPO = HERE.parents[2]
DEFAULT_OUT = REPO / "sim/build/fv-sdf-first-divergence"


def sdf_basename(sdf):
    if not isinstance(sdf, dict):
        return None
    f = sdf.get("file")
    if isinstance(f, dict):
        f = f.get("path")
    return pathlib.Path(f).name if isinstance(f, str) and f else None


def matches_annotation(sdf, expected_file, *, request=False):
    if expected_file is None:
        return sdf is None
    if not isinstance(sdf, dict):
        return False
    file_matches = (
        sdf.get("file") == str((HERE / expected_file).resolve())
        if request
        else sdf_basename(sdf) == expected_file
    )
    return (
        file_matches
        and sdf.get("corner") == "typ"
        and sdf.get("scope") == "dut"
        and sdf.get("entries", "all" if request else None) == "all"
        and (request or sdf.get("annotated") is True)
    )


def build_request(template_name, pdk_variant_dir, extra_env=None, sdf_override="keep"):
    tmpl = (HERE / template_name).read_text().replace("@SKY130_VARIANT_DIR@", pdk_variant_dir)
    req = json.loads(tmpl)
    req["sources"] = [str((HERE / s).resolve()) for s in req["sources"]]
    req["testbench"] = {"module": "test_first_divergence", "search_path": str(HERE)}
    if extra_env:
        req.setdefault("env", {}).update(extra_env)
    if sdf_override == "none":
        req.setdefault("options", {}).pop("sdf", None)
    elif sdf_override != "keep":
        req.setdefault("options", {})["sdf"] = sdf_override
    elif "sdf" in req.get("options", {}):
        req["options"]["sdf"]["file"] = str((HERE / req["options"]["sdf"]["file"]).resolve())
    return req


def run_klt(klt_cmd, req_dict, req_path, out_dir):
    req_path.parent.mkdir(parents=True, exist_ok=True)
    req_path.write_text(json.dumps(req_dict, indent=2) + "\n")
    proc = subprocess.run(
        [*klt_cmd, "functional-verification", str(req_path), "-o", str(out_dir), "--format", "json"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    report = None
    if proc.stdout.strip():
        try:
            report = json.loads(proc.stdout)
        except ValueError:
            report = None
    return proc.returncode, report, proc.stderr.strip()


def first_event(events, signal, to_val=None):
    for ev in events:
        if ev["signal"] == signal and (to_val is None or ev["to"] == to_val):
            return ev
    return None


def check_rejection(name, rc, report, stderr, out_dir):
    """Verify the injected fault stopped klt before it produced a test verdict."""
    if report is not None:
        return False, "klt produced a functional-verification report"
    if rc != 1:
        return False, f"expected klt exit 1, got {rc}"
    try:
        message = json.loads(stderr)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return False, stderr or "missing klt diagnostic"
    if not isinstance(message, str):
        return False, "missing klt error message"
    if name == "missing_sdf_file":
        return message == f"SDF file not found: {out_dir.parent / 'nonexistent.sdf'}", message
    if name == "wrong_scope" and message.startswith("icarus build/elaboration failed:"):
        # klt summarizes the build error. Icarus records the unbound scope in the log.
        log = out_dir / "build_icarus.log"
        if log.is_file():
            for line in log.read_text(errors="replace").splitlines():
                if "error: Unable to bind" in line and ".wrong_scope'" in line:
                    return True, line
    if name == "wrong_celltype":
        return "SDF ERROR:" in message and "is not a other_block; it is a sram_ctrl" in message, message
    return False, message


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT), help="Scratch output directory (default: %(default)s)")
    ap.add_argument("--klt", default="klt", help="klt command prefix (default: klt; e.g. 'uvx --from klayout-tools[functional-verification]==0.9.0 klt')")
    args = ap.parse_args()

    pdk_dir = os.environ.get("SKY130_VARIANT_DIR")
    if not pdk_dir:
        sys.exit("replay_first_divergence.py: SKY130_VARIANT_DIR unset (source sim/env.sh first)")

    require_reviewed_exports()
    klt_cmd = shlex.split(args.klt)
    out_root = pathlib.Path(args.out_dir).resolve()
    req_dir = out_root / "requests"
    out_root.mkdir(parents=True, exist_ok=True)

    runs = [
        ("ss_n40C_1v28", "fv-sdf-ss.request.json.in", "fail", 3, "sram_ctrl.ss_n40C_1v28.sdf"),
        ("unannotated", "fv-zero-delay-tt.request.json.in", "pass", 0, None),
        ("tt_025C_1v80", "fv-sdf-tt.request.json.in", "pass", 0, "sram_ctrl.tt_025C_1v80.sdf"),
    ]

    summary = {"vector": {"we": 1, "addr": "0x00", "din": "0x5a5a5a5a", "clock_ns": 10}, "replays": {}, "traces": {}, "negative_controls": {}}
    errors = []

    for label, tmpl, want_status, want_rc, want_sdf in runs:
        req = build_request(tmpl, pdk_dir)
        if not matches_annotation(req.get("options", {}).get("sdf"), want_sdf, request=True):
            errors.append(f"{label}: unexpected annotation in {tmpl} (expected SDF {want_sdf!r}, all entries when annotated)")
            continue
        rc, report, stderr = run_klt(klt_cmd, req, req_dir / f"{label}.request.json", out_root / f"replay-{label}")
        if rc != want_rc or report is None or report.get("status") != want_status:
            errors.append(f"{label}: got rc={rc} status={report.get('status') if report else None} (want rc={want_rc} status={want_status}); stderr={stderr[:200]}")
            continue
        sdf = report.get("environment", {}).get("sdf")
        if not matches_annotation(sdf, want_sdf):
            errors.append(f"{label}: unexpected report annotation: {sdf!r}")
            continue
        t0 = (report.get("tests") or [{}])[0]
        if label == "ss_n40C_1v28":
            msg = t0.get("error_message") or ""
            if "ready must drop on acceptance" not in msg or abs(float(t0.get("sim_time_ns", -1)) - 31.0) > 1e-6:
                errors.append(f"ss_n40C_1v28: unexpected failure signature: sim_time_ns={t0.get('sim_time_ns')} msg={msg!r}")
        summary["replays"][label] = {
            "rc": rc,
            "status": report["status"],
            "sim_time_ns": t0.get("sim_time_ns"),
            "error_type": t0.get("error_type"),
            "error_first_line": (t0.get("error_message") or "").splitlines()[0] if t0.get("error_message") else None,
            "sdf_file": sdf_basename(sdf),
            "sdf_corner": (sdf or {}).get("corner"),
            "sdf_scope": (sdf or {}).get("scope"),
            "sdf_entries": (sdf or {}).get("entries"),
            "sdf_annotated": (sdf or {}).get("annotated"),
        }

        trace_file = out_root / f"trace-{label}.json"
        req.setdefault("env", {})["SDF_TRACE_OUT"] = str(trace_file)
        trc, trace_report, tstderr = run_klt(klt_cmd, req, req_dir / f"trace-{label}.request.json", out_root / f"trace-{label}")
        if trc != 0 or not trace_report or not trace_file.is_file():
            errors.append(f"trace {label}: failed rc={trc} stderr={tstderr[:200]}")
            continue
        trace_sdf = trace_report.get("environment", {}).get("sdf")
        if not matches_annotation(trace_sdf, want_sdf):
            errors.append(f"trace {label}: unexpected report annotation: {trace_sdf!r}")
            continue
        tdata = json.loads(trace_file.read_text())
        evs = tdata["events"]
        summary["traces"][label] = {
            "t31_sample": tdata["samples"]["t31"],
            "t41_sample": tdata["samples"]["t41"],
            "t61_sample": tdata["samples"]["t61"],
            "t71_sample": tdata["samples"]["t71"],
            "clk_leaf_3_4_rise_ps": (first_event([e for e in evs if e["t_ps"] >= 30000], "dut.clknet_3_4__leaf_clk", "1") or {}).get("t_ps"),
            "clk_leaf_3_3_rise_ps": (first_event([e for e in evs if e["t_ps"] >= 30000], "dut.clknet_3_3__leaf_clk", "1") or {}).get("t_ps"),
            "ready_fall_ps": (first_event([e for e in evs if e["t_ps"] >= 30000], "ready", "0") or {}).get("t_ps"),
            "ready_rise_ps": (first_event([e for e in evs if e["t_ps"] >= 55000], "ready", "1") or {}).get("t_ps"),
            "wen_rise_ps": (first_event([e for e in evs if e["t_ps"] >= 30000], "wen", "1") or {}).get("t_ps"),
            "ph0_d_early_rise_ps": (first_event([e for e in evs if e["t_ps"] >= 31000], "dut._001_", "1") or {}).get("t_ps"),
            "wen_d_early_fall_ps": (first_event([e for e in evs if e["t_ps"] >= 31000], "dut._070_", "0") or {}).get("t_ps"),
        }

    wrong_cell_sdf = out_root / "wrong_celltype.sdf"
    wrong_cell_sdf.write_text('(DELAYFILE\n (SDFVERSION "3.0")\n (DESIGN "other_block")\n (TIMESCALE 1ns)\n (CELL (CELLTYPE "other_block") (INSTANCE))\n)\n')
    neg_cases = [
        ("missing_sdf_file", {"file": str(out_root / "nonexistent.sdf"), "corner": "typ", "scope": "dut"}),
        ("wrong_scope", {"file": str((HERE / "sram_ctrl.ss_n40C_1v28.sdf").resolve()), "corner": "typ", "scope": "wrong_scope"}),
        ("wrong_celltype", {"file": str(wrong_cell_sdf), "corner": "typ", "scope": "dut"}),
    ]
    for name, sdf_cfg in neg_cases:
        nreq = build_request("fv-sdf-ss.request.json.in", pdk_dir, sdf_override=sdf_cfg)
        control_dir = out_root / f"neg-{name}"
        if name == "wrong_scope":
            (control_dir / "build_icarus.log").unlink(missing_ok=True)
        nrc, nrep, nerr = run_klt(klt_cmd, nreq, req_dir / f"neg-{name}.request.json", control_dir)
        rejected, diagnostic = check_rejection(name, nrc, nrep, nerr, control_dir)
        summary["negative_controls"][name] = {"rc": nrc, "rejected": rejected, "error": diagnostic}
        if not rejected:
            errors.append(f"negative control {name}: expected annotation rejection (rc={nrc}): {diagnostic}")

    (out_root / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    for label, info in summary["replays"].items():
        tr = summary["traces"].get(label, {})
        t31 = tr.get("t31_sample", {})
        t41 = tr.get("t41_sample", {})
        t61 = tr.get("t61_sample", {})
        print(
            f"{label:14s} status={info['status']:4s} sim={info['sim_time_ns']}ns "
            f"t31(ready={t31.get('ready')} pch={t31.get('pch')} wl={t31.get('wl_en')} wen={t31.get('wen')}) "
            f"clk3_4={tr.get('clk_leaf_3_4_rise_ps')}ps ready_fall={tr.get('ready_fall_ps')}ps "
            f"ph0_d={tr.get('ph0_d_early_rise_ps')}ps wen_d={tr.get('wen_d_early_fall_ps')}ps "
            f"t41_ph={t41.get('ph')} t61(ready={t61.get('ready')} ph={t61.get('ph')})"
        )
    for name, info in summary["negative_controls"].items():
        print(f"neg:{name:18s} rc={info['rc']} rejected={info['rejected']}")

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        sys.exit(1)
    print(f"replay_first_divergence.py: ok ({out_root / 'summary.json'})")


if __name__ == "__main__":
    main()
