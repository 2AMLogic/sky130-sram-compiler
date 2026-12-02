#!/usr/bin/env bash
# Extract-only PEX capacity probe: can the signoff-pinned klt extract the bare bitcell and
# the 8,192-cell macro, and what body bias does each extraction carry? Supplies the capacity
# and body-bias evidence for #207 (ROADMAP item 7, analog) before the column benches move
# to a pex netlist (#209/#210). No measurement leg, no PDK needed: `--extract-only` is a
# layout-in, netlist+report-out run.
# Usage: design/macro/lvs/run_pex.sh [--report PATH] [--klt CMD] <layout.gds> <top> <outdir>
#   design/macro/lvs/run_pex.sh --self-test <tmpdir>
#     <outdir>: scratch, outside the repo (or under gitignored sim/build/). Each invocation
#     allocates its own unique child <outdir>/<top>.XXXXXX (mktemp -d; nothing is ever
#     removed, so a retry or a concurrent run cannot discard another run's evidence),
#     holding: extracted.spice report.json stdout.json stderr time.v limits.before meta.json
#     Layout, <outdir> and --report paths are resolved relative to the caller's directory.
#     --report PATH also copies a completed run's report.json there (committed evidence);
#     a failed copy fails the wrapper (exit 1).
#     --klt CMD overrides the klt launcher; default `uvx --from klayout-tools==0.9.0 klt`,
#     the signoff.yml pin (host klt is not the pin -- see the dated record for the version
#     actually used; the report's provenance.klt_version is the authority and meta.json
#     records it per run).
# Acceptance (a run is accepted ONLY when every item holds):
#   process exited 4; extracted.spice exists nonempty; report.json parses and has
#   status "not_checked", measurement.mode "extract-only", delta [], a 4-key
#   extraction.model and a body_bias block. An error envelope, a missing netlist, a killed
#   extractor (any exit other than 4, incl. 128+signal) or a malformed report fails the
#   wrapper -- always per run, nothing from an earlier invocation is reused (each run has a
#   fresh scratch and each artifact is re-read). On a failed run the scratch (netlist if
#   written, diagnostics) is preserved for the record: exit 4 also captures the enforced
#   limits (ulimit -v/-m/-d/-s, cgroup memory.max/high) beside host MemTotal/MemAvailable,
#   elapsed time, peak RSS, the last stderr lines, and any terminating signal (reported
#   whatever its cause; RESOURCE_LIMIT is added when a signal or an allocation diagnostic
#   is present). The validator is the sibling module validate_pex.py: it writes meta.json
#   and exits 0 (prints the summary to stdout) or 3/4 (prints the diagnostic to stderr).
# Body bias is read from the extraction itself: meta.json carries the report's body_bias
# block verbatim plus the top subckt's pin list, .GLOBAL directives and a histogram of
# device bulk nodes (the bare cell's nfet bulks sit on the deck substrate net `vsubs`,
# exposed as a pin -- the array's drawn taps are what the macro adds). The report's own
# body_bias.status derives from PMOS bulks only (klt 0.9.0 unbiased_pmos_body_nets): it says
# nothing about the NFET bulks on `vsubs`, which a consuming bench must bias itself.
# Exit: 0 accepted extract-only run; 1 TOOL_MISSING/setup; 2 usage; 3 the run completed but
#       its report violates the extract-only contract above; 4 the extractor run itself
#       failed (unexpected exit code, error envelope, killed, no netlist).
# Self-test (--self-test <tmpdir>): delegates to the sibling test_run_pex.py, the PDK-free
# unittest suite that drives this wrapper end to end through a stub klt (the failure shapes
# plus the good shape, retry keeps the first run's evidence, relative paths, a failed
# --report copy, launcher pre-flight, and validate_pex.py itself). It keeps its scratch
# under a unique child <tmpdir>/selftest.XXXXXX. Exits 0 only if every test passes.
set -uo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
here="$repo/design/macro/lvs"
KLT="uvx --from klayout-tools==0.9.0 klt"
report=""
self_test=""

usage() { sed -n '2,46p' "${BASH_SOURCE[0]}"; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --report) [ $# -ge 2 ] || usage; report=$2; shift 2 ;;
    --klt) [ $# -ge 2 ] || usage; KLT=$2; shift 2 ;;
    --self-test) [ $# -ge 2 ] || usage; self_test=$2; shift 2 ;;
    -h|--help) usage ;;
    --*) echo "run_pex.sh: usage: unknown option $1" >&2; exit 2 ;;
    *) break ;;
  esac
done

if [ -n "$self_test" ]; then
  python3 -I "$here/test_run_pex.py" --keep-dir "$self_test" && { echo "run_pex.sh self-test: PASS"; exit 0; }
  echo "run_pex.sh self-test: FAIL" >&2; exit 1
fi

[ $# -eq 3 ] || { echo "run_pex.sh: usage: run_pex.sh [--report PATH] [--klt CMD] <layout.gds> <top> <outdir>" >&2; exit 2; }
G=$1; TOP=$2; O=$3
# Parse the launcher into arguments ONCE; the probe and the extraction use the same array.
read -r -a KLT_ARR <<< "$KLT"
[ "${#KLT_ARR[@]}" -gt 0 ] || { echo "run_pex.sh: TOOL_MISSING: empty klt command" >&2; exit 1; }
for t in python3 /usr/bin/time "${KLT_ARR[0]}"; do
  command -v "$t" >/dev/null || { echo "run_pex.sh: TOOL_MISSING: $t not on PATH" >&2; exit 1; }
done
# Probe the full launcher (not just its first word): a launcher such as `uvx ... klt` must
# actually be able to run the requested tool. Done before any scratch is allocated.
timeout 300 "${KLT_ARR[@]}" --version >/dev/null 2>&1 \
  || { echo "run_pex.sh: TOOL_MISSING: '$KLT --version' failed (launcher or tool unavailable)" >&2; exit 1; }
[ -f "$G" ] || { echo "run_pex.sh: NO_INPUT: $G is not a file" >&2; exit 1; }
# Resolve every caller-supplied path against the caller's directory BEFORE changing directory.
G=$(realpath "$G"); GSRC=$G
[ -z "$report" ] || report=$(realpath -m "$report")
mkdir -p "$O" || { echo "run_pex.sh: cannot create outdir $O" >&2; exit 1; }
O=$(realpath "$O")
cd "$repo"
scratch=$(mktemp -d "$O/$TOP.XXXXXX") && [ -d "$scratch" ] \
  || { echo "run_pex.sh: cannot allocate a scratch directory under $O" >&2; exit 1; }

# Resource-limit context, recorded before the run (the limits a killed run hit): host memory
# plus the limits actually enforced on this process (ulimit, cgroup v2/v1) where available.
{
  grep -E '^(MemTotal|MemAvailable):' /proc/meminfo 2>/dev/null | tr -d ' ' | sed 's/kB$//; s/:/_kb=/; s/^/host_/'
  echo "ulimit_v_kb=$(ulimit -v)"; echo "ulimit_m_kb=$(ulimit -m)"
  echo "ulimit_d_kb=$(ulimit -d)"; echo "ulimit_s_kb=$(ulimit -s)"
  cgp=$(sed -n 's/^0:://p' /proc/self/cgroup 2>/dev/null)
  for f in "/sys/fs/cgroup$cgp/memory.max" "/sys/fs/cgroup$cgp/memory.high" /sys/fs/cgroup/memory.max \
           /sys/fs/cgroup/memory/memory.limit_in_bytes; do
    [ -r "$f" ] && echo "cgroup_$(basename "$f")=$(cat "$f" 2>/dev/null) # $f"
  done
} > "$scratch/limits.before"

# The capacity probe itself. --outdir keeps klt's own .klt/pex/ artifacts in the scratch,
# out of the repo tree next to the layout. Everything else is the issue-#208 contract verb.
/usr/bin/time -v -o "$scratch/time.v" -- "${KLT_ARR[@]}" pex "$GSRC" --top "$TOP" --deck sky130 \
  --extract-only --outdir "$scratch/klt-outdir" \
  -o "$scratch/extracted.spice" --envelope-out "$scratch/report.json" \
  --format json > "$scratch/stdout.json" 2> "$scratch/stderr"
rc=$?

# The validator writes meta.json and prints its line itself -- the accepted summary on
# stdout, a rejection diagnostic on stderr -- so only its exit status is read here:
# 0 accepted, 3 contract violation, 4 extractor failure; anything else is a validator
# crash (its traceback is on stderr) and fails the wrapper.
python3 -I "$here/validate_pex.py" "$scratch" "$G" "$TOP" "$rc" "$KLT"
vrc=$?
case "$vrc" in
  0)
    if [ -n "$report" ] && ! cp "$scratch/report.json" "$report"; then
      echo "run_pex.sh: $TOP accepted but publishing the report to $report FAILED; scratch $scratch" >&2
      exit 1
    fi
    echo "run_pex.sh: $TOP extract-only accepted; scratch $scratch"
    exit 0 ;;
  3|4)
    [ "$vrc" -eq 3 ] && why="report violates the extract-only contract" || why="extractor run failed"
    echo "run_pex.sh: $TOP extract-only FAILED ($why; validator exit $vrc); scratch preserved at $scratch" >&2
    exit "$vrc" ;;
  *)
    echo "run_pex.sh: $TOP extract-only FAILED (validator produced no verdict; exit $vrc); scratch preserved at $scratch" >&2
    exit 1 ;;
esac
