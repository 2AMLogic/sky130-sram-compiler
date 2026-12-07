#!/usr/bin/env python3
"""PDK-free tests for check_probe.py's requested-names completeness check (synthetic single-corner reports),
and for check_pex_probe.py replaying the tracked five-bench `klt pex` report through it in one process."""
import gzip
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(HERE, "check_probe.py")
PEX = os.path.join(HERE, "check_pex_probe.py")
REQ = os.path.join(HERE, "..", "requests")
RECORD = os.path.join(HERE, "..", "records", "pex-sram_col_slice.report.json.gz")
PEX_BENCHES = ("col_read0", "col_read1", "col_write0", "col_write1", "col_write0_nowen")
NO_CHILD = """
import runpy, sys
def refuse(event, args):
    if event == "subprocess.Popen":
        raise RuntimeError("check_pex_probe.py launched a child process: %r" % (args[1],))
sys.addaudithook(refuse)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def names(bench):
    return [x["name"] for x in json.load(open(os.path.join(REQ, f"{bench}.probe.request.json")))["measurements"]]


def sim_report(values):
    return {"status": "pass", "corners": [{"supply_v": {"vvdd": 1.8},
                                           "measurements": [{"name": k, "value": v} for k, v in values.items()]}]}


def run(bench, values, req_path=None):
    """check_probe.py CLI on a synthetic single-corner report carrying `values` (optional explicit request path)."""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "r.json")
        json.dump(sim_report(values), open(p, "w"))
        c = subprocess.run([sys.executable, "-I", CHECK, bench, p] + [req_path] * bool(req_path),
                           capture_output=True, text=True)
    return c.returncode, c.stdout + c.stderr


def archived():
    """The tracked five-bench `klt pex` envelope behind records/20261123-69ff7430.md: real tool output,
    five testbenches with prefixed spec rows, one corner per side, both legs OK on every bench."""
    with gzip.open(RECORD, "rt") as f:
        return json.load(f)


def run_pex_report(bench, rep, inprocess=False):
    """check_pex_probe.py CLI on a klt-pex report object written to a scratch file; with `inprocess`, under
    an interpreter whose audit hook refuses every child process launch."""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "pex.json")
        json.dump(rep, open(p, "w"))
        argv = [sys.executable, "-I", PEX, bench, p]
        if inprocess:
            argv[2:2] = ["-c", NO_CHILD]
        c = subprocess.run(argv, capture_output=True, text=True)
    return c.returncode, c.stdout + c.stderr


def run_pex(bench, values):
    """Drive check_pex_probe.py on a synthetic klt-pex report carrying `values` on both legs."""
    rep = {"testbenches": [{"request": {"path": os.path.join(REQ, "pex", f"{bench}.probe.request.json")},
                            "sides": {s: {"corners": [{"corner_id": "tt", "produced_value": 1}]}
                                      for s in ("schematic", "extracted")}}],
           "delta": [{"corner_id": "tt", "spec_row": k, "schematic_value": v, "extracted_value": v}
                     for k, v in values.items()]}
    return run_pex_report(bench, rep)


def main():
    ns = names("col_write0_nowen")
    good = {k: 1.8 for k in ns if k.startswith("q")}
    good.update({k: 1.8 for k in ns if k not in good})
    rc, out = run("col_write0_nowen", good)
    assert rc == 0, out
    for drop in [k for k in ns if k.startswith("q")] + ["hs1", "hs2"]:
        rc, out = run("col_write0_nowen", {k: v for k, v in good.items() if k != drop})
        assert rc != 0 and drop in out, (drop, rc, out)
    rc, out = run("col_write0_nowen", {k: v for k, v in good.items() if not k.startswith("q")})
    assert rc != 0, out                      # empty Q list must not pass
    flipped = dict(good, q05=0.0)
    assert run("col_write0_nowen", flipped)[0] != 0
    for bench in ("col_read0", "col_read1", "col_write0", "col_write1"):
        n = names(bench)
        rc, out = run(bench, {k: 0.9 for k in n[1:]})   # first requested sample absent
        assert rc != 0 and n[0] in out, (bench, out)
    req = os.path.join(REQ, "pex", "col_write1.probe.request.json")
    write1 = dict.fromkeys(names("col_write1"), 1.8)
    write1["q00"] = 0.0
    rc, out = run("col_write1", write1, req)
    assert rc == 0 and out == "check_probe: col_write1: OK\n", (rc, out)
    rc, out = run("nosuchbench", write1, req)
    assert rc == 1 and "unknown bench nosuchbench" in out, (rc, out)
    # wrapper level: check_probe.py's structural refusals must surface per leg, side-labelled, not be
    # swallowed (#227); each leg is validated in the one process, never through a child interpreter (#306)
    rc, out = run_pex("col_write0_nowen", good)
    assert rc == 0, out
    rc, out = run_pex("col_write0_nowen", {k: v for k, v in good.items() if k != "q05"})
    assert rc != 0 and "q05" in out, (rc, out)        # the missing sample is named through the wrapper
    rc, out = run_pex("col_write0_nowen", flipped)
    lines = [l for l in out.splitlines() if "negative control" in l]
    assert rc != 0 and len(lines) == 2 and lines[0].startswith("[schematic]") \
        and lines[1].startswith("[extracted]"), (rc, out)   # stdout verdict once per leg, not duplicated
    rc, out = run_pex_report("col_write0_nowen", archived(), inprocess=True)
    assert rc == 0 and out.count("OK") == 2, (rc, out)
    for bench in PEX_BENCHES:
        rc, out = run_pex_report(bench, archived())
        assert rc == 0 and out.splitlines() == [f"[{s}] check_probe: {bench}: OK"
                                                for s in ("schematic", "extracted")], (bench, rc, out)
    rep = archived()
    for row in rep["delta"]:
        if row["spec_row"] == "col_write0_nowen.probe.request.q05":
            row["extracted_value"] = None
    rc, out = run_pex_report("col_write0_nowen", rep)
    assert rc == 1 and out.splitlines() == [
        "[schematic] check_probe: col_write0_nowen: OK",
        "[extracted] check_probe: col_write0_nowen: requested sample(s) missing from the report: ['q05']"], (rc, out)
    rep = archived()
    for t in rep["testbenches"]:
        if os.path.basename(t["request"]["path"]).startswith("col_write1."):
            del t["sides"]["extracted"]
    rc, out = run_pex_report("col_write1", rep)
    assert rc == 1 and out.splitlines() == [
        "[schematic] check_probe: col_write1: OK",
        "check_pex_probe: col_write1: the extracted side was never simulated"], (rc, out)
    print("test_check_probe: OK")


main()
