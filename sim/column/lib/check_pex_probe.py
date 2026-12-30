#!/usr/bin/env python3
"""Run the ladder checks of check_probe.py on EACH leg of a `klt pex` report.

Usage: check_pex_probe.py <bench> <klt-pex-report.json> [request.json]

For each side, confirm execution from testbenches[].sides, then pass that side's
measurements from the matching delta[] rows to the shared ladder checks. The
schematic and extracted legs must both show the behaviour their bench tests.
Exit 0 if both legs pass, 1 if either fails, or 2 for missing CLI arguments.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

sys.path.insert(0, HERE)
import check_probe  # noqa: E402


def leg_measurements(r, bench, side):
    """Return (values, None) for one simulated side or (None, reason) if its evidence is missing."""
    tb = next((t for t in r["testbenches"]
               if os.path.basename(t["request"]["path"]).startswith(f"{bench}.")), None)
    if tb is None:
        return None, f"no testbench matching {bench} in the report"
    s = (tb.get("sides") or {}).get(side)
    if s is None:
        return None, f"the {side} side was never simulated"
    bad = [c for c in s["corners"] if not c["produced_value"]]
    if len(s["corners"]) != 1 or bad:
        return None, (f"the {side} side has {len(s['corners'])} corner(s), "
                      f"{len(bad)} without a produced value")
    corner_id = s["corners"][0]["corner_id"]
    # with several testbenches in one report, spec_row carries the request stem as a
    # prefix ("col_read0.probe.request.dout00"); a single-testbench report uses bare names
    stem = os.path.basename(tb["request"]["path"])[:-len(".json")]
    pref = stem + "."
    values = {}
    for row in r["delta"]:
        if row["corner_id"] != corner_id:
            continue
        name = row["spec_row"]
        if name.startswith(pref):
            name = name[len(pref):]
        elif any(x["spec_row"].startswith(pref) for x in r["delta"]):
            continue            # this report prefixes rows: only prefixed ones are ours
        v = row.get(f"{side}_value")
        if v is not None:
            values[name] = v
    if not values:
        return None, f"no {side} delta values for {bench} at {corner_id}"
    return values, None


def main():
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    bench, path = sys.argv[1], sys.argv[2]
    req_path = sys.argv[3] if len(sys.argv) > 3 else os.path.join(
        HERE, "..", "requests", "pex", f"{bench}.probe.request.json")
    req = json.load(open(req_path))
    vdd = req["corners"]["supply_v"]["vvdd"][0]
    requested = [x["name"] for x in req["measurements"]]
    r = json.load(open(path))
    rc = 0
    for side in ("schematic", "extracted"):
        values, err = leg_measurements(r, bench, side)
        if values is None:
            print(f"check_pex_probe: {bench}: {err}")
            rc = 1
            continue
        # a structural refusal (a requested sample missing, ...) is reported like a ladder
        # verdict, side-labelled, or the missing-sample name is lost (#227)
        try:
            ok, msg = check_probe.check_measurements(bench, vdd, values, requested)
        except check_probe.Refusal as e:
            ok, msg = False, str(e)
        print(f"[{side}] " + msg)
        if not ok:
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
