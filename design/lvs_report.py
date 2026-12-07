"""Summarize and grade the klt reports written by the three LVS runners."""
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sim/lib"))
from spice_cards import logical_cards  # noqa: E402


def summarize(mode, outdir, label, expected):
    """Print one comparison and return its overall, power and body verdicts."""
    width = 6 if mode == "control" else 8
    try:
        with open(f"{outdir}/{label}.lvs.json") as report:
            data = json.load(report)
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
    except (OSError, ValueError) as exc:
        print(f"{label:{width}} NO REPORT ({exc}); see {outdir}/{label}.err")
        return None, None, None

    status = data.get("status")
    counts = {name: (c["layout"], c["reference"], c["matched"])
              for name, c in data.get("counts", {}).items()
              if mode != "control" or name != "devices"}
    engine = "" if mode == "bitcell" else f"engine={data.get('engine')} "
    print(f"{label:{width}} {engine}status={status} (expected {expected})",
          counts, data.get("category_counts", {}))
    if mode == "bitcell":
        return status, None, None

    power = data.get("power_connectivity") or {}
    power_status = power.get("status")
    body_status = (data.get("body_verification") or {}).get("status")
    findings = ""
    if mode == "control":
        findings = f" findings={[(f['rule'], f['pin']) for f in power.get('findings', [])]}"
    print(f"{'':{width}} power_connectivity={power_status}{findings} body_verification={body_status}")
    return status, power_status, body_status


def bulk_counts(outdir):
    bulk = Counter()
    try:
        with open(f"{outdir}/flat.spice") as netlist:
            for card in logical_cards(netlist.read()):
                if card.startswith("M"):
                    fields = card.split()
                    bulk[fields[5], fields[4]] += 1
    except OSError:
        pass  # The extraction is diagnostic only.
    return dict(bulk)


def grade(mode, outdir):
    control = mode == "control"
    positive = "post" if control else "ref"
    negative = "neg" if control else "ref_bad"
    status, power, body = summarize(mode, outdir, positive, "match")
    if control:
        summarize(mode, outdir, "synth", "(not gating)")
    bad_status, _, _ = summarize(mode, outdir, negative, "mismatch")
    if control:
        print("flat transistor-level extraction, (device class, bulk net) -> count:", bulk_counts(outdir))

    if status != "match":
        return 3
    if mode != "bitcell" and (not power or power == "mismatch"):
        if control and power == "mismatch":
            print("power_connectivity is `mismatch`: T1 item 4 (digital) is NOT satisfied")
        return 4
    if mode == "macro" and body != "verified":
        return 4
    if bad_status != "mismatch":
        return 5
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("bitcell", "macro", "control"):
        sys.exit("usage: lvs_report.py {bitcell,macro,control} <outdir>")
    sys.exit(grade(sys.argv[1], sys.argv[2]))
