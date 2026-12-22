#!/usr/bin/env python3
"""PDK-free tests for the bitcell record writers: python3 -I sim/bitcell/lib/test_record_writers.py

make_write_mc_record.py, make_controls_record.py and make_record.py derive every claim in a record
from the inputs (issues #91, #260, #265, #268) and replay the archived reports byte-for-byte. The
write-Monte-Carlo and controls fixtures live here with the tests that use them; the ladder helpers
and the PDK-free extractor stub come from test_record_common, and the column writer with the
refuse-before-evidence suite is test_record_refusal.py.
"""
import gzip
import json
import math
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))  # -I drops the script dir
from test_record_common import corner, flips_at, stub_snm_from_artifacts  # noqa: E402
import make_tb  # noqa: E402
import record_common as rc  # noqa: E402
import tb_common  # noqa: E402

# Before make_record: it imports snm_from_artifacts at import time (the stub is installed here, so
# this suite never depends on a sibling module having been imported first).
stub_snm_from_artifacts()
import make_controls_record  # noqa: E402
import make_record  # noqa: E402
import make_write_mc_record  # noqa: E402

ref_kstar = make_controls_record.ref_kstar


def mc_sample(n, proc, vdd, temp, kstar, i):
    """One Monte Carlo sample of a (process, VDD, T) point: a corner with a unique corner_id.
    kstar None is a unit that produced no ladder (every measurement missing): counted, never dropped."""
    q = flips_at(n, kstar, vdd) if kstar is not None else [None] * n
    c = corner(q, f"{proc}/{vdd:.3f}V/{temp}C#{i}", vdd)
    c["process"] = proc
    c["temperature_c"] = temp
    return c


def mc_report(corners, mc=None):
    """A minimal write-trip report carrying the fields the record generators read; `mc` replaces the
    Monte Carlo block (by default n is the number of corners)."""
    return {"corners": corners, "environment": {"monte_carlo": mc if mc is not None else {"n": len(corners)}}}


def write_mc_record(reports, mc=None, later_mc=None):
    """Run the write-MC writer over one report per element of `reports` (each a list of samples), the
    first being the base. `mc` is the base report's Monte Carlo block (n defaults to its sample count;
    a short run asks for more) and `later_mc` every later report's (defaults to `mc`). Returns
    (record text, base report path)."""
    mc = mc if mc is not None else {"n": len(reports[0])}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        paths = []
        for j, corners in enumerate(reports):
            p = tmp / f"mc_write_trip.report{'' if j == 0 else j}.json"
            p.write_text(json.dumps(mc_report(corners, later_mc if j and later_mc is not None else mc)))
            paths.append(p)
        out = tmp / "record.md"
        argv = ["make_write_mc_record.py", "--id", "fixture", "--out", str(out),
                "--evidence", str(tmp / "ev"), "--report", *map(str, paths)]
        with mock.patch.object(sys, "argv", argv):
            make_write_mc_record.main()
        return out.read_text(), paths[0]


def regenerate_write_mc_record(levels, kstars=(10, 12, 14)):
    text, _ = write_mc_record([[mc_sample(levels, "fs_mm", 1.62, -40, k, i) for i, k in enumerate(kstars)]])
    return text


# --base-record for a run that also carried a read SNM Monte Carlo table (one point), so --neg-read has a
# baseline row to look up; parse_base_snm reads the point name and the mean / sigma cells.
READ_SNM_BASE_MD = ("### read SNM\n\n"
                    "| point | n | extract fail | mean eye SNM (V) | sigma (V) | min (V) |\n"
                    "|---|---:|---:|---:|---:|---:|\n"
                    "| tt_mm_1p800V_25C | 3 | 0 | 0.4000 | 0.0100 | 0.3800 |\n\n## Limits\n")


def controls_record(levels, kstars=(10, 12, 14), mc=None, read_snm=False, base=None, neg=None):
    """Run the controls writer; returns (record text, files).

    `base` and `neg` are the baseline and write negative control sample sets, {(process, VDD, T): [k* per
    sample]}; by default one point, fs_mm / 1.62 V / -40 C, with the baseline carrying `kstars` under
    Monte Carlo block `mc` (n defaults to the sample count) and the control three samples. The
    determinism reference and control carry three samples at that one point only, and `read_snm` adds
    `--neg-read` over three artifact dirs whose snm_for answers vary per sample (so the read table has
    a non-zero sigma) against a base record with one read SNM MC row. The `klt yield` step is stubbed
    into its error branch and the provenance lookups into rc 0 (same shape as
    RecordProseTracksLadder.regenerate_controls_record), so the suite stays hermetic: no real klt on
    PATH, no real git needed.
    """
    one = ("fs_mm", 1.62, -40)
    base = base if base is not None else {one: list(kstars)}
    neg = neg if neg is not None else {one: [5] * 3}
    fake = subprocess.CompletedProcess([], 1, stdout="", stderr="klt yield: stub failure")

    def run_stub(cmd, *args, **kwargs):
        if cmd[:2] == ["klt", "yield"]:
            return fake
        return subprocess.CompletedProcess([], 0, stdout="stub", stderr="")

    def snm_for(path, pair):
        i = int(pathlib.Path(path).parent.name.rsplit("_mc", 1)[1])  # the sample index of the artifact dir
        return ((0.1, 0.2), (0.3 + 0.05 * i, 0.4 + 0.05 * i))

    def report(pts, mc=None):
        return mc_report([mc_sample(levels, p, v, t, k, i) for (p, v, t), ks in pts.items() for i, k in enumerate(ks)], mc=mc)

    with mock.patch.object(subprocess, "run", side_effect=run_stub), \
            mock.patch.object(sys.modules["snm_from_artifacts"], "snm_for", snm_for, create=True), \
            tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        det_ref = mc_report([corner(flips_at(levels, 10), "fs/1.620V/-40C")])
        det = report({one: [10] * 3})
        files = {}
        for nm, rep in (("base", report(base, mc)), ("detref", det_ref), ("det", det), ("neg", report(neg)),
                        ("negread", mc_report([]))):
            files[nm] = tmp / f"{nm}.json"
            files[nm].write_text(json.dumps(rep))
        files["basemd"] = tmp / "base.md"
        files["basemd"].write_text(READ_SNM_BASE_MD if read_snm else "## stub\n")
        argv = ["make_controls_record.py", "--id", "fixture", "--out", str(tmp / "record.md"),
                "--evidence", str(tmp / "ev"), "--base-record", str(files["basemd"]),
                "--base-reports", str(files["base"]), "--det-ref", str(files["detref"]),
                "--det", str(files["det"]), "--neg", str(files["neg"])]
        if read_snm:
            for i in range(3):  # one artifacts dir per batch job, one point dir per sample
                d = tmp / "art-read" / f"klt-sim-{i:012x}" / f"tt_mm_1p800V_25C_mc{i}"
                d.mkdir(parents=True)
                (d / "waveform.raw.json").write_text("{}")
            argv += ["--neg-read", str(tmp / "art-read"), str(files["negread"])]
        with mock.patch.object(sys, "argv", argv):
            make_controls_record.main()
        return (tmp / "record.md").read_text(), files


class WriteMCConclusion(unittest.TestCase):
    NO_GRADED_CLAIM = ("This record lacks the determinism control, negative control and `klt yield` report "
                       "required for a graded yield claim.")

    @staticmethod
    def samples(kstars):
        return [mc_sample(rc.LADDER, "fs_mm", 1.62, -40, k, i) for i, k in enumerate(kstars)]

    def conclusion(self, text):
        self.assertIn("## Conclusion\n", text, "the record carries no Conclusion")
        return text.split("## Conclusion\n", 1)[1].split("\n## ", 1)[0]

    def test_complete_report_with_one_no_flip(self):
        record = regenerate_write_mc_record(rc.LADDER, (10, -1, 12))
        conclusion = self.conclusion(record)
        self.assertIn("1 of 3 valid samples failed to flip.", conclusion)
        self.assertNotIn("No sample failed to flip", conclusion)
        self.assertNotIn("No mismatch-driven write failure", conclusion)
        self.assertNotIn("partial", conclusion)

    def test_short_run_with_a_no_flip_sample_concludes_with_the_observed_count(self):
        """A short run (units below the requested n) used to get no Conclusion at all, so an observed
        no-flip showed only in the table's `no-flip` column."""
        whole = [mc_sample(rc.LADDER, "sf_mm", 1.98, 125, 8, i) for i in range(8)]
        for name, samples, landed, count in (
                ("one point", self.samples((10, -1, 12, 14, None)), "1 of 1 points", "1 of 4 valid samples failed to flip."),
                ("two points", self.samples((10, -1, 12, 14, None)) + whole, "1 of 2 points", "1 of 12 valid samples failed to flip.")):
            with self.subTest(record=name):
                text, _ = write_mc_record([samples], mc={"n": 8, "seed": 7})
                conclusion = self.conclusion(text)
                self.assertIn(count, conclusion)
                self.assertIn(f"The run is partial: 8 samples were requested per point and fewer valid ladders landed at {landed}; "
                              "this count covers the valid samples only and is not a complete result.", conclusion)
                self.assertIn(self.NO_GRADED_CLAIM, conclusion)
                self.assertNotIn("at every point", conclusion)

    def test_short_run_with_zero_no_flip_still_says_partial(self):
        text, _ = write_mc_record([self.samples((10, 12, 14, 16, None))], mc={"n": 8, "seed": 7})
        conclusion = self.conclusion(text)
        self.assertIn("0 of 4 valid samples failed to flip.", conclusion)
        self.assertIn("The run is partial: 8 samples were requested per point and fewer valid ladders landed at 1 of 1 points; "
                      "this count covers the valid samples only and is not a complete result.", conclusion)
        self.assertIn(self.NO_GRADED_CLAIM, conclusion)
        self.assertNotIn("at every point", conclusion)


class WriteMCLimitsDerivedFromInputs(unittest.TestCase):
    """Issue #265 (after #242 and #260): the Limits and comparison blocks baked claims of the 2026-10-18
    run into every record as static prose -- an unconditional zero-no-flip bound beside a Conclusion
    that reports a no-flip, the fleet incident, the October sample counts, base-report path and seed,
    and a "no controls were run" that later records contradict. Every limit is now derived from the
    inputs or gone; both directions are asserted on the complete, the short and the merged path."""

    OCTOBER = ("BATCH_MAX_CONCURRENT_INSTANCES=8", "far below the requested 60", "16 % at n = 20",
               "8.5 to 12.3", "3.3x fewer units", "No determinism control", "partial first look",
               "2026-10-18-write-mc.md", "20261018-write-mc", "seed 20261018",
               "fs and sf `_mm` sections", "tt/ff/ss and 1.80 V were not run")
    KEPT = ("Fixed 2 ns write pulse", "No layout parasitics (no PEX)", "options.stage_model_inputs",
            "no pooled estimate across points")

    @staticmethod
    def samples(kstars, start=0):
        return [mc_sample(rc.LADDER, "fs_mm", 1.62, -40, k, i) for i, k in enumerate(kstars, start)]

    @staticmethod
    def limits(text):
        return text.split("## Limits of this record\n", 1)[1]

    def test_zero_no_flip_states_the_rule_of_three_at_the_run_own_n(self):
        text, _ = write_mc_record([self.samples((10, 12, 14, 16))], mc={"n": 4, "seed": 7})
        lim = self.limits(text)
        self.assertIn("0 of 4 valid samples failed to flip.", text)
        self.assertIn("n = 4 valid samples at every point", lim)
        self.assertIn(f"1/sqrt(2(n-1)) = {100 / math.sqrt(6):.0f} %", lim)
        self.assertIn("zero no-flip count bounds the empirical failure rate only from above", lim)
        self.assertIn(f"(rule of three: at 95 % confidence p < {3 / 4:.2f} per point at n = 4)", lim)

    def test_small_n_suppresses_vacuous_rule_of_three(self):
        """At n <= 3, 3/n >= 1 (3.00, 1.50, 1.00) is not a useful probability bound; omit the clause."""
        for n in (1, 2, 3):
            with self.subTest(n=n):
                text, _ = write_mc_record([self.samples((10, 12, 14)[:n])], mc={"n": n, "seed": 7})
                lim = self.limits(text)
                for old in ("zero no-flip count", "rule of three"):
                    self.assertNotIn(old, lim)

    def test_observed_no_flip_drops_the_rule_of_three(self):
        """The defect: a 'zero no-flip count ... (rule of three ...)' limit emitted beside an observed
        no-flip, on the complete path and on the short path (Conclusion and table on both).
        Uses n_min = 4 > 3 so only total_noflip > 0 suppresses the clause."""
        for name, kstars, n, listed in (("complete", (10, -1, 12, 14), 4, "1 of 4 valid samples failed to flip."),
                                        ("short", (10, -1, 12, 14, None), 8, "| fs_mm | 1.62 | -40 | 5 | 4 | 1 | 0 |")):
            with self.subTest(record=name):
                text, _ = write_mc_record([self.samples(kstars)], mc={"n": n})
                self.assertIn(listed, text)
                for old in ("zero no-flip count", "rule of three"):
                    self.assertNotIn(old, self.limits(text))

    def test_short_run_reports_its_own_counts(self):
        text, _ = write_mc_record([self.samples((10, 12, 14, 16, None))], mc={"n": 8, "seed": 7})
        lim = self.limits(text)
        self.assertIn("| fs_mm | 1.62 | -40 | 5 | 4 | 0 | 0 |", text)  # the lost unit is listed: 5 requested, 4 valid
        self.assertIn("8 samples were requested per point; fewer valid ladders landed at 1 of 1 points", lim)
        self.assertIn("the n valid column, not the request, is the sample size per point", lim)
        self.assertIn(f"1/sqrt(2(n-1)) = {100 / math.sqrt(6):.0f} % at the smallest n valid, 4", lim)
        self.assertIn(f"(rule of three: at 95 % confidence p < 3/n valid per point; {3 / 4:.2f} at the smallest n valid, 4)", lim)

    def test_all_lost_point_sets_smallest_n_valid_to_zero(self):
        """A point where every unit failed lands in `fail` alone, not `pts`: n_min must come from
        `covered` (0), not `pts.values()` (4), so Limits neither claims 4 as the smallest n valid
        nor states a sampling error or rule-of-three bound derived from it."""
        two = self.samples((10, 12, 14, 16)) + [mc_sample(rc.LADDER, "sf_mm", 1.98, 125, None, i) for i in range(4)]
        text, _ = write_mc_record([two], mc={"n": 4, "seed": 7})
        lim = self.limits(text)
        self.assertIn("| fs_mm | 1.62 | -40 | 4 | 4 | 0 | 0 |", text)
        self.assertIn("| sf_mm | 1.98 | 125 | 4 | 0 | 0 | 0 | - | - | - | - | - | - |", text)
        self.assertIn("4 samples were requested per point; fewer valid ladders landed at 1 of 2 points", lim)
        self.assertIn("Sigma has relative sampling error about 1/sqrt(2(n-1)).", lim)
        for bad in ("at the smallest n valid, 4", "zero no-flip count", "rule of three"):
            self.assertNotIn(bad, lim)

    def test_covered_points_come_from_the_report(self):
        text, _ = write_mc_record([self.samples((10, 12, 14))], mc={"n": 3})
        self.assertIn("3 units over 1 points (fs_mm at 1.62 V and -40 C); no pooled estimate across points", text)
        two = self.samples((10, 12, 14)) + [mc_sample(rc.LADDER, "sf_mm", 1.98, 125, 8, i) for i in range(3)]
        text, _ = write_mc_record([two], mc={"n": 3})
        self.assertIn("6 units over 2 points (fs_mm / sf_mm at 1.62 / 1.98 V and -40 / 125 C); "
                      "no pooled estimate across points", text)

    def test_no_run_specific_claim_survives_on_any_path(self):
        complete, _ = write_mc_record([self.samples((10, 12, 14))], mc={"n": 3, "seed": 7})
        short, _ = write_mc_record([self.samples((10, 12, 14, None))], mc={"n": 8, "seed": 7})
        merged, base = write_mc_record([self.samples((10, 12)), self.samples((14, 15), 2)], mc={"n": 4, "seed": 7})
        for name, text in (("complete", complete), ("short", short), ("merged", merged)):
            for old in self.OCTOBER:
                with self.subTest(record=name, literal=old):
                    self.assertNotIn(old, text)
            for limit in self.KEPT:
                with self.subTest(record=name, limit=limit):
                    self.assertIn(limit, self.limits(text))
            self.assertIn("This record covers write-trip Monte Carlo only", self.limits(text))
        self.assertIn("## Compared with base report", merged)
        # The base report is the one --report named, not an October path.
        self.assertIn(f"`{base}` (base)", merged)
        self.assertIn(f"Base report: `{base}`", merged)
        self.assertIn("seed 7 are unchanged, so a re-run index is the same mismatch draw", merged)

    def test_merge_over_another_seed_does_not_claim_the_same_draw(self):
        merged, _ = write_mc_record([self.samples((10, 12)), self.samples((14, 15), 2)],
                                    mc={"n": 4, "seed": 7}, later_mc={"n": 4, "seed": 9})
        self.assertIn("The base report used seed 7 and the later report seed 9, "
                      "so a re-run index is not the same mismatch draw", merged)
        self.assertNotIn("are unchanged", merged)

    def test_base_report_path_is_repo_relative_only_inside_the_repo(self):
        d = make_write_mc_record.display_path
        self.assertEqual(d(make_write_mc_record.repo / "sim/bitcell/corners/x/mc_write_trip.report.json.gz"),
                         "sim/bitcell/corners/x/mc_write_trip.report.json.gz")
        self.assertEqual(d("/nonexistent/mc_write_trip.report.json.gz"), "/nonexistent/mc_write_trip.report.json.gz")


class DeterminismReference(unittest.TestCase):
    """make_controls_record.ref_kstar subscripted write_ladder() unguarded; it now says what is wrong."""

    def test_complete_reference(self):
        ref = {"corners": [corner(flips_at(rc.LADDER, 10), "tt/1.800V/25C"),
                           corner(flips_at(rc.LADDER, 7), "ss/1.620V/125C")]}
        self.assertEqual(ref_kstar(ref), {"tt/1.800V/25C": 10, "ss/1.620V/125C": 7})

    def test_missing_measurement_is_named(self):
        q = flips_at(rc.LADDER, 10)
        q[3] = None
        with self.assertRaises(ValueError) as cm:
            ref_kstar({"corners": [corner(q, "ss/1.620V/125C")]})
        self.assertIn("ss/1.620V/125C", str(cm.exception))
        self.assertNotIsInstance(cm.exception, TypeError)

    def test_wrong_length_is_named(self):
        with self.assertRaises(rc.LadderLengthError):
            ref_kstar({"corners": [corner(flips_at(rc.LADDER + 1, 10), "ss/1.620V/125C")]})


class RecordProseTracksLadder(unittest.TestCase):
    """Issue #91: a record's stated ladder methodology must track tb_common.LADDER, not a hardcoded 33.

    The stub-and-regenerate shape is the manipulation that found the defect: stub LADDER to a length
    with no digit overlap against the old literals (41 -> step /40), regenerate each record from a
    small fixture, and assert both directions -- the derived step appears, the old spellings do not.
    """

    STUB = 41

    def setUp(self):
        # LADDER is imported by value, so the stub must land on every module that reads it:
        # write_ladder validates through record_common's binding, the prose through the generators'.
        # create=True: pre-fix, make_record does not import LADDER at all -- part of the defect.
        for m in (tb_common, rc, make_write_mc_record, make_record, make_controls_record):
            p = mock.patch.object(m, "LADDER", self.STUB, create=True)
            p.start()
            self.addCleanup(p.stop)

    def step_mv(self, vdd):
        return f"{vdd / (self.STUB - 1) * 1000:.0f}"

    def test_write_mc_record_prose_reports_the_stubbed_step(self):
        text = regenerate_write_mc_record(self.STUB)
        self.assertIn(f"step VDD/{self.STUB - 1} = {self.step_mv(1.62)} mV at 1.62 V, "
                      f"{self.step_mv(1.98)} mV at 1.98 V", text)
        self.assertIn(f"[VDD*k*/{self.STUB - 1}, VDD*(k*+1)/{self.STUB - 1})", text)
        for old in ("/32", "33-level", "51 mV", "62 mV", "56 mV"):
            with self.subTest(literal=old):
                self.assertNotIn(old, text)

    def test_digit_overlap_stub_is_distinguished_from_the_old_literals(self):
        """Issue edge case: stub 34 makes the derived denominator 33, digits overlapping the old
        literals. The pin is the specific old spellings, not bare digits, so the derived /33 is
        asserted present while '33-level' and '/32' are still asserted absent."""
        for m in (tb_common, rc, make_write_mc_record, make_record, make_controls_record):
            p = mock.patch.object(m, "LADDER", 34, create=True)
            p.start()
            self.addCleanup(p.stop)
        text = regenerate_write_mc_record(34)
        self.assertIn("[VDD*k*/33, VDD*(k*+1)/33)", text)
        for old in ("/32", "33-level", "51 mV", "62 mV", "56 mV"):
            with self.subTest(literal=old):
                self.assertNotIn(old, text)

    def regenerate_margin_record(self, mc=False):
        """With `mc`, the record also carries a Monte Carlo section: `--mc-read` with three samples of
        one `_mm` point plus `--mc-report-read`, the path the run-specific limits were written for."""
        def snm_for(path, pair):
            # Varies per _mc sample so the Monte Carlo table has a non-zero sigma; the read/hold
            # artifacts (no _mc suffix) all answer sample 0.
            name = pathlib.Path(path).parent.name
            i = int(name.rsplit("_mc", 1)[1]) if "_mc" in name else 0
            return ((0.1, 0.2), (0.3 + 0.01 * i, 0.4 + 0.01 * i))

        p = mock.patch.object(sys.modules["snm_from_artifacts"], "snm_for", snm_for, create=True)
        p.start()
        self.addCleanup(p.stop)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            files = {}
            for nm in ("read", "hold"):
                files[nm] = tmp / f"{nm}.json"
                files[nm].write_text(json.dumps({"corners": [{"corner_id": "tt/1.800V/25C"}],
                                                 "environment": {}}))
            files["write"] = tmp / "write.json"
            files["write"].write_text(json.dumps(mc_report([corner(flips_at(self.STUB, 10))])))
            out = tmp / "record.md"
            argv = ["make_record.py", "--id", "prose-pin", "--out", str(out),
                    "--evidence", str(tmp / "ev"),
                    "--read", str(files["read"]), str(tmp / "art-read"),
                    "--hold", str(files["hold"]), str(tmp / "art-hold"),
                    "--write", str(files["write"])]
            if mc:
                for i in range(3):  # the stubbed snm_for never opens these; mc_stats globs for them
                    d = tmp / "art-mc" / f"tt_mm_1p800V_25C_mc{i}"
                    d.mkdir(parents=True)
                    (d / "waveform.raw.json").write_text("{}")
                files["mcrep"] = tmp / "mc-read.json"
                files["mcrep"].write_text(json.dumps({"corners": [], "environment": {"monte_carlo": {"n": 3}}}))
                argv += ["--mc-read", str(tmp / "art-mc"), "--mc-report-read", str(files["mcrep"])]
            with mock.patch.object(sys, "argv", argv):
                make_record.main()
            return out.read_text()

    def test_margin_record_prose_reports_the_stubbed_step(self):
        text = self.regenerate_margin_record()
        self.assertIn(f"ladder step VDD/{self.STUB - 1}, so the true trip lies in the next "
                      f"{self.step_mv(1.8)} mV-class step above", text)
        self.assertIn(f"(resolution VDD/{self.STUB - 1})", text)
        for old in ("/32", "33-level", "51 mV", "62 mV", "56 mV"):
            with self.subTest(literal=old):
                self.assertNotIn(old, text)

    def test_margin_record_limits_carry_no_run_specific_claim(self):
        """Issue #260: the limits block baked three claims of the October run into every record -- no
        write Monte Carlo, "60 samples at 6 points", no negative control or `klt yield` report -- each
        contradicted by a later committed record. Only what holds for every run is prose; the sample
        count is the table's, derived from the inputs. Both directions, on both paths."""
        gone = ("no Monte Carlo was run on write margin",
                "60 samples at 6 points",
                "not the full 45",
                "No negative control and no `klt yield` report")
        kept = ("Graded margin is `eye_snm`", "not gf180-sram's bisection",
                "Monte Carlo covers read and hold SNM only.",
                "a consistency check, not gf180-sram's exact mismatch-off rerun",
                "they model no layout parasitics (no PEX)", "options.stage_model_inputs")
        for mc in (False, True):
            text = self.regenerate_margin_record(mc=mc)
            if mc:
                self.assertIn("| tt_mm_1p800V_25C | 3 | 0 |", text)  # n is the table's, from the inputs
            for old in gone:
                with self.subTest(mc=mc, literal=old):
                    self.assertNotIn(old, text)
            for limit in kept:
                with self.subTest(mc=mc, limit=limit):
                    self.assertIn(limit, text)

    def regenerate_controls_record(self):
        # The `klt yield` step is stubbed into its error branch: the note quoting the failure is the
        # one place this generator names the no-flip ladder step. Issue #103's provenance lookups at
        # the top of main() go through the same stub as successes, so the suite stays hermetic (no
        # real klt on PATH, no real git needed) and still runs from a git-archive scratch checkout.
        # LADDER is imported by value, so the stub landed on every module in setUp already.
        return controls_record(self.STUB)[0]

    def test_controls_record_prose_reports_the_stubbed_step(self):
        text = self.regenerate_controls_record()
        self.assertIn(f"a no-flip sample enters as -VDD/{self.STUB - 1}", text)
        for old in ("/32", "33-level", "51 mV", "62 mV", "56 mV"):
            with self.subTest(literal=old):
                self.assertNotIn(old, text)

    def test_generator_sources_carry_no_ladder_literal(self):
        """The docstrings describe the bench, so they must name the declaration like make_tb.py's do;
        stub-and-regenerate covers the emitted prose, this covers the text beside it."""
        literals = ("/32", "33-level", "33-trial", "51 mV", "62 mV")
        for name in ("make_record.py", "make_write_mc_record.py", "make_controls_record.py",
                     "../README.md"):
            src = (HERE / name).resolve().read_text()
            for lit in literals:
                with self.subTest(module=name, literal=lit):
                    self.assertNotIn(lit, src)


class ControlsRecordDerivedFromInputs(unittest.TestCase):
    """Issue #268 (after #242, #260 and #265): the controls generator baked the 2026-10-18 run into every
    record as static prose -- "all 8 points" under a one-row table, "n=60 ... seed 20261018" beside an
    interpolated sample count of 3, the October record and report names regardless of --base-record /
    --base-reports, "there are none" beside a no-flip sample, the closed klayout-tools#2900 as the
    diagnosis of any `klt yield` failure, a read/hold provenance line with no read/hold control, and a
    "same 8 / 6 points" Limits line. Each is now derived from the inputs or gone; the data-independent
    prose stays. Asserted in both directions on a one-point, three-sample fixture, plus the no-flip
    and read/hold paths."""

    OCTOBER = ("n=60", "seed 20261018", "2026-10-18-write-mc-complete.md", "20261018-040941-91ba071.md",
               "corners/20261018-write-mc", "klayout-tools#2900", "same 6 points", "the same 8 points",
               "there are none", "baseline's 60", "sigma of 60", "16 % and 9 %")
    KEPT = ("## Grading bar (by reference, not redesigned)", "mismatch sigma only through the pinned model's slope",
            "Under the larger sigma the lower-bound mean can rise rather than fall",
            "The pass/fail thresholds are this record's own", "No layout parasitics (no PEX)",
            "2AMLogic/klayout-tools#3942", "Known related: klayout-tools#2909",
            "`klt yield: stub failure` (klt `stub`)", "none is hand-computed in its place")

    def test_no_flip_baseline_sample_is_counted_not_denied(self):
        """The defect: the sample-set document encodes k* = -1 as -VDD/(LADDER - 1), yet the sentence
        beside it said "there are none" whatever the baseline held."""
        text, _ = controls_record(rc.LADDER, kstars=(10, -1, 12))
        self.assertIn(f"a no-flip sample enters as -VDD/{rc.LADDER - 1}: 1 of 3 baseline samples", text)
        self.assertNotIn("there are none", text)

    def test_zero_no_flip_states_the_count_too(self):
        text, _ = controls_record(rc.LADDER)
        self.assertIn(f"a no-flip sample enters as -VDD/{rc.LADDER - 1}: 0 of 3 baseline samples", text)

    def test_counts_seed_and_paths_come_from_the_inputs(self):
        text, files = controls_record(rc.LADDER, mc={"n": 3, "seed": 9999})
        self.assertIn("Result: all 1 points reproduce the deterministic k*.", text)
        self.assertIn(f"- baseline: n=3 per point write-trip Monte Carlo (seed 9999) from `{files['base']}`, ", text)
        self.assertIn(f"and the read/hold MC tables of `{files['basemd']}`; neither was re-run.", text)
        self.assertIn(f"The baseline record `{files['basemd']}` is not edited", text)
        self.assertIn(f"seed {make_tb.NEG_SEED} (baseline seed 9999)", text)
        self.assertIn("## klt yield (baseline write trip)", text)
        self.assertIn("the 1 points x 3 lower-bound trip voltages of the baseline, seed 9999, limit min 0 V", text)
        lim = text.split("## Limits of this record\n", 1)[1]
        self.assertIn("(baseline: n = 3 valid samples per point). The write-trip detection test compares the "
                      "control's sigma (n = 3 valid samples) against the baseline's (n = 3), relative sampling "
                      "error about 1/sqrt(2(n-1)) = 50 % and 50 %.", lim)
        self.assertIn("- Write controls cover the same 1 points as the baseline (fs_mm at 1.62 V and -40 C).", lim)

    def test_short_run_states_the_range_and_the_smallest_n(self):
        """Two points, uneven on both sides: the per-point counts are a range, the sampling error is the
        one at the smallest n of each, the covered axes list both points, and the `klt yield` description
        names that same range rather than the first point's count."""
        a, b = ("fs_mm", 1.62, -40), ("sf_mm", 1.98, 125)
        text, _ = controls_record(rc.LADDER, base={a: [10, 12, 14, 16], b: [8, 9, 10]}, neg={a: [5] * 5, b: [4] * 3})
        lim = text.split("## Limits of this record\n", 1)[1]
        self.assertIn("(baseline: n = 3 to 4 valid samples per point). The write-trip detection test compares the "
                      "control's sigma (n = 3 to 5 valid samples) against the baseline's (n = 3 to 4), relative sampling "
                      "error about 1/sqrt(2(n-1)) = 50 % and 50 % at the smallest n of each.", lim)
        self.assertIn("- Write controls cover the same 2 points as the baseline (fs_mm / sf_mm at 1.62 / 1.98 V and "
                      "-40 / 125 C).", lim)
        self.assertIn("a no-flip sample enters as -VDD/32: 0 of 7 baseline samples", text)
        self.assertIn("the 2 points x 3 to 4 lower-bound trip voltages of the baseline", text)
        self.assertNotIn("x 4 lower-bound", text)
        self.assertIn("| sf_mm | 1.98 | 125 | 0 | [] | None | NO |", text)  # no determinism samples at b
        self.assertIn("Result: AT LEAST ONE POINT DOES NOT REPRODUCE the deterministic k* (see NO rows).", text)

    def test_untested_point_drops_the_comparison_clause(self):
        """A control with fewer than three valid samples at the only point compares nothing: no sampling
        error is stated for a comparison that did not happen."""
        one = ("fs_mm", 1.62, -40)
        text, _ = controls_record(rc.LADDER, neg={one: [5, 5]})
        lim = text.split("## Limits of this record\n", 1)[1]
        self.assertIn("(baseline: n = 3 valid samples per point).\n", lim)
        self.assertNotIn("detection test compares", lim)
        self.assertIn("| fs_mm | 1.62 | -40 | 2 | - | - | - | - | - | - | - | NO (too few valid samples) |", text)

    def test_count_span_and_axes_helpers(self):
        m = make_controls_record
        self.assertEqual((m.n_span([3, 3, 3]), m.n_span([3, 5]), m.n_span([])), ("3", "3 to 5", "0"))
        self.assertEqual(m.axes([("sf_mm", 1.98, 125), ("fs_mm", 1.62, -40), ("fs_mm", 1.62, -40)]),
                         "(fs_mm / sf_mm at 1.62 / 1.98 V and -40 / 125 C)")
        self.assertEqual(m.snm_point("tt_mm_1p620V_125C"), ("tt_mm", 1.62, 125))

    def test_no_run_specific_claim_survives(self):
        """With and without a read/hold control, nothing names the October run."""
        for read_snm in (False, True):
            text, _ = controls_record(rc.LADDER, mc={"n": 3, "seed": 9999}, read_snm=read_snm)
            with self.subTest(read_snm=read_snm):
                for old in self.OCTOBER:
                    with self.subTest(literal=old):
                        self.assertNotIn(old, text)
                for kept in self.KEPT:
                    with self.subTest(kept=kept):
                        self.assertIn(kept, text)

    def test_read_hold_control_is_listed_only_when_run(self):
        """The provenance and Limits lines for read/hold were emitted unconditionally, naming six points."""
        text, _ = controls_record(rc.LADDER)
        for old in ("negative control: requests", "read/hold controls cover", "read/hold MC points ("):
            with self.subTest(literal=old):
                self.assertNotIn(old, text)
        text, _ = controls_record(rc.LADDER, read_snm=True)
        self.assertIn("- read negative control: requests `mc_read_snm_neg`, n=20 per point, seed 20261019, "
                      "mismatch sigma x6, at 1 of the baseline's read/hold MC points", text)
        self.assertIn("the read/hold controls cover 1 of the baseline's read/hold MC points "
                      "(tt_mm at 1.80 V and 25 C)", text)
        self.assertIn("| tt_mm_1p800V_25C | 3 | 0 | 0.4000 / 0.0100 | 0.3500 / 0.0500 | 40.0 | 7.0 | 0.3000 | yes |", text)

    def test_several_base_reports_are_listed_with_the_merge_rule(self):
        """Two --base-reports: both paths, and the merge rule that used to be hardcoded October prose."""
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            sample = [mc_sample(rc.LADDER, "fs_mm", 1.62, -40, 10, i) for i in range(3)]
            (tmp / "r0.json").write_text(json.dumps(mc_report(sample, {"n": 3, "seed": 7})))
            (tmp / "r1.json").write_text(json.dumps(mc_report(sample, {"n": 3, "seed": 7})))
            out = tmp / "record.md"
            argv = ["make_controls_record.py", "--id", "m", "--out", str(out), "--evidence", str(tmp / "ev"),
                    "--base-record", str(tmp / "base.md"), "--base-reports", str(tmp / "r0.json"), str(tmp / "r1.json"),
                    "--det-ref", str(tmp / "detref.json"), "--det", str(tmp / "det.json"), "--neg", str(tmp / "neg.json")]
            for nm in ("detref", "det", "neg"):
                (tmp / f"{nm}.json").write_text(json.dumps(mc_report([])))
            (tmp / "base.md").write_text("## stub\n")
            fake = subprocess.CompletedProcess([], 0, stdout="stub", stderr="")
            with mock.patch.object(subprocess, "run", return_value=fake), mock.patch.object(sys, "argv", argv):
                make_controls_record.main()
            text = out.read_text()
        self.assertIn(f"from `{tmp / 'r0.json'}`, `{tmp / 'r1.json'}`, merged by `corner_id` with the first valid "
                      "ladder kept (rule of `make_write_mc_record.py`), and", text)

    def test_importing_the_generator_loads_neither_make_record_nor_the_extractor(self):
        """`mr.mc_stats` reached through make_record, which loads the pinned gf180-sram extractor at import
        time (not present in a PDK-free checkout); mc_stats lives in record_common, imported lazily."""
        code = ("import sys; sys.path.insert(0, 'sim/bitcell/lib'); import make_controls_record as m, record_common as rc; "
                "assert m.mc_stats is rc.mc_stats, 'mc_stats must come from record_common'; "
                "assert 'make_record' not in sys.modules, 'make_record still imported'; "
                "assert 'snm_from_artifacts' not in sys.modules, 'the pinned extractor is loaded at import time'")
        r = subprocess.run([sys.executable, "-I", "-c", code], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class BitcellRecordEvidence(unittest.TestCase):
    """Replay the archived bitcell reports with a fixed SNM result for the unarchived waveforms."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.ev = self.tmp / "ev"
        self.out = self.tmp / "record.md"
        self.original = REPO / "sim/bitcell/corners/20261018-040941-91ba071"
        self.inputs = {}
        for archive in self.original.glob("*.json.gz"):
            path = self.tmp / archive.stem
            with gzip.open(archive) as f:
                path.write_bytes(f.read())
            self.inputs[path.stem] = str(path)
        self.argv = ["make_record.py", "--id", "fixture", "--out", str(self.out), "--evidence", str(self.ev),
                     "--read", self.inputs["read_snm_corners.report"], str(self.tmp / "read"),
                     "--hold", self.inputs["hold_snm_corners.report"], str(self.tmp / "hold"),
                     "--write", self.inputs["write_trip_corners.report"],
                     "--mc-report-read", self.inputs["mc_read_snm.report0"],
                     "--mc-report-hold", self.inputs["mc_hold_snm.report0"]]
        self.argv += ["--mc-read", str(self.tmp / "mc-read"), "--mc-hold", str(self.tmp / "mc-hold")]
        sample = self.tmp / "mc-read/tt_mm_1p620V_25C_mc0"
        sample.mkdir(parents=True)
        (sample / "waveform.raw.json").write_text("{}")
        for patch in (mock.patch.object(sys, "argv", self.argv),
                      mock.patch.object(make_record, "git_short_sha", return_value="fixture"),
                      mock.patch.object(make_record.sa, "snm_for", return_value=((0.1, 0.2), (0.3, 0.4)))):
            patch.start()
            self.addCleanup(patch.stop)

    def test_load_each_report_once(self):
        # The same input can also be requested under two numbered archive names.
        self.argv.insert(self.argv.index("--mc-report-hold"), self.inputs["mc_read_snm.report0"])
        with mock.patch.object(json, "load", wraps=json.load) as loads:
            make_record.main()
        self.assertCountEqual([str(call.args[0].name) for call in loads.call_args_list],
                              [*self.inputs.values(), str(REPO / "design/bitcell/sizing.json")])

    def test_reproduce_archives_and_record_rows(self):
        make_record.main()
        self.assertCountEqual([p.name for p in self.ev.iterdir()], [p.name for p in self.original.glob("*.json.gz")])
        for p in self.ev.iterdir():
            self.assertEqual(p.read_bytes(), (self.original / p.name).read_bytes(), p.name)
        lines = self.out.read_text().splitlines()
        self.assertIn("| tt/1.620V/-40C | 0.3000 | 0.1000 | 0.3000 | 0.1000 | 0.506 (10) |", lines)
        self.assertIn("- write trip minimum 0.203 V at fs/1.620V/125C; "
                      "corners with no flip or a non-monotone ladder: none", lines)
        self.assertEqual(lines.count("- n=60 samples per point, seed=20261018, vary=mismatch, "
                                     "k_sigma=3.0; merged report `ev/` (gz)"), 2)

    def assert_missing_environment_refused(self, name):
        path = pathlib.Path(self.inputs[name])
        report = json.loads(path.read_bytes())
        del report["environment"]
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(KeyError, "environment"):
            make_record.main()
        self.assertFalse(self.ev.exists())
        self.assertFalse(self.out.exists())

    def test_missing_read_environment_leaves_no_output(self):
        self.assert_missing_environment_refused("read_snm_corners.report")

    def test_missing_mc_environment_leaves_no_output(self):
        self.assert_missing_environment_refused("mc_read_snm.report0")

    def test_mc_report_without_artifacts_still_requires_environment(self):
        del self.argv[self.argv.index("--mc-read"):]
        self.assert_missing_environment_refused("mc_read_snm.report0")

    def test_mc_statistics_failure_leaves_no_output(self):
        with mock.patch.object(make_record, "mc_stats", side_effect=ValueError("MC statistics failed")):
            with self.assertRaisesRegex(ValueError, "MC statistics failed"):
                make_record.main()
        self.assertFalse(self.ev.exists())
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
