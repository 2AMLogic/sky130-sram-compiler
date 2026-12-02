"""PDK-free tests for the bitcell, macro and control LVS grading CLI."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GRADER = Path(__file__).with_name("lvs_report.py")
REPORT = {
    "engine": "klayout",
    "status": "match",
    "counts": {"nets": {"layout": 8, "reference": 7, "matched": 6},
               "devices": {"layout": 6, "reference": 6, "matched": 6}},
    "category_counts": {"topology": 1},
    "power_connectivity": {"status": "match", "findings": [{"rule": "tie", "pin": "VNB"}]},
    "body_verification": {"status": "verified"},
}
MODES = (("bitcell", "ref", "ref_bad"), ("macro", "ref", "ref_bad"), ("control", "post", "neg"))


class LvsReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        for label in ("ref", "post"):
            self.write_report(label, REPORT)
        for label in ("ref_bad", "synth", "neg"):
            self.write_report(label, {"status": "mismatch"})

    def write_report(self, label, report):
        (self.out / f"{label}.lvs.json").write_text(json.dumps(report))

    def grade(self, mode, code):
        result = subprocess.run([sys.executable, "-I", GRADER, mode, self.out],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def test_bitcell_record_format(self):
        self.assertEqual(self.grade("bitcell", 0),
                         "ref      status=match (expected match) "
                         "{'nets': (8, 7, 6), 'devices': (6, 6, 6)} {'topology': 1}\n"
                         "ref_bad  status=mismatch (expected mismatch) {} {}\n")

    def test_macro_summary(self):
        self.assertEqual(self.grade("macro", 0),
                         "ref      engine=klayout status=match (expected match) "
                         "{'nets': (8, 7, 6), 'devices': (6, 6, 6)} {'topology': 1}\n"
                         "         power_connectivity=match body_verification=verified\n"
                         "ref_bad  engine=None status=mismatch (expected mismatch) {} {}\n"
                         "         power_connectivity=None body_verification=None\n")

    def test_control_summary_and_wrapped_bulk_nets(self):
        (self.out / "flat.spice").write_text(
            ".subckt ctrl\nM1 d g s\n+ VSS nfet\nM2 d g s\n  + VDD pfet\nM3 d g s VSS nfet\n.ends\n")
        self.assertEqual(self.grade("control", 0),
                         "post   engine=klayout status=match (expected match) {'nets': (8, 7, 6)} {'topology': 1}\n"
                         "       power_connectivity=match findings=[('tie', 'VNB')] body_verification=verified\n"
                         "synth  engine=None status=mismatch (expected (not gating)) {} {}\n"
                         "       power_connectivity=None findings=[] body_verification=None\n"
                         "neg    engine=None status=mismatch (expected mismatch) {} {}\n"
                         "       power_connectivity=None findings=[] body_verification=None\n"
                         "flat transistor-level extraction, (device class, bulk net) -> count: "
                         "{('nfet', 'VSS'): 2, ('pfet', 'VDD'): 1}\n")

    def test_missing_corrupt_or_wrong_compare(self):
        for mode, positive, negative in MODES:
            for label, wrong_status, code in ((positive, "mismatch", 3), (negative, "match", 5)):
                path = self.out / f"{label}.lvs.json"
                original = path.read_text()
                for contents in (None, "{", json.dumps({"status": wrong_status})):
                    with self.subTest(mode=mode, label=label, contents=contents):
                        if contents is None:
                            path.unlink()
                        else:
                            path.write_text(contents)
                        output = self.grade(mode, code)
                        if contents in (None, "{"):
                            width = 6 if mode == "control" else 8
                            self.assertIn(f"{label:{width}} NO REPORT (", output)
                            self.assertIn(f"); see {self.out}/{label}.err\n", output)
                path.write_text(original)

    def test_power_and_body_gates(self):
        for mode, positive, field in (("macro", "ref", "power_connectivity"),
                                      ("macro", "ref", "body_verification"),
                                      ("control", "post", "power_connectivity")):
            for verdict in (None, {}, {"status": "mismatch"}):
                with self.subTest(mode=mode, field=field, verdict=verdict):
                    report = REPORT.copy()
                    if verdict is None:
                        del report[field]
                    else:
                        report[field] = verdict
                    self.write_report(positive, report)
                    output = self.grade(mode, 4)
                    if mode == "control" and verdict == {"status": "mismatch"}:
                        self.assertTrue(output.endswith(
                            "power_connectivity is `mismatch`: T1 item 4 (digital) is NOT satisfied\n"))

    def test_only_required_verdicts_gate(self):
        self.write_report("ref", {"status": "match"})
        self.grade("bitcell", 0)
        self.write_report("post", {"status": "match", "power_connectivity": {"status": "not_checked"}})
        (self.out / "synth.lvs.json").unlink()
        output = self.grade("control", 0)
        self.assertIn("synth  NO REPORT (", output)
        self.assertTrue(output.endswith("flat transistor-level extraction, (device class, bulk net) -> count: {}\n"))


if __name__ == "__main__":
    unittest.main()
