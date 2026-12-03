"""Grade the four supply ERC reports or cut the macro's negative-control GDS files."""
import argparse
import json
from pathlib import Path
import shutil
import sys

REPORTS = (
    ("erc_macro", True),
    ("erc_control", True),
    ("erc_macro_severed_vss", False),
    ("erc_macro_severed_vdd", False),
)
EVIDENCE = tuple(name for name, _ in REPORTS)


def read_report(path):
    """Read one klt envelope and validate the fields used in its verdict and summary."""
    with path.open() as stream:
        report = json.load(stream)
    if not (isinstance(report, dict)
            and isinstance(report.get("erc_status"), str)
            and isinstance(report.get("erc_findings"), list)
            and all(isinstance(f, dict) and isinstance(f.get("rule"), str)
                    for f in report["erc_findings"])
            and isinstance(report.get("erc_coverage"), dict)
            and {"missing_tie_checked", "skipped"} <= report["erc_coverage"].keys()):
        raise ValueError("missing or malformed erc_status/erc_findings/erc_coverage")
    return report


def grade(outdir, write=None):
    lines = []
    rc = 0
    for name, want_clean in REPORTS:
        path = outdir / f"{name}.json"
        try:
            report = read_report(path)
        except (OSError, ValueError) as err:
            print(f"run_erc: {path.name} is not a `klt erc` envelope ({err}); "
                  "refusing to overwrite committed evidence", file=sys.stderr)
            return 1
        status = report["erc_status"]
        rules = sorted({finding["rule"] for finding in report["erc_findings"]})
        coverage = report["erc_coverage"]
        lines.append(f"{name:24s} erc_status={status} findings={rules} "
                     f"missing_tie_checked={coverage['missing_tie_checked']} skipped={coverage['skipped']}")
        if want_clean and (status != "clean" or rules):
            rc = max(rc, 3)
        elif not want_clean and not rules:
            rc = max(rc, 4)

    if write is not None:
        for name in EVIDENCE:
            filename = f"{name}.json"
            shutil.copyfile(outdir / filename, write / filename)
    print(*lines, sep="\n")
    return rc


def sever(src, outdir):
    import klayout.db as db

    design = Path(__file__).resolve().parents[2] / "design"
    sys.path[:0] = [str(design / "compiler"), str(design)]  # python -I
    from layout_cells import BC_W
    from sky130_pdk import LAYERS, write_gds

    x = 64 * BC_W
    for rail, layers, left, right in (("vss", ("m1", "li"), 0.6, 4.6),
                                      ("vdd", ("m2",), 1.5, 3.7)):
        layout = db.Layout()
        layout.read(str(src))
        top = layout.top_cell()
        top.flatten(True)  # The bitcell instances carry their own rail pads.
        cut = db.Region(db.DBox(x + left, 50.0, x + right, 51.8).to_itype(layout.dbu))
        for layer in layers:
            shapes = top.shapes(layout.layer(*LAYERS[layer]))
            remaining = db.Region(shapes) - cut
            shapes.clear()
            shapes.insert(remaining)
        write_gds(layout, outdir / f"severed_{rail}.gds")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    grader = commands.add_parser("grade")
    grader.add_argument("--write", type=Path, metavar="DEST_DIR")
    grader.add_argument("outdir", type=Path)
    cutter = commands.add_parser("sever")
    cutter.add_argument("src", type=Path)
    cutter.add_argument("outdir", type=Path)
    args = parser.parse_args()
    if args.command == "grade":
        return grade(args.outdir, args.write)
    sever(args.src, args.outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
