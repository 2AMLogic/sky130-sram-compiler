#!/usr/bin/env python3
"""PDK-free regression tests for the full SDF runner and first-divergence replay.

Verifies that neither missing annotation nor mismatched SDF file, delay mode,
or scope can produce a passing record or overwrite historical evidence, that a
report naming a same-named SDF elsewhere and a request whose compiler arguments
can override the delay mode are both refused, and that the generated requests
and committed SDF files stay aligned. Reports must also account for every
expected test and explicitly identify zero-delay timing.

Usage: python3 -I layout/control/sdf/test_functional_sdf_gate.py
"""
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[3]
SDF_DIR = REPO / "layout/control/sdf"
sys.path.insert(0, str(SDF_DIR))  # -I drops the script directory
import check_fv_annotation as gate
import make_fv_request as fv
import replay_first_divergence as replay

SDF_FILES = (
    "sram_ctrl.tt_025C_1v80.sdf",
    "sram_ctrl.ss_n40C_1v28.sdf",
)

INTERCONNECT_ONLY_CELL = """ (CELL
  (CELLTYPE "sram_ctrl")
  (INSTANCE)
  (DELAY (ABSOLUTE (INTERCONNECT clk clkbuf_0_clk.A (0.000:0.000:0.000))))
 )
)
"""

EVIDENCE_FILES = (
    "item7-digital.json",
    "item7-digital-ss-n40C-1v28.json",
    "item7-digital-unannotated.json",
)

STUB_ENV = """#!/usr/bin/env bash
export PDK=sky130A
export PDK_ROOT=/stub/pdk
export SKY130_VARIANT_DIR=/stub/pdk/sky130A
"""

STUB_IVERILOG = """#!/usr/bin/env sh
exit 0
"""

STUB_KLT = r"""#!/usr/bin/env python3
import hashlib
import json
import os
import pathlib
import sys

req_path = pathlib.Path(sys.argv[2])
req_name = req_path.name
log_path = os.environ.get("KLT_STUB_LOG")
if log_path:
    with open(log_path, "a") as fh:
        fh.write(req_name + "\n")

# A test can substitute the exact report returned for one request.
override = req_path.with_name(req_name + ".report")
if override.exists():
    report = json.loads(override.read_text())
    print(json.dumps(report))
    sys.exit(3 if report["status"] == "fail" else 0)

mode = os.environ.get("KLT_STUB_MODE", "valid")
file_shape = os.environ.get("KLT_STUB_FILE_SHAPE", "str")
REPO = pathlib.Path(__file__).resolve().parents[1] / "repo"
SDF_DIR = REPO / "layout/control/sdf"
OTHER_DIR = REPO / "previous-run"
TT = "sram_ctrl.tt_025C_1v80.sdf"
SS = "sram_ctrl.ss_n40C_1v28.sdf"


def digest(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def sdf_file_field(name, directory=SDF_DIR, shape=None):
    # klt 0.9.0 reports the absolute path, later releases a hashed repository path.
    path = directory / name
    if (shape or file_shape) == "obj":
        return {"path": path.relative_to(REPO).as_posix(), "scope": "repo", "sha256": digest(path)}
    return str(path)


# Passing slow-corner reports whose file is not the reviewed export.
MISNAMED_FILES = {
    "other_directory": lambda: sdf_file_field(SS, OTHER_DIR),
    "relative_string": lambda: f"layout/control/sdf/{SS}",
    "external_object": lambda: {"path": None, "scope": "external", "sha256": digest(SDF_DIR / SS)},
    "wrong_digest": lambda: {**sdf_file_field(SS, shape="obj"), "sha256": digest(SDF_DIR / TT)},
    "missing_digest": lambda: {"path": f"layout/control/sdf/{SS}", "scope": "repo"},
}


def make_report(status, passed, failed, sdf):
    if sdf is not None:
        sdf.setdefault("entries", "all")
    return {
        "schema_version": 2,
        "engine": "icarus",
        "hdl_toplevel": "tb_top",
        "testbench": "test_sram_ctrl",
        "status": status,
        "test_count": passed + failed,
        "passed_count": passed,
        "failed_count": failed,
        "skipped_count": 0,
        "tests": [
            {"name": name, "status": "passed" if index < passed else "failed"}
            for index, name in enumerate(
                ["reset_state", "write_read_walk", "random_mix_vs_model",
                 "ce_ignored_while_busy", "reset_mid_access"][:passed + failed]
            )
        ],
        "environment": {"engine": "icarus", "sdf": sdf},
    }


if req_name == ".fv-fv-sdf-tt.request.json":
    sdf = {
        "file": sdf_file_field("sram_ctrl.tt_025C_1v80.sdf"),
        "corner": "typ",
        "scope": "dut",
        "annotated": True,
    }
    print(json.dumps(make_report("pass", 5, 0, sdf)))
    sys.exit(0)

if req_name == ".fv-fv-sdf-ss.request.json":
    if mode in MISNAMED_FILES:
        sdf = {"file": MISNAMED_FILES[mode](), "corner": "typ", "scope": "dut", "annotated": True}
        print(json.dumps(make_report("pass", 5, 0, sdf)))
        sys.exit(0)
    if mode == "preflight_error":
        print('{"error": {"message": "SDF file not found"}}', file=sys.stderr)
        sys.exit(1)
    if mode == "missing_sdf_null":
        print(json.dumps(make_report("pass", 5, 0, None)))
        sys.exit(0)
    if mode == "annotated_false":
        sdf = {
            "file": sdf_file_field("sram_ctrl.ss_n40C_1v28.sdf"),
            "corner": "typ",
            "scope": "dut",
            "annotated": False,
        }
        print(json.dumps(make_report("pass", 5, 0, sdf)))
        sys.exit(0)
    if mode == "mismatched_sdf_file":
        sdf = {
            "file": sdf_file_field("sram_ctrl.tt_025C_1v80.sdf"),
            "corner": "typ",
            "scope": "dut",
            "annotated": True,
        }
        print(json.dumps(make_report("pass", 5, 0, sdf)))
        sys.exit(0)
    if mode == "mismatched_delay_corner":
        sdf = {
            "file": sdf_file_field("sram_ctrl.ss_n40C_1v28.sdf"),
            "corner": "min",
            "scope": "dut",
            "annotated": True,
        }
        print(json.dumps(make_report("pass", 5, 0, sdf)))
        sys.exit(0)
    if mode == "mismatched_scope":
        sdf = {
            "file": sdf_file_field("sram_ctrl.ss_n40C_1v28.sdf"),
            "corner": "typ",
            "scope": "wrong_scope",
            "annotated": True,
        }
        print(json.dumps(make_report("pass", 5, 0, sdf)))
        sys.exit(0)
    sdf = {
        "file": sdf_file_field("sram_ctrl.ss_n40C_1v28.sdf"),
        "corner": "typ",
        "scope": "dut",
        "annotated": True,
    }
    if mode in ("interconnect_only", "unreported_entries"):
        report = make_report("pass", 5, 0, sdf)
        if mode == "interconnect_only":
            sdf["entries"] = "interconnect"
        else:
            del sdf["entries"]
        print(json.dumps(report))
        sys.exit(0)
    print(json.dumps(make_report("fail", 1, 4, sdf)))
    sys.exit(3)

if req_name == ".fv-fv-zero-delay-tt.request.json":
    if mode == "control_has_sdf":
        sdf = {
            "file": sdf_file_field("sram_ctrl.tt_025C_1v80.sdf"),
            "corner": "typ",
            "scope": "dut",
            "annotated": True,
        }
        print(json.dumps(make_report("pass", 5, 0, sdf)))
        sys.exit(0)
    print(json.dumps(make_report("pass", 5, 0, None)))
    sys.exit(0)

if req_name == "ss_n40C_1v28.request.json":
    # The reduced replay's slow-corner run, up to its first-divergence failure.
    directory = OTHER_DIR if mode == "other_directory" else SDF_DIR
    sdf = {"file": sdf_file_field(SS, directory), "corner": "typ", "scope": "dut", "annotated": True}
    report = make_report("fail", 0, 1, sdf)
    report["testbench"] = "test_first_divergence"
    report["tests"] = [{"name": "first_write_vector_acceptance", "status": "failed",
                        "sim_time_ns": 31.0, "error_message": "AssertionError: ready must drop on acceptance"}]
    print(json.dumps(report))
    sys.exit(3)

print(f"unexpected request {req_name}", file=sys.stderr)
sys.exit(99)
"""


class FunctionalSdfGateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.repo = self.root / "repo"
        self.sdf_dir = self.repo / "layout/control/sdf"
        self.ev_dir = self.repo / "evidence"
        self.bin_dir = self.root / "bin"
        self.sdf_dir.mkdir(parents=True)
        self.ev_dir.mkdir(parents=True)
        (self.repo / "sim").mkdir(parents=True)
        self.bin_dir.mkdir(parents=True)

        for name in (
            fv.BASE_NAME, "make_fv_request.py", *SDF_FILES,
            "run_functional_sdf.sh", "replay_first_divergence.py", "check_sdf_exports.py",
            "check_fv_annotation.py",
        ):
            shutil.copy2(SDF_DIR / name, self.sdf_dir / name)

        (self.repo / "sim/env.sh").write_text(STUB_ENV)
        for name, body in (("klt", STUB_KLT), ("iverilog", STUB_IVERILOG)):
            p = self.bin_dir / name
            p.write_text(body)
            p.chmod(0o755)

        self.sentinels = {}
        for name in EVIDENCE_FILES:
            content = json.dumps({"sentinel": name}) + "\n"
            (self.ev_dir / name).write_text(content)
            self.sentinels[name] = content

        self.klt_log = self.root / "klt.log"

    def run_script(self, mode="valid", file_shape="str", extra_args=(), *, cwd=None):
        env = os.environ.copy()
        env["PATH"] = f"{self.bin_dir}:{env.get('PATH', '')}"
        env["KLT_STUB_MODE"] = mode
        env["KLT_STUB_FILE_SHAPE"] = file_shape
        env["KLT_STUB_LOG"] = str(self.klt_log)
        return subprocess.run(
            [self.sdf_dir / "run_functional_sdf.sh", *extra_args],
            cwd=self.repo if cwd is None else cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def run_replay(self, mode="valid", file_shape="str"):
        env = {
            **os.environ,
            "SKY130_VARIANT_DIR": "/stub/pdk/sky130A",
            "KLT_STUB_MODE": mode,
            "KLT_STUB_FILE_SHAPE": file_shape,
            "KLT_STUB_LOG": str(self.klt_log),
        }
        return subprocess.run(
            [sys.executable, "-I", str(self.sdf_dir / "replay_first_divergence.py"),
             "--out-dir", str(self.root / "replay-out"), "--klt", str(self.bin_dir / "klt")],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def klt_requests(self):
        return self.klt_log.read_text().splitlines() if self.klt_log.exists() else []

    def assert_sentinels_intact(self):
        for report, sentinel in self.sentinels.items():
            self.assertEqual((self.ev_dir / report).read_text(), sentinel)

    def assert_ss_sentinel_intact(self):
        self.assertEqual(
            (self.ev_dir / "item7-digital-ss-n40C-1v28.json").read_text(),
            self.sentinels["item7-digital-ss-n40C-1v28.json"],
        )

    def assert_expected_reports(self, directory):
        tt = json.loads((directory / "item7-digital.json").read_text())
        ss = json.loads((directory / "item7-digital-ss-n40C-1v28.json").read_text())
        zd = json.loads((directory / "item7-digital-unannotated.json").read_text())
        self.assertEqual(tt["status"], "pass")
        self.assertEqual(ss["status"], "fail")
        self.assertEqual(zd["status"], "pass")
        self.assertIsNone(zd["environment"]["sdf"])

    def test_valid_annotated_and_control_accepted_str(self):
        res = self.run_script("valid", "str")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_expected_reports(self.ev_dir)

    def test_incomplete_full_bench_preserves_previous_slow_report(self):
        report = json.loads((REPO / "evidence/item7-digital.json").read_text())
        report["environment"]["sdf"]["file"] = str(self.sdf_dir / SDF_FILES[1])
        reset, write, *others = report["tests"]
        faults = {
            "reset only": {"tests": [reset], "test_count": 1, "passed_count": 1},
            "skipped": {"tests": [reset, {**write, "status": "skipped"}, *others],
                        "skipped_count": 1, "passed_count": 4},
            "duplicate": {"tests": [reset, reset, *others]},
            "wrong test": {"tests": [reset, {**write, "name": "other_test"}, *others]},
            "wrong bench": {"testbench": "test_first_divergence"},
            "wrong count": {"passed_count": 4},
            "wrong verdict": {"tests": [reset, {**write, "status": "failed"}, *others],
                              "failed_count": 1, "passed_count": 4},
        }
        override = self.sdf_dir / ".fv-fv-sdf-ss.request.json.report"
        for fault, changes in faults.items():
            with self.subTest(fault=fault):
                override.write_text(json.dumps({**report, **changes}))
                res = self.run_script()
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertIn("test_sram_ctrl", res.stderr)
                self.assert_ss_sentinel_intact()

    def test_zero_delay_requires_explicit_null_and_preserves_previous_report(self):
        name = "item7-digital-unannotated.json"
        report = json.loads((REPO / "evidence/item7-digital.json").read_text())
        del report["environment"]
        for fields in ({}, {"environment": {"engine": "icarus"}}, {"environment": None}, {"environment": []}):
            with self.subTest(fields=fields):
                (self.sdf_dir / ".fv-fv-zero-delay-tt.request.json.report").write_text(json.dumps({**report, **fields}))
                res = self.run_script()
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertIn("environment", res.stderr)
                self.assertEqual((self.ev_dir / name).read_text(), self.sentinels[name])

    def test_replay_and_trace_check_the_control_report(self):
        out = self.root / "replay-out"
        requests = out / "requests"
        requests.mkdir(parents=True)
        report = {"status": "pass", "testbench": "test_first_divergence",
                  "test_count": 1, "passed_count": 1, "failed_count": 0, "skipped_count": 0,
                  "tests": [{"name": "first_write_vector_acceptance", "status": "passed"}],
                  "environment": {"sdf": None}}
        replay_file = requests / "unannotated.request.json.report"
        trace_file = requests / "trace-unannotated.request.json.report"
        samples = {key: {} for key in ("t31", "t41", "t61", "t71")}
        (out / "trace-unannotated.json").write_text(json.dumps({"events": [], "samples": samples}))
        for target, label in ((replay_file, "replays"), (trace_file, "traces")):
            for changes in ({"environment": {}}, {"tests": []}):
                with self.subTest(target=target.name, changes=changes):
                    replay_file.write_text(json.dumps(report))
                    trace_file.write_text(json.dumps(report))
                    target.write_text(json.dumps({**report, **changes}))
                    res = self.run_replay()
                    self.assertIn("unannotated: report rejected", res.stderr)
                    summary = json.loads((out / "summary.json").read_text())
                    self.assertNotIn("unannotated", summary[label])
                    self.assertEqual("unannotated" in summary["replays"], target == trace_file)

    def test_valid_annotated_and_control_accepted_obj(self):
        res = self.run_script("valid", "obj")
        self.assertEqual(res.returncode, 0, res.stderr)
        ss = json.loads((self.ev_dir / "item7-digital-ss-n40C-1v28.json").read_text())
        self.assertEqual(ss["status"], "fail")

    def test_missing_annotation_null_rejected(self):
        res = self.run_script("missing_sdf_null")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()

    def test_missing_annotation_false_rejected(self):
        res = self.run_script("annotated_false")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()

    def test_mismatched_sdf_corner_file_rejected_str(self):
        res = self.run_script("mismatched_sdf_file", "str")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()

    def test_mismatched_sdf_corner_file_rejected_obj(self):
        res = self.run_script("mismatched_sdf_file", "obj")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()

    def test_mismatched_delay_corner_rejected(self):
        res = self.run_script("mismatched_delay_corner")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()

    def test_mismatched_scope_rejected(self):
        res = self.run_script("mismatched_scope")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()

    def test_incomplete_report_entries_preserve_output(self):
        for mode in ("interconnect_only", "unreported_entries"):
            with self.subTest(mode=mode):
                res = self.run_script(mode)
                self.assertNotEqual(res.returncode, 0)
                self.assert_ss_sentinel_intact()

    def override_generated_sdf(self, case, sdf):
        """Run the generator with one faulty case in the scratch checkout."""
        shutil.copy2(SDF_DIR / "make_fv_request.py", self.sdf_dir / "fixture_generator.py")
        (self.sdf_dir / "make_fv_request.py").write_text(
            "import runpy\n"
            "from pathlib import Path\n"
            "generator = runpy.run_path(str(Path(__file__).with_name('fixture_generator.py')))\n"
            f"generator['CASES'][{case!r}] = {sdf!r}\n"
            "raise SystemExit(generator['main']())\n"
        )

    def test_request_entries_checked_before_klt(self):
        for entries in ("interconnect", None, False, "all"):
            with self.subTest(entries=entries):
                self.override_generated_sdf("fv-sdf-ss", {**fv.CASES["fv-sdf-ss"], "entries": entries})
                res = self.run_script()
                invoked = self.klt_log.read_text().splitlines()
                if entries == "all":
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertIn(".fv-fv-sdf-ss.request.json", invoked)
                else:
                    self.assertNotEqual(res.returncode, 0)
                    self.assertNotIn(".fv-fv-sdf-ss.request.json", invoked)
                    self.assert_ss_sentinel_intact()

    def test_mismatched_generated_sdf_rejected_before_klt(self):
        for field, value in (("file", fv.CASES["fv-sdf-tt"]["file"]), ("corner", "min"), ("scope", "wrong_scope")):
            with self.subTest(field=field):
                self.override_generated_sdf("fv-sdf-ss", {**fv.CASES["fv-sdf-ss"], field: value})
                res = self.run_script()
                self.assertEqual(res.returncode, 1)
                self.assertIn("fv-sdf-ss: expected sram_ctrl.ss_n40C_1v28.sdf", res.stderr)
                self.assert_ss_sentinel_intact()
                self.assertNotIn(".fv-fv-sdf-ss.request.json", self.klt_log.read_text().splitlines())

    def test_missing_generated_sdf_rejected_before_klt(self):
        self.override_generated_sdf("fv-sdf-ss", None)
        res = self.run_script("valid")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()
        invoked = self.klt_log.read_text().splitlines() if self.klt_log.exists() else []
        self.assertNotIn(".fv-fv-sdf-ss.request.json", invoked)

    def test_preflight_error_rejected(self):
        res = self.run_script("preflight_error")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()

    def test_control_with_sdf_rejected(self):
        res = self.run_script("control_has_sdf")
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(
            (self.ev_dir / "item7-digital-unannotated.json").read_text(),
            self.sentinels["item7-digital-unannotated.json"],
        )

    def test_generated_control_with_sdf_rejected_before_klt(self):
        self.override_generated_sdf("fv-zero-delay-tt", fv.CASES["fv-sdf-tt"])
        res = self.run_script("valid")
        self.assertNotEqual(res.returncode, 0)
        invoked = self.klt_log.read_text().splitlines() if self.klt_log.exists() else []
        self.assertNotIn(".fv-fv-zero-delay-tt.request.json", invoked)

    def test_out_dir_preserves_historical_evidence(self):
        alt = self.root / "rerun-out"
        res = self.run_script("valid", "str", extra_args=("--out-dir", str(alt)))
        self.assertEqual(res.returncode, 0, res.stderr)
        for name in EVIDENCE_FILES:
            self.assertEqual((self.ev_dir / name).read_text(), self.sentinels[name])
            self.assertTrue((alt / name).is_file())

    def test_report_destinations_from_outside_checkout(self):
        res = self.run_script(extra_args=("--out-dir", "evidence"), cwd=self.root)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_sentinels_intact()
        self.assert_expected_reports(self.root / "evidence")

        res = self.run_script(cwd=self.root)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assert_expected_reports(self.ev_dir)

    def test_missing_sdf_file_on_disk_rejected_before_klt(self):
        (self.sdf_dir / "sram_ctrl.ss_n40C_1v28.sdf").unlink()
        res = self.run_script("valid")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()
        invoked = self.klt_log.read_text().splitlines() if self.klt_log.exists() else []
        self.assertNotIn(".fv-fv-sdf-ss.request.json", invoked)

    def test_sdf_without_cell_arcs_rejected_by_runner_and_replay(self):
        for name in SDF_FILES:
            with self.subTest(sdf=name):
                path = self.sdf_dir / name
                export = path.read_text()
                header, _ = export.split(" (CELL\n", 1)
                path.write_text(header + INTERCONNECT_ONLY_CELL)
                self.addCleanup(path.write_text, export)

                result = self.run_script()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(f"{name}: SDF content does not match the reviewed export", result.stderr)
                self.assertFalse(self.klt_log.exists())
                for report, sentinel in self.sentinels.items():
                    self.assertEqual((self.ev_dir / report).read_bytes(), sentinel.encode())

                result = self.run_replay()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(f"{name}: SDF content does not match the reviewed export", result.stderr)
                self.assertFalse(self.klt_log.exists())
                self.assertFalse((self.root / "replay-out").exists())
                path.write_text(export)

    def test_regenerated_sdf_date_is_accepted(self):
        for name in SDF_FILES:
            path = self.sdf_dir / name
            export, replaced = re.subn(r'^ \(DATE "[^"]*"\)$', ' (DATE "Fri Dec 11 12:00:00 2026")',
                                       path.read_text(), flags=re.MULTILINE)
            self.assertEqual(replaced, 1)
            path.write_text(export)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)

    def copy_typical_export_to_another_directory(self):
        """The typical export under the slow corner's name, outside the reviewed directory."""
        other = self.repo / "previous-run"
        other.mkdir()
        shutil.copy2(self.sdf_dir / SDF_FILES[0], other / SDF_FILES[1])

    def test_report_naming_another_directory_rejected(self):
        self.copy_typical_export_to_another_directory()
        for shape in ("str", "obj"):
            with self.subTest(shape=shape):
                res = self.run_script("other_directory", shape)
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertIn(f"previous-run/{SDF_FILES[1]}, not the reviewed export", res.stderr)
                self.assert_ss_sentinel_intact()

    def test_report_file_that_cannot_be_the_export_rejected(self):
        for mode, reason in (
            ("relative_string", "names no file by absolute path or repository path"),
            ("external_object", "names no file by absolute path or repository path"),
            ("wrong_digest", "but the reviewed export is sha256:"),
            ("missing_digest", "but the reviewed export is sha256:"),
        ):
            with self.subTest(mode=mode):
                res = self.run_script(mode)
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertIn(reason, res.stderr)
                self.assert_ss_sentinel_intact()

    def test_replay_rejects_report_naming_another_directory(self):
        self.copy_typical_export_to_another_directory()
        for shape in ("str", "obj"):
            # The stub stops after the slow-corner replay, so both modes exit 1;
            # only an accepted report goes on to the trace run.
            for mode, rejected in (("valid", False), ("other_directory", True)):
                with self.subTest(shape=shape, mode=mode):
                    self.klt_log.unlink(missing_ok=True)
                    res = self.run_replay(mode, shape)
                    self.assertEqual(res.returncode, 1, res.stdout)
                    self.assertIn("ss_n40C_1v28.request.json", self.klt_requests())
                    self.assertEqual("ss_n40C_1v28: report rejected" in res.stderr, rejected)
                    self.assertEqual("trace-ss_n40C_1v28.request.json" in self.klt_requests(), not rejected)

    def add_compiler_arguments(self, build_args):
        """Add options.build_args to the scratch checkout's base request."""
        base = self.sdf_dir / fv.BASE_NAME
        request = json.loads(base.read_text())
        request["options"]["build_args"] = build_args
        base.write_text(json.dumps(request, indent=2) + "\n")

    def test_compiler_arguments_rejected_before_klt_by_runner_and_replay(self):
        # klt appends build_args after its own -T typ, so the first three would
        # simulate the max delays under a report that still says typ. The check
        # refuses every compiler argument rather than parse Icarus's options.
        for build_args in (["-Tmax"], ["-T", "max"], ["-vTmax"], ["-Ttyp"], ["-g2012"]):
            with self.subTest(build_args=build_args):
                self.klt_log.unlink(missing_ok=True)
                self.add_compiler_arguments(build_args)
                res = self.run_script()
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertIn("an annotated request must pass no compiler arguments", res.stderr)
                self.assertEqual(self.klt_requests(), [])
                self.assert_sentinels_intact()

                res = self.run_replay()
                self.assertEqual(res.returncode, 1, res.stdout)
                for label, case in (("ss_n40C_1v28", "fv-sdf-ss"), ("tt_025C_1v80", "fv-sdf-tt")):
                    self.assertIn(f"{label}: {case} request rejected before klt ran: options.build_args", res.stderr)
                    self.assertNotIn(f"{label}.request.json", self.klt_requests())
                    self.assertNotIn(f"trace-{label}.request.json", self.klt_requests())

    def test_empty_compiler_arguments_accepted(self):
        self.add_compiler_arguments([])
        res = self.run_script()
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_empty_out_dir_rejected(self):
        res = self.run_script("valid", extra_args=("--out-dir", ""))
        self.assertEqual(res.returncode, 2)
        self.assert_ss_sentinel_intact()


class AnnotationCheckTest(unittest.TestCase):
    """check_fv_annotation.py, the check both entry points apply to every case."""

    NAME = "sram_ctrl.ss_n40C_1v28.sdf"
    EXPORT = SDF_DIR / NAME

    def request_problem(self, request_dir=REPO, **changes):
        sdf = {"file": str(self.EXPORT), "scope": "dut", "corner": "typ"}
        options = {"sdf": {**sdf, **changes.pop("sdf", {})}, **changes}
        return gate.request_problem({"options": options}, self.NAME, request_dir)

    def report_problem(self, **changes):
        sdf = {"file": str(self.EXPORT), "scope": "dut", "corner": "typ", "entries": "all", "annotated": True}
        return gate.annotation_problem({"environment": {"sdf": {**sdf, **changes}}}, self.NAME)

    def assert_problem(self, text, problem):
        self.assertIsNotNone(problem, f"accepted; expected a problem naming {text!r}")
        self.assertIn(text, problem)

    def test_entries_default_only_on_requests(self):
        self.assertIsNone(self.request_problem())
        report = {"environment": {"sdf": {"file": str(self.EXPORT), "scope": "dut", "corner": "typ", "annotated": True}}}
        self.assert_problem("environment.sdf.entries", gate.annotation_problem(report, self.NAME))
        for entries in ("all", "interconnect", None):
            with self.subTest(entries=entries):
                self.assertEqual(self.request_problem(sdf={"entries": entries}) is None, entries == "all")
                self.assertEqual(self.report_problem(entries=entries) is None, entries == "all")

    def test_request_cannot_use_a_different_path_with_the_same_basename(self):
        self.assert_problem("is not the reviewed export", self.request_problem(sdf={"file": f"/another/export/{self.NAME}"}))
        # klt anchors a bare name at the request's directory, so it is the
        # reviewed export only for a request written beside it.
        self.assertIsNone(self.request_problem(SDF_DIR, sdf={"file": self.NAME}))
        self.assert_problem("is not the reviewed export", self.request_problem(REPO, sdf={"file": self.NAME}))

    def test_annotated_request_passes_no_compiler_arguments(self):
        for build_args in (["-Tmax"], ["-T", "max"], ["-vTmax"], ["-Tmin"], ["-Ttyp"], ["-g2012"], "-Tmax"):
            with self.subTest(build_args=build_args):
                self.assert_problem("options.build_args", self.request_problem(build_args=build_args))
        for build_args in ([], None):
            with self.subTest(build_args=build_args):
                self.assertIsNone(self.request_problem(build_args=build_args))

    def test_report_file_is_resolved_by_its_format(self):
        digest = "sha256:" + hashlib.sha256(self.EXPORT.read_bytes()).hexdigest()
        other = "sha256:" + hashlib.sha256((SDF_DIR / "sram_ctrl.tt_025C_1v80.sdf").read_bytes()).hexdigest()
        here = "layout/control/sdf"
        accepted = (
            str(self.EXPORT),
            str(SDF_DIR / ".." / "sdf" / self.NAME),
            {"path": f"{here}/{self.NAME}", "scope": "repo", "sha256": digest},
        )
        rejected = (
            f"/another/export/{self.NAME}",
            str(REPO / "previous-run" / self.NAME),
            f"{here}/{self.NAME}",
            self.NAME,
            {"path": f"previous-run/{self.NAME}", "scope": "repo", "sha256": digest},
            {"path": f"{here}/{self.NAME}", "scope": "repo", "sha256": other},
            {"path": f"{here}/{self.NAME}", "scope": "repo", "sha256": None},
            {"path": f"{here}/{self.NAME}", "scope": "repo"},
            {"path": f"{here}/{self.NAME}", "scope": "external", "sha256": digest},
            {"path": None, "scope": "external", "sha256": digest},
            {"path": "\0", "scope": "repo", "sha256": digest},
            None,
        )
        for file in accepted:
            with self.subTest(accepted=file):
                self.assertIsNone(self.report_problem(file=file))
        for file in rejected:
            with self.subTest(rejected=file):
                self.assert_problem("environment.sdf.file", self.report_problem(file=file))

    def test_control_is_unannotated(self):
        self.assertIsNone(gate.request_problem({"options": {}}, None, SDF_DIR))
        self.assertIsNone(gate.annotation_problem({"environment": {"sdf": None}}, None))
        sdf = {"file": str(self.EXPORT), "scope": "dut", "corner": "typ"}
        self.assert_problem("must omit options.sdf", gate.request_problem({"options": {"sdf": sdf}}, None, SDF_DIR))
        self.assert_problem("environment.sdf null", gate.annotation_problem({"environment": {"sdf": sdf}}, None))


class ReplayGateTest(unittest.TestCase):
    def test_control_requires_its_own_diagnostic_and_no_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = pathlib.Path(tmp) / "control"
            out_dir.mkdir()
            log = out_dir / "build_icarus.log"
            log.write_text("error: Unable to bind wire/reg/memory `dut.wrong_scope' in `klt_sdf_annotate'\n")
            diagnostics = {
                "missing_sdf_file": f"SDF file not found: {out_dir.parent / 'nonexistent.sdf'}",
                "wrong_scope": "icarus build/elaboration failed: Command failed with return code: 2",
                "wrong_celltype": "SDF ERROR: Module in dut is not a other_block; it is a sram_ctrl.",
            }
            for name, diagnostic in diagnostics.items():
                stderr = json.dumps({"error": {"message": diagnostic}})
                with self.subTest(name=name):
                    self.assertTrue(replay.check_rejection(name, 1, None, stderr, out_dir)[0])
                    for rc, status in ((3, "fail"), (0, "pass"), (1, "fail")):
                        report = {"status": status, "test_count": 1}
                        self.assertFalse(replay.check_rejection(name, rc, report, stderr, out_dir)[0])
                    for other, message in diagnostics.items():
                        if other != name:
                            wrong_error = json.dumps({"error": {"message": message}})
                            self.assertFalse(replay.check_rejection(name, 1, None, wrong_error, out_dir)[0])
            log.write_text("error: Unable to bind an unrelated net\n")
            stderr = json.dumps({"error": {"message": diagnostics["wrong_scope"]}})
            self.assertFalse(replay.check_rejection("wrong_scope", 1, None, stderr, out_dir)[0])


class GeneratedRequestsAndSdfTest(unittest.TestCase):
    def test_requests_bind_matching_sdf_and_control(self):
        tt = fv.build_request("fv-sdf-tt")
        ss = fv.build_request("fv-sdf-ss")
        zd = fv.build_request("fv-zero-delay-tt")
        self.assertEqual(
            tt["options"]["sdf"],
            {"file": "sram_ctrl.tt_025C_1v80.sdf", "corner": "typ", "scope": "dut"},
        )
        self.assertEqual(
            ss["options"]["sdf"],
            {"file": "sram_ctrl.ss_n40C_1v28.sdf", "corner": "typ", "scope": "dut"},
        )
        self.assertNotIn("sdf", zd["options"])

    def test_committed_sdf_headers_match_corners(self):
        expected = {
            "sram_ctrl.tt_025C_1v80.sdf": ("1.800::1.800", "25.000::25.000"),
            "sram_ctrl.ss_n40C_1v28.sdf": ("1.280::1.280", "-40.000::-40.000"),
        }
        for name, (volt, temp) in expected.items():
            head = (SDF_DIR / name).read_text()[:512]
            self.assertIn('(DESIGN "sram_ctrl")', head)
            self.assertIn(f"(VOLTAGE {volt})", head)
            self.assertIn(f"(TEMPERATURE {temp})", head)
            self.assertRegex(head, re.compile(r'\(TIMESCALE 1ns\)'))


if __name__ == "__main__":
    unittest.main()
