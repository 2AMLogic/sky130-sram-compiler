#!/usr/bin/env python3
"""PDK-free generator and wrapper tests: python3 -I sim/column/lib/test_probe_selection.py"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
MACRO = "design/compiler/macro/sram_256x32_m4.spice"
TRANSIENT = ["col_read0", "col_read1", "col_write0", "col_write1", "col_write0_nowen"]

# The wrappers call this entry point in the temporary repo. Extend the real
# generator's output so the real writer, drift check and listing see the same probes.
FIXTURE_GENERATOR = """
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import column_generator as gen

build = gen.build
def build_with_fixtures():
    build()
    for directory, extra in [("requests", "schematic_extra"), ("requests/pex", "pex_extra")]:
        gen.files[f"{directory}/{extra}.probe.request.json"] = gen.files[f"{directory}/col_read0.probe.request.json"]

if "--list-probes" in sys.argv and os.environ.get("LIST_FAILURE"):
    with open(os.environ["CALLS"], "a") as log:
        print("list-probes", sys.argv[-1], file=log)
    if os.environ["LIST_FAILURE"] == "partial":
        print("col_read0")
        sys.exit(1)
    sys.exit(0)

with patch.object(gen, "build", build_with_fixtures):
    gen.main()
"""

KLT = r"""#!/usr/bin/env bash
set -eu
case "$1" in
  sim)
    echo sim >> "$CALLS"
    echo "$PWD/$2" >> "$REQUESTS"
    ;;
  pex)
    echo pex >> "$CALLS"
    shift 2  # klt pex LAYOUT REQUEST... [options]
    while (( $# )) && [[ $1 != -* ]]; do
      echo "$PWD/$1" >> "$REQUESTS"
      shift
    done
    ;;
  lvs)
    status=match
    if [[ $(cat) == *slice_bad.spice* ]]; then status=mismatch; fi
    printf '{"status":"%s","counts":{"nets":{"matched":1,"layout":1},"devices":{"matched":1,"layout":1}}}\n' "$status"
    ;;
  *) exit 1 ;;
esac
"""

CHECKER = """
import os
from pathlib import Path
import sys

with open(os.environ["CHECKS"], "a") as log:
    print(Path(__file__).name, sys.argv[1], file=log)
"""


class ColumnGeneratorTest(unittest.TestCase):
    def test_one_macro_snapshot_per_build(self):
        macro = ROOT / MACRO
        source = macro.read_text()
        read_text = Path.read_text
        reads = []

        def changing_macro(path, *args, **kwargs):
            if path != macro:
                return read_text(path, *args, **kwargs)
            width = "0.42" if not reads else "0.43"
            reads.append(width)
            return re.sub(r"^(XMPL .* W=)[\d.]+", rf"\g<1>{width}", source, flags=re.M)

        lib = str(Path(__file__).resolve().parent)
        with patch.object(sys, "path", [lib, *sys.path]), patch.object(Path, "read_text", changing_macro):
            import make_column_tb as gen

            self.assertEqual(reads, [])
            for build, width in enumerate(("0.42", "0.43"), start=1):
                with patch.object(gen, "files", {}) as files:
                    gen.build()
                self.assertEqual(len(reads), build)
                for mode in ("read", "hold"):
                    for bench, count in [(f"{mode}_snm", 1), (f"mc_{mode}_snm", 2), (f"mc_{mode}_snm_neg", 2)]:
                        name = f"tb/col_{bench}.sp"
                        widths = re.findall(r"^XMP[ab]? .* w=([\d.]+)", files[name], re.M)
                        self.assertEqual(widths, [width] * count, name)
                flat = files[f"tb/pex/{gen.SLICE_TOP}.spice"]
                widths = re.findall(r"^Xxc\d+_\d+\.MPL .* W=([\d.]+)", flat, re.M)
                self.assertEqual(widths, [width] * (gen.ROWS * gen.COLS))


class ProbeSelectionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.column = self.root / "sim/column"
        lib = self.column / "lib"
        lib.mkdir(parents=True)
        for name in ("run.sh", "run_pex.sh"):
            shutil.copy(ROOT / "sim/column" / name, self.column / name)
        for path in ("sim/bitcell/lib/tb_common.py", MACRO):
            (self.root / path).parent.mkdir(parents=True)
            shutil.copy(ROOT / path, self.root / path)
        shutil.copy(ROOT / "sim/column/lib/make_column_tb.py", lib / "column_generator.py")
        generator = lib / "make_column_tb.py"
        generator.write_text(FIXTURE_GENERATOR)
        subprocess.run([sys.executable, "-I", generator], check=True, stdout=subprocess.DEVNULL)
        for directory in (self.column / "requests", self.column / "requests/pex"):
            (directory / "stale.probe.request.json").write_text("{}")

        (self.root / "sim/env.sh").write_text("export PDK=sky130A\n")
        for name in ("check_probe.py", "check_pex_probe.py"):
            (lib / name).write_text(CHECKER)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        for name, script in {
            "ngspice": "#!/bin/sh\nexit 1\n",  # only the PATH check needs ngspice
            "uv": "#!/bin/sh\nexit 0\n",  # layout drift check
            "uvx": '#!/bin/sh\nshift 2\nexec "$@"\n',  # --from PACKAGE klt ...
            "klt": KLT,
        }.items():
            (bin_dir / name).write_text(script)
            (bin_dir / name).chmod(0o755)
        self.env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    def run_wrapper(self, wrapper, *benches, failure=""):
        logs = {key: self.root / key for key in ("CALLS", "REQUESTS", "CHECKS")}
        for log in logs.values():
            log.write_text("")
        result = subprocess.run(["bash", self.column / wrapper, *benches], capture_output=True, text=True,
                                env=dict(self.env, **logs, LIST_FAILURE=failure))
        return result, {key: path.read_text().splitlines() for key, path in logs.items()}

    def assert_selection(self, wrapper, benches, *args, failure=""):
        result, logs = self.run_wrapper(wrapper, *args, failure=failure)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        directory = self.column / "requests"
        checker = "check_probe.py"
        if wrapper == "run_pex.sh":
            directory = directory / "pex"
            checker = "check_pex_probe.py"
            calls = ["pex"]
        else:
            calls = ["sim"] * len(benches)
        self.assertEqual(logs["REQUESTS"], [str(directory / f"{b}.probe.request.json") for b in benches])
        self.assertEqual(logs["CHECKS"], [f"{checker} {b}" for b in benches])
        self.assertEqual(logs["CALLS"], calls)

    def test_generated_defaults(self):
        for wrapper, expected in [
            ("run.sh", ["col_read_snm", "col_hold_snm", *TRANSIENT, "schematic_extra"]),
            ("run_pex.sh", [*TRANSIENT, "pex_extra"]),
        ]:
            with self.subTest(wrapper=wrapper):
                self.assert_selection(wrapper, expected)

    def test_explicit_order_and_repeats_bypass_listing(self):
        benches = ["col_write1", "col_read0", "col_write1"]
        for wrapper in ("run.sh", "run_pex.sh"):
            with self.subTest(wrapper=wrapper):
                self.assert_selection(wrapper, benches, *benches, failure="partial")

    def test_invalid_list_stops_before_simulation(self):
        for wrapper, suite in (("run.sh", "schematic"), ("run_pex.sh", "pex")):
            for failure in ("empty", "partial"):
                with self.subTest(wrapper=wrapper, failure=failure):
                    result, logs = self.run_wrapper(wrapper, failure=failure)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(logs, {"CALLS": [f"list-probes {suite}"], "REQUESTS": [], "CHECKS": []})


if __name__ == "__main__":
    unittest.main()
