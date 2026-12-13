#!/usr/bin/env python3
"""PDK-free regression tests for layout/control/sdf/run_functional_sdf.sh.

Verifies that neither missing annotation nor mismatched SDF file, delay mode,
or scope can produce a passing record or overwrite historical evidence, and
that the committed request templates and SDF files stay aligned.

Usage: python3 -I layout/control/sdf/test_functional_sdf_gate.py
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[3]
SDF_DIR = REPO / "layout/control/sdf"

TEMPLATES = (
    "fv-sdf-tt.request.json.in",
    "fv-sdf-ss.request.json.in",
    "fv-zero-delay-tt.request.json.in",
)

SDF_FILES = (
    "sram_ctrl.tt_025C_1v80.sdf",
    "sram_ctrl.ss_n40C_1v28.sdf",
)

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

mode = os.environ.get("KLT_STUB_MODE", "valid")
file_shape = os.environ.get("KLT_STUB_FILE_SHAPE", "str")


def sdf_file_field(name):
    if file_shape == "obj":
        return {"path": f"layout/control/sdf/{name}", "scope": "repo", "sha256": "sha256:stub"}
    return f"/stub/worktree/layout/control/sdf/{name}"


def make_report(status, passed, failed, sdf):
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
        "tests": [],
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

        shutil.copy2(SDF_DIR / "run_functional_sdf.sh", self.sdf_dir / "run_functional_sdf.sh")
        for name in TEMPLATES:
            shutil.copy2(SDF_DIR / name, self.sdf_dir / name)
        for name in SDF_FILES:
            (self.sdf_dir / name).write_text('(DELAYFILE (DESIGN "sram_ctrl"))\n')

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

    def run_script(self, mode="valid", file_shape="str", extra_args=()):
        env = os.environ.copy()
        env["PATH"] = f"{self.bin_dir}:{env.get('PATH', '')}"
        env["KLT_STUB_MODE"] = mode
        env["KLT_STUB_FILE_SHAPE"] = file_shape
        env["KLT_STUB_LOG"] = str(self.klt_log)
        return subprocess.run(
            ["bash", str(self.sdf_dir / "run_functional_sdf.sh"), *extra_args],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def assert_ss_sentinel_intact(self):
        self.assertEqual(
            (self.ev_dir / "item7-digital-ss-n40C-1v28.json").read_text(),
            self.sentinels["item7-digital-ss-n40C-1v28.json"],
        )

    def test_valid_annotated_and_control_accepted_str(self):
        res = self.run_script("valid", "str")
        self.assertEqual(res.returncode, 0, res.stderr)
        tt = json.loads((self.ev_dir / "item7-digital.json").read_text())
        ss = json.loads((self.ev_dir / "item7-digital-ss-n40C-1v28.json").read_text())
        zd = json.loads((self.ev_dir / "item7-digital-unannotated.json").read_text())
        self.assertEqual(tt["status"], "pass")
        self.assertEqual(ss["status"], "fail")
        self.assertIsNone(zd["environment"]["sdf"])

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

    def test_mismatched_template_sdf_rejected_before_klt(self):
        tmpl = self.sdf_dir / "fv-sdf-ss.request.json.in"
        data = json.loads(tmpl.read_text())
        data["options"]["sdf"]["file"] = "sram_ctrl.tt_025C_1v80.sdf"
        tmpl.write_text(json.dumps(data, indent=2))
        res = self.run_script("valid")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()
        invoked = self.klt_log.read_text().splitlines() if self.klt_log.exists() else []
        self.assertNotIn(".fv-fv-sdf-ss.request.json", invoked)

    def test_missing_template_sdf_rejected_before_klt(self):
        tmpl = self.sdf_dir / "fv-sdf-ss.request.json.in"
        data = json.loads(tmpl.read_text())
        del data["options"]["sdf"]
        tmpl.write_text(json.dumps(data, indent=2))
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

    def test_control_template_with_sdf_rejected_before_klt(self):
        tmpl = self.sdf_dir / "fv-zero-delay-tt.request.json.in"
        data = json.loads(tmpl.read_text())
        data["options"]["sdf"] = {"file": "sram_ctrl.tt_025C_1v80.sdf", "corner": "typ", "scope": "dut"}
        tmpl.write_text(json.dumps(data, indent=2))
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

    def test_missing_sdf_file_on_disk_rejected_before_klt(self):
        (self.sdf_dir / "sram_ctrl.ss_n40C_1v28.sdf").unlink()
        res = self.run_script("valid")
        self.assertNotEqual(res.returncode, 0)
        self.assert_ss_sentinel_intact()
        invoked = self.klt_log.read_text().splitlines() if self.klt_log.exists() else []
        self.assertNotIn(".fv-fv-sdf-ss.request.json", invoked)

    def test_empty_out_dir_rejected(self):
        res = self.run_script("valid", extra_args=("--out-dir", ""))
        self.assertEqual(res.returncode, 2)
        self.assert_ss_sentinel_intact()


class CommittedTemplatesAndSdfTest(unittest.TestCase):
    def test_templates_bind_matching_sdf_and_control(self):
        tt = json.loads((SDF_DIR / "fv-sdf-tt.request.json.in").read_text())
        ss = json.loads((SDF_DIR / "fv-sdf-ss.request.json.in").read_text())
        zd = json.loads((SDF_DIR / "fv-zero-delay-tt.request.json.in").read_text())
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
