#!/usr/bin/env python3
"""Validate one finished extract-only PEX run of run_pex.sh and write its meta.json.

Usage: validate_pex.py <scratch> <layout.gds> <top> <klt-exit> <klt-command>
Reads <scratch>/{time.v,limits.before,report.json,extracted.spice,stderr} -- the artifacts
run_pex.sh leaves beside the klt run -- writes <scratch>/meta.json (the same schema on every
verdict) and prints the accepted summary to stdout (exit 0) or the rejection diagnostic to
stderr: exit 3 the report violates the extract-only contract, 4 the extractor run itself
failed (unexpected exit, error envelope, killed, no netlist). Extracted from run_pex.sh's
heredoc so test_run_pex.py can reach it without the PDK.
"""
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "sim/lib"))
from spice_cards import logical_cards  # noqa: E402

ACCEPTED, CONTRACT, EXTRACTOR = 0, 3, 4
SIGNAL_LINE = re.compile(r"terminated (by|with) signal|died with non-zero signal")
ALLOCATION_ERROR = re.compile(r"alloc|out of memory|cannot allocate|bad_alloc|memoryerror", re.I)


def parse_time_v(lines):
    """-> (elapsed_s, peak_rss_kb, exit_signal) from GNU `time -v` output; None where absent."""
    elapsed_s = peak_rss_kb = signal = None
    for ln in lines:
        if "Elapsed (wall clock) time" in ln:
            t = ln.split("):")[-1].strip().split(":")   # after "(h:mm:ss or m:ss):"
            elapsed_s = round(sum(float(x) * 60 ** i for i, x in enumerate(reversed(t))), 2)
        elif "Maximum resident set size" in ln:
            peak_rss_kb = int(ln.rsplit(":", 1)[1])
        elif SIGNAL_LINE.search(ln):
            m = re.search(r"signal (\d+)", ln)
            signal = int(m.group(1)) if m else -1
    return elapsed_s, peak_rss_kb, signal


def parse_limits(lines):
    """-> {name: int or str} from limits.before (`k=v`, an optional ` # comment` per line)."""
    limits = {}
    for ln in lines:
        k, _, v = ln.rstrip("\n").partition("=")
        v = v.split(" # ")[0].strip()
        limits[k] = int(v) if v.isdigit() else v
    return limits


def parse_netlist(text, top):
    """-> (top pins, .GLOBAL nets, device bulk-node histogram, most frequent first) from
    extracted.spice read as logical cards ('+' continuation lines joined). .GLOBAL counts at
    file level or inside the top subckt only; an `M d g s b` bulk node that is a star-network
    terminal (`__t<N>`) folds back into its net."""
    pins, globs, bulk = [], [], {}
    in_top = in_sub = False
    for s in logical_cards(text):
        if s.upper().startswith(".GLOBAL"):         # file-level (outside any .SUBCKT) or in the top
            if not in_sub or in_top:
                globs += [g for g in s.split()[1:] if g not in globs]
        elif s.upper().startswith(".SUBCKT"):
            in_sub = True
            in_top = s.split()[1] == top
            if in_top:
                pins = s.split()[2:]
        elif s.upper().startswith(".ENDS"):
            in_sub = in_top = False
        elif in_top and re.match(r"^M\S+", s):
            base = re.sub(r"__t\d+$", "", s.split()[4])   # M d g s b model
            bulk[base] = bulk.get(base, 0) + 1
    return pins, globs, dict(sorted(bulk.items(), key=lambda kv: -kv[1]))


def report_defects(d):
    """-> the extract-only contract violations of a parsed report.json ([] when it conforms)."""
    why = []
    if d.get("status") != "not_checked": why.append(f"status={d.get('status')!r}")
    m = d.get("measurement") or {}
    if m.get("mode") != "extract-only": why.append(f"measurement.mode={m.get('mode')!r}")
    if d.get("delta") != []: why.append(f"delta={d.get('delta')!r}")
    model = (d.get("extraction") or {}).get("model") or {}
    for k in ("capacitance", "coupling", "resistance", "frequency"):
        if not isinstance(model.get(k), str) or not model[k]: why.append(f"model.{k} missing")
    bb = d.get("body_bias")
    if not isinstance(bb, dict):
        why.append("body_bias block missing")
    else:
        if bb.get("status") not in ("biased", "unbiased"):
            why.append(f"body_bias.status={bb.get('status')!r} not biased/unbiased")
        if not isinstance(bb.get("unbiased_nets"), list) or not all(isinstance(n, str) for n in bb["unbiased_nets"]):
            why.append("body_bias.unbiased_nets missing or not a list of strings")
        c = bb.get("unbiased_device_count")
        if not isinstance(c, int) or isinstance(c, bool):
            why.append("body_bias.unbiased_device_count missing or not an int")
        if not isinstance(bb.get("unbiased_pmos_body_nets"), list):
            why.append("body_bias.unbiased_pmos_body_nets missing or not a list")
    return why


def validate(scratch, layout, top, rc, klt_cmd):
    """Grade the finished run in <scratch> (klt exit `rc`). Writes <scratch>/meta.json and
    returns (exit code, message): (ACCEPTED, summary) or (CONTRACT | EXTRACTOR, diagnostic);
    the CLI prints the message on the matching stream."""
    scratch = pathlib.Path(scratch)
    out = {"klt_command": klt_cmd, "layout": layout, "top": top, "exit_code": rc}

    def finish(code, reason, message):
        out["verdict"], out["reason"] = ("accepted", None) if code == ACCEPTED else ("rejected", reason)
        with open(scratch / "meta.json", "w") as f:
            json.dump(out, f, indent=1, sort_keys=True)
        return code, message

    # --- GNU time -v: wall time, peak RSS, terminating signal ---
    with open(scratch / "time.v") as f:
        elapsed_s, peak_rss_kb, signal = parse_time_v(f.read().splitlines())
    if signal is None and rc > 128:
        signal = rc - 128                           # shell-style 128+N from the child's status
    out.update(elapsed_s=elapsed_s, peak_rss_kb=peak_rss_kb, exit_signal=signal)
    with open(scratch / "limits.before") as f:
        limits = parse_limits(f)
    out["limits_at_start"] = limits                 # host_MemTotal/MemAvailable in kB, ulimits, cgroup

    if rc != 4:
        with open(scratch / "stderr") as f:
            tail = f.read().splitlines()[-5:]
        out["last_diagnostic"] = tail
        sig = f"; terminated by signal {signal}" if signal is not None else ""
        alloc = ALLOCATION_ERROR.search(" ".join(tail))
        kind = f"unexpected exit {rc}{sig}"
        if signal is not None or alloc:
            kind = f"RESOURCE_LIMIT ({kind}; enforced limits: {limits})"
        return finish(EXTRACTOR, kind, f"{kind}; stderr tail: {tail}")

    # --- the report: malformed / error envelope / contract ---
    try:
        with open(scratch / "report.json") as f:
            d = json.load(f)
    except Exception as e:
        return finish(CONTRACT, f"report.json unreadable ({e})", f"report.json unreadable ({e})")
    if not isinstance(d, dict) or "error" in d or d.get("status") == "error":
        err = d.get("error") if isinstance(d, dict) else None
        return finish(EXTRACTOR, f"error envelope {err}", f"error envelope: {err}")
    why = report_defects(d)
    if why:
        return finish(CONTRACT, "; ".join(why), f"report violates extract-only contract: {'; '.join(why)}")

    # --- the netlist: present, nonempty, and its own body-bias facts ---
    try:
        with open(scratch / "extracted.spice") as f:
            nl = f.read()
    except FileNotFoundError:
        return finish(EXTRACTOR, "extracted.spice missing", "extracted.spice missing")
    if not nl.strip():
        return finish(EXTRACTOR, "extracted.spice empty", "extracted.spice empty")
    pins, globs, bulk = parse_netlist(nl, top)
    ex, m, bb = d["extraction"], d["measurement"], d["body_bias"]
    out["report"] = {"status": d["status"], "measurement_mode": m["mode"], "delta_rows": len(d["delta"]),
                     "klt_version": (d.get("provenance") or {}).get("klt_version"),
                     "deck": ex.get("deck"), "device_count": ex.get("device_count"),
                     "net_count": ex.get("net_count"), "netlist_sha256": ex.get("netlist_sha256")}
    out["body_bias"] = bb
    out["netlist"] = {"pins": pins, "globals": globs, "device_bulk_nets": bulk}
    return finish(ACCEPTED, None,
                  f"top={top} exit=4 elapsed={elapsed_s}s peak_rss={peak_rss_kb}kB "
                  f"devices={ex.get('device_count')} nets={ex.get('net_count')} "
                  f"body_bias.status={bb['status']} unbiased_nets={bb['unbiased_nets']} "
                  f"bulk_nets={list(bulk)[:6]}")


def main(argv):
    if len(argv) != 6:
        sys.exit(f"usage: {pathlib.Path(argv[0]).name} <scratch> <layout.gds> <top> <klt-exit> <klt-command>")
    scratch, layout, top, rc, klt_cmd = argv[1:6]
    code, message = validate(scratch, layout, top, int(rc), klt_cmd)
    tag = pathlib.Path(argv[0]).name
    print(f"{tag}: {message}", file=sys.stdout if code == ACCEPTED else sys.stderr)
    sys.exit(code)


if __name__ == "__main__":
    main(sys.argv)
