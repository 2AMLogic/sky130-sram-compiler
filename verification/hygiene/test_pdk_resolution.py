"""PDK-free regression test: the deck runners must resolve a variant DIR while
PDK keeps its variant-NAME meaning, and both must resolve the same one.

Usage: python3 -I verification/hygiene/test_pdk_resolution.py

Issue #131: design/bitcell/three_deck_drc.sh and verification/marker/
run_checks.sh each read ${PDK:-...} as a directory, which collided with
sim/env.sh exporting PDK=sky130A (the ciel/volare convention: PDK is the
variant NAME, PDK_ROOT its parent dir). Both runners now resolve

    PDK_DIR=${SKY130_VARIANT_DIR:-${PDK_ROOT:-$HOME/.ciel}/${PDK:-sky130A}}

through one function, sky130_drc_variant_dir in design/bitcell/variant_dir.sh
(issue #322), which each of them sources.

This suite runs each runner's real code path against a stubbed `klt` on PATH
and a fake variant dir under a fake HOME, so it needs no PDK install and no
klayout engine. It asserts, in the exact #131 collision shape (PDK=sky130A
with PDK_ROOT and SKY130_VARIANT_DIR unset), that the resolved dir is absolute
and correct; that both legacy styles still resolve; and that the old dir-style
override and a non-absolute dir now fail loudly naming SKY130_VARIANT_DIR,
each runner under its own error prefix. With the klt-python stub emitting one
GDS it also follows run_checks.sh into its three-deck loop and asserts that
build_cases.py and the downstream mr deck were given the same variant dir on
every resolution leg.
"""
import os
import pathlib
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
THREE_DECK = REPO / "design/bitcell/three_deck_drc.sh"
RUN_CHECKS = REPO / "verification/marker/run_checks.sh"
DECK_REL = "libs.tech/klayout/drc/sky130A_mr.drc"

KLT_STUB = "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"${KLT_STUB_LOG:?}\"\nexit 0\n"
# <klt python> -I <script> <args...>: logs the call; the build_cases.py call
# also writes one GDS into its outdir when KLT_STUB_GDS names the case.
PY_STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "${KLT_PY_LOG:?}"
case "$2" in
  */build_cases.py) [ -n "${KLT_STUB_GDS:-}" ] && : > "$4/$KLT_STUB_GDS.gds" ;;
esac
exit 0
"""


class PDKResolution(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        self.home = root / "home"
        self.variant = self.home / ".ciel" / "sky130A"
        deck = self.variant / DECK_REL
        deck.parent.mkdir(parents=True)
        deck.write_text("# stub deck\n")
        self.bin = root / "bin"
        self.bin.mkdir()
        (self.bin / "klt").write_text(KLT_STUB)
        (self.bin / "klt").chmod(0o755)
        self.klt_py = self.bin / "klt-python-stub"
        self.klt_py.write_text(PY_STUB)
        self.klt_py.chmod(0o755)
        self.klt_log = root / "klt.log"
        self.py_log = root / "klt_py.log"
        self.out = root / "out"

    def run_env(self, **over):
        e = {k: v for k, v in os.environ.items()
             if k not in ("PDK", "PDK_ROOT", "SKY130_VARIANT_DIR", "KLT_PY")}
        e["HOME"] = str(self.home)
        e["PATH"] = f"{self.bin}:{e.get('PATH', '')}"
        e["KLT_STUB_LOG"] = str(self.klt_log)
        e["KLT_PY_LOG"] = str(self.py_log)
        e.update(over)
        return e

    def run_three_deck(self, **over):
        return subprocess.run(
            [str(THREE_DECK), "dummy.gds", str(self.out)],
            env=self.run_env(**over), capture_output=True, text=True, timeout=120)

    def run_checks(self, out, **over):
        return subprocess.run(
            [str(RUN_CHECKS), str(out)],
            env=self.run_env(KLT_PY=str(self.klt_py), **over),
            capture_output=True, text=True, timeout=120)

    def deck_file_args(self):
        return self.klt_log.read_text().splitlines()

    def test_collision_shape_resolves_absolute_dir(self):
        # The exact #131 shape: sim/env.sh sourced -> PDK=sky130A, PDK_ROOT and
        # SKY130_VARIANT_DIR unset. The old code read PDK as a directory and aborted.
        r = self.run_three_deck(PDK="sky130A")
        self.assertEqual(r.returncode, 0, r.stderr)
        mr = [l for l in self.deck_file_args() if "--deck-file" in l]
        self.assertEqual(len(mr), 1, self.klt_log.read_text())
        self.assertIn(f"--deck-file {self.variant / DECK_REL} ", mr[0])
        self.assertIn("--deck-var feol=true --deck-var beol=true --deck-var thr=1", mr[0])

    def test_nothing_sourced_falls_back_to_ciel_default(self):
        r = self.run_three_deck()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"--deck-file {self.variant / DECK_REL}",
                      self.deck_file_args()[2])

    def test_variant_dir_wins_over_disagreeing_pdk(self):
        # sky130B does not exist under the fake ciel root, so only the
        # SKY130_VARIANT_DIR leg can resolve.
        r = self.run_three_deck(SKY130_VARIANT_DIR=str(self.variant), PDK="sky130B")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"--deck-file {self.variant / DECK_REL}",
                      self.deck_file_args()[2])

    def test_dir_style_pdk_override_fails_loudly(self):
        # Old README style: PDK=<.../sky130A> as a directory. Must fail loudly
        # naming SKY130_VARIANT_DIR, not silently mis-resolve. The path is
        # absolute, so it is the deck runner's mr-deck-exists check that fires.
        r = self.run_three_deck(PDK=str(self.variant))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("three_deck_drc: mr deck not found at", r.stderr)
        self.assertIn("SKY130_VARIANT_DIR", r.stderr)

    def test_variant_dir_keeps_trailing_newline_in_both_runners(self):
        # Only the unrequested neighbor has a deck. Both the fixture builder
        # and the missing-deck diagnostic must receive the exact override.
        requested = self.variant.with_name("sky130A\n")
        r = self.run_checks(self.out, SKY130_VARIANT_DIR=str(requested),
                            KLT_STUB_GDS="one_case")
        self.assertEqual(
            self.py_log.read_text(),
            f"-I {REPO / 'verification/marker/build_cases.py'} {requested} {self.out}\n")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn(f"three_deck_drc: mr deck not found at {requested / DECK_REL} ", r.stderr)
        self.assertFalse(self.klt_log.exists())

    def test_relative_runner_paths_with_cdpath(self):
        for script, args in ((THREE_DECK, ["dummy.gds", str(self.out)]),
                             (RUN_CHECKS, [str(self.out)])):
            with self.subTest(script=script):
                r = subprocess.run(
                    [script.relative_to(REPO), *args], cwd=REPO,
                    env=self.run_env(CDPATH=".", KLT_PY=str(self.klt_py), KLT_STUB_GDS="one_case"),
                    capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_non_absolute_dir_fails_naming_override(self):
        r = self.run_three_deck(PDK_ROOT="relative/pdk", PDK="sky130A")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("three_deck_drc: PDK_DIR=", r.stderr)
        self.assertIn("SKY130_VARIANT_DIR", r.stderr)

    def test_run_checks_passes_absolute_dir_to_build_cases(self):
        r = self.run_checks(self.out, PDK="sky130A")
        self.assertEqual(r.returncode, 0, r.stderr)
        first = self.py_log.read_text().splitlines()[0]
        self.assertEqual(
            first, f"-I {REPO / 'verification/marker/build_cases.py'} "
                   f"{self.variant} {self.out}",
            "run_checks.sh did not pass an absolute variant dir to build_cases.py")

    def test_run_checks_rejects_non_absolute_dir_under_its_own_prefix(self):
        r = self.run_checks(self.out, PDK_ROOT="relative/pdk", PDK="sky130A")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("run_checks: PDK_DIR=", r.stderr)
        self.assertIn("SKY130_VARIANT_DIR", r.stderr)
        self.assertFalse(self.py_log.exists(),
                         "run_checks.sh built the fixtures from a non-absolute dir")

    def test_run_checks_mr_deck_comes_from_the_builders_variant_dir(self):
        # run_checks.sh resolves the variant dir for build_cases.py, then
        # three_deck_drc.sh resolves it again for the mr deck. One GDS from the
        # builder -> one three-deck run; both must land in the same dir on every
        # leg, or a one-sided edit to one runner splits fixture and deck.
        pdks, override = self.home / "pdks", self.home / "override" / "sky130A"
        other = self.home / ".ciel" / "sky130B"
        for v in (other, pdks / "sky130B", override):
            (v / DECK_REL).parent.mkdir(parents=True)
            (v / DECK_REL).write_text("# stub deck\n")
        legs = (({"PDK": "sky130A"}, self.variant),
                ({"PDK": "sky130B"}, other),
                ({"PDK_ROOT": str(pdks), "PDK": "sky130B"}, pdks / "sky130B"),
                ({"SKY130_VARIANT_DIR": str(override), "PDK_ROOT": str(pdks),
                  "PDK": "sky130B"}, override))
        for i, (over, want) in enumerate(legs):
            with self.subTest(env=over):
                out = self.out / f"leg{i}"
                self.klt_log.write_text("")
                self.py_log.write_text("")
                r = self.run_checks(out, KLT_STUB_GDS="one_case", **over)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(
                    self.py_log.read_text().splitlines()[0],
                    f"-I {REPO / 'verification/marker/build_cases.py'} {want} {out}")
                decks = self.klt_log.read_text().splitlines()
                self.assertEqual(len(decks), 3, decks)
                self.assertEqual(
                    decks[2],
                    f"drc {out}/one_case.gds --engine klayout "
                    f"--deck-file {want / DECK_REL} "
                    "--deck-var feol=true --deck-var beol=true --deck-var thr=1 "
                    "--format json")


if __name__ == "__main__":
    unittest.main()
