"""Leaf-cell layout layer of the SRAM compiler: drawing primitives and periphery cells.

design/compiler/gen_layout.py (the macro assembler and CLI entry point) imports
everything here; the split mirrors cells.py versus sram_compile.py on the netlist
side. Contents: the drawing constants, the Pen drawing helper, the contact stacks,
the standard-height CMOS cells built from two diffusion strips (std_cell, cell_inv,
cell_nand) and the column-pitch cells matched to the bitcell (cell_precharge,
cell_colmux, cell_senseamp, cell_wdrv). Nothing here depends on the array geometry
(ROW_DY, STRAP_H, PITCH_Y, ArrayGeom), which stays in gen_layout.py. The bitcell is
not drawn here: gen_layout.py tiles the committed design/bitcell/bitcell_6t.gds.

Device widths come from cells.SIZING (sizing.json) and the shared PDK rules and
layer table from design/sky130_pdk.py, so layout and netlist cannot drift apart
silently. All shapes are drawn to the ordinary (logic) sky130 rules.

Needs klayout's python module. Runs under `python -I`, which drops the script's own
directory from sys.path, so the sys.path inserts below precede the imports.
"""
import pathlib
import sys

import klayout.db as db

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # design/: sky130_pdk
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # -I drops the script dir
import cells  # noqa: E402
from sky130_pdk import (DIFF_END, IMPL, LAYERS, LIC, NPC_ENC,  # noqa: E402
                        POLY_DIFF, POLY_END, VIA)

# ---- layers (GDS layer, datatype) ------------------------------------------------
LBL = {"li": "li_lbl", "m1": "m1_lbl", "m2": "m2_lbl", "m3": "m3_lbl", "m4": "m4_lbl"}

# ---- drawing constants (um), all multiples of the 0.005 grid ----------------------
# LIC, VIA, DIFF_END, POLY_END, POLY_DIFF, IMPL and NPC_ENC are shared PDK
# rules, imported above from design/sky130_pdk.py; only compiler-local dimensions
# are defined here.
LI_W = 0.17          # li bar width
M1_W = 0.23          # m1 stub / pad width (mcon 0.17 + 0.03 enclosure each side)
M1_H = 0.37          # m1 pad height: 0.10 beyond the mcon (m1.5) and area >= 0.083
VIA2 = 0.20
PAD1 = 0.32          # m1 / m2 pad around via (0.085 enclosure)
PAD3 = 0.38          # m3 pad around via2 / via3 (0.09 enclosure)
POLY_PAD = 0.33      # poly contact pad
GATE_PITCH = 0.74    # gate-to-gate pitch of the periphery cells
RAIL = 0.29          # m1 supply rail width in the standard-height cells


def snap(v):
    """Round to the 0.005 um manufacturing grid."""
    return round(round(v / 0.005) * 0.005, 4)


class Pen:
    """A cell plus the helpers to draw shapes on it (um coordinates)."""

    default_labels = False      # cells are unlabelled inside the macro (see build()); tests switch it on

    def __init__(self, ly, name, labels=None):
        self.labels_on = Pen.default_labels if labels is None else labels
        self.ly = ly
        self.cell = ly.create_cell(name)
        self.name = name
        self.pins = {}      # name -> (layer, x, y)   m1/m2/m3 pad centres exported to the parent
        self.pin_rects = {}  # macro pins only: name -> (layer, x0, y0, x1, y1) of the pin metal

    def li(self, layer):
        return self.ly.layer(*LAYERS[layer])

    def rect(self, layer, x0, y0, x1, y1):
        self.cell.shapes(self.li(layer)).insert(
            db.DBox(snap(min(x0, x1)), snap(min(y0, y1)), snap(max(x0, x1)), snap(max(y0, y1))))

    def pad(self, layer, cx, cy, w, h=None):
        h = w if h is None else h
        self.rect(layer, cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)

    def cut(self, layer, cx, cy, size):
        self.pad(layer, cx, cy, size)

    def label(self, layer, text, x, y, drawing=False):
        """Text on the layer's label purpose; drawing=True repeats it on the drawing purpose
        (macro pins: `klt lef-abstract` resolves a pin's LEF layer from its declared GDS layer)."""
        if not self.labels_on:
            return
        self.cell.shapes(self.li(LBL[layer])).insert(db.DText(text, snap(x), snap(y)))
        if drawing:
            self.cell.shapes(self.li(layer)).insert(db.DText(text, snap(x), snap(y)))

    def pin(self, name, layer, x, y):
        self.pins[name] = (layer, snap(x), snap(y))
        self.label(layer, name, x, y)


# ---- contact stacks -----------------------------------------------------------------
def li_pad(p, cx, cy, h=0.33):
    p.pad("li", cx, cy, LI_W, h)


def sd_contact(p, cx, cy, to_m1=False):
    """licon on diff/tap with an li pad; optionally continue to an m1 pad."""
    p.cut("licon", cx, cy, LIC)
    li_pad(p, cx, cy)
    if to_m1:
        p.cut("mcon", cx, cy, LIC)
        p.pad("m1", cx, cy, M1_W, M1_H)


def poly_contact(p, cx, cy, to_m1=True):
    """licon on a poly pad (pad itself drawn by the caller) with npc and li pad."""
    p.cut("licon", cx, cy, LIC)
    p.pad("npc", cx, cy, LIC + 2 * NPC_ENC)
    li_pad(p, cx, cy)
    if to_m1:
        p.cut("mcon", cx, cy, LIC)
        p.pad("m1", cx, cy, M1_W, M1_H)


def via1(p, cx, cy):
    p.cut("via", cx, cy, VIA)
    p.pad("m1", cx, cy, PAD1)
    p.pad("m2", cx, cy, PAD1)


def via2(p, cx, cy):
    p.cut("via2", cx, cy, VIA2)
    p.pad("m2", cx, cy, 0.37)
    p.pad("m3", cx, cy, PAD3)


def via3(p, cx, cy):
    p.cut("via3", cx, cy, VIA2)
    p.pad("m3", cx, cy, PAD3)
    p.pad("m4", cx, cy, PAD3)


# ---- CMOS cells built from two diffusion strips ------------------------------------
X0 = 1.25            # first SD column of a cell (tap column sits left of it)
TAP_X = 0.40


def _tap(p, kind, cx, cy, rail_y):
    """Substrate/well tap 0.29 square with licon, li, mcon and an m1 stub to the rail."""
    p.pad("tap", cx, cy, 0.29)
    p.pad("psdm" if kind == "p" else "nsdm", cx, cy, 0.29 + 2 * IMPL)
    sd_contact(p, cx, cy, to_m1=True)
    p.rect("m1", cx - M1_W / 2, min(cy, rail_y), cx + M1_W / 2, max(cy, rail_y))


SUPPLY = ("VDD", "VSS")


def std_cell(ly, name, nseq, pseq, wn, wp, gap=0.90, ports=(), pitch=GATE_PITCH,
             join=(), m2_trunks=False, wn_cols=None, wp_cols=None, hc=None):
    """Two diffusion strips (N below, P above) with vertical poly gates.

    nseq/pseq alternate SD net, gate net, SD net ... (even index = SD column, odd =
    gate column); None = no diffusion/device there (a gate column with None breaks
    the strip). A gate with the same net in both strips is one poly line through
    the gap; a gate present in one strip only stops in the gap. Gates of nets in
    `join` are tied with a poly bar and one contact (inverter fingers); every other
    contact of a net is wired with li (same column, N above P) or a trunk in the
    gap: m1 (default) or, with m2_trunks, one m2 track per net so crossings are
    impossible. Returns the Pen with .pins and .size.
    """
    p = Pen(ly, name)
    n = len(nseq)
    assert n == len(pseq) and n % 2 == 1
    xs = [snap(X0 + i * pitch / 2) for i in range(n)]
    yn0 = 0.30
    wn_cols, wp_cols = wn_cols or {}, wp_cols or {}

    def runs(seq):
        out, i = [], 0
        while i < n:
            if seq[i] is None:
                i += 1
                continue
            j = i
            while j + 2 < n and seq[j + 1] is not None:
                j += 2
            out.append((i, j))
            i = j + 2
        return out

    def run_w(r, cols, dflt):
        ws = {cols.get(g, dflt) for g in range(r[0] + 1, r[1], 2)}
        assert len(ws) <= 1, (name, r, ws)
        return ws.pop() if ws else dflt

    wcol_n, wcol_p = {}, {}
    for r in runs(nseq):
        for c in range(r[0], r[1] + 1):
            wcol_n[c] = run_w(r, wn_cols, wn)
    for r in runs(pseq):
        for c in range(r[0], r[1] + 1):
            wcol_p[c] = run_w(r, wp_cols, wp)
    wn_max, wp_max = max(wcol_n.values()), max(wcol_p.values())
    yn1 = yn0 + wn_max
    # nets that need a trunk: more than one column
    cols_of = {}
    for strip, seq in (("n", nseq), ("p", pseq)):
        for i, net in enumerate(seq):
            if net and net not in SUPPLY:
                cols_of.setdefault(net, set()).add(i)
    trunk_nets = [k for k, v in cols_of.items() if len(v) > 1 and k not in join]
    trunk_nets += [k for k in join if k in cols_of and len(cols_of[k]) > 1
                   and len(cols_of[k] - {i for i in range(1, n, 2)}) > 0]
    trunk_nets = sorted(set(trunk_nets), key=lambda k: min(cols_of[k]))
    ntr = len(trunk_nets)
    if m2_trunks:
        gap = max(gap, 0.90 + 0.7 * max(ntr - 1, 0) + 0.50)
    min_gap = gap
    if hc is not None:                # force the cell height: all the slack goes into the gap
        gap = hc - 0.60 - wn_max - wp_max
        assert gap >= min_gap - 1e-9, (name, "hc too small", hc)
    yp0 = snap(yn1 + gap)
    yp1 = yp0 + wp_max
    hc = snap(yp1 + 0.30)
    w_cell = snap(xs[-1] + DIFF_END + LIC / 2 + 0.145)
    ync = {c: snap(yn0 + w / 2) for c, w in wcol_n.items()}
    ypc = {c: snap(yp0 + w / 2) for c, w in wcol_p.items()}
    for (y0, seq, wcol, kind) in ((yn0, nseq, wcol_n, "n"), (yp0, pseq, wcol_p, "p")):
        prev = None
        for (i, j) in runs(seq):
            y1 = y0 + wcol[i]
            dl, dr = xs[i] - LIC / 2 - DIFF_END - 0.02, xs[j] + LIC / 2 + DIFF_END + 0.02
            p.rect("diff", dl, y0, dr, y1)
            impl = "nsdm" if kind == "n" else "psdm"
            p.rect(impl, dl - IMPL, y0 - IMPL, dr + IMPL, y1 + IMPL)
            if prev:                  # implants closer than their 0.38 spacing are merged
                p.rect(impl, prev[0] + IMPL, y0 - IMPL, dl - IMPL, y0 + min(prev[1], wcol[i]) + IMPL)
            prev = (dr, wcol[i])
    p.rect("nwell", 0, yp0 - 0.20, w_cell, hc)
    p.rect("m1", 0, 0, w_cell, RAIL)
    p.rect("m1", 0, hc - RAIL, w_cell, hc)
    p.label("m1", "VSS", w_cell - 0.15, RAIL / 2)
    p.label("m1", "VDD", w_cell - 0.15, hc - RAIL / 2)
    _tap(p, "p", TAP_X, yn0 + 0.30, RAIL / 2)
    _tap(p, "n", TAP_X, yp0 + wp_max - 0.30, hc - RAIL / 2)
    track = {k: snap(yn1 + 0.90 + 0.7 * t) for t, k in enumerate(trunk_nets)}
    y_tr1 = snap(yp0 - 0.20)

    pts = {}                                    # net -> [(x, y, kind)] connection points
    # gates
    y_gp = snap(yn1 + POLY_DIFF + POLY_PAD / 2)
    gates = {}
    for i in range(1, n, 2):
        gn, gp = nseq[i], pseq[i]
        if gn is None and gp is None:
            continue
        assert gp is None or gn == gp, (name, i, gn, gp)
        assert gn is not None
        top = yp0 + wcol_p[i] + POLY_END if gp else y_gp + POLY_PAD / 2
        p.rect("poly", xs[i] - 0.075, yn0 - POLY_END, xs[i] + 0.075, top)
        p.pad("poly", xs[i], y_gp, POLY_PAD)
        gates.setdefault(gn, []).append(xs[i])
    for net, gx in gates.items():
        if net in join:
            p.rect("poly", gx[0] - POLY_PAD / 2, y_gp - POLY_PAD / 2, gx[-1] + POLY_PAD / 2, y_gp + POLY_PAD / 2)
            gx = gx[:1]
        for x in gx:
            poly_contact(p, x, y_gp)
            pts.setdefault(net, []).append((x, y_gp))
    # SD contacts
    colpts = {}
    for strip, seq, ycs in (("n", nseq, ync), ("p", pseq, ypc)):
        for i in range(0, n, 2):
            net = seq[i]
            if net is None:
                continue
            yc = ycs[i]
            sd_contact(p, xs[i], yc)
            if net == "VSS":
                p.cut("mcon", xs[i], yc, LIC)
                p.rect("m1", xs[i] - M1_W / 2, RAIL / 2, xs[i] + M1_W / 2, yc + M1_H / 2)
            elif net == "VDD":
                p.cut("mcon", xs[i], yc, LIC)
                p.rect("m1", xs[i] - M1_W / 2, yc - M1_H / 2, xs[i] + M1_W / 2, hc - RAIL / 2)
            else:
                colpts.setdefault((net, xs[i]), []).append((strip, yc))
    for (net, x), lst in colpts.items():
        if len(lst) == 2:
            p.rect("li", x - LI_W / 2, lst[0][1], x + LI_W / 2, lst[1][1])
        # the contact that carries the net's metal: the P one if the column has both
        # (keeps m1 off the VSS rail), else the only one
        pts.setdefault(net, []).append((x, lst[-1][1]))
    for net, plist in pts.items():
        multi = len({x for x, _ in plist}) > 1
        if not multi:
            if net in ports:
                x, yc = plist[0]
                if yc == y_gp:
                    pass
                else:
                    p.cut("mcon", x, yc, LIC)
                    p.pad("m1", x, yc, M1_W, M1_H)
                p.pin(net, "m1", x, yc)
            continue
        ytr = track[net] if m2_trunks else y_tr1
        for x, yc in plist:
            if yc != y_gp:
                p.cut("mcon", x, yc, LIC)
            p.rect("m1", x - M1_W / 2, min(yc, ytr) - M1_H / 2, x + M1_W / 2, max(yc, ytr) + M1_H / 2)
            if m2_trunks:
                via1(p, x, ytr)
        xa, xb = min(x for x, _ in plist), max(x for x, _ in plist)
        if m2_trunks:
            p.rect("m2", xa - PAD1 / 2, ytr - 0.115, xb + PAD1 / 2, ytr + 0.115)
        else:
            p.rect("m1", xa - M1_W / 2, ytr - M1_W / 2, xb + M1_W / 2, ytr + M1_W / 2)
        if net in ports:
            p.pin(net, "m2" if m2_trunks else "m1", xb, ytr)
    p.rect("bound", 0, 0, w_cell, hc)
    p.size = (w_cell, hc)
    return p


def cell_inv(ly, name, nf, wn_tot, wp_tot, hc=None, pitch=GATE_PITCH):
    ns = ["VSS" if j % 2 == 0 else "Y" for j in range(nf + 1)]
    seqn, seqp = [], []
    for j in range(nf + 1):
        seqn += [ns[j]] + (["A"] if j < nf else [])
        seqp += ["VDD" if ns[j] == "VSS" else "Y"] + (["A"] if j < nf else [])
    return std_cell(ly, name, seqn, seqp, wn_tot / nf, wp_tot / nf, ports=("A", "Y"), join=("A",), hc=hc, pitch=pitch)


def cell_nand(ly, name, k, wn, wp, hc=None, pitch=GATE_PITCH):
    seqn = ["Y"]
    for i in range(k):
        seqn += [f"A{i}", f"N{i + 1}" if i < k - 1 else "VSS"]
    seqp = ["VDD"]
    for i in range(k):
        seqp += [f"A{i}", "Y" if i % 2 == 0 else "VDD"]
    return std_cell(ly, name, seqn, seqp, wn, wp, ports=tuple(f"A{i}" for i in range(k)) + ("Y",), hc=hc, pitch=pitch)


def cell_senseamp(ly, name):
    S = cells.SIZING
    nseq = ["SBL", "SAEB", "SAN", "SANB", "TAIL", "SAN", "SANB", "SAEB", "SBLB", None,
            "TAIL", "SAE", "VSS", None, "DOUT", "SANB", "VSS"]
    pseq = [None, None, "SAN", "SANB", "VDD", "SAN", "SANB", None, None, None,
            None, None, None, None, "DOUT", "SANB", "VDD"]
    return std_cell(ly, name, nseq, pseq, S["sa_n"]["w"], S["sa_p"]["w"],
                    ports=("SBL", "SBLB", "SAE", "SAEB", "DOUT"), pitch=0.9, m2_trunks=True,
                    wn_cols={11: S["sa_tail"]["w"], 15: S["sa_out_n"]["w"]},
                    wp_cols={15: S["sa_out_p"]["w"]})


def cell_wdrv(ly, name):
    S = cells.SIZING
    nseq = ["SBL", "DINB", "X1", "WEN", "VSS", "WEN", "X2", "DIN", "SBLB", None,
            "DINB", "DIN", "VSS"]
    pseq = [None] * 10 + ["DINB", "DIN", "VDD"]
    return std_cell(ly, name, nseq, pseq, S["wd_n"]["w"], S["wd_inv_p"]["w"],
                    ports=("SBL", "SBLB", "DIN", "WEN"), pitch=0.9, m2_trunks=True,
                    wn_cols={11: S["wd_inv_n"]["w"]})


# ---- column-pitch cells (pitch-matched to the bitcell, drawn by hand) ----------------
BC_W, BC_H = 5.18, 1.665     # bitcell box (asserted against the committed GDS in build())
BL_X, BLB_X = 0.45, 4.73     # bit-line m1 centres inside a column
VSS_XS = (0.87, 4.31)        # vertical m1 VSS columns
VDD_XS = (1.81, 3.37)        # vertical m2 VDD columns (0.33 wide)
MP_X = ((0.27, 1.11), (4.07, 4.91))     # diff x extent of the two pass/precharge devices
STRIPE_X = (0.14, 5.04)                 # horizontal gate-poly stripe
ROW_OFF = 0.215                         # licon centre to gate centre


def _hdev(p, kind, x0, x1, yb):
    """Horizontal-poly device (W along x): diff + implant. Contact rows at yb and yb+2*ROW_OFF."""
    y0, y1 = yb - LIC / 2 - DIFF_END, yb + 2 * ROW_OFF + LIC / 2 + DIFF_END
    p.rect("diff", x0, y0, x1, y1)
    # implant runs to the cell edge so abutting column cells merge their implants (0.38 spacing)
    p.rect("psdm" if kind == "p" else "nsdm", 0 if x0 < 1 else x0 - IMPL, y0 - IMPL,
           BC_W if x1 > BC_W - 1 else x1 + IMPL, y1 + IMPL)


def cell_precharge(ly, name):
    """Per-column precharge: MP1/MP2 (BL/BLB to VDD) and the lateral equaliser MEQ,
    one PCHB gate stripe. The bit-line m1 lines enter from below and land on the top
    contact row; PCHB is an m3 bar through the cell (abutting cells merge it)."""
    p = Pen(ly, name)
    W = BC_W
    yb = 0.53
    yg, yt = snap(yb + ROW_OFF), snap(yb + 2 * ROW_OFF)
    ym = snap(yg + 0.42)
    hpc = 3.25
    p.rect("nwell", 0, 0.20, W, hpc)
    p.rect("nwell", 1.42, 0, 3.76, 0.30)          # joins the array nwell stripe
    for (x0, x1) in MP_X:
        _hdev(p, "p", x0, x1, yb)
    p.rect("poly", STRIPE_X[0], yg - 0.075, STRIPE_X[1], yg + 0.075)
    # MP1: BL (top row, x=BL_X) / VDD (bottom row); MP2 mirrored
    for xb, xv in ((BL_X, 0.80), (BLB_X, 4.38)):
        sd_contact(p, xb, yt, to_m1=True)
        sd_contact(p, xv, yb)
    p.rect("m1", BL_X - 0.07, 0, BL_X + 0.07, yt)
    p.rect("m1", BLB_X - 0.07, 0, BLB_X + 0.07, yt)
    p.pin("BL", "m1", BL_X, 0.1)
    p.pin("BLB", "m1", BLB_X, 0.1)
    # VDD: li bar on the bottom row, landed on both array VDD m2 columns
    p.rect("li", 0.80 - LI_W / 2, yb - LI_W / 2, 4.38 + LI_W / 2, yb + LI_W / 2)
    for x in VDD_XS:
        p.cut("mcon", x, yb, LIC)
        via1(p, x, yb)
        p.rect("m2", x - 0.165, 0, x + 0.165, 2.50)
    # n-tap on the first VDD column (nwell body tie)
    tcy = 1.80
    p.pad("tap", VDD_XS[0], tcy, 0.29)
    p.pad("nsdm", VDD_XS[0], tcy, 0.29 + 2 * IMPL)
    sd_contact(p, VDD_XS[0], tcy, to_m1=True)
    via1(p, VDD_XS[0], tcy)
    # equaliser: lateral PMOS, W along y, between the two devices
    xe1, xg, xe2 = 2.375, 2.59, 2.805
    p.rect("diff", xe1 - 0.145, ym - 0.21, xe2 + 0.145, ym + 0.21)
    p.rect("psdm", xe1 - 0.145 - IMPL, ym - 0.21 - IMPL, xe2 + 0.145 + IMPL, ym + 0.21 + IMPL)
    p.rect("poly", xg - 0.075, yg - 0.075, xg + 0.075, ym + 0.21 + POLY_END)
    sd_contact(p, xe1, ym)
    sd_contact(p, xe2, ym)
    p.rect("li", BL_X - LI_W / 2, yt - LI_W / 2, xe1 + LI_W / 2, yt + LI_W / 2)
    p.rect("li", xe1 - LI_W / 2, yt, xe1 + LI_W / 2, ym)
    p.rect("li", xe2 - LI_W / 2, yt - LI_W / 2, BLB_X + LI_W / 2, yt + LI_W / 2)
    p.rect("li", xe2 - LI_W / 2, yt, xe2 + LI_W / 2, ym)
    # PCHB: poly stub up to a contact pad, m1/m2 to the m3 bar
    xp, yp = 3.88, 1.45
    p.rect("poly", xp - 0.075, yg - 0.075, xp + 0.075, yp)
    p.pad("poly", xp, yp, POLY_PAD)
    poly_contact(p, xp, yp)
    via1(p, xp, yp)
    via2(p, xp, yp)
    p.rect("m3", 0, yp - 0.15, W, yp + 0.15)
    p.pin("PCHB", "m3", xp, yp)
    # supply buses on m3 at the top: VDD from the m2 columns, VSS from the m1 columns
    yv, ys = 2.30, 3.00
    p.rect("m3", 0, yv - 0.15, W, yv + 0.15)
    p.rect("m3", 0, ys - 0.15, W, ys + 0.15)
    for x in VDD_XS:
        via2(p, x, yv)
    for x in VSS_XS:
        p.rect("m1", x - 0.07, 0, x + 0.07, ys)
        via1(p, x, ys)
        via2(p, x, ys)
    p.pin("VDD", "m3", 0.5, yv)
    p.pin("VSS", "m3", 0.5, ys)
    p.rect("bound", 0, 0, W, hpc)
    p.size = (W, hpc)
    return p


def cell_colmux(ly, name, m, mux=1):
    """Per-column NMOS pass pair (BL->SBL, BLB->SBLB, gate SEL). The bit-line m1 lines
    enter from above; SBL/SBLB leave downward on m1. The SEL contact is an m3 pad at
    track m (the macro draws the CS<m> m3 line through it)."""
    p = Pen(ly, name)
    W = BC_W
    yb = 0.40
    yg, yt = snap(yb + ROW_OFF), snap(yb + 2 * ROW_OFF)
    ytap = 1.40
    ypad = snap(1.55 + 0.7 * m)
    hcm = snap(1.55 + 0.7 * (mux - 1) + 0.55)
    for (x0, x1) in MP_X:
        _hdev(p, "n", x0, x1, yb)
    p.rect("poly", STRIPE_X[0], yg - 0.075, STRIPE_X[1], yg + 0.075)
    for xb in (BL_X, BLB_X):
        for yc, up in ((yt, True), (yb, False)):    # tight rows: short li, m1 pad grows away from the other row
            p.cut("licon", xb, yc, LIC)
            # li encloses the licon by 0.08 on the sides and on the far end only
            p.rect("li", xb - 0.165, yc - LIC / 2 - (0 if up else 0.08), xb + 0.165, yc + LIC / 2 + (0.08 if up else 0))
            p.cut("mcon", xb, yc, LIC)
            if up:
                p.rect("m1", xb - M1_W / 2, yc - 0.145, xb + M1_W / 2, yc + 0.20)
            else:
                p.rect("m1", xb - M1_W / 2, yc - 0.20, xb + M1_W / 2, yc + 0.145)
        p.rect("m1", xb - 0.07, yt, xb + 0.07, hcm)
        p.rect("m1", xb - 0.07, 0, xb + 0.07, yb)
    p.pin("BL", "m1", BL_X, hcm - 0.1)
    p.pin("BLB", "m1", BLB_X, hcm - 0.1)
    p.pin("SBL", "m1", BL_X, 0.1)
    p.pin("SBLB", "m1", BLB_X, 0.1)
    # p-substrate tap on the VSS column (bulk tie)
    p.pad("tap", VSS_XS[0], ytap, 0.29)
    p.pad("psdm", VSS_XS[0], ytap, 0.29 + 2 * IMPL)
    sd_contact(p, VSS_XS[0], ytap, to_m1=True)
    p.rect("m1", VSS_XS[0] - 0.07, ytap, VSS_XS[0] + 0.07, hcm)
    p.pin("VSS", "m1", VSS_XS[0], hcm - 0.1)
    # SEL
    xp = 2.60
    p.rect("poly", xp - 0.075, yg - 0.075, xp + 0.075, ypad)
    p.pad("poly", xp, ypad, POLY_PAD)
    poly_contact(p, xp, ypad)
    via1(p, xp, ypad)
    via2(p, xp, ypad)
    p.rect("m3", 0, ypad - 0.15, W, ypad + 0.15)
    p.pin("SEL", "m3", xp, ypad)
    p.rect("bound", 0, 0, W, hcm)
    p.size = (W, hcm)
    return p
