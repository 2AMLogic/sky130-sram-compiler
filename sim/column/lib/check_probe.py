#!/usr/bin/env python3
"""Assert that a single-corner (tt, 1.8 V, 25 C) probe report shows the behaviour its bench exists to detect.

Usage: check_probe.py <bench> <klt-sim-report.json> [request.json]
The expected samples are the measurement names the bench's probe request asks for (default
requests/<bench>.probe.request.json beside this lib/ directory, or the explicit third argument), so a report
that silently dropped samples (an empty Q list would otherwise pass the "never flipped" test) fails and names
what is missing. The same check applies to the schematic and the extracted (PEX) leg.
A probe that merely ran proves little: each ladder bench must show BOTH a failing and a passing end (so a
broken stimulus that makes every trial pass or fail is caught), and the negative control must never flip.
Exit 0 = as expected, 1 = not.

check_measurements() applies the same ladder checks to the schematic measurements
and to each side of a `klt pex` report.
"""
import json
import os
import sys


class Refusal(Exception):
    """The report cannot be ladder-checked at all (bad klt sim status, a requested sample absent, a
    measurement without value, an unknown bench); str() names what is missing."""


def check(bench, r, requested):
    """Validate a loaded klt sim report and check its single corner's measurements."""
    if r["status"] != "pass" or len(r["corners"]) != 1:
        raise Refusal(f"check_probe: {bench}: klt sim status {r['status']!r}, {len(r['corners'])} corner(s)")
    c = r["corners"][0]
    vdd = c["supply_v"]["vvdd"]
    values = {x["name"]: x["value"] for x in c["measurements"]}
    return check_measurements(bench, vdd, values, requested)


def check_measurements(bench, vdd, values, requested):
    """Return (ok, verdict line) for one name-to-value map, or raise Refusal if it cannot be checked."""
    missing = [k for k in requested if k not in values]
    if not requested or missing:
        raise Refusal(f"check_probe: {bench}: requested sample(s) missing from the report: {missing or 'request lists none'}")
    if any(v is None for v in values.values()):
        raise Refusal(f"check_probe: {bench}: measurement(s) without value: {[k for k, v in values.items() if v is None]}")

    def ladder(prefix):
        return [values[k] for k in sorted(values) if k.startswith(prefix) and k[len(prefix):].isdigit()]

    ok, why = True, ""
    if bench in ("col_read0", "col_read1"):
        want = 1 if bench.endswith("1") else 0
        dout = [int(v > vdd / 2) for v in ladder("dout")]
        q = [int(v > vdd / 2) for v in ladder("q")]
        right = [d == want for d in dout]
        if not right[-1] or not all(right[len(right) // 2:]):
            ok, why = False, "the long-SAE-delay half of the ladder does not read the stored value"
        if bench.endswith("1") and right[0]:
            ok, why = False, "read-1 with SAE at WL (delay 0) reads correctly: the ladder has no failing end"
        if any(x != want for x in q):
            ok, why = False, "a read changed the stored value"
        dv = ladder("dv")
        if (dv[-1] > 0) != (want == 1):   # SBL - SBLB: positive when a 1 is read (BLB discharges)
            ok, why = False, f"differential sign at the long delay is wrong ({dv[-1]:.3f} V)"
    elif bench in ("col_write0", "col_write1", "col_write0_nowen"):
        want = 0 if bench.startswith("col_write0") else 1
        q = [int(v > vdd / 2) for v in ladder("q")]
        if bench.endswith("nowen"):
            if any(x != 1 for x in q):
                ok, why = False, "negative control: the cell flipped with WEN never asserted"
        else:
            if q[0] == want:
                ok, why = False, "the shortest write pulse already flips the cell: no failing end"
            if not all(x == want for x in q[-3:]):
                ok, why = False, "the longest write pulses do not write the cell"
    elif bench in ("col_read_snm", "col_hold_snm"):
        v = values["vtrip"]
        if not 0.2 < v < 0.7:
            ok, why = False, f"half-cell trip point {v:.3f} V is implausible"
    else:
        raise Refusal(f"check_probe: unknown bench {bench}")
    if "hs1" in values and not (values["hs1"] > 0.8 * vdd or values["hs1"] < 0.2 * vdd):
        ok, why = False, "half-selected cell left a rail"
    return ok, f"check_probe: {bench}: {'OK' if ok else 'FAIL: ' + why}"


def main():
    bench, path = sys.argv[1], sys.argv[2]
    req_path = sys.argv[3] if len(sys.argv) > 3 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "requests", f"{bench}.probe.request.json")
    requested = [x["name"] for x in json.load(open(req_path))["measurements"]]
    r = json.load(open(path))
    try:
        ok, verdict = check(bench, r, requested)
    except Refusal as e:
        sys.exit(str(e))
    print(verdict)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
