"""Require the reviewed controller SDF export for each timing corner."""
import hashlib
import re
from pathlib import Path

# OpenSTA changes the DATE header on each export. Pin all other bytes so a
# same-named file with missing timing arcs or delays from another corner fails.
DATE_HEADER = re.compile(rb'^ \(DATE "[^"\r\n]*"\)\n', re.MULTILINE)
REVIEWED_SHA256 = {
    "sram_ctrl.tt_025C_1v80.sdf": "9be407f484229b31fa31af4f5383f40e119b65a6a70b8064d6c1496766769a71",
    "sram_ctrl.ss_n40C_1v28.sdf": "4b14f34ae3e20f9498adbdbc91044dac8e089d9df04128542ab4bc9cda52eb42",
}


def require_reviewed_exports():
    directory = Path(__file__).resolve().parent
    for name, expected in REVIEWED_SHA256.items():
        path = directory / name
        try:
            contents = path.read_bytes()
        except OSError as error:
            raise SystemExit(f"Cannot read reviewed SDF export {path}: {error.strerror}") from error
        digest = hashlib.sha256(DATE_HEADER.sub(b"", contents, count=1)).hexdigest()
        if digest != expected:
            raise SystemExit(f"{path}: SDF content does not match the reviewed export (SHA-256 {digest}, expected {expected})")


if __name__ == "__main__":
    require_reviewed_exports()
