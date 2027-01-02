"""PDK-free drift test: the controller SDF functional-verification requests are
derived from one base request and still equal the three templates they replace.

Usage: python3 -I layout/control/sdf/test_make_fv_request.py

`fv-sdf-tt.request.json.in`, `fv-sdf-ss.request.json.in` and
`fv-zero-delay-tt.request.json.in` were three copies of one request -- the same
routed netlist, cell models, cocotb bench, SRAM geometry and seeds -- differing
only in `options.sdf`, so every shared setting needed three coordinated edits.
make_fv_request.py now derives the three cases from fv.request.json.in, and this
suite holds that derivation to what it replaced:

- BASE_REVISION_REQUEST is
  `git show f9ccf5b4e255:layout/control/sdf/fv-zero-delay-tt.request.json.in`
  parsed, and BASE_REVISION_SDF holds the two `options.sdf` blocks that were the
  only differences in the tt and ss templates on that revision (the last commit
  carrying all three). Every derived request must equal its base-revision
  request as parsed JSON, with the same PDK path substituted on both sides.
- a case differs from the base by `options.sdf` only, and the zero-delay control
  omits that key rather than carrying it as null.
- sdf/ holds exactly one request template, so a per-case copy cannot return
  beside the base, and run_functional_sdf.sh runs each derived case in its role.
- the generator refuses a base that annotates, and the CLI refuses to write a
  request that still carries the PDK placeholder.
- the CLI prints the resolved request path for klt. Directory symlinks to the
  template directory preserve relative inputs, but a file symlink crossing
  that directory's boundary needs absolute inputs in either direction (#377).

Every probe runs on a throwaway copy; nothing inside the repository is written.
"""

import copy
import json
import pathlib
import pprint
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[3]
SDF_DIR = REPO / "layout/control/sdf"
GENERATOR = SDF_DIR / "make_fv_request.py"
RUNNER = SDF_DIR / "run_functional_sdf.sh"
PDK_TOKEN = "@SKY130_VARIANT_DIR@"
PDK_DIR = "/pdk/sky130A"

TT, SS, CONTROL = "fv-sdf-tt", "fv-sdf-ss", "fv-zero-delay-tt"

BASE_REVISION_REQUEST = {
    "schema": "klt.functional_verification.request/1",
    "engine": "icarus",
    "sources": [
        "@SKY130_VARIANT_DIR@/libs.ref/sky130_fd_sc_hd/verilog/primitives.v",
        "@SKY130_VARIANT_DIR@/libs.ref/sky130_fd_sc_hd/verilog/sky130_fd_sc_hd.v",
        "../sram_ctrl_routed.v",
        "../../../rtl/sram_behav.v",
        "../../../rtl/tb/cocotb/tb_top.v",
    ],
    "hdl_toplevel": "tb_top",
    "testbench": {
        "module": "test_sram_ctrl",
        "search_path": "../../../rtl/tb/cocotb",
    },
    "env": {
        "SRAM_WORDS": "256",
        "SRAM_BITS": "32",
        "SRAM_SEED": "20261027",
    },
    "options": {
        "timescale": ["1ns", "1ps"],
        "random_seed": 20261120,
        "defines": {"SYNTH_NETLIST": None},
    },
}

BASE_REVISION_SDF = {
    TT: {"file": "sram_ctrl.tt_025C_1v80.sdf", "corner": "typ", "scope": "dut"},
    SS: {"file": "sram_ctrl.ss_n40C_1v28.sdf", "corner": "typ", "scope": "dut"},
}


def _with_sdf(request, sdf):
    annotated = copy.deepcopy(request)
    annotated["options"]["sdf"] = dict(sdf)
    return annotated


BASE_REVISION_REQUESTS = {
    TT: _with_sdf(BASE_REVISION_REQUEST, BASE_REVISION_SDF[TT]),
    SS: _with_sdf(BASE_REVISION_REQUEST, BASE_REVISION_SDF[SS]),
    CONTROL: BASE_REVISION_REQUEST,
}

RUNNER_REPORT_AND_ROLE = {
    TT: ("item7-digital.json", "annotated"),
    SS: ("item7-digital-ss-n40C-1v28.json", "annotated"),
    CONTROL: ("item7-digital-unannotated.json", "control"),
}

RUN_LINE = re.compile(
    r'^run\s+(\S+)\s+"?\$out_dir/([^"\s]+?)"?\s+(annotated|control)(?:\s+\S+)?\s*$',
    re.MULTILINE,
)

sys.path.insert(0, str(SDF_DIR))
import make_fv_request as fv


def show(request):
    return pprint.pformat(request, width=99)


def base_revision_request(case, pdk_dir=None):
    """The request `case` had on the base revision, parsed, with `pdk_dir`
    substituted textually the way the retired `sed` did."""
    text = json.dumps(BASE_REVISION_REQUESTS[case])
    if pdk_dir:
        text = text.replace(PDK_TOKEN, pdk_dir)
    return json.loads(text)


def repository_inputs(request):
    """The request's paths that are relative beside the base and absolute
    elsewhere: the non-PDK sources, the bench search path and the SDF file."""
    paths = [
        path
        for path, original in zip(request["sources"], BASE_REVISION_REQUEST["sources"])
        if not original.startswith(PDK_TOKEN)
    ]
    paths.append(request["testbench"]["search_path"])
    if "sdf" in request["options"]:
        paths.append(request["options"]["sdf"]["file"])
    return paths


class DerivedRequestsMatchBaseRevision(unittest.TestCase):
    def test_case_set_is_the_base_revision_template_set(self):
        self.assertEqual(
            set(fv.CASES),
            set(BASE_REVISION_REQUESTS),
            "the derived cases are no longer exactly the three requests the "
            "base revision committed",
        )

    def test_template_form_equals_base_revision(self):
        for case in BASE_REVISION_REQUESTS:
            with self.subTest(case=case):
                self.assertEqual(
                    show(fv.build_request(case)), show(base_revision_request(case))
                )

    def test_same_pdk_path_on_both_sides(self):
        for case in BASE_REVISION_REQUESTS:
            with self.subTest(case=case):
                request = fv.build_request(case, PDK_DIR)
                self.assertNotIn(PDK_TOKEN, show(request))
                self.assertEqual(
                    show(request), show(base_revision_request(case, PDK_DIR))
                )

    def test_rendered_request_parses_back(self):
        for case in BASE_REVISION_REQUESTS:
            with self.subTest(case=case):
                request = fv.build_request(case, PDK_DIR)
                self.assertEqual(json.loads(fv.render(request)), request)


class CasesShareTheBaseStimulus(unittest.TestCase):
    def test_base_does_not_annotate(self):
        self.assertNotIn("sdf", fv.load_base()["options"])

    def test_every_case_differs_from_base_by_sdf_only(self):
        base = fv.load_base()
        for case, sdf in fv.CASES.items():
            with self.subTest(case=case):
                request = fv.build_request(case)
                added = request["options"].pop("sdf", None)
                self.assertEqual(show(request), show(base))
                if sdf is None:
                    self.assertIsNone(added)
                else:
                    self.assertEqual(added, BASE_REVISION_SDF[case])

    def test_control_omits_sdf_key(self):
        self.assertNotIn("sdf", fv.build_request(CONTROL)["options"])
        self.assertNotIn('"sdf"', fv.render(fv.build_request(CONTROL)))

    def test_annotated_cases_differ_only_in_the_sdf_file(self):
        tt, ss = fv.build_request(TT), fv.build_request(SS)
        self.assertNotEqual(tt["options"]["sdf"]["file"], ss["options"]["sdf"]["file"])
        del tt["options"]["sdf"]["file"], ss["options"]["sdf"]["file"]
        self.assertEqual(show(tt), show(ss))

    def test_sdf_file_of_each_annotated_case_is_committed(self):
        for case in (TT, SS):
            with self.subTest(case=case):
                name = fv.build_request(case)["options"]["sdf"]["file"]
                self.assertTrue((SDF_DIR / name).is_file(), name)


class OneTemplateFeedsTheRunner(unittest.TestCase):
    def test_only_template_is_the_base(self):
        templates = sorted(p.name for p in SDF_DIR.glob("*.request.json.in"))
        self.assertEqual(
            templates,
            [fv.BASE_NAME],
            "a per-case request template is back beside the base: derive the "
            "case in make_fv_request.py instead",
        )

    def test_runner_runs_each_case_once_in_its_role(self):
        runs = RUN_LINE.findall(RUNNER.read_text())
        self.assertEqual(
            {case: (report, role) for case, report, role in runs},
            RUNNER_REPORT_AND_ROLE,
        )


class GeneratorRefusesAnnotatingBase(unittest.TestCase):
    def test_annotating_base_is_refused(self):
        poisoned = _with_sdf(BASE_REVISION_REQUEST, BASE_REVISION_SDF[TT])
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp) / fv.BASE_NAME
            base.write_text(json.dumps(poisoned))
            with self.assertRaises(ValueError):
                fv.build_request(CONTROL, base=base)


class Cli(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="fv-request-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.dir = self.root / "real"
        self.dir.mkdir()
        self.away = self.root / "away"
        self.away.mkdir()
        shutil.copy(GENERATOR, self.dir / GENERATOR.name)
        (self.dir / fv.BASE_NAME).write_text((SDF_DIR / fv.BASE_NAME).read_text())

    def write_base(self, text):
        (self.dir / fv.BASE_NAME).write_text(text)

    def run_cli(self, *args, generator=None):
        return subprocess.run(
            [sys.executable, "-I", generator or self.dir / GENERATOR.name, *args],
            cwd=self.dir,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def generate_file(self, case, out, *, generator=None, pdk_dir=PDK_DIR):
        """Check the filename handed to klt and read the request from there."""
        target = out.resolve()
        result = self.run_cli(
            case, "--pdk-dir", pdk_dir, "--out", out, generator=generator
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"make_fv_request.py: {case} -> {target}\n")
        return json.loads(target.read_text())

    def assert_nothing_written(self):
        self.assertEqual(
            sorted(p.name for p in self.dir.iterdir()),
            [fv.BASE_NAME, GENERATOR.name],
            "a request was written although the run was refused",
        )

    def test_writes_requested_file(self):
        request = self.generate_file(SS, self.dir / "custom.json")
        self.assertEqual(request, base_revision_request(SS, PDK_DIR))

    def test_symlinked_base_directory_keeps_relative_inputs(self):
        """`--out` reaching the template directory through a directory symlink
        writes what the real path writes: relative repository inputs, absolute
        PDK models and no options.sdf for the control (#377)."""
        # Put the link under a different parent so klt's lexical handling of
        # ../sram_ctrl_routed.v would point elsewhere through the alias.
        link = self.away / "link"
        link.symlink_to(self.dir, target_is_directory=True)
        for case in BASE_REVISION_REQUESTS:
            for directory in (self.dir, link):
                with self.subTest(case=case, directory=directory):
                    out = directory / f"{case}-{directory.name}.json"
                    request = self.generate_file(
                        case, out, generator=directory / GENERATOR.name
                    )
                    self.assertEqual(request, base_revision_request(case, PDK_DIR))

    def test_symlink_to_elsewhere_still_anchors_inputs(self):
        """Only a symlink to the template directory is beside the base: a request
        written through any other symlink is relocated and keeps absolute inputs."""
        link = self.root / "away-link"
        link.symlink_to(self.away.name, target_is_directory=True)
        direct = self.generate_file(SS, self.away / "nested/a.json", generator=GENERATOR)
        linked = self.generate_file(SS, link / "nested/b.json", generator=GENERATOR)
        self.assertEqual(direct, linked)
        for path in repository_inputs(linked):
            self.assertTrue(pathlib.Path(path).is_absolute(), path)
            self.assertTrue(pathlib.Path(path).exists(), path)

    def test_file_symlink_crossing_the_base_directory_anchors_inputs(self):
        original = base_revision_request(SS, PDK_DIR)
        anchored = [str((self.dir / p).resolve()) for p in repository_inputs(original)]
        for link, target, beside in (
            (self.dir / "local.json", self.dir / "local-target.json", True),
            (self.dir / "out.json", self.away / "target.json", False),
            (self.away / "in.json", self.dir / "target.json", False),
        ):
            with self.subTest(link=link, target=target):
                link.symlink_to(target)
                request = self.generate_file(SS, link)
                if beside:
                    self.assertEqual(request, original)
                else:
                    self.assertEqual(repository_inputs(request), anchored)

    def test_relocated_request_resolves_all_inputs(self):
        pdk = self.dir / "sky130A"
        for source in BASE_REVISION_REQUEST["sources"]:
            if source.startswith(PDK_TOKEN):
                model = pathlib.Path(source.replace(PDK_TOKEN, str(pdk)))
                model.parent.mkdir(parents=True, exist_ok=True)
                model.touch()
        for case in BASE_REVISION_REQUESTS:
            with self.subTest(case=case):
                out = self.dir / "scratch/nested" / f"{case}.json"
                request = self.generate_file(
                    case, out, generator=GENERATOR, pdk_dir=pdk.name
                )
                original = base_revision_request(case, str(pdk))
                self.assertEqual(len(request["sources"]), len(original["sources"]))
                for path, expected in zip(request["sources"], original["sources"]):
                    self.assertTrue((out.parent / path).samefile(SDF_DIR / expected))
                bench = request["testbench"]
                module = out.parent / bench["search_path"] / (bench["module"] + ".py")
                self.assertTrue(
                    module.samefile(REPO / "rtl/tb/cocotb/test_sram_ctrl.py")
                )
                if case == CONTROL:
                    self.assertNotIn("sdf", request["options"])
                else:
                    sdf = request["options"]["sdf"]["file"]
                    self.assertTrue(
                        (out.parent / sdf).samefile(
                            SDF_DIR / BASE_REVISION_SDF[case]["file"]
                        )
                    )

    def test_default_output_sits_beside_the_base(self):
        result = self.run_cli(TT, "--pdk-dir", PDK_DIR)
        self.assertEqual(result.returncode, 0, result.stderr)
        request = self.dir / f".fv-{TT}.request.json"
        self.assertEqual(
            json.loads(request.read_text()), base_revision_request(TT, PDK_DIR)
        )
        self.assertEqual([p.name for p in self.dir.glob(".fv-*")], [request.name])

    def test_stdout_keeps_the_placeholder_without_pdk_dir(self):
        result = self.run_cli(CONTROL, "--out", "-")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), base_revision_request(CONTROL))
        self.assert_nothing_written()

    def test_stdout_substitutes_with_pdk_dir(self):
        result = self.run_cli(SS, "--pdk-dir", PDK_DIR, "--out", "-")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), base_revision_request(SS, PDK_DIR))

    def test_refuses_file_output_without_pdk_dir(self):
        for args in ([TT], [SS, "--out", "x.json"]):
            with self.subTest(args=args):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(PDK_TOKEN, result.stderr)
                self.assert_nothing_written()

    def test_refuses_empty_pdk_dir(self):
        result = self.run_cli(TT, "--pdk-dir", "")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("--pdk-dir", result.stderr)
        self.assert_nothing_written()

    def test_unknown_case_writes_nothing(self):
        result = self.run_cli("fv-sdf-ff", "--pdk-dir", PDK_DIR)
        self.assertEqual(result.returncode, 2, result.stderr)
        for case in BASE_REVISION_REQUESTS:
            self.assertIn(case, result.stderr)
        self.assert_nothing_written()

    def test_refuses_annotating_base(self):
        poisoned = _with_sdf(BASE_REVISION_REQUEST, BASE_REVISION_SDF[SS])
        self.write_base(json.dumps(poisoned))
        result = self.run_cli(SS, "--pdk-dir", PDK_DIR)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("options.sdf", result.stderr)
        self.assert_nothing_written()

    def test_refuses_unparseable_base(self):
        self.write_base("{")
        result = self.run_cli(CONTROL, "--pdk-dir", PDK_DIR)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assert_nothing_written()


if __name__ == "__main__":
    unittest.main()
