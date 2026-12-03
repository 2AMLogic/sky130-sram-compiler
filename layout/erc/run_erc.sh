#!/usr/bin/env bash
# klt erc supply evidence (T1 item 11): macro, severed-rail negative controls, control block.
# Usage: layout/erc/run_erc.sh [--write] <outdir>
#   outdir: scratch, outside the repo (holds the severed GDS copies). --write also commits the
#   reports next to this script (erc_macro.json, erc_control.json, erc_macro_severed_*.json).
# Specs are generated: design/compiler/gen_erc_spec.py (uv run --no-project --with klayout python -I ...).
# klt runs from the repo root so report paths are repo-relative. Pin: klayout-tools==0.9.0.
# Negative controls cut the committed macro GDS in a copy: (a) both VSS m1/li columns of one bitcell row, (b) both VDD m2 columns of that row
# (cutting one of the two columns is bridged by the cell and reads clean: the rails are a mesh). Each must yield a blocking finding.
# Exit: 0 all as expected; 3 macro/control not clean; 4 a control produced no blocking finding.
# klt erc exits outside {0,3,4} abort the run with that code, and the --write copy only follows
# a structural check of every envelope (#185; the #183 DRC-runner rule).
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
grade=(grade)
if [[ ${1:-} == --write ]]; then
  grade+=(--write layout/erc)
  shift
fi
O=${1:?outdir}; mkdir -p "$O"; O=$(realpath "$O")
cd "$repo"
KLT=(uvx --from "klayout-tools==0.9.0" klt)
GDS=layout/sram_256x32_m4.gds
uv run --no-project --with klayout python -I design/compiler/gen_erc_spec.py macro 256 32 4 --check layout/erc/erc_macro_spec.json
uv run --no-project --with klayout python -I design/compiler/gen_erc_spec.py control --check layout/erc/erc_control_spec.json
uv run --no-project --with klayout python -I layout/erc/erc_report.py sever "$GDS" "$O"
run() { # $1 gds $2 spec $3 report
  # Gate the klt exit code (#185, the #183 rule for the DRC runners -- never
  # `|| true`). klt erc contract (klayout-tools==0.9.0, docs/cli/erc.md): 0
  # clean/clean_partial, 3 violations, 4 not_checked -- and every
  # --findings-only run that completes exits 3 or 4, since --findings-only
  # skips the antenna accumulation outright (#2219), so a clean connectivity
  # read is not_checked/4, never 0. The verdict lives in the payload's
  # erc_status, graded below. 1 (bad file/spec, unresolvable top) and 2
  # (argparse usage) are failures: abort with that code, naming the .err.
  local rc=0
  "${KLT[@]}" erc "$1" "$2" --findings-only --omit-antenna-tables --format json > "$3" 2> "$3.err" || rc=$?
  case $rc in
    0|3|4) ;;
    *) echo "run_erc: klt erc FAILED (exit $rc) on $1 -- see $3.err" >&2; exit "$rc";;
  esac
}
run "$GDS" layout/erc/erc_macro_spec.json "$O/erc_macro.json"
run layout/control/control.gds layout/erc/erc_control_spec.json "$O/erc_control.json"
run "$O/severed_vss.gds" layout/erc/erc_macro_spec.json "$O/erc_macro_severed_vss.json"
run "$O/severed_vdd.gds" layout/erc/erc_macro_spec.json "$O/erc_macro_severed_vdd.json"
python3 -I layout/erc/erc_report.py "${grade[@]}" "$O"
