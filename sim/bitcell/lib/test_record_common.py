#!/usr/bin/env python3
"""PDK-free tests for the write-trip ladder seam: python3 -I sim/bitcell/lib/test_record_common.py

The ladder length is a producer/consumer seam: make_tb.py emits the ladder, record_common.write_ladder
validates it, and a disagreement between the two used to be reported as a write-margin failure (a record
asserting the cell never flips) rather than as the tooling error it is. These tests hold both halves of
the fix: the length is declared once (issue #76), and a length that is not LADDER is loud.

This module loads only its own dependencies (make_tb, record_common, tb_common). The record writer
suites are the sibling modules test_record_writers.py (the bitcell writers) and test_record_refusal.py
(refuse-before-evidence and the column writer), each independently runnable under python3 -I and each
importing corner() / flips_at() and the extractor stub from here rather than from each other, so
discovery order never matters. Under discovery, all three run with:
python3 -I -m unittest discover -s sim/bitcell/lib -p 'test_record_*.py'
"""
import gzip
import json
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


def corner(values, corner_id="tt/1.800V/25C", vdd=1.8):
    """A `klt sim` report corner carrying `values` as the q00.. write-trip measurements."""
    return {"corner_id": corner_id, "supply_v": {"vvdd": vdd},
            "measurements": [{"name": f"q{k:02d}", "value": v} for k, v in enumerate(values)]}


def flips_at(n, kstar, vdd=1.8):
    """Ladder values for a cell that flips at levels 0..kstar and holds above (monotone)."""
    return [0.0 if k <= kstar else vdd for k in range(n)]


def stub_snm_from_artifacts():
    """Install the PDK-free `snm_from_artifacts` stub; call it before importing make_record or
    make_column_record, the two writers that reach the extractor at import time.

    Both load the pinned gf180-sram SNM extractor (sim/build/pinned/, fetched by fetch_pinned.sh),
    which has nothing to do with the write-trip ladder and is not available in a PDK-free checkout.
    (make_controls_record no longer reaches it through make_record, issue #268; record_common.mc_stats
    imports it lazily.) An attribute-less stub keeps the suite PDK-free and still fails loudly if
    anything under test ever actually reaches for the extractor -- except for the file access itself:
    snm_for keeps the real function's open/json.load so a missing or unparseable waveform.raw.json
    raises exactly what the real writer would (issue #174). setdefault keeps the first install, so
    either sibling suite may be imported first.
    """
    stub = types.ModuleType("snm_from_artifacts")

    def snm_for(path, pair):
        json.load(open(path))
        raise RuntimeError("stub snm_from_artifacts.snm_for: pinned extractor not under test")

    stub.snm_for = snm_for
    sys.modules.setdefault("snm_from_artifacts", stub)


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


class ShardedFleetVersions(unittest.TestCase):
    """A split batch run keeps both klt version strings per shard only.

    `batch.max_units_per_job` shards a grid into one fleet job per shard, and the merged report's
    `environment.remote` then carries `fleet[]` (one block per shard, `null` for a lost shard)
    instead of the single-job fields: a reader written against the single-job shape used to
    answer "unknown (not in report)" for a run whose every shard had published its build. The
    helpers read either shape, never invent a value, and never drop a shard that reported none.
    """

    MARKER = "unknown (not in report)"

    @staticmethod
    def sharded(*fleet):
        return {"environment": {"remote": {"fleet": list(fleet),
                                           "job_ids": [e["job_id"] for e in fleet if e],
                                           "runner_compatibility": "match"}}}

    def test_single_job_report_reads_as_before(self):
        rep = {"environment": {"remote": {"job_id": "klt-sim-1", "instance_type": "m7i.4xlarge",
                                          "runner_klt_version": "0.7.0", "client_klt_version": "0.7.0"}}}
        self.assertEqual(rc.runner_version_of(rep), "0.7.0")
        self.assertEqual(rc.klt_version_of(rep), "0.7.0")
        self.assertEqual(rc.klt_version_of({"environment": {"client_klt_version": "0.9.1"}}), "0.9.1")

    def test_report_without_the_field_is_still_the_marker(self):
        for rep in ({"environment": {}}, {"environment": {"remote": {}}},
                    {"environment": {"remote": {"job_id": "klt-sim-1"}}}):
            self.assertEqual(rc.runner_version_of(rep), self.MARKER)
            self.assertEqual(rc.klt_version_of(rep), self.MARKER)

    def test_runner_version_is_never_read_from_the_client_slot(self):
        """The runner is the fleet image's klt, not the client that submitted: the client build at the
        top of `environment` names the submitter and is no evidence of what ran."""
        self.assertEqual(rc.runner_version_of({"environment": {"runner_klt_version": "9.9.9"}}), self.MARKER)

    def test_agreeing_shards_read_like_one_job(self):
        rep = self.sharded(*[{"job_id": f"klt-sim-{i}", "runner_klt_version": "0.10.0",
                              "client_klt_version": "0.10.11.dev670+ge2af956e0845"} for i in range(3)])
        self.assertEqual(rc.runner_version_of(rep), "0.10.0")
        self.assertEqual(rc.klt_version_of(rep), "0.10.11.dev670+ge2af956e0845")

    def test_disagreeing_shards_are_counted_not_averaged(self):
        """Shards can legitimately disagree (a fleet image rolled mid-run); the roll-up names each
        build with the shards that reported it, in first-seen order."""
        rep = self.sharded({"job_id": "a", "runner_klt_version": "0.10.0"},
                           {"job_id": "b", "runner_klt_version": "0.9.0"},
                           {"job_id": "c", "runner_klt_version": "0.10.0"})
        self.assertEqual(rc.runner_version_of(rep), "0.10.0 (2 shards), 0.9.0 (1 shard)")

    def test_a_shard_that_reported_no_version_is_counted_never_dropped(self):
        """A lost (`null`) shard and a block without the field both lack the version: with every
        present shard agreeing, the value is still named, beside the number that reported none."""
        lost = self.sharded({"job_id": "a", "runner_klt_version": "0.10.0"}, None, None)
        self.assertEqual(rc.runner_version_of(lost), "0.10.0 (1 shard); 2 shards reported none")
        bare = self.sharded({"job_id": "a", "runner_klt_version": "0.10.0"}, {"job_id": "b"})
        self.assertEqual(rc.runner_version_of(bare), "0.10.0 (1 shard); 1 shard reported none")
        mixed = self.sharded({"job_id": "a", "runner_klt_version": "0.10.0"},
                             {"job_id": "b", "runner_klt_version": "0.9.0"}, None)
        self.assertEqual(rc.runner_version_of(mixed), "0.10.0 (1 shard), 0.9.0 (1 shard); 1 shard reported none")

    def test_a_fleet_of_no_versions_is_the_marker(self):
        self.assertEqual(rc.runner_version_of(self.sharded(None, None)), self.MARKER)
        self.assertEqual(rc.klt_version_of(self.sharded({"job_id": "a"})), self.MARKER)
        self.assertEqual(rc.runner_version_of(self.sharded()), self.MARKER)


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
        artifacts = sorted((REPO / "sim/bitcell/corners").glob("**/*.json.gz")) + \
            sorted((REPO / "sim/column/corners").glob("**/*.json.gz"))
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


if __name__ == "__main__":
    unittest.main()
