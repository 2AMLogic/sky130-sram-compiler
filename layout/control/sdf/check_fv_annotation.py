"""Hold a controller functional-verification request and its report to the reviewed SDF timing.

Usage: python3 -I layout/control/sdf/check_fv_annotation.py request FILE (--sdf NAME | --control)
       python3 -I layout/control/sdf/check_fv_annotation.py report FILE (--sdf NAME | --control)

  request    a materialized `klt functional-verification` request, before klt runs
  report     the full five-test controller report, before publication
  --sdf      the reviewed export an annotated case uses (a check_sdf_exports.py name)
  --control  the zero-delay control: no options.sdf, and environment.sdf null

An annotated case is recorded as that export with delay mode typ, scope dut and
all entries. Two things beyond those fields decide whether the record is true:

  * The delay mode Icarus compiles with. klt passes `-T <options.sdf.corner>`
    and then the request's options.build_args, and Icarus takes the last -T, so
    `-Tmax`, `-T max` or `-vTmax` there moves the simulated delays while the
    report still says typ. Neither the report nor the build log records the
    compile command, so an annotated request may pass no compiler arguments.
  * Which file the report names. klt 0.9.0 reports the absolute path it
    annotated; later releases report {"path", "scope": "repo", "sha256"}
    relative to the repository root. The name is resolved that way and must be
    the export beside this file, not a same-named file elsewhere. A path object
    must also carry that export's SHA-256, because a repository path reads the
    same in every checkout.

Exit 0 when the document matches, 1 with the reason on stderr, 2 on a usage
error. Needs only the standard library. run_functional_sdf.sh and
replay_first_divergence.py apply it to every case.
"""
import argparse
import hashlib
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # -I drops the script directory
from check_sdf_exports import REVIEWED_SHA256

REPO = HERE.parents[2]
EXPECTED = {"corner": "typ", "scope": "dut", "entries": "all"}
BENCH_TESTS = {
    "test_sram_ctrl": {
        "reset_state", "write_read_walk", "random_mix_vs_model",
        "ce_ignored_while_busy", "reset_mid_access",
    },
    "test_first_divergence": {"first_write_vector_acceptance"},
}


def request_problem(request, export, request_dir):
    """Why `request` must not run as this case, or None. `export` is None for the control."""
    options = request.get("options") if isinstance(request, dict) else None
    if not isinstance(options, dict):
        return "the request has no options object"
    if export is None:
        return "the zero-delay control request must omit options.sdf" if "sdf" in options else None
    if options.get("build_args"):
        return (
            f"options.build_args {options['build_args']!r} follows klt's own -T {EXPECTED['corner']}, "
            "so it can change the compiled delay mode without changing the report; "
            "an annotated request must pass no compiler arguments"
        )
    sdf = options.get("sdf")
    if not isinstance(sdf, dict):
        return "options.sdf is missing"
    reviewed = (HERE / export).resolve()
    # klt anchors a relative file at the request's own directory.
    beside = sdf.get("file") == export and pathlib.Path(request_dir).resolve() == HERE
    if not beside and sdf.get("file") != str(reviewed):
        return f"options.sdf.file {sdf.get('file')!r} is not the reviewed export {reviewed}"
    for key, want in EXPECTED.items():
        # klt annotates all entries when the request names none.
        if sdf.get(key, want if key == "entries" else None) != want:
            return f"options.sdf.{key} is {sdf.get(key)!r}, expected {want!r}"
    return None


def reported_file_problem(value, reviewed):
    """Why a report's environment.sdf.file is not the export at `reviewed`, or None."""
    if isinstance(value, str) and os.path.isabs(value):
        named = pathlib.Path(value)
    elif isinstance(value, dict) and value.get("scope") == "repo" and isinstance(value.get("path"), str):
        named = REPO / value["path"]
    else:
        return f"environment.sdf.file {value!r} names no file by absolute path or repository path"
    try:
        same_file = named.resolve() == reviewed
    except (OSError, RuntimeError, ValueError):
        same_file = False
    if not same_file:
        return f"environment.sdf.file names {named}, not the reviewed export {reviewed}"
    if isinstance(value, dict):
        digest = "sha256:" + hashlib.sha256(reviewed.read_bytes()).hexdigest()
        if value.get("sha256") != digest:
            return f"environment.sdf.file sha256 is {value.get('sha256')!r}, but the reviewed export is {digest}"
    return None


def annotation_problem(report, export):
    """Why the reported SDF does not match the case, or None."""
    if not isinstance(report, dict):
        return "the report is not a JSON object"
    environment = report.get("environment")
    if not isinstance(environment, dict) or "sdf" not in environment:
        return "the report must include environment.sdf"
    sdf = environment["sdf"]
    if export is None:
        return None if sdf is None else "the zero-delay control must report environment.sdf null"
    if not isinstance(sdf, dict):
        return "environment.sdf is missing: the run was not annotated"
    if sdf.get("annotated") is not True:
        return f"environment.sdf.annotated is {sdf.get('annotated')!r}, expected True"
    for key, want in EXPECTED.items():
        if sdf.get(key) != want:
            return f"environment.sdf.{key} is {sdf.get(key)!r}, expected {want!r}"
    return reported_file_problem(sdf.get("file"), (HERE / export).resolve())


def report_problem(report, export, bench="test_sram_ctrl"):
    """Require matching annotation and one executed result per expected test."""
    problem = annotation_problem(report, export)
    if problem:
        return problem
    if report.get("testbench") != bench:
        return f"expected testbench {bench}, got {report.get('testbench')!r}"
    tests = report.get("tests")
    if not isinstance(tests, list):
        return f"{bench}: the report must include a tests array"

    remaining = BENCH_TESTS[bench].copy()
    failed = 0
    for test in tests:
        name = test.get("name") if isinstance(test, dict) else None
        if not isinstance(name, str) or name not in remaining:
            return f"{bench}: unexpected or duplicate test {name!r}"
        status = test.get("status")
        if status not in ("passed", "failed"):
            return f"{bench}.{name}: expected an executed test result, got {status!r}"
        remaining.remove(name)
        failed += status == "failed"
    if remaining:
        return f"{bench}: missing tests: {', '.join(sorted(remaining))}"

    expected_counts = {
        "test_count": len(tests), "passed_count": len(tests) - failed,
        "failed_count": failed, "skipped_count": 0,
    }
    for field, count in expected_counts.items():
        actual = report.get(field)
        if type(actual) is not int or actual != count:
            return f"{bench}: {field} is {actual!r}, expected {count} from the test results"
    verdict = "fail" if failed else "pass"
    if report.get("status") != verdict:
        return f"{bench}: status is {report.get('status')!r}, expected {verdict!r} from the test results"
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="check_fv_annotation.py",
        description="Hold a controller functional-verification request or report "
        "to the reviewed SDF timing.",
    )
    parser.add_argument("kind", choices=("request", "report"))
    parser.add_argument("file", metavar="FILE")
    case = parser.add_mutually_exclusive_group(required=True)
    case.add_argument("--sdf", metavar="NAME", choices=sorted(REVIEWED_SHA256))
    case.add_argument("--control", action="store_true")
    args = parser.parse_args(argv)
    path = pathlib.Path(args.file)
    try:
        document = json.loads(path.read_text())
        if args.kind == "request":
            problem = request_problem(document, args.sdf, path.parent)
        else:
            problem = report_problem(document, args.sdf)
    except (OSError, ValueError) as error:
        problem = str(error)
    if problem:
        print(f"check_fv_annotation.py: {path}: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
