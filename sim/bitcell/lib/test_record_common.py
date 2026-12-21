#!/usr/bin/env python3
"""PDK-free tests for the write-trip ladder seam: python3 -I sim/bitcell/lib/test_record_common.py

The ladder length is a producer/consumer seam: make_tb.py emits the ladder, record_common.write_ladder
validates it, and a disagreement between the two used to be reported as a write-margin failure (a record
asserting the cell never flips) rather than as the tooling error it is. These tests hold both halves of
the fix: the length is declared once (issue #76), and a length that is not LADDER is loud.
"""
import gzip
import json
import math
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))  # -I drops the script dir
import make_tb  # noqa: E402
import record_common as rc  # noqa: E402
import tb_common  # noqa: E402

# make_record and make_column_record -> snm_from_artifacts load the pinned gf180-sram SNM extractor
# (sim/build/pinned/, fetched by fetch_pinned.sh), which has nothing to do with the write-trip ladder and
# is not available in a PDK-free checkout. (make_controls_record no longer reaches it through make_record,
# issue #268; record_common.mc_stats imports it lazily.) An attribute-less stub keeps this suite PDK-free
# and still fails loudly if anything under test ever actually reaches for the extractor -- except for the
# file access itself: snm_for keeps the real function's open/json.load so a missing or unparseable
# waveform.raw.json raises exactly what the real writer would (issue #174).
_stub_sfa = types.ModuleType("snm_from_artifacts")


def _stub_snm_for(path, pair):
    json.load(open(path))
    raise RuntimeError("stub snm_from_artifacts.snm_for: pinned extractor not under test")


_stub_sfa.snm_for = _stub_snm_for
sys.modules.setdefault("snm_from_artifacts", _stub_sfa)
sys.path.insert(0, str(HERE.parents[1] / "column/lib"))  # make_column_record's own directory
import make_column_record  # noqa: E402
import make_controls_record  # noqa: E402
import make_record  # noqa: E402
import make_write_mc_record  # noqa: E402

ref_kstar = make_controls_record.ref_kstar


def corner(values, corner_id="tt/1.800V/25C", vdd=1.8):
    """A `klt sim` report corner carrying `values` as the q00.. write-trip measurements."""
    return {"corner_id": corner_id, "supply_v": {"vvdd": vdd},
            "measurements": [{"name": f"q{k:02d}", "value": v} for k, v in enumerate(values)]}


def flips_at(n, kstar, vdd=1.8):
    """Ladder values for a cell that flips at levels 0..kstar and holds above (monotone)."""
    return [0.0 if k <= kstar else vdd for k in range(n)]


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


# The two corners every populated column fixture corner set is built from (process, VDD, T).
COLUMN_CORNERS = (("tt", 1.8, 25), ("ss", 1.6, -40))


def column_corner(proc, vdd, temp, values):
    """A `klt sim` report corner carrying `values` ({name: value}) as its measurements, named
    the way the writer's cname() spells it (<process>/<vvdd>V/<temp>C)."""
    return {"corner_id": f"{proc}/{vdd:.3f}V/{temp}C", "process": proc, "supply_v": {"vvdd": vdd},
            "temperature_c": temp, "measurements": [{"name": k, "value": v} for k, v in values.items()]}


def column_read_corner(proc, vdd, temp, dmin_k, want, dv, bump, hs):
    """A read-bench corner whose ladder first passes at trial `dmin_k` and passes at every later
    trial: every trial before it reads wrongly (DOUT and Q both at the wrong rail), so
    ladder_min(ok) is `dmin_k` and `fail@0` / `state kept` have both outcomes in one fixture."""
    ms = {}
    for k in range(len(make_column_record.gen.READ_D)):
        rail = (1.0 if want else 0.0) if k >= dmin_k else (0.0 if want else vdd)
        ms[f"dout{k:02d}"] = rail
        ms[f"q{k:02d}"] = rail
        ms[f"dv{k:02d}"] = dv
    ms.update(bump=bump, hs1=hs[0], hs2=hs[1])
    return column_corner(proc, vdd, temp, ms)


def column_write_corner(proc, vdd, temp, wmin_k, want):
    """A write-bench corner whose ladder first writes the cell at trial `wmin_k` and at every
    later trial (None = never, the negative control's shape: WEN held low, the cell keeps
    its stored 1 whichever value DIN carries)."""
    ms = {}
    for k in range(len(make_column_record.gen.WRITE_W)):
        wrote = wmin_k is not None and k >= wmin_k
        ms[f"q{k:02d}"] = (1.0 if want else 0.0) if wrote else (0.0 if want else vdd)
    ms.update(hs1=vdd, hs2=vdd)
    return column_corner(proc, vdd, temp, ms)


def column_read1_waveform(n):
    """A read-1 corner's waveform.raw.json (time in s, as ngspice writes it) with `n` SAE rising
    edges 10 ns apart, DOUT rising from 0 to 1.0 V over the 0.3 ns after each one: the writer's
    crossing() puts the first DOUT 50 % crossing 0.27 ns after the first SAE rise."""
    pts = []
    for k in range(n):
        pts += [[(10 * k) * 1e-9, 0.0, 0.0], [(10 * k + 0.5) * 1e-9, 1.0, 0.0],
                [(10 * k + 0.8) * 1e-9, 1.0, 1.0], [(10 * k + 9.0) * 1e-9, 0.0, 1.0]]
    return {"variables": [{"name": "time"}, {"name": "v(sae)"}, {"name": "v(dout)"}], "points": pts}


def column_stub_snm_for(path, pair):
    """Stand-in for snm_from_artifacts.snm_for over the column fixture: reads the corner's
    waveform.raw.json (a missing or unparseable one raises exactly what the real extractor's
    open/json.load would, like _stub_snm_for) and answers the (pinned, eye) pairs the fixture
    stored in it, so the SNM tables hold values without the pinned extractor."""
    wf = json.load(open(path))
    return tuple(wf["pinned"]), tuple(wf["eye"])


def column_fixture(tmp):
    """A complete, populated column-bench scratch for make_column_record.py: every bench in the
    writer's ordered roster (make_column_record.BENCHES, the module-level name the writer itself
    loads and gzips in) carries a parseable report, and the seven transient and SNM benches carry
    two real-shaped corners each so the writer's read, write and SNM tables all hold values (the
    four Monte Carlo benches are loaded and archived only). Returns (argv, scratch, ev, reps):
    the writer's argv and `reps`, bench -> the fixture report both the tables and the archives
    must derive from (issue #280).

    The corners are COLUMN_CORNERS: tt/1.800V/25C and ss/1.600V/-40C, the latter's read and
    write ladders first passing at a later trial, so d_min and w_min index into the ladder rather
    than sitting at step 0, and its write1 never completing (the NONE row). Read 1's first corner
    carries a waveform (t_sa = 0.27 ns) and its second none (tsa=None, the supported absent case,
    #176); the SNM benches' waveform files carry the stubbed extraction result.
    """
    tmp = pathlib.Path(tmp)
    scratch = tmp / "scratch"
    scratch.mkdir()
    for b in make_column_record.BENCHES:
        (scratch / f"{b}.json").write_text('{"corners": [], "environment": {}}')
    (proc, vdd, temp), (proc2, vdd2, temp2) = COLUMN_CORNERS
    snm = {"col_read_snm": ((0.30, 0.35, 0.40, 0.45), (0.22, 0.26, 0.31, 0.36)),
           "col_hold_snm": ((0.28, 0.33, 0.37, 0.41), (0.20, 0.24, 0.29, 0.33))}
    corners = {
        "col_read0": [column_read_corner(proc, vdd, temp, 0, 0, 0.12, 0.05, (vdd, vdd)),
                      column_read_corner(proc2, vdd2, temp2, 4, 0, 0.08, 0.10, (vdd2, vdd2))],
        "col_read1": [column_read_corner(proc, vdd, temp, 0, 1, 0.15, 0.06, (1.79, 1.80)),
                      column_read_corner(proc2, vdd2, temp2, 2, 1, 0.09, 0.10, (1.58, 1.60))],
        "col_write0": [column_write_corner(proc, vdd, temp, 0, 0), column_write_corner(proc2, vdd2, temp2, 5, 0)],
        "col_write1": [column_write_corner(proc, vdd, temp, 3, 1), column_write_corner(proc2, vdd2, temp2, None, 1)],
        "col_write0_nowen": [column_write_corner(proc, vdd, temp, None, 0), column_write_corner(proc2, vdd2, temp2, None, 0)],
        "col_read_snm": [column_corner(proc, vdd, temp, {}), column_corner(proc2, vdd2, temp2, {})],
        "col_hold_snm": [column_corner(proc, vdd, temp, {}), column_corner(proc2, vdd2, temp2, {})],
    }
    reps = {}
    for b in make_column_record.BENCHES:
        rep = {"corners": corners.get(b, []), "environment": {}}
        reps[b] = rep
        (scratch / f"{b}.json").write_text(json.dumps(rep))
    n = len(make_column_record.gen.READ_D)
    for b, cs in corners.items():
        for j, c in enumerate(cs):
            d = scratch / b / rc.dirname(c["corner_id"])
            d.mkdir(parents=True)
            if b == "col_read1" and j == 0:
                (d / "waveform.raw.json").write_text(json.dumps(column_read1_waveform(n)))
            elif b in snm:
                plo, phi, elo, ehi = snm[b][j]
                (d / "waveform.raw.json").write_text(json.dumps({"pinned": [plo, phi], "eye": [elo, ehi]}))
    argv = ["make_column_record.py", "--id", "fixture", "--out", str(tmp / "record.md"),
            "--evidence", str(tmp / "ev"), "--scratch", str(scratch)]
    return argv, scratch, tmp / "ev", reps


class DeclaredOnce(unittest.TestCase):
    """Issue #76: one declaration, so the emitter and the validator cannot drift apart."""

    def test_all_sides_share_one_object(self):
        self.assertIs(rc.LADDER, tb_common.LADDER)
        self.assertIs(make_tb.LADDER, tb_common.LADDER)

    def test_only_tb_common_assigns_ladder(self):
        assign = re.compile(r"^LADDER\s*=", re.M)
        self.assertTrue(assign.search((HERE / "tb_common.py").read_text()),
                        "tb_common.py must be the one place LADDER is assigned")
        for name in ("make_tb.py", "record_common.py", "make_record.py",
                     "make_write_mc_record.py", "make_controls_record.py"):
            with self.subTest(module=name):
                self.assertIsNone(assign.search((HERE / name).read_text()),
                                  f"{name} re-declares LADDER; it must import it")

    def test_committed_request_matches_the_declared_length(self):
        """The one gate CI runs over the benches (make_tb.py --check) now sees the same length as the records."""
        req = json.loads((REPO / "sim/bitcell/requests/write_trip_corners.request.json").read_text())
        names = sorted(m["name"] for m in req["measurements"])
        self.assertEqual(names, [f"q{k:02d}" for k in range(tb_common.LADDER)])
        self.assertEqual(req["analysis"]["args"], f"0.02n {tb_common.LADDER * make_tb.TRIAL_NS:g}n")


class WrongLengthIsLoud(unittest.TestCase):
    """A ladder of the wrong length is a tooling error, never a margin result."""

    def test_wrong_length_is_not_the_unit_failure_signal(self):
        """The defect this closes: a wrong length returned the same None that means "this unit failed",
        so a tooling mismatch was published as a write-margin failure (a record asserting no flip)."""
        n = rc.LADDER + 8
        try:
            got = rc.write_ladder(corner(flips_at(n, 10)))
        except ValueError:
            return  # distinguished from a unit failure
        self.fail(f"a {n}-level ladder returned {got!r}, the same signal a failed unit returns")

    def test_too_many_levels_raises(self):
        with self.assertRaises(rc.LadderLengthError) as cm:
            rc.write_ladder(corner(flips_at(rc.LADDER + 8, 10)))
        msg = str(cm.exception)
        self.assertIn(str(rc.LADDER + 8), msg)
        self.assertIn(f"LADDER={rc.LADDER}", msg)
        self.assertIn("not a write-margin failure", msg)

    def test_too_few_levels_raises(self):
        with self.assertRaises(rc.LadderLengthError):
            rc.write_ladder(corner(flips_at(rc.LADDER - 1, 10)))

    def test_is_a_value_error(self):
        """Subclassing ValueError keeps it an ordinary data error for anything catching broadly."""
        self.assertTrue(issubclass(rc.LadderLengthError, ValueError))


class MissingMeasurementIsAUnitFailure(unittest.TestCase):
    """The `None` contract the record generators rely on is unchanged: it means this unit failed."""

    def test_none_value_at_full_length_returns_none(self):
        q = flips_at(rc.LADDER, 10)
        q[17] = None
        self.assertIsNone(rc.write_ladder(corner(q)))

    def test_all_values_missing_returns_none(self):
        self.assertIsNone(rc.write_ladder(corner([None] * rc.LADDER)))


class ValidLadder(unittest.TestCase):
    def test_kstar_and_monotone(self):
        self.assertEqual(rc.write_ladder(corner(flips_at(rc.LADDER, 10))), (10, True, rc.LADDER))

    def test_no_flip_at_level_zero(self):
        self.assertEqual(rc.write_ladder(corner(flips_at(rc.LADDER, -1))), (-1, True, rc.LADDER))

    def test_non_monotone_is_reported_not_rejected(self):
        q = flips_at(rc.LADDER, 10)
        q[20] = 0.0  # flips again above the leading run
        self.assertEqual(rc.write_ladder(corner(q)), (10, False, rc.LADDER))

    def test_measurements_are_read_in_name_order_not_report_order(self):
        c = corner(flips_at(rc.LADDER, 10))
        c["measurements"].reverse()
        self.assertEqual(rc.write_ladder(c), (10, True, rc.LADDER))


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


class ProvenanceLookupsRefuse(unittest.TestCase):
    """git_short_sha / klt_version_local refuse instead of degrading (issue #103).

    A failed lookup returned "" (git) or a stderr diagnostic recorded as a "version" (klt), and both
    landed in append-only records that cannot be corrected in place. Every failure mode -- non-zero
    rc, rc 0 with empty stdout, binary missing from PATH -- must raise the one named ProvenanceError
    carrying the command, never a bare Exception or a blank field.
    """

    def stub_path(self, *scripts):
        """A temp dir on PATH holding stub executables: each script is a (name, body) pair."""
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for name, body in scripts:
            p = pathlib.Path(d.name) / name
            p.write_text(body)
            p.chmod(0o755)
        return d.name

    def assert_refuses(self, fn, *args):
        """The helper raises the named error (not a bare Exception) for the failure under test."""
        with self.assertRaises(rc.ProvenanceError):
            fn(*args)

    def test_git_nonzero_rc_raises_named_error(self):
        """A real failing git: GIT_DIR pointing nowhere gives rc 128, empty stdout, a diagnostic on stderr."""
        with mock.patch.dict(os.environ, {"GIT_DIR": "/nonexistent"}):
            self.assert_refuses(rc.git_short_sha, REPO)

    def test_klt_nonzero_rc_raises_named_error(self):
        """The '- klt: ;' shape: a klt that runs and exits non-zero with its diagnostic on stderr."""
        path = self.stub_path(("klt", "#!/bin/sh\necho 'stub: broken klt' >&2\nexit 129\n"))
        with mock.patch.dict(os.environ, {"PATH": path}):
            self.assert_refuses(rc.klt_version_local)

    def test_rc0_empty_stdout_raises_for_both(self):
        """An exit-0 lookup with nothing on stdout is half the defect; it must refuse too."""
        path = self.stub_path(("git", "#!/bin/sh\nexit 0\n"), ("klt", "#!/bin/sh\nexit 0\n"))
        with mock.patch.dict(os.environ, {"PATH": path}):
            for fn, args in ((rc.git_short_sha, (REPO,)), (rc.klt_version_local, ())):
                with self.subTest(helper=fn.__name__):
                    self.assert_refuses(fn, *args)

    def test_missing_binary_raises_for_both(self):
        """An absent binary must be the one named error, not a FileNotFoundError traceback by accident."""
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        with mock.patch.dict(os.environ, {"PATH": empty.name}):
            for fn, args in ((rc.git_short_sha, (REPO,)), (rc.klt_version_local, ())):
                with self.subTest(helper=fn.__name__):
                    self.assert_refuses(fn, *args)

    def test_error_carries_command_and_stderr_tail(self):
        path = self.stub_path(("klt", "#!/bin/sh\necho 'stub: diagnostic tail' >&2\nexit 3\n"))
        with mock.patch.dict(os.environ, {"PATH": path}):
            with self.assertRaises(rc.ProvenanceError) as cm:
                rc.klt_version_local()
        msg = str(cm.exception)
        self.assertIn("klt --version", msg)
        self.assertIn("stub: diagnostic tail", msg)
        self.assertIn("rc 3", msg)

    def test_success_paths_still_return_values(self):
        """The guard changes failures only: a working lookup returns what it always returned."""
        path = self.stub_path(("klt", "#!/bin/sh\necho 'klt 1.2.3'\n"))
        with mock.patch.dict(os.environ, {"PATH": path}):
            self.assertEqual(rc.klt_version_local(), "klt 1.2.3")
        sha = rc.git_short_sha(REPO)
        self.assertTrue(re.fullmatch(r"[0-9a-f]{7,}(-dirty)?", sha),
                        f"the real repo sha should resolve, got {sha!r}")


class DirtyTreeIsStamped(unittest.TestCase):
    """git_short_sha stamps a dirty tree `<sha>-dirty` instead of a commit that cannot reproduce the record (issue #151).

    A record generated from uncommitted code used to name plain HEAD -- a commit that does not
    contain the code that produced it -- and records are append-only, so the mis-attribution was
    permanent once merged (PR #139's `88af0fd` record is the concrete instance). Decision 0002:
    stamp the dirtiness visibly rather than refuse, so the fix+evidence-in-one-PR workflow keeps
    working and an un-reproducible stamp is honest about what it names.
    """

    def scratch_repo(self):
        """A throwaway git repo with one committed source file; returns its path."""
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        repo = pathlib.Path(d.name)
        git = ["git", "-C", str(repo)]
        subprocess.run(git + ["init", "-q"], check=True)
        (repo / "src").mkdir()
        (repo / "src" / "cell.py").write_text("a = 1\n")
        subprocess.run(git + ["add", "src"], check=True)
        subprocess.run(git + ["-c", "user.email=t@t", "-c", "user.name=t",
                              "commit", "-qm", "init"], check=True)
        return repo

    def rev_sha(self, repo):
        """HEAD's short sha, read directly rather than through the helper under test."""
        return subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, check=True).stdout.strip()

    def test_clean_tree_returns_bare_sha(self):
        repo = self.scratch_repo()
        self.assertEqual(rc.git_short_sha(repo), self.rev_sha(repo))

    def test_modified_tracked_file_stamps_dirty(self):
        """The defect this closes: an edit to a tracked source file changes the code HEAD names."""
        repo = self.scratch_repo()
        (repo / "src" / "cell.py").write_text("a = 2\n")
        self.assertEqual(rc.git_short_sha(repo), f"{self.rev_sha(repo)}-dirty")

    def test_untracked_source_file_stamps_dirty(self):
        """A new untracked source file is a real reproducibility gap; only gitignored scratch is exempt."""
        repo = self.scratch_repo()
        (repo / "src" / "new_cell.py").write_text("b = 1\n")
        self.assertEqual(rc.git_short_sha(repo), f"{self.rev_sha(repo)}-dirty")

    def test_user_config_cannot_silence_untracked_dirty(self):
        """status.showUntrackedFiles=no in ambient git config must not switch the untracked half of the check off (issue #186).

        The status probe inherited the ambient config's untracked-files default, so a user- or
        system-level `showUntrackedFiles = no` suppressed exactly the new-source-file half of the
        dirty decision and stamped a bare sha for a tree HEAD cannot reproduce -- the silent-clean
        direction the record stamps exist to make impossible. The helper passes
        --untracked-files=normal itself; the test proves the hostile config is live (a bare
        `git status --porcelain` under the same env lists nothing) and that the helper still
        stamps dirty. GIT_CONFIG_SYSTEM is pointed at /dev/null so the host's system config
        cannot mask the result either way.
        """
        repo = self.scratch_repo()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        hostile = pathlib.Path(d.name) / "gitconfig"
        hostile.write_text("[status]\n\tshowUntrackedFiles = no\n")
        saved = {k: os.environ.get(k) for k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM")}

        def restore_env():
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

        self.addCleanup(restore_env)
        os.environ["GIT_CONFIG_GLOBAL"] = str(hostile)
        os.environ["GIT_CONFIG_SYSTEM"] = os.devnull
        (repo / "src" / "new_cell.py").write_text("b = 1\n")
        bare = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                              capture_output=True, text=True, check=True).stdout
        self.assertEqual(bare, "", "hostile config is not live: untracked files are listed anyway")
        self.assertEqual(rc.git_short_sha(repo), f"{self.rev_sha(repo)}-dirty")

    def test_gitignored_scratch_output_is_not_dirty(self):
        repo = self.scratch_repo()
        (repo / ".gitignore").write_text("out/\n")
        subprocess.run(["git", "-C", str(repo), "add", ".gitignore"], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
                        "commit", "-qm", "ignore scratch"], check=True)
        (repo / "out").mkdir()
        (repo / "out" / "waveform.raw").write_text("simulator noise\n")
        self.assertEqual(rc.git_short_sha(repo), self.rev_sha(repo))

    def test_uncommitted_record_does_not_stamp_dirty(self):
        """An earlier uncommitted record in the same PR must not mark the next one dirty."""
        repo = self.scratch_repo()
        (repo / "records").mkdir()
        (repo / "records" / "draft.md").write_text("evidence written after the last commit\n")
        self.assertEqual(rc.git_short_sha(repo), self.rev_sha(repo))

    def test_failing_status_refuses_rather_than_reads_clean(self):
        """A git whose `status` fails must raise, never degrade to a clean stamp (same refusal class as #103).

        `_checked_output` cannot probe the dirty/clean split itself -- empty stdout IS the clean
        case -- so the status lookup needs its own rc check; this stub returns a valid sha but
        fails on `status`, the shape that would silently degrade to clean if the rc were dropped.
        """
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        g = pathlib.Path(d.name) / "git"
        g.write_text("#!/bin/sh\n"
                     "for a in \"$@\"; do [ \"$a\" = status ] && "
                     "{ echo 'stub: broken status' >&2; exit 128; }; done\n"
                     "echo deadbee\n")
        g.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": d.name}):
            with self.assertRaises(rc.ProvenanceError) as cm:
                rc.git_short_sha(REPO)
        msg = str(cm.exception)
        self.assertIn("status", msg)
        self.assertIn("rc 128", msg)
        self.assertIn("stub: broken status", msg)


class SaveGzJsonIsByteReproducible(unittest.TestCase):
    """Issue #104: the deterministic gzip-JSON write lives in one place and is held by tests.

    `mtime=0` plus sort_keys/indent is what makes a committed record artifact reproducible from
    its input; that invariant used to be spelled out inline in four generators and asserted
    nowhere, so a change to any part of it could land in some copies and not others. These tests
    hold the shared helper: every committed fixture replays byte-identically through it (at
    GzipFile's default compression level, which is part of the format -- no compresslevel argument
    exists to silently change the evidence bytes), the payload is exactly
    `json.dumps(scrub(obj), indent=1, sort_keys=True)`, and two writes of one object agree.
    """

    def replay(self, src):
        """save_gz_json(load(src)) into a temp dir -> bytes. The temp file keeps src's basename:
        GzipFile embeds the output basename in the header, so a differently named destination
        would differ in bytes without any format change."""
        with tempfile.TemporaryDirectory() as td:
            dst = pathlib.Path(td) / src.name
            rc.save_gz_json(dst, rc.load(src))
            return dst.read_bytes()

    def test_every_committed_artifact_replays_byte_identically(self):
        """The append-only evidence contract: committed artifacts are re-derivable from their inputs."""
        artifacts = sorted((REPO / "sim/bitcell/corners").glob("**/*.json.gz"))
        self.assertTrue(artifacts, "fixture discovery found nothing; the glob pattern broke")
        for src in artifacts:
            with self.subTest(artifact=str(src.relative_to(REPO))):
                self.assertEqual(self.replay(src), src.read_bytes())

    def test_payload_is_scrubbed_sorted_indent1(self):
        """The write is exactly the former inline shape, scrub included: host-absolute artifact
        paths are rewritten, dicts are key-sorted, indent is 1."""
        obj = {"b": [1, {"z": 2, "y": 3}], "a": {"k": 4},
               "p": "/tmp/scratch/klt-sim-x/waveform.raw.json", "q": "/home/u/klt-sim-run/report.json"}
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "o.json.gz"
            rc.save_gz_json(p, obj)
            raw = gzip.open(p).read().decode()
        self.assertEqual(raw, json.dumps(rc.scrub(obj), indent=1, sort_keys=True))
        self.assertNotIn("/tmp/scratch", raw)
        self.assertNotIn("/home/u/", raw)

    def test_two_writes_of_one_object_are_identical_bytes(self):
        """The mtime=0 guarantee held directly: no wall-clock timestamp ever reaches the header."""
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "o.json.gz"
            rc.save_gz_json(p, {"k": [1, 2, 3]})
            first = p.read_bytes()
            rc.save_gz_json(p, {"k": [1, 2, 3]})
            self.assertEqual(p.read_bytes(), first)


class RefusesBeforeWritingEvidence(unittest.TestCase):
    """Issue #129: every report a record needs is read before any evidence artifact is written.

    Three of the four writers used to interleave their report reads with their gzip writes, so a
    missing or unparseable report for bench N left the gzips for benches 0..N-1 on disk in the
    evidence directory the published record cites -- indistinguishable from a completed run until
    someone counts the files. The refusal must land zero .json.gz files; the pre-change
    interleaved shape leaves N-1 (the distinguishing measurement this class holds).

    Issue #172 extends the same refusal to the inputs that are not argv paths: the repo-tracked
    constants each writer still read after its gzip writes (design/bitcell/sizing.json in the two
    bitcell writers, the sim/column/requests/<bench>.request.json shas in the column writer).

    Issue #174 extends it once more to the per-corner waveform.raw.json artifacts the column
    writer reads through snm_rows after its eleven report gzips have landed.

    Issue #176 extends it to the read benches' waveform.raw.json (read_rows): present but
    unparseable refuses; absent stays a supported input (tsa=None), the wf.exists() guard.

    Issue #280 closes the last gap of that ordering: the read, write and SNM row helpers
    reopened seven of the eleven reports, the three write ones only after every archive had
    landed, so a write report that parsed but carried a corner without `supply_v` raised
    KeyError with all eleven .json.gz on disk and no record (the positive counterpart, one
    load per bench, is ColumnRecordLoadsEachBenchOnce).
    """

    def stub_provenance(self):
        """Hermetic provenance lookups (same shape as regenerate_controls_record): main()'s
        git/klt calls answer rc 0 with non-empty stdout so a refusal test fails on the report
        read it is about, never on a missing binary or a git-archive checkout."""
        fake = subprocess.CompletedProcess([], 0, stdout="stub", stderr="")
        p = mock.patch.object(subprocess, "run", return_value=fake)
        p.start()
        self.addCleanup(p.stop)

    def assert_refused(self, main_fn, argv, ev, exc, missing=None):
        """main() refuses with `exc` and leaves zero .json.gz in the evidence directory.
        With `missing`, the refusal must name exactly that path (FileNotFoundError's
        filename): a fixture that omits the wrong input, or a writer that stops one
        input short of the intended one, fails here instead of passing on any
        FileNotFoundError (issue #213's stale-fixture hole)."""
        self.stub_provenance()
        ev = pathlib.Path(ev)
        with mock.patch.object(sys, "argv", argv):
            with self.assertRaises(exc) as raised:
                main_fn()
        if missing is not None:
            self.assertEqual(getattr(raised.exception, "filename", None), str(missing),
                             f"refusal names {getattr(raised.exception, 'filename', None)!r}, "
                             f"not the intended missing input")
        left = sorted(p.name for p in ev.glob("*.json.gz")) if ev.exists() else []
        self.assertEqual(left, [], f"refusal left evidence behind: {left}")

    @staticmethod
    def make_record_argv(tmp, mc_body):
        """Full make_record.py argv with an `--mc-report-read` file holding `mc_body`
        ('{' = truncated); the read/hold/write reports are minimal but parseable."""
        tmp = pathlib.Path(tmp)
        for nm in ("read", "hold"):
            (tmp / f"{nm}.json").write_text('{"corners": [], "environment": {}}')
        (tmp / "write.json").write_text('{"corners": [], "environment": {}}')
        if mc_body is not None:
            (tmp / "mc-read.json").write_text(mc_body)
        return ["make_record.py", "--id", "refuse", "--out", str(tmp / "record.md"),
                "--evidence", str(tmp / "ev"),
                "--read", str(tmp / "read.json"), str(tmp / "a-read"),
                "--hold", str(tmp / "hold.json"), str(tmp / "a-hold"),
                "--write", str(tmp / "write.json"),
                "--mc-report-read", str(tmp / "mc-read.json")], tmp / "ev"

    def test_make_record_missing_mc_report_writes_nothing(self):
        """The orphan window: three primary gzips used to land before the MC reports were read."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev = self.make_record_argv(td, None)
            self.assert_refused(make_record.main, argv, ev, FileNotFoundError)

    def test_make_record_unparseable_mc_report_writes_nothing(self):
        """The other reachable shape: the MC report exists but is truncated JSON."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev = self.make_record_argv(td, "{")
            self.assert_refused(make_record.main, argv, ev, json.JSONDecodeError)

    def controls_argv(self, tmp, base_body):
        """make_controls_record.py argv whose `--base-reports` file holds `base_body`
        (None = absent). det/neg/det-ref exist; --neg-read/--neg-hold are omitted."""
        tmp = pathlib.Path(tmp)
        for nm in ("det", "neg"):
            (tmp / f"{nm}.json").write_text('{"corners": [], "environment": {}}')
        (tmp / "detref.json").write_text('{"corners": [], "environment": {}}')
        (tmp / "base.md").write_text("## stub\n")
        if base_body is not None:
            (tmp / "base.json").write_text(base_body)
        return ["make_controls_record.py", "--id", "refuse", "--out", str(tmp / "record.md"),
                "--evidence", str(tmp / "ev"), "--base-record", str(tmp / "base.md"),
                "--base-reports", str(tmp / "base.json"),
                "--det-ref", str(tmp / "detref.json"),
                "--det", str(tmp / "det.json"), "--neg", str(tmp / "neg.json")], tmp / "ev"

    def test_controls_missing_base_report_writes_nothing(self):
        """--base-reports is read after every keep() pre-change: the det/neg gzips orphan."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev = self.controls_argv(td, None)
            self.assert_refused(make_controls_record.main, argv, ev, FileNotFoundError)

    def test_controls_unparseable_det_ref_writes_nothing(self):
        """A truncated --det-ref (read last pre-change) must refuse with all gzips unwritten."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev = self.controls_argv(td, '{"corners": [], "environment": {}}')
            (pathlib.Path(td) / "detref.json").write_text("{")
            self.assert_refused(make_controls_record.main, argv, ev, json.JSONDecodeError)

    def test_controls_missing_base_record_writes_nothing(self):
        """--base-record was still read after the mkdir until #168: the det/neg gzips orphan."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev = self.controls_argv(td, '{"corners": [], "environment": {}}')
            (pathlib.Path(td) / "base.md").unlink()
            self.assert_refused(make_controls_record.main, argv, ev, FileNotFoundError)

    def test_controls_missing_job_log_writes_nothing(self):
        """A --job-log stderr file that does not exist must refuse before the mkdir (#168)."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev = self.controls_argv(td, '{"corners": [], "environment": {}}')
            argv += ["--job-log", f"det={pathlib.Path(td) / 'det.log'}"]
            self.assert_refused(make_controls_record.main, argv, ev, FileNotFoundError)

    def test_controls_job_log_missing_last_file_writes_nothing(self):
        """Several --job-log files with only the last one missing: the earlier ones are read
        but no gzip may land (all reads complete before the mkdir)."""
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            argv, ev = self.controls_argv(td, '{"corners": [], "environment": {}}')
            for nm in ("det", "neg"):
                (tmp / f"{nm}.log").write_text("batch job klt-sim-deadbeef submitting\n")
            argv += ["--job-log", f"det={tmp / 'det.log'}", f"neg={tmp / 'neg.log'}",
                     f"neg-read={tmp / 'missing.log'}"]
            self.assert_refused(make_controls_record.main, argv, ev, FileNotFoundError)

    def column_scratch(self, tmp):
        """make_column_record.py argv over a complete scratch: every bench in the writer's
        ordered roster (make_column_record.BENCHES, the module-level name the writer itself
        loads and gzips in) carries an empty-corner report. Each case removes or replaces
        its intended input on top of this; the roster is the writer's own, so no test-side
        copy can drift from it (issue #213)."""
        tmp = pathlib.Path(tmp)
        scratch = tmp / "scratch"
        scratch.mkdir()
        for b in make_column_record.BENCHES:
            (scratch / f"{b}.json").write_text('{"corners": [], "environment": {}}')
        return ["make_column_record.py", "--id", "refuse", "--out", str(tmp / "record.md"),
                "--evidence", str(tmp / "ev"), "--scratch", str(scratch)], scratch, tmp / "ev"

    def column_argv(self, tmp, missing_or_body):
        """The complete scratch except that `col_write0.json` (bench 3 of 11) holds
        `missing_or_body` (None = absent, str = content); returns the bench's path so
        the missing case can assert the refusal names it."""
        argv, scratch, ev = self.column_scratch(tmp)
        bench = scratch / "col_write0.json"
        if missing_or_body is None:
            bench.unlink()
        else:
            bench.write_text(missing_or_body)
        return argv, ev, bench

    def test_column_missing_bench_writes_nothing(self):
        """The README's manual invocation against a scratch missing bench 3: pre-change leaves
        col_read0/col_read1 gzips behind."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev, missing = self.column_argv(td, None)
            self.assert_refused(make_column_record.main, argv, ev, FileNotFoundError, missing)

    def test_column_unparseable_bench_writes_nothing(self):
        """A truncated bench report (present but malformed) refuses the same way."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev, _ = self.column_argv(td, "{")
            self.assert_refused(make_column_record.main, argv, ev, json.JSONDecodeError)

    def column_snm_argv(self, tmp, wf_body):
        """The complete scratch with `col_read_snm`'s report replaced by one carrying a single
        corner, whose `waveform.raw.json` artifact holds `wf_body` (None = absent, str =
        content); every other bench stays an empty-corner report, so the only reachable
        refusal is the SNM waveform read. Returns the waveform's path so the missing case
        can assert the refusal names it."""
        argv, scratch, ev = self.column_scratch(tmp)
        corner = ('{"corner_id": "tt/1.800V/25C", "process": "tt", "supply_v": {"vvdd": 1.8},'
                  ' "temperature_c": 25, "measurements": []}')
        (scratch / "col_read_snm.json").write_text(f'{{"corners": [{corner}], "environment": {{}}}}')
        d = scratch / "col_read_snm" / rc.dirname("tt/1.800V/25C")
        d.mkdir(parents=True)
        wf = d / "waveform.raw.json"
        if wf_body is not None:
            wf.write_text(wf_body)
        return argv, ev, wf

    def test_column_missing_snm_waveform_writes_nothing(self):
        """A missing SNM-corner waveform.raw.json is an input too: pre-#174 it raised after
        all eleven report gzips had landed (the distinguishing measurement: 11 left)."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev, missing = self.column_snm_argv(td, None)
            self.assert_refused(make_column_record.main, argv, ev, FileNotFoundError, missing)

    def test_column_unparseable_snm_waveform_writes_nothing(self):
        """A truncated waveform artifact (present but malformed) refuses the same way."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev, _ = self.column_snm_argv(td, "{")
            self.assert_refused(make_column_record.main, argv, ev, json.JSONDecodeError)

    def column_read1_argv(self, tmp, wf_body):
        """The complete scratch with `col_read1`'s report replaced by one carrying a single
        corner with a full passing read-1 measurement set over `gen.READ_D` (so
        `ladder_min(ok)` is 0 and `read_rows` reaches the corner's `waveform.raw.json`
        artifact, holding `wf_body`: None = absent, str = content); every other bench
        stays an empty-corner report, so the only reachable refusal on the read benches
        is this waveform read (`col_read0` cannot reach it: the `want == 1` guard)."""
        argv, scratch, ev = self.column_scratch(tmp)
        vdd, n = 1.8, len(make_column_record.gen.READ_D)
        ms = [{"name": f"dout{k:02d}", "value": 1.0} for k in range(n)]
        ms += [{"name": f"q{k:02d}", "value": 1.0} for k in range(n)]
        ms += [{"name": f"dv{k:02d}", "value": 0.1} for k in range(n)]
        ms += [{"name": nm, "value": v} for nm, v in (("bump", 0.0), ("hs1", vdd), ("hs2", vdd))]
        corner = ('{"corner_id": "tt/1.800V/25C", "process": "tt", "supply_v": {"vvdd": 1.8},'
                  f' "temperature_c": 25, "measurements": {json.dumps(ms)}}}')
        (scratch / "col_read1.json").write_text(f'{{"corners": [{corner}], "environment": {{}}}}')
        d = scratch / "col_read1" / rc.dirname("tt/1.800V/25C")
        d.mkdir(parents=True)
        wf = d / "waveform.raw.json"
        if wf_body is not None:
            wf.write_text(wf_body)
        return argv, ev, wf

    def test_column_unparseable_read1_waveform_writes_nothing(self):
        """A truncated read-1 waveform artifact (present but malformed) is an input too (#176):
        the read_rows hoist makes it refuse before any of the eleven report gzips land."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev, _ = self.column_read1_argv(td, "{")
            self.assert_refused(make_column_record.main, argv, ev, json.JSONDecodeError)

    def test_column_read1_absent_waveform_yields_tsa_none(self):
        """The positive counterpart the wf.exists() guard exists for (#176): a read-1 corner
        with NO waveform artifact is a supported input, not a refusal -- the row lands with
        tsa=None and the rest of the measurement set intact."""
        with tempfile.TemporaryDirectory() as td:
            argv, _, _ = self.column_read1_argv(td, None)
            scratch = pathlib.Path(argv[argv.index("--scratch") + 1])
            rows = make_column_record.read_rows(scratch, "col_read1", make_column_record.load_bench(scratch, "col_read1"))
            (cid, x), = rows
            self.assertEqual(cid, "tt/1.800V/25C")
            self.assertEqual(x["dmin"], make_column_record.gen.READ_D[0])
            self.assertIsNone(x["tsa"])
            self.assertFalse(x["low_fail"])
            self.assertTrue(x["all_state_ok"])
            self.assertEqual(x["dv"], 0.1)
            self.assertEqual(x["bump"], 0.0)
            self.assertEqual(x["hs"], (1.8, 1.8))
            self.assertEqual(x["vdd"], 1.8)

    def test_column_malformed_write_corner_writes_nothing(self):
        """Issue #280: a write report that parses but carries a corner without `supply_v` used to
        raise KeyError in write_rows -- a reopen that ran after the mkdir and all eleven report
        gzips had landed, so the evidence directory was left full with no Markdown record beside
        it (the distinguishing measurement: 11 left, pre-change). The write rows are now derived
        from the already-loaded reports before the mkdir: neither the evidence directory nor the
        record is created at all."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev, _ = self.column_argv(
                td, '{"corners": [{"corner_id": "tt/1.800V/25C", "measurements": []}], "environment": {}}')
            self.assert_refused(make_column_record.main, argv, ev, KeyError)
            self.assertFalse(ev.exists(), "refusal created the evidence directory")
            self.assertFalse((pathlib.Path(td) / "record.md").exists(), "refusal wrote the record")

    @staticmethod
    def sizing_repo(tmp, body):
        """A stub repo whose tracked `design/bitcell/sizing.json` holds `body` ('{' = truncated):
        the constant all three other writers read for the provenance lines."""
        repo = pathlib.Path(tmp) / "stub-repo"
        (repo / "design" / "bitcell").mkdir(parents=True)
        (repo / "design" / "bitcell" / "sizing.json").write_text(body)
        return repo

    def test_make_record_unparseable_sizing_writes_nothing(self):
        """The repo-tracked sizing constant is still read after the mkdir pre-#172: the four
        report gzips orphan even with every report input present and parseable."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev = self.make_record_argv(td, '{"corners": [], "environment": {}}')
            with mock.patch.object(make_record, "repo", self.sizing_repo(td, "{")):
                self.assert_refused(make_record.main, argv, ev, json.JSONDecodeError)

    def test_make_record_missing_request_writes_nothing(self):
        """The three sim/bitcell/requests/<bench>.request.json sha lookups ran after the gzip
        writes too (pre-#172, missed by the issue's sizing-only enumeration): one missing
        request file orphans all four report gzips."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev = self.make_record_argv(td, '{"corners": [], "environment": {}}')
            repo = self.sizing_repo(td, (REPO / "design" / "bitcell" / "sizing.json").read_text())
            requests = repo / "sim" / "bitcell" / "requests"
            requests.mkdir(parents=True)
            for req in ("read_snm_corners", "hold_snm_corners"):  # write_trip_corners missing
                (requests / f"{req}.request.json").write_text("{}")
            with mock.patch.object(make_record, "repo", repo):
                self.assert_refused(make_record.main, argv, ev, FileNotFoundError)

    @staticmethod
    def write_mc_argv(tmp):
        """make_write_mc_record.py argv with two parseable reports: the base plus one new one
        (a single report writes no gzip at all, so the orphan would go unnoticed)."""
        tmp = pathlib.Path(tmp)
        body = '{"corners": [], "environment": {}}'
        (tmp / "base.json").write_text(body)
        (tmp / "new.json").write_text(body)
        return ["make_write_mc_record.py", "--id", "refuse", "--out", str(tmp / "record.md"),
                "--evidence", str(tmp / "ev"),
                "--report", str(tmp / "base.json"), str(tmp / "new.json")], tmp / "ev"

    def test_write_mc_unparseable_sizing_writes_nothing(self):
        """Same shape one writer later: the sizing constant is read after the new report's gzip
        landed pre-#172, so that gzip orphans."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev = self.write_mc_argv(td)
            with mock.patch.object(make_write_mc_record, "repo", self.sizing_repo(td, "{")):
                self.assert_refused(make_write_mc_record.main, argv, ev, json.JSONDecodeError)

    def test_write_mc_empty_merged_corners_writes_nothing(self):
        """Every input report has zero corners: the record would claim '0 of 0 valid samples failed
        to flip' and n valid samples at every point over an empty Results table. Refused before
        any evidence or record lands (an empty report merged with a populated one stays valid)."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev = self.write_mc_argv(td)
            with mock.patch.object(make_write_mc_record, "repo", self.sizing_repo(td, "{}")):
                self.assert_refused(make_write_mc_record.main, argv, ev, ValueError)
            self.assertFalse((pathlib.Path(td) / "record.md").exists())

    def test_column_missing_request_writes_nothing(self):
        """One `sim/column/requests/<bench>.request.json` missing among eleven: its sha256
        lookup ran after all eleven bench gzips landed pre-#172 (the issue's edge case).
        The request roster is the writer's own BENCHES with col_write0 removed by name, and
        the refusal must name col_write0's path: a fixture that omits a different request
        instead (issue #213's stale-fixture hole) fails on the filename mismatch."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev, _ = self.column_argv(td, '{"corners": [], "environment": {}}')
            repo = self.sizing_repo(td, "{}")
            requests = repo / "sim" / "column" / "requests"
            requests.mkdir(parents=True)
            for b in make_column_record.BENCHES:  # col_write0's request file is the missing one
                if b != "col_write0":
                    (requests / f"{b}.request.json").write_text("{}")
            with mock.patch.object(make_column_record, "repo", repo):
                self.assert_refused(make_column_record.main, argv, ev, FileNotFoundError,
                                    requests / "col_write0.request.json")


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


class ColumnRecordLoadsEachBenchOnce(unittest.TestCase):
    """Issue #280: the column writer's tables and archives derive from one read per bench.

    The writer loads its eleven bench reports into `reps` for the archives, and the read, write
    and SNM row helpers used to reopen seven of them -- the three write ones only after every
    archive had landed -- so a table and its archived input could describe different reads of
    the same scratch file (a scratch copy removed between the two reads left all eleven archives
    with no record; the malformed-corner refusal is
    RefusesBeforeWritingEvidence.test_column_malformed_write_corner_writes_nothing). The
    helpers now take the loaded report and return only the rows, and the write tables are built
    before the evidence directory exists.
    """

    def setUp(self):
        """Run the writer over column_fixture with the SNM extraction stubbed and every report
        load counted (a wrapper around the real record_common.load, so the loads really
        happen); the provenance lookups answer rc 0 (same shape as stub_provenance)."""
        fake = subprocess.CompletedProcess([], 0, stdout="stub", stderr="")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.argv, self.scratch, self.ev, self.reps = column_fixture(tmp.name)
        with mock.patch.object(subprocess, "run", return_value=fake), \
                mock.patch.object(make_column_record.sa, "snm_for", column_stub_snm_for), \
                mock.patch.object(make_column_record, "load", wraps=rc.load) as loads, \
                mock.patch.object(sys, "argv", self.argv):
            make_column_record.main()
        self.loads = [pathlib.Path(c.args[0]).name for c in loads.call_args_list]
        self.record = (self.tmp / "record.md").read_text()

    def test_each_bench_loaded_once_in_roster_order(self):
        """Pre-change: 18 loads for the 11 inputs -- the roster, then the seven row-helper
        reopens (read0, read1, read_snm, hold_snm, write0, write1, write0_nowen)."""
        self.assertEqual(self.loads, [f"{b}.json" for b in make_column_record.BENCHES])

    def test_archives_are_the_loaded_reports(self):
        """Every archive is the byte-reproducible gzip-JSON of the very report object the tables
        were built from (one read, so the two can never disagree). The reference is written
        under the same basename: gzip stores it in the header, so a differently named file
        would never compare byte-equal."""
        refdir = self.tmp / "ref"
        refdir.mkdir()
        for b in make_column_record.BENCHES:
            ref = refdir / f"{b}.report.json.gz"
            rc.save_gz_json(ref, self.reps[b])
            self.assertEqual((self.ev / f"{b}.report.json.gz").read_bytes(), ref.read_bytes(), b)
        self.assertEqual(sorted(p.name for p in self.ev.iterdir()),
                         sorted(f"{b}.report.json.gz" for b in make_column_record.BENCHES))

    def test_tables_hold_the_fixture_values(self):
        """The read, write, negative-control, SNM and summary lines the pre-change writer
        produced over this same fixture: the refactor moves when the rows are built, not what
        they say. Every row carries the later-trial d_min / w_min of the ss corner, the NONE
        write, the 0.27 ns t_sa of the one read-1 corner with a waveform and the `-` of the
        one without."""
        lines = self.record.splitlines()
        for want in [
                "| tt/1.800V/25C | 0.00 | 0.120 | 0.050 | 0.00 | 0.270 | 0.270 | 0.150 | 0.060 | False | True | 1.79/1.80 |",
                "| ss/1.600V/-40C | 0.20 | 0.080 | 0.100 | 0.10 | - | - | 0.090 | 0.100 | True | False | 1.58/1.60 |",
                "| tt/1.800V/25C | 0.05 | 20 | 0.20 | 17 |",
                "| ss/1.600V/-40C | 0.30 | 15 | NONE | 0 |",
                "Corners where a write is never completed within 2.0 ns: [('ss/1.600V/-40C', 'write1', 0)].",
                "Same ladder, 2 corners, DIN = 0 but WEN held low: trials that wrote the cell (must be 0 everywhere): 0 of 40; "
                "corners with no value: none.",
                "| tt/1.800V/25C | 0.4000 | 0.3000 | 0.3700 | 0.2800 |",
                "| ss/1.600V/-40C | 0.3100 | 0.2200 | 0.2900 | 0.2000 |",
                "- slowest read access (read 1, WL to DOUT): 0.27 ns at tt/1.800V/25C; corners without a clean read ladder: none",
                "- write completion not reached within 2.0 ns: [('ss/1.600V/-40C', 'write1', 0)]",
                "- in-situ read SNM minimum 0.3100 V at ss/1.600V/-40C; hold 0.2900 V at ss/1.600V/-40C"]:
            self.assertIn(want, lines)


unittest.main()
