"""Derive the controller SDF functional-verification requests from one base request.

Usage: python3 -I layout/control/sdf/make_fv_request.py CASE [--pdk-dir DIR] [--out FILE]

  CASE        fv-sdf-tt | fv-sdf-ss | fv-zero-delay-tt
  --pdk-dir   sky130 variant dir substituted for @SKY130_VARIANT_DIR@; required
              whenever a file is written, so no materialized request keeps the
              placeholder (klt functional-verification has no --pdk flag)
  --out       request file to write. Default .fv-CASE.request.json beside the
              base (gitignored). Directory symlinks to the base keep relative
              inputs. If the output name or its target is elsewhere, inputs
              are absolute. Pass the printed, resolved filename to klt so it
              resolves ../ paths from the correct directory. `-` prints the
              template-relative JSON to stdout.

fv.request.json.in is the whole request minus `options.sdf`: the routed netlist,
the sky130_fd_sc_hd models, the cocotb bench and the SRAM geometry and seeds
every case must share, so a shared setting is edited once. A case adds the one
`options.sdf` block named in CASES; the zero-delay control adds nothing and
carries no `options.sdf` key at all. test_make_fv_request.py holds the derived
requests to the three per-case templates this replaces (base revision
f9ccf5b4e255).

Exit 0 clean, 1 when the base request cannot be used, 2 on a usage error.
Needs only the standard library. run_functional_sdf.sh calls this per case.
"""

import argparse
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
BASE_NAME = "fv.request.json.in"
BASE = HERE / BASE_NAME
PDK_TOKEN = "@SKY130_VARIANT_DIR@"

CASES = {
    "fv-sdf-tt": {
        "file": "sram_ctrl.tt_025C_1v80.sdf",
        "corner": "typ",
        "scope": "dut",
    },
    "fv-sdf-ss": {
        "file": "sram_ctrl.ss_n40C_1v28.sdf",
        "corner": "typ",
        "scope": "dut",
    },
    "fv-zero-delay-tt": None,
}


def substitute(node, pdk_dir):
    if isinstance(node, dict):
        return {key: substitute(value, pdk_dir) for key, value in node.items()}
    if isinstance(node, list):
        return [substitute(value, pdk_dir) for value in node]
    if isinstance(node, str):
        return node.replace(PDK_TOKEN, pdk_dir)
    return node


def load_base(base=BASE, pdk_dir=None):
    """The base request, parsed, with the PDK path substituted when given."""
    base = pathlib.Path(base)
    request = json.loads(base.read_text())
    if "sdf" in request.get("options", {}):
        raise ValueError(
            f"{base.name}: the base request must not carry options.sdf"
            " -- it is the zero-delay control; annotate a case in CASES"
        )
    return substitute(request, pdk_dir) if pdk_dir else request


def build_request(case, pdk_dir=None, base=BASE):
    """The `klt functional-verification` request for `case`."""
    if case not in CASES:
        raise KeyError(f"unknown case {case!r}; expected one of {', '.join(CASES)}")
    request = load_base(base, pdk_dir)
    if CASES[case] is not None:
        request.setdefault("options", {})["sdf"] = dict(CASES[case])
    return request


def render(request):
    return json.dumps(request, indent=2) + "\n"


def anchor_inputs(request):
    """Keep inputs bound to the template when writing a request elsewhere."""

    def absolute(path):
        return str((HERE / path).resolve())

    request["sources"] = [absolute(path) for path in request["sources"]]
    bench = request["testbench"]
    bench["search_path"] = absolute(bench["search_path"])
    if "sdf" in request["options"]:
        sdf = request["options"]["sdf"]
        sdf["file"] = absolute(sdf["file"])


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="make_fv_request.py",
        description="Derive a controller SDF functional-verification request "
        "from fv.request.json.in.",
    )
    parser.add_argument("case", metavar="CASE", choices=list(CASES))
    parser.add_argument(
        "--pdk-dir", metavar="DIR", help="sky130 variant dir for @SKY130_VARIANT_DIR@"
    )
    parser.add_argument(
        "--out",
        metavar="FILE",
        help="request file to write (default .fv-CASE.request.json beside the base). "
        "Inputs are absolute if the name or target is elsewhere. "
        "Pass the printed, resolved filename to klt. Use - for stdout.",
    )
    args = parser.parse_args(argv)
    out = (
        args.out
        if args.out is not None
        else str(HERE / f".fv-{args.case}.request.json")
    )
    if args.pdk_dir is not None and not args.pdk_dir:
        parser.error("--pdk-dir must be a non-empty directory")
    if out != "-" and args.pdk_dir is None:
        parser.error(
            f"writing {out} needs --pdk-dir: the request must not keep {PDK_TOKEN}"
        )
    try:
        pdk_dir = args.pdk_dir
        if out != "-" and pdk_dir:
            pdk_dir = str(pathlib.Path(pdk_dir).absolute())
        request = build_request(args.case, pdk_dir)
    except (OSError, ValueError) as error:
        print(f"make_fv_request.py: {error}", file=sys.stderr)
        return 1
    if out == "-":
        sys.stdout.write(render(request))
    else:
        path = pathlib.Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        resolved = path.resolve()
        # A consumer can open a file symlink by either name and use that
        # name's directory as the base for relative inputs.
        if path.parent.resolve() != HERE or resolved.parent != HERE:
            anchor_inputs(request)
        path.write_text(render(request))
        print(f"make_fv_request.py: {args.case} -> {resolved}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
