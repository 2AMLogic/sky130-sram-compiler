#!/usr/bin/env python3
"""PDK-free tests for the extract-only PEX capacity probe run_pex.sh and its validator
validate_pex.py: python3 -I design/macro/lvs/test_run_pex.py [--keep-dir <tmpdir>]

No PDK and no klt: a stub klt stands in for the extractor and every wrapper test drives the
real run_pex.sh end to end. Extracted from run_pex.sh's --self-test block so the wrapper's
failure paths run in CI. --keep-dir <tmpdir> is the `run_pex.sh --self-test <tmpdir>` path:
the suite's scratch is kept under a unique <tmpdir>/selftest.XXXXXX child (nothing is
removed) instead of a TemporaryDirectory cleaned up afterwards.
"""
import contextlib
import copy
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # -I drops the script dir
import validate_pex  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
RUN_PEX = HERE / "run_pex.sh"
GDS = HERE.parents[1] / "bitcell" / "bitcell_6t.gds"

# Stub klt. Behaviour keyed by $STUB_MODE; `--version` succeeds so the launcher probe passes.
STUB_KLT = r"""#!/usr/bin/env bash
# Stub klt for the run_pex.sh tests. Behaviour keyed by $STUB_MODE.
[ "${1:-}" = "--version" ] && { echo "klt 0.test"; exit 0; }
scratch="" ; prev=""
for a in "$@"; do
  [ "$prev" = "-o" ] && scratch="$a"
  [ "$prev" = "--envelope-out" ] && envelope="$a"
  prev="$a"
done
good_report() {
  cat > "$envelope" <<'JSON'
{"schema_version": 2, "status": "not_checked",
 "measurement": {"mode": "extract-only", "command": null, "timeout_s": null, "sides": null},
 "delta": [], "testbenches": [],
 "extraction": {"deck": "sky130", "device_count": 6, "net_count": 8, "netlist_sha256": "x",
   "model": {"capacitance": "c", "coupling": "k", "resistance": "r", "frequency": "f"}},
 "body_bias": {"status": "biased", "unbiased_device_count": 0, "unbiased_nets": [],
   "unbiased_pmos_body_nets": []},
 "provenance": {"klt_version": "0.test", "deck": {"name": "sky130"}}}
JSON
  if [ "${STUB_MODE:-}" = badbias ]; then
    sed -i 's/"status": "biased"/"status": ""/' "$envelope"
  fi
  # file-level .GLOBAL before the first .SUBCKT, as the real deck emits it
  printf '.GLOBAL vsubs\n.SUBCKT t a b vsubs\nM$1 a b vsubs vsubs nfet\n.ENDS\n' > "$scratch"
}
case "${STUB_MODE:?}" in
  good|badbias)  good_report; echo '{}'; exit 4 ;;
  malformed)     printf '{"status": "not_checked", oops' > "$envelope"; exit 4 ;;
  error-envelope) printf '{"error": {"code": "extraction_failed", "message": "boom"}}' > "$envelope"
                  echo '{"error": {"code": "extraction_failed"}}'; echo "klt: boom" >&2; exit 1 ;;
  no-netlist)    good_report; rm -f "$scratch"; exit 4 ;;
  killed)        echo "klt(1) killed by OOM killer" >&2; exit 137 ;;
esac
echo "stub: no such STUB_MODE" >&2; exit 99
"""

# the stub's good report as the validator sees it once parsed
REPORT = {"schema_version": 2, "status": "not_checked",
          "measurement": {"mode": "extract-only", "command": None, "timeout_s": None, "sides": None},
          "delta": [], "testbenches": [],
          "extraction": {"deck": "sky130", "device_count": 6, "net_count": 8, "netlist_sha256": "x",
                         "model": {"capacitance": "c", "coupling": "k", "resistance": "r", "frequency": "f"}},
          "body_bias": {"status": "biased", "unbiased_device_count": 0, "unbiased_nets": [],
                        "unbiased_pmos_body_nets": []},
          "provenance": {"klt_version": "0.test", "deck": {"name": "sky130"}}}
TIME_V = ('\tCommand being timed: "klt pex"\n'
          "\tElapsed (wall clock) time (h:mm:ss or m:ss): 0:01.04\n"
          "\tMaximum resident set size (kbytes): 125000\n")
LIMITS = ("host_MemTotal_kb=130494976\n"
          "ulimit_v_kb=unlimited\n"
          "cgroup_memory.max=max # /sys/fs/cgroup/memory.max\n")
NETLIST = ".GLOBAL vsubs\n.SUBCKT t a b vsubs\nM$1 a b vsubs vsubs nfet\n.ENDS\n"

KEEP_DIR = None  # set by --keep-dir: this run IS a `run_pex.sh --self-test <tmpdir>`
if "--keep-dir" in sys.argv[1:]:
    _i = sys.argv.index("--keep-dir")
    if _i + 1 >= len(sys.argv):
        sys.exit("usage: test_run_pex.py [--keep-dir <tmpdir>]")
    KEEP_DIR = pathlib.Path(sys.argv[_i + 1])
    del sys.argv[_i:_i + 2]

ROOT = None  # the suite's scratch root
_ROOT_TMP = None


def setUpModule():
    global ROOT, _ROOT_TMP
    if KEEP_DIR is not None:
        try:
            KEEP_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            sys.exit(f"test_run_pex.py: cannot create {KEEP_DIR} ({e})")
        ROOT = pathlib.Path(tempfile.mkdtemp(prefix="selftest.", dir=KEEP_DIR))
    else:
        _ROOT_TMP = tempfile.TemporaryDirectory()
        ROOT = pathlib.Path(_ROOT_TMP.name)
    (ROOT / "stub-klt").write_text(STUB_KLT)
    (ROOT / "stub-klt").chmod(0o755)


def tearDownModule():
    if _ROOT_TMP is not None:
        _ROOT_TMP.cleanup()


def scratch_of(result):
    """The scratch a wrapper run reports on its verdict line."""
    m = re.search(r"(?:accepted; scratch |scratch preserved at )(.+)$", result.stdout + result.stderr, re.M)
    return pathlib.Path(m.group(1))


class WrapperTests(unittest.TestCase):
    """The real run_pex.sh end to end, stub klt, full run+validate path."""

    def run_pex(self, mode, outdir, *extra, klt=None, cwd=None, layout=None):
        cmd = [str(RUN_PEX), "--klt", str(klt if klt is not None else ROOT / "stub-klt"),
               *map(str, extra), str(layout or GDS), "t", str(outdir)]
        return subprocess.run(cmd, cwd=cwd, env=dict(os.environ, STUB_MODE=mode),
                              capture_output=True, text=True, timeout=120)

    def test_stub_scenarios_verdict_as_documented(self):
        for mode, want in (("good", 0), ("error-envelope", 4), ("no-netlist", 4),
                           ("killed", 4), ("malformed", 3), ("badbias", 3)):
            with self.subTest(mode=mode):
                r = self.run_pex(mode, ROOT / f"case-{mode}")
                self.assertEqual(r.returncode, want, r.stderr)

    def test_accepted_summary_on_stdout_stderr_empty(self):
        r = self.run_pex("good", ROOT / "good")
        self.assertRegex(r.stdout, r"top=t exit=4 .*devices=6 nets=8 body_bias.status=biased")
        self.assertIn("extract-only accepted; scratch ", r.stdout)
        self.assertEqual(r.stderr, "")

    def test_rejection_diagnostics_on_stderr(self):
        for mode, needles in (("malformed", ("report.json unreadable", "scratch preserved at")),
                              ("killed", ("unexpected exit 137", "killed by OOM")),
                              ("error-envelope", ("klt: boom",)),
                              ("badbias", ("body_bias.status=''",))):
            with self.subTest(mode=mode):
                r = self.run_pex(mode, ROOT / f"diag-{mode}")
                self.assertEqual(r.stdout, "")
                for needle in needles:
                    self.assertIn(needle, r.stderr)

    def test_tool_missing_reported_before_any_scratch(self):
        # a missing executable, and a multiword launcher whose child is missing
        for launcher in (str(ROOT / "no-such-klt"), "env no-such-tool-xyz"):
            with self.subTest(launcher=launcher):
                outdir = ROOT / "pre"
                r = self.run_pex("good", outdir, klt=launcher)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn("TOOL_MISSING", r.stderr)
                self.assertIn(launcher.rsplit("/", 1)[-1], r.stderr)
                self.assertFalse(outdir.exists(), "scratch allocated before the launcher probe")

    def test_retry_into_same_outdir_keeps_first_run(self):
        outdir = ROOT / "shared"
        first, second = self.run_pex("good", outdir), self.run_pex("malformed", outdir)
        self.assertEqual((first.returncode, second.returncode), (0, 3), first.stderr + second.stderr)
        kept, failed = scratch_of(first), scratch_of(second)
        self.assertNotEqual(kept, failed)
        for name in ("meta.json", "extracted.spice"):
            self.assertGreater((kept / name).stat().st_size, 0, name)
        self.assertGreater((failed / "report.json").stat().st_size, 0)

    def test_file_level_globals_kept_in_meta_json(self):
        meta = json.loads((scratch_of(self.run_pex("good", ROOT / "globals")) / "meta.json").read_text())
        self.assertEqual(meta["netlist"]["globals"], ["vsubs"])

    def test_caller_relative_paths_resolve_against_the_caller(self):
        rel = ROOT / "rel"
        rel.mkdir()
        r = self.run_pex("good", rel / "out", "--report", rel / "ok.json", cwd=GDS.parent, layout=GDS.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreater((rel / "ok.json").stat().st_size, 0)

    def test_report_copy_failure_fails_the_wrapper(self):
        target = ROOT / "no" / "such" / "dir" / "r.json"
        r = self.run_pex("good", ROOT / "rep", "--report", target)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("publishing the report", r.stderr)
        self.assertFalse(target.exists())

    @unittest.skipIf(KEEP_DIR is not None, "this run is itself the run_pex.sh --self-test child")
    def test_self_test_flag_delegates_and_keeps_a_unique_child(self):
        tmpdir = ROOT / "st"
        r = subprocess.run([str(RUN_PEX), "--self-test", str(tmpdir)],
                           capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("run_pex.sh self-test: PASS", r.stdout)
        children = list(tmpdir.glob("selftest.*"))
        self.assertEqual(len(children), 1, children)
        self.assertTrue(any(children[0].iterdir()), "the self-test left nothing under its child")


class ValidatePex(unittest.TestCase):
    """validate_pex.py: the pure parsers, then the grade on a synthetic scratch."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def scratch(self, rc=4, report=REPORT, netlist=NETLIST, time_v=TIME_V, limits=LIMITS, stderr=""):
        """A finished extraction's scratch as run_pex.sh leaves it (report=None: no report.json)."""
        d = self.root / f"s{len(list(self.root.iterdir()))}"
        d.mkdir()
        (d / "time.v").write_text(time_v)
        (d / "limits.before").write_text(limits)
        (d / "stderr").write_text(stderr)
        if report is not None:
            (d / "report.json").write_text(report if isinstance(report, str) else json.dumps(report))
        if netlist is not None:
            (d / "extracted.spice").write_text(netlist)
        return d

    def validate(self, d, rc=4):
        return validate_pex.validate(d, "layout.gds", "t", rc, "klt stub")

    def meta_of(self, d, rc=4):
        self.validate(d, rc)
        return json.loads((d / "meta.json").read_text())

    def test_parse_time_v(self):
        from time_v import parse_time_v
        self.assertIs(validate_pex.parse_time_v, parse_time_v)
        self.assertEqual(validate_pex.parse_time_v(TIME_V.splitlines()), (1.04, 125000, None))
        killed = TIME_V.splitlines() + ["\tCommand terminated by signal 9"]
        self.assertEqual(validate_pex.parse_time_v(killed), (1.04, 125000, 9))
        hours = ["\tElapsed (wall clock) time (h:mm:ss or m:ss): 1:02:03"]
        self.assertEqual(validate_pex.parse_time_v(hours), (3723.0, None, None))

    def test_parse_limits(self):
        self.assertEqual(validate_pex.parse_limits(LIMITS.splitlines()),
                         {"host_MemTotal_kb": 130494976, "ulimit_v_kb": "unlimited", "cgroup_memory.max": "max"})

    def test_parse_netlist(self):
        pins, globs, bulk = validate_pex.parse_netlist("\n".join([
            ".GLOBAL vsubs",
            ".GLOBAL vdd vsubs",
            ".SUBCKT inner x y",
            ".GLOBAL only_inside_a_non_top_subckt",
            ".ENDS",
            ".SUBCKT top a b vsubs",
            ".GLOBAL vsubs",
            "M0 a b vsubs vsubs nfet",
            "M1 a b vsubs vsubs__t3 nfet",
            "M2 a b vdd vdd pfet",
            ".ENDS"]), "top")
        self.assertEqual(pins, ["a", "b", "vsubs"])
        self.assertEqual(globs, ["vsubs", "vdd"])
        self.assertEqual(bulk, {"vsubs": 2, "vdd": 1})

    def test_parse_netlist_joins_continuation_lines(self):
        """A card the extractor wraps onto `+` lines reports the same interface as the single-line
        one (#282): the SNM reference's 71-pin header split after every pin, a wrapped .GLOBAL and
        a wrapped M card, in parse_netlist and in the accepted meta.json alike."""
        toks = next(ln for ln in (HERE / "sram_snm_halfcell_col64.spice").read_text().splitlines()
                    if ln.lower().startswith(".subckt sram_snm_halfcell_col64 ")).split()
        top, pins = toks[1], toks[2:]
        self.assertEqual(len(pins), 71)
        parsed = (pins, ["vsubs", "vdd"], {"vss": 1})
        flat = "\n".join([".GLOBAL vsubs vdd", " ".join(toks), "M0 BL0 WL0 OUT vss nfet W=1 L=0.15", ".ENDS"])
        self.assertEqual(validate_pex.parse_netlist(flat, top), parsed)

        def wrapped(k):
            return "\n".join([".GLOBAL vsubs", "+ vdd", " ".join(toks[:2 + k]), "+ " + " ".join(toks[2 + k:]),
                              "M0 BL0 WL0 OUT vss", "+ nfet W=1 L=0.15", ".ENDS"])

        for k in range(1, len(pins)):
            with self.subTest(split_after=pins[k - 1]):
                self.assertEqual(validate_pex.parse_netlist(wrapped(k), top), parsed)
        for nl in (flat, wrapped(2)):
            d = self.scratch(netlist=nl)
            self.assertEqual(validate_pex.validate(d, "layout.gds", top, 4, "klt stub")[0], 0)
            self.assertEqual(json.loads((d / "meta.json").read_text())["netlist"],
                             {"pins": pins, "globals": ["vsubs", "vdd"], "device_bulk_nets": {"vss": 1}})

    def test_report_defects(self):
        self.assertEqual(validate_pex.report_defects(REPORT), [])
        bad = copy.deepcopy(REPORT)
        bad["status"], bad["measurement"]["mode"], bad["delta"] = "checked", "sim", [{"net": "x"}]
        del bad["extraction"]["model"]["resistance"]
        self.assertEqual(validate_pex.report_defects(bad),
                         ["status='checked'", "measurement.mode='sim'", "delta=[{'net': 'x'}]",
                          "model.resistance missing"])
        for patch, want in (({"status": ""}, "body_bias.status='' not biased/unbiased"),
                            ({"unbiased_nets": "vsubs"}, "body_bias.unbiased_nets missing or not a list of strings"),
                            ({"unbiased_device_count": True}, "body_bias.unbiased_device_count missing or not an int"),
                            ({"unbiased_pmos_body_nets": None}, "body_bias.unbiased_pmos_body_nets missing or not a list")):
            with self.subTest(patch=patch):
                bad = copy.deepcopy(REPORT)
                bad["body_bias"].update(patch)
                self.assertEqual(validate_pex.report_defects(bad), [want])
        del bad["body_bias"]
        self.assertEqual(validate_pex.report_defects(bad), ["body_bias block missing"])

    def test_accepted_writes_meta_json_with_the_schema(self):
        d = self.scratch()
        code, summary = self.validate(d)
        self.assertEqual(code, 0)
        self.assertEqual(summary, "top=t exit=4 elapsed=1.04s peak_rss=125000kB devices=6 nets=8 "
                                  "body_bias.status=biased unbiased_nets=[] bulk_nets=['vsubs']")
        meta = json.loads((d / "meta.json").read_text())
        self.assertEqual(sorted(meta), ["body_bias", "elapsed_s", "exit_code", "exit_signal", "klt_command",
                                        "layout", "limits_at_start", "netlist", "peak_rss_kb", "reason",
                                        "report", "top", "verdict"])
        self.assertEqual((meta["verdict"], meta["reason"]), ("accepted", None))
        self.assertEqual((meta["exit_code"], meta["elapsed_s"], meta["peak_rss_kb"], meta["exit_signal"]),
                         (4, 1.04, 125000, None))
        self.assertEqual(meta["limits_at_start"], {"host_MemTotal_kb": 130494976, "ulimit_v_kb": "unlimited",
                                                   "cgroup_memory.max": "max"})
        self.assertEqual(meta["body_bias"], REPORT["body_bias"])
        self.assertEqual(meta["netlist"], {"pins": ["a", "b", "vsubs"], "globals": ["vsubs"],
                                           "device_bulk_nets": {"vsubs": 1}})
        self.assertEqual(meta["report"], {"status": "not_checked", "measurement_mode": "extract-only",
                                          "delta_rows": 0, "klt_version": "0.test", "deck": "sky130",
                                          "device_count": 6, "net_count": 8, "netlist_sha256": "x"})

    def test_extractor_failures_exit_4_and_keep_the_evidence(self):
        limits = "{'host_MemTotal_kb': 130494976, 'ulimit_v_kb': 'unlimited', 'cgroup_memory.max': 'max'}"
        d = self.scratch(rc=137, time_v=TIME_V + "Command terminated by signal 9\n",
                         stderr="klt(1) killed by OOM killer\n")
        self.assertEqual(self.validate(d, 137), (
            4, f"RESOURCE_LIMIT (unexpected exit 137; terminated by signal 9; enforced limits: {limits}); "
               "stderr tail: ['klt(1) killed by OOM killer']"))
        self.assertEqual(self.meta_of(d, 137)["exit_signal"], 9)
        # no signal line from time -v: the shell-style 128+N from the child's status
        self.assertEqual(self.meta_of(self.scratch(rc=137), 137)["exit_signal"], 9)
        # an allocation diagnostic alone also names RESOURCE_LIMIT
        d = self.scratch(rc=1, stderr="terminate called after throwing an instance of 'std::bad_alloc'\n")
        self.assertEqual(self.validate(d, 1), (
            4, f"RESOURCE_LIMIT (unexpected exit 1; enforced limits: {limits}); "
               "stderr tail: [\"terminate called after throwing an instance of 'std::bad_alloc'\"]"))
        d = self.scratch(rc=1)
        self.assertEqual(self.validate(d, 1), (4, "unexpected exit 1; stderr tail: []"))
        self.assertEqual(self.meta_of(d, 1)["reason"], "unexpected exit 1")
        d = self.scratch(rc=1, stderr="klt: boom\n", report={"error": {"code": "extraction_failed"}})
        # the exit gate comes first: klt's own exit 1 is the verdict, its error envelope is never read
        self.assertEqual(self.validate(d, 1), (4, "unexpected exit 1; stderr tail: ['klt: boom']"))
        d = self.scratch(report={"error": {"code": "extraction_failed", "message": "boom"}})
        self.assertEqual(self.validate(d),
                         (4, "error envelope: {'code': 'extraction_failed', 'message': 'boom'}"))
        self.assertEqual(self.meta_of(d)["reason"], "error envelope {'code': 'extraction_failed', 'message': 'boom'}")
        for netlist, why in ((None, "extracted.spice missing"), ("", "extracted.spice empty")):
            with self.subTest(why=why):
                d = self.scratch(netlist=netlist)
                self.assertEqual(self.validate(d), (4, why))
                self.assertEqual(self.meta_of(d)["reason"], why)

    def test_contract_violations_exit_3(self):
        d = self.scratch(report='{"status": "not_checked", oops')
        code, msg = self.validate(d)
        self.assertEqual(code, 3)
        self.assertRegex(msg, r"^report\.json unreadable \(")
        self.assertEqual(self.meta_of(d)["reason"], msg)  # a rejected run still gets its meta.json
        bad = copy.deepcopy(REPORT)
        bad["body_bias"]["status"] = ""
        d = self.scratch(report=bad)
        self.assertEqual(self.validate(d),
                         (3, "report violates extract-only contract: body_bias.status='' not biased/unbiased"))
        self.assertEqual(self.meta_of(d)["reason"], "body_bias.status='' not biased/unbiased")
        bad = copy.deepcopy(REPORT)
        bad["status"] = "error"
        self.assertEqual(self.validate(self.scratch(report=bad)), (4, "error envelope: None"))

    def test_cli_prints_summary_to_stdout_or_diagnostic_to_stderr(self):
        def cli(*args):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as cm:
                    validate_pex.main(["validate_pex.py", *args])
            return cm.exception.code, out.getvalue(), err.getvalue()

        code, out, err = cli(str(self.scratch()), "layout.gds", "t", "4", "klt stub")
        self.assertEqual(code, 0)
        self.assertEqual(out, "validate_pex.py: top=t exit=4 elapsed=1.04s peak_rss=125000kB devices=6 nets=8 "
                              "body_bias.status=biased unbiased_nets=[] bulk_nets=['vsubs']\n")
        self.assertEqual(err, "")
        code, out, err = cli(str(self.scratch(rc=1)), "layout.gds", "t", "1", "klt stub")
        self.assertEqual(code, 4)
        self.assertEqual(out, "")
        self.assertEqual(err, "validate_pex.py: unexpected exit 1; stderr tail: []\n")


if __name__ == "__main__":
    unittest.main()
