"""Logical SPICE cards: the one '+' continuation reader of the two PEX netlist readers,
design/macro/lvs/validate_pex.py and sim/column/lib/snm_pex.py (#282).

An extractor may wrap a card -- a 71-pin `.subckt` header, a `.GLOBAL`, an `M` device line --
onto physical lines that start with `+`. A reader that walks physical lines takes only the
first one's tokens, so the two readers could publish different interfaces for one netlist.
Both iterate logical_cards() instead and keep their own rules for what a card means.

Dependency-free on purpose: every caller puts sim/lib on sys.path itself (`python3 -I` drops
the script directory), so neither reader pulls in the other's imports.
"""


def logical_cards(text):
    """Join SPICE '+' continuation lines into logical cards: one stripped string per card,
    every other physical line kept as it is, blank and comment lines included."""
    out = []
    for raw in text.splitlines():
        s = raw.strip()
        if s.startswith("+") and out:
            out[-1] += " " + s[1:].strip()
        else:
            out.append(s)
    return out
