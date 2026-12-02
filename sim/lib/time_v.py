"""Resource measurements from GNU time -v for the PEX runners."""
import re

SIGNAL_LINE = re.compile(r"terminated (by|with) signal|died with non-zero signal")


def parse_time_v(lines, *, raw_elapsed=False):
    """Return (elapsed, peak_rss_kb, exit_signal), with None for missing fields.

    Elapsed is in seconds unless raw_elapsed requests GNU time's wall-clock text.
    """
    elapsed = peak_rss_kb = signal = None
    for ln in lines:
        if "Elapsed (wall clock) time" in ln:
            elapsed = ln.split("):")[-1].strip()
            if not raw_elapsed:
                parts = reversed(elapsed.split(":"))
                elapsed = round(sum(float(x) * 60 ** i for i, x in enumerate(parts)), 2)
        elif "Maximum resident set size" in ln:
            peak_rss_kb = int(ln.rsplit(":", 1)[-1])
        elif SIGNAL_LINE.search(ln):
            m = re.search(r"signal (\d+)", ln)
            signal = int(m.group(1)) if m else -1
    return elapsed, peak_rss_kb, signal
