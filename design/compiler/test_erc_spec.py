"""Tests for the ERC specs and severed-rail negative controls (needs klayout):
  uv run --no-project --with klayout python -I design/compiler/test_erc_spec.py
"""
import pathlib
import sys
import tempfile
import unittest

import klayout.db as db

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "layout/erc"))
import gen_erc_spec as ge  # noqa: E402
from erc_report import sever  # noqa: E402
from layout_cells import BC_W, VDD_XS, VSS_XS  # noqa: E402
from sky130_pdk import LAYERS, write_gds  # noqa: E402


class ErcSpec(unittest.TestCase):
    def test_committed_reference(self):
        self.assertEqual((ROOT / "layout/erc/erc_macro_spec.json").read_text(), ge.render(ge.macro_spec(256, 32, 4)))
        self.assertEqual((ROOT / "layout/erc/erc_control_spec.json").read_text(), ge.render(ge.control_spec()))

    def test_supplies_are_vdd_vss_and_ties_declared(self):
        s = ge.macro_spec(256, 32, 4)
        self.assertEqual([(n["name"], n["kind"]) for n in s["nets"]], [("VDD", "supply"), ("VSS", "supply")])
        self.assertTrue(all(n["roles"] for n in s["nets"]))
        self.assertEqual([t["name"] for t in s["ties"]], ["nwell_tie", "psub_array_straps", "psub_colmux_taps"])

    def test_spec_follows_size(self):
        a, b = ge.macro_spec(256, 32, 4), ge.macro_spec(64, 8, 2)
        self.assertNotEqual(a, b)
        straps = lambda s: s["ties"][1]["well_boxes"]           # noqa: E731
        taps = lambda s: s["ties"][2]["well_boxes"]             # noqa: E731
        self.assertEqual(len(straps(a)), 5)                      # 64 rows: below row 0, every 16, above the last
        self.assertEqual(len(straps(b)), 3)                      # 32 rows
        self.assertEqual(len(taps(a)), 32 * 4 // 4 * 4)          # one bulk tap per column (bits * mux)
        self.assertEqual(len(taps(b)), 8 * 2)

    def test_control_spec_covers_pdn_straps(self):
        names = {s["name"] for s in ge.control_spec()["stackup"]}
        self.assertTrue({"met1", "met4", "met5"} <= names)       # P&R response power.straps layers

    def test_severed_rails(self):
        layout = db.Layout()
        top = layout.create_cell("TOP")
        rails = layout.create_cell("RAILS")
        centers = {"m1": VSS_XS, "li": VSS_XS, "m2": VDD_XS}
        for layer, xs in centers.items():
            for x in xs:
                rails.shapes(layout.layer(*LAYERS[layer])).insert(db.DBox(x - 0.1, 49, x + 0.1, 53))
        for col in (63, 64):
            top.insert(db.DCellInstArray(rails.cell_index(), db.DTrans(col * BC_W, 0)))
        row = db.Region(db.DBox(64 * BC_W, 50, 65 * BC_W, 51.8).to_itype(layout.dbu))

        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp)
            src = out / "source.gds"
            write_gds(layout, src)
            sever(src, out)
            first = {p: p.read_bytes() for p in out.glob("severed_*.gds")}
            sever(src, out)
            for rail, cut_layers in (("vss", {"m1", "li"}), ("vdd", {"m2"})):
                path = out / f"severed_{rail}.gds"
                self.assertEqual(path.read_bytes(), first[path])
                # Same-second repeats alone cannot catch a timestamped writer.
                # The BGNLIB timestamps must match the deterministic source header.
                self.assertEqual(first[path][10:34], src.read_bytes()[10:34])
                result = db.Layout()
                result.read(str(path))
                for layer in centers:
                    with self.subTest(rail=rail, layer=layer):
                        expected = db.Region(top.begin_shapes_rec(layout.layer(*LAYERS[layer])))
                        if layer in cut_layers:
                            expected -= row
                        actual = db.Region(result.top_cell().begin_shapes_rec(result.layer(*LAYERS[layer])))
                        self.assertTrue((actual ^ expected).is_empty())


if __name__ == "__main__":
    unittest.main()
