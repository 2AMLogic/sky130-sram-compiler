#!/usr/bin/env python3
"""PDK-free refuse-before-evidence tests for the record writers, plus the column writer's
one-load-per-bench evidence: python3 -I sim/bitcell/lib/test_record_refusal.py

Every writer must read all of its inputs before any evidence artifact lands (issues #129, #172,
#174, #176, #280); the column writer's tables and archives must derive from one read per bench
(#280), of the report where it sits, flat or in the batch set (#357). The column fixtures and the
column path setup live here with the tests that use them; the PDK-free extractor stub comes from
test_record_common, and the bitcell writers' own suites are test_record_writers.py.
"""
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))  # -I drops the script dir
from test_record_common import stub_snm_from_artifacts  # noqa: E402
import record_common as rc  # noqa: E402

# Before make_record and make_column_record: both import snm_from_artifacts at import time (the stub
# is installed here, so this suite never depends on a sibling module having been imported first).
stub_snm_from_artifacts()
import make_controls_record  # noqa: E402
import make_record  # noqa: E402
import make_write_mc_record  # noqa: E402
sys.path.insert(0, str(HERE.parents[1] / "column/lib"))  # make_column_record's own directory
import make_column_record  # noqa: E402


# The two corners every populated column fixture corner set is built from (process, VDD, T).
COLUMN_CORNERS = (("tt", 1.8, 25), ("ss", 1.6, -40))

# The scratch shapes column_fixture lays a bench's report out in (issue #357): only the flat
# `<bench>.json` a single request's `--format json` on stdout captures (the copy the grid recipe
# used to make), only the batch set's own `<bench>/report.json`, or both.
COLUMN_LAYOUTS = ("flat", "native", "both")


def column_report_paths(scratch, bench, layout):
    """Path(s) at which `layout` (one of COLUMN_LAYOUTS) holds bench `bench`'s report under
    `scratch`, in the writer's order of choice."""
    flat, native = scratch / f"{bench}.json", scratch / bench / "report.json"
    return {"flat": (flat,), "native": (native,), "both": (flat, native)}[layout]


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
    open/json.load would, like the stub's own snm_for) and answers the (pinned, eye) pairs the
    fixture stored in it, so the SNM tables hold values without the pinned extractor."""
    wf = json.load(open(path))
    return tuple(wf["pinned"]), tuple(wf["eye"])


def column_fixture(tmp, layout="flat"):
    """A complete, populated column-bench scratch for make_column_record.py: every bench in the
    writer's ordered roster (make_column_record.BENCHES, the module-level name the writer itself
    loads and gzips in) carries a parseable report at each path `layout` (COLUMN_LAYOUTS) holds it,
    and the seven transient and SNM benches carry two real-shaped corners each so the writer's read,
    write and SNM tables all hold values (the four Monte Carlo benches are loaded and archived only).
    Returns (argv, scratch, ev, reps): the writer's argv and `reps`, bench -> the fixture report
    both the tables and the archives must derive from (issue #280).

    The corners are COLUMN_CORNERS: tt/1.800V/25C and ss/1.600V/-40C, the latter's read and
    write ladders first passing at a later trial, so d_min and w_min index into the ladder rather
    than sitting at step 0, and its write1 never completing (the NONE row). Read 1's first corner
    carries a waveform (t_sa = 0.27 ns) and its second none (tsa=None, the supported absent case,
    #176); the SNM benches' waveform files carry the stubbed extraction result.
    """
    tmp = pathlib.Path(tmp)
    scratch = tmp / "scratch"
    scratch.mkdir()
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
        for p in column_report_paths(scratch, b, layout):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(rep))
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
        `missing_or_body` (None = absent, str = content); returns the path the missing case must
        see the refusal name: with the flat report gone, `<bench>/report.json` is the one place
        left for the writer to look (#357)."""
        argv, scratch, ev = self.column_scratch(tmp)
        bench = scratch / "col_write0.json"
        if missing_or_body is None:
            bench.unlink()
            bench = column_report_paths(scratch, "col_write0", "native")[0]
        else:
            bench.write_text(missing_or_body)
        return argv, ev, bench

    def test_column_missing_bench_writes_nothing(self):
        """The README's manual invocation against a scratch missing bench 3: pre-change leaves
        col_read0/col_read1 gzips behind. No flat report, so the refusal names the batch set's
        own path."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev, missing = self.column_argv(td, None)
            self.assert_refused(make_column_record.main, argv, ev, FileNotFoundError, missing)

    def test_column_unparseable_bench_writes_nothing(self):
        """A truncated bench report (present but malformed) refuses the same way."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev, _ = self.column_argv(td, "{")
            self.assert_refused(make_column_record.main, argv, ev, json.JSONDecodeError)

    def test_column_missing_native_report_writes_nothing(self):
        """Issue #357: a batch-set member whose `<bench>/report.json` never came home, and no flat
        copy either, refuses naming that path before any evidence lands."""
        with tempfile.TemporaryDirectory() as td:
            argv, scratch, ev, _ = column_fixture(td, "native")
            missing = column_report_paths(scratch, "col_write0", "native")[0]
            missing.unlink()
            self.assert_refused(make_column_record.main, argv, ev, FileNotFoundError, missing)

    def test_column_unparseable_native_report_writes_nothing(self):
        """A truncated `<bench>/report.json` (present but malformed) refuses the same way."""
        with tempfile.TemporaryDirectory() as td:
            argv, scratch, ev, _ = column_fixture(td, "native")
            column_report_paths(scratch, "col_write0", "native")[0].write_text("{")
            self.assert_refused(make_column_record.main, argv, ev, json.JSONDecodeError)

    def test_column_unparseable_flat_report_does_not_fall_back(self):
        """Both present: the flat report is the one parsed (#357), so a truncated one refuses
        although a well-formed `<bench>/report.json` sits beside it -- the choice is made by
        presence, and no second read rescues a bad flat report."""
        with tempfile.TemporaryDirectory() as td:
            argv, scratch, ev, _ = column_fixture(td, "both")
            (scratch / "col_write0.json").write_text("{")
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

    def test_column_missing_matching_hold_corner_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            argv, scratch, ev, reps = column_fixture(td)
            hold = reps["col_hold_snm"]
            missing = hold["corners"].pop()["corner_id"]
            (scratch / "col_hold_snm.json").write_text(json.dumps(hold))

            self.stub_provenance()
            with mock.patch.object(make_column_record.sa, "snm_for", column_stub_snm_for), \
                    mock.patch.object(sys, "argv", argv), self.assertRaises(KeyError) as raised:
                make_column_record.main()
            self.assertEqual(raised.exception.args, (missing,))
            self.assertFalse(ev.exists(), "refusal created the evidence directory")
            self.assertFalse((pathlib.Path(td) / "record.md").exists(), "refusal wrote the record")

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

    def test_column_request_without_a_grid_writes_nothing(self):
        """The unit count each provenance line states reads every request's corner axes: a request
        that is not a grid refuses before any evidence lands, exactly as a missing one does."""
        with tempfile.TemporaryDirectory() as td:
            argv, ev, _ = self.column_argv(td, '{"corners": [], "environment": {}}')
            repo = self.sizing_repo(td, "{}")
            requests = repo / "sim" / "column" / "requests"
            requests.mkdir(parents=True)
            for b in make_column_record.BENCHES:
                (requests / f"{b}.request.json").write_text("{}")
            with mock.patch.object(make_column_record, "repo", repo):
                self.assert_refused(make_column_record.main, argv, ev, KeyError)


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


class ColumnRecordReadsBatchSetReportsInPlace(unittest.TestCase):
    """Issue #357: the writer reads each bench's `klt sim` report where it already sits.

    `klt sim --batch-set -o <scratch>` lands every member's report at `<scratch>/<bench>/report.json`,
    beside the member's waveform artifacts, but the writer opened only a flat `<scratch>/<bench>.json`,
    so the grid recipe copied eleven reports into that shape before invoking it: eleven more files to
    stage and refresh after a retry, and in reused scratch a flat report from an earlier run could
    outlive a failed copy. The writer now selects one path per bench -- the flat one when present (a
    single request's stdout capture and existing scratch keep working), else the batch set's own --
    and parses it once, before any evidence lands. The refusals are in RefusesBeforeWritingEvidence:
    a missing or malformed `<bench>/report.json`, and no fallback from a malformed flat report to a
    well-formed one beside it.
    """

    def write(self, layout, damage=None):
        """Run the writer over column_fixture(tmp, layout) after `damage(scratch)`, the SNM
        extraction stubbed and every report load counted. Returns what it wrote, as (record bytes,
        {archive name: bytes}, [loaded path, relative to scratch]): none of it names the temporary
        directory, so runs over different layouts compare byte for byte."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        argv, scratch, ev, _ = column_fixture(tmp.name, layout)
        if damage is not None:
            damage(scratch)
        fake = subprocess.CompletedProcess([], 0, stdout="stub", stderr="")
        with mock.patch.object(subprocess, "run", return_value=fake), \
                mock.patch.object(make_column_record.sa, "snm_for", column_stub_snm_for), \
                mock.patch.object(make_column_record, "load", wraps=rc.load) as loads, \
                mock.patch.object(sys, "argv", argv):
            make_column_record.main()
        return ((pathlib.Path(tmp.name) / "record.md").read_bytes(),
                {p.name: p.read_bytes() for p in sorted(ev.iterdir())},
                [str(pathlib.Path(c.args[0]).relative_to(scratch)) for c in loads.call_args_list])

    def test_flat_native_and_both_present_write_the_same_record(self):
        """The Markdown record and the eleven archives are byte-identical whichever layout holds the
        reports, and each bench is loaded exactly once, in roster order: from `<bench>.json`
        wherever there is one, else from `<bench>/report.json`."""
        out = {layout: self.write(layout) for layout in COLUMN_LAYOUTS}
        for layout in ("native", "both"):
            self.assertEqual(out[layout][:2], out["flat"][:2], layout)
        self.assertEqual(sorted(out["flat"][1]),
                         sorted(f"{b}.report.json.gz" for b in make_column_record.BENCHES))
        self.assertEqual(out["flat"][2], [f"{b}.json" for b in make_column_record.BENCHES])
        self.assertEqual(out["both"][2], [f"{b}.json" for b in make_column_record.BENCHES])
        self.assertEqual(out["native"][2], [f"{b}/report.json" for b in make_column_record.BENCHES])

    def test_a_batch_set_report_beside_a_flat_one_is_never_opened(self):
        """Both present: the flat report is the bench's input and `<bench>/report.json` is not
        read, so a truncated one there changes nothing -- the record, the archives and the loads
        are those of the clean run."""
        clean = self.write("both")
        truncated = self.write("both", lambda s: (s / "col_write0" / "report.json").write_text("{"))
        self.assertEqual(truncated, clean)


class ColumnRecordStatesJobsAndUnits(unittest.TestCase):
    """The provenance lines name what ran and how much of it: every fleet job of a split run (a
    lost shard counted, never skipped) and `<n> of <requested> units`, <requested> being the grid
    the request expands to. Written against the single-job `remote` block, the line used to read
    `job `None`, None` for a split run -- which is what every committed grid request produces --
    and nothing in the record said whether a table held every unit the request asked for.
    """

    CLIENT = "0.10.11.dev670+ge2af956e0845"

    @staticmethod
    def record_over(tmp, edit):
        """Run the writer over column_fixture after `edit(scratch, reps)`; the record's text."""
        argv, scratch, _, reps = column_fixture(tmp)
        edit(scratch, reps)
        for b, rep in reps.items():
            (scratch / f"{b}.json").write_text(json.dumps(rep))
        fake = subprocess.CompletedProcess([], 0, stdout="stub", stderr="")
        with mock.patch.object(subprocess, "run", return_value=fake), \
                mock.patch.object(make_column_record.sa, "snm_for", column_stub_snm_for), \
                mock.patch.object(sys, "argv", argv):
            make_column_record.main()
        return (pathlib.Path(tmp) / "record.md").read_text()

    def test_a_split_run_lists_its_shards_and_counts_a_lost_one(self):
        """Two shards came back and one is `null`: both jobs are named with their instance type,
        the lost one is counted, and both version roll-ups name the two reporting shards."""
        def edit(_, reps):
            reps["col_read0"]["environment"]["remote"] = {
                "runner_compatibility": "unknown",
                "fleet": [{"job_id": "klt-sim-0be83141ba90", "instance_type": "c7i.4xlarge",
                           "runner_klt_version": "0.10.0", "client_klt_version": self.CLIENT},
                          None,
                          {"job_id": "klt-sim-4f9100254c52", "instance_type": "m7i.4xlarge",
                           "runner_klt_version": "0.10.0", "client_klt_version": self.CLIENT}]}
            for c in reps["col_read0"]["corners"]:
                c["status"] = "pass"
        with tempfile.TemporaryDirectory() as td:
            text = self.record_over(td, edit)
        self.assertIn("- col_read0: 2 shard jobs: `klt-sim-0be83141ba90` (c7i.4xlarge), "
                      "`klt-sim-4f9100254c52` (m7i.4xlarge); 1 lost; 2 of 45 units in the report (pass: 2); "
                      "request sha256 `", text)
        self.assertIn(f"- klt: client {self.CLIENT} (2 shards); 1 shard reported none, "
                      "fleet runner 0.10.0 (2 shards); 1 shard reported none", text)

    def test_a_one_job_report_reads_as_before(self):
        """The single-job line is unchanged, and a report without a `remote` block (a local run,
        the fixture's default) still reads `job `None`, None`."""
        def edit(_, reps):
            reps["col_read1"]["environment"]["remote"] = {"job_id": "klt-sim-d7dda1d7acaf",
                                                          "instance_type": "m7i.4xlarge"}
        with tempfile.TemporaryDirectory() as td:
            text = self.record_over(td, edit)
        self.assertIn("- col_read1: job `klt-sim-d7dda1d7acaf`, m7i.4xlarge; 2 of 45 units in the report (no unit status); ", text)
        self.assertIn("- col_read0: job `None`, None; 2 of 45 units in the report (no unit status); ", text)

    def test_units_are_counted_against_the_requested_grid(self):
        """45 = the read benches' 5 x 3 x 3 axes, 360 = the Monte Carlo bench's 3 x 2 x 1 x 60
        samples: a report with fewer units than its request asks for says so."""
        def edit(_, reps):
            for c, status in zip(reps["col_read0"]["corners"], ("pass", "error")):
                c["status"] = status
        with tempfile.TemporaryDirectory() as td:
            text = self.record_over(td, edit)
        self.assertIn("- col_read0: job `None`, None; 2 of 45 units in the report (pass: 1, error: 1); ", text)
        self.assertIn("- col_mc_read_snm: job `None`, None; 0 of 360 units in the report", text)


class ColumnRecordReadsShardedBatchScratch(unittest.TestCase):
    """The committed grids reach the writer as a sharded batch run's scratch, not as one job's.

    `batch.max_units_per_job` splits every column request into one fleet job per shard (the
    fleet's 3600 s whole-job ceiling), and `klt sim` brings each shard's artifacts home under
    `<bench>/<job-id>/<unit>/` and reports job identity and both klt builds per shard in
    `environment.remote.fleet[]`. The writer was built against `<bench>/<unit>/` and the
    single-job `remote` block, so on real fleet output its Monte Carlo tables came out with
    headings and no rows, its read and SNM rows lost their waveforms, and its provenance said
    `job None` and `unknown (not in report)` for runs whose every shard had published its
    identity. These tests hold the sharded reads; column_fixture writes the one-job layout.

    A corner the fleet did return must read the same whichever layout it arrived in, and a
    corner it did not return must still fail where it is read.
    """

    JOBS = ("klt-sim-0be83141ba90", "klt-sim-4f9100254c52")

    @classmethod
    def shard(cls, scratch, bench, units_per_job=1):
        """Move `<bench>/<unit>/` into `<bench>/<klt-sim-…>/<unit>/`, one job per `units_per_job`
        units in directory-name order."""
        root = scratch / bench
        for i, unit in enumerate(sorted(p for p in root.iterdir() if p.is_dir()) if root.exists() else []):
            job = root / cls.JOBS[min(i // units_per_job, len(cls.JOBS) - 1)]
            job.mkdir(exist_ok=True)
            unit.rename(job / unit.name)

    @staticmethod
    def rows(scratch):
        """The writer's read-1 and read-SNM rows over `scratch`, the extractor stubbed."""
        with mock.patch.object(make_column_record.sa, "snm_for", column_stub_snm_for):
            return (make_column_record.read_rows(scratch, "col_read1", make_column_record.load_bench(scratch, "col_read1")),
                    make_column_record.snm_rows(scratch, "col_read_snm", make_column_record.load_bench(scratch, "col_read_snm")))

    def test_corner_dir_prefers_the_one_job_layout_and_otherwise_finds_the_shard(self):
        """`shard` moves the units in directory-name order, so ss_… lands in the first job and
        tt_… in the second."""
        with tempfile.TemporaryDirectory() as td:
            _, scratch, _, _ = column_fixture(td)
            one_job = scratch / "col_read_snm" / "tt_1p800V_25C"
            self.assertEqual(make_column_record.corner_dir(scratch, "col_read_snm", "tt/1.800V/25C"), one_job)
            self.shard(scratch, "col_read_snm")
            self.assertFalse(one_job.exists())
            self.assertEqual(make_column_record.corner_dir(scratch, "col_read_snm", "tt/1.800V/25C"),
                             scratch / "col_read_snm" / self.JOBS[1] / "tt_1p800V_25C")
            self.assertEqual(make_column_record.corner_dir(scratch, "col_read_snm", "ss/1.600V/-40C"),
                             scratch / "col_read_snm" / self.JOBS[0] / "ss_1p600V_n40C")

    def test_a_corner_no_directory_holds_still_resolves_to_the_one_job_path(self):
        """Where the read must fail: a missing waveform raises FileNotFoundError naming the
        one-job path exactly as before, instead of an empty glob passing as no data."""
        with tempfile.TemporaryDirectory() as td:
            _, scratch, _, _ = column_fixture(td)
            self.shard(scratch, "col_read_snm")
            rep = {"corners": [column_corner("ff", 1.98, 125, {})], "environment": {}}
            with mock.patch.object(make_column_record.sa, "snm_for", column_stub_snm_for):
                with self.assertRaises(FileNotFoundError) as cm:
                    make_column_record.snm_rows(scratch, "col_read_snm", rep)
            self.assertEqual(pathlib.Path(cm.exception.filename),
                             scratch / "col_read_snm" / "ff_1p980V_125C" / "waveform.raw.json")

    def test_read_and_snm_rows_are_the_same_whichever_layout_holds_the_waveforms(self):
        """The one-job rows carry a t_sa read from a waveform and a stubbed SNM pair, so the
        equality after `shard` is not vacuous."""
        with tempfile.TemporaryDirectory() as td:
            _, scratch, _, _ = column_fixture(td)
            one_job = self.rows(scratch)
            (cid, x), (_, x2) = one_job[0]
            self.assertEqual((cid, x["dmin"], round(x["tsa"], 2)), ("tt/1.800V/25C", 0.0, 0.27))
            self.assertIsNone(x2["tsa"])
            self.assertEqual(one_job[1]["tt/1.800V/25C"], (0.40, 0.30))
            for b in ("col_read0", "col_read1", "col_read_snm", "col_hold_snm"):
                self.shard(scratch, b)
            self.assertEqual(self.rows(scratch), one_job)

    def test_monte_carlo_tables_hold_the_sharded_samples(self):
        """Pre-change: `mc_stats` globbed `<bench>/*/waveform.raw.json`, which a sharded run
        never matches, so all four tables printed their headings with no data rows while the
        record read as complete. Now `n` counts every sample the shards brought home and the
        unparseable one is an extraction failure, not a vanished sample."""
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            argv, scratch, _, _ = column_fixture(td)

            def good(eye):
                """A sample's waveform as the stub reads it; the eye SNM differs per sample, as a
                real draw's does (identical samples would give sigma = 0)."""
                return json.dumps({"pinned": [0.30, 0.35], "eye": [eye, 0.26]})
            samples = {self.JOBS[0]: [("tt_mm_1p620V_125C_mc0", good(0.22)), ("tt_mm_1p620V_125C_mc1", good(0.23)),
                                      ("tt_mm_1p620V_125C_mc2", good(0.21)), ("tt_mm_1p620V_125C_mc3", "{}")],
                       self.JOBS[1]: [("tt_mm_1p620V_125C_mc4", good(0.24)), ("sf_mm_1p980V_125C_mc0", good(0.19)),
                                      ("sf_mm_1p980V_125C_mc1", good(0.21)), ("sf_mm_1p980V_125C_mc2", good(0.20))]}
            for job, units in samples.items():
                for unit, body in units:
                    d = scratch / "col_mc_read_snm" / job / unit
                    d.mkdir(parents=True)
                    (d / "waveform.raw.json").write_text(body)
            fake = subprocess.CompletedProcess([], 0, stdout="stub", stderr="")
            with mock.patch.object(subprocess, "run", return_value=fake), \
                    mock.patch.object(make_column_record.sa, "snm_for", column_stub_snm_for), \
                    mock.patch.object(sys, "argv", argv):
                make_column_record.main()
            table = (tmp / "record.md").read_text().split("### read SNM, n = 60 per point")[1]
            rows = [[c.strip() for c in ln.strip("|").split("|")][:3]
                    for ln in table.splitlines() if ln.startswith("| ")]
            header = ["point", "n", "extract fail"]
            self.assertEqual(rows[:4], [header, ["sf_mm_1p980V_125C", "3", "0"],
                                        ["tt_mm_1p620V_125C", "5", "1"], header])


if __name__ == "__main__":
    unittest.main()
