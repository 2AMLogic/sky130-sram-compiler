#!/usr/bin/env bash
# layout/control/sdf/run_functional_sdf.sh -- T1 item 7 (digital): re-run the
# committed cocotb control bench (rtl/tb/cocotb/, unmodified) against the
# post-route gate-level netlist layout/control/sram_ctrl_routed.v through
# `klt functional-verification` with the post-route SDF back-annotated
# (options.sdf), and rewrite the committed reports under evidence/:
#
#   fv-sdf-tt          tt_025C_1v80 SDF (the P&R corner;
#                      evidence/item7-digital.json, the file
#                      the manifest cites for 7.digital)
#   fv-sdf-ss          ss_n40C_1v28 SDF, the worst-setup corner
#                      the P&R response reports
#                      (evidence/item7-digital-ss-n40C-1v28.json)
#   fv-zero-delay-tt   negative control: the same request minus
#                      options.sdf -- it passes at zero delay
#                      with environment.sdf null, which klt
#                      signoff grades not_post_layout, showing
#                      the annotated: true evidence is
#                      load-bearing (evidence/item7-digital-unannotated.json)
#
# The three cases are one request: make_fv_request.py derives each from the
# base fv.request.json.in (netlist, cell models, bench, geometry, seeds) by
# adding that case's options.sdf, or nothing for the zero-delay control, so a
# shared setting is edited once and the three runs cannot drift apart.
#
# The bench clock stays the placeholder 10 ns (#40): every result this script
# writes is tied to that period and to the committed routed netlist; a re-route
# under #40 regenerates the SDFs and this evidence.
#
# The base is committed with an @SKY130_VARIANT_DIR@ placeholder because
# klt functional-verification has no --pdk flag: the sky130_fd_sc_hd Verilog
# models must be named as concrete source paths, and a committed request with
# a host-absolute path would not be checkout-free. Each run materializes its
# request into layout/control/sdf/.fv-<case>.request.json (gitignored) so the
# request's own relative paths (netlist, SDF, bench) resolve as committed.
#
# Usage: layout/control/sdf/run_functional_sdf.sh [--out-dir <dir>]
#   Without --out-dir, rewrites evidence/item7-digital*.json in place.
#   With --out-dir <dir>, writes the three reports to the specified directory.
#   Relative destinations are resolved from the caller's working directory.
# Needs the pinned klt (klayout-tools 0.9.0 with the functional-verification
# extra), iverilog >= 13.0, python3 and the PDK pinned in sim/pdk.json.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
dir=layout/control/sdf
scratch=sim/build/fv-sdf
out_dir=evidence

while [[ $# -gt 0 ]]; do
  case "$1" in
    --out-dir)
      [[ $# -ge 2 && -n "$2" ]] || { echo "run_functional_sdf.sh: --out-dir requires a non-empty directory" >&2; exit 2; }
      out_dir="$2"
      [[ "$out_dir" = /* ]] || out_dir="$PWD/$out_dir"
      shift 2
      ;;
    *)
      echo "run_functional_sdf.sh: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

cd "$repo"
for t in klt iverilog jq python3; do
  command -v "$t" >/dev/null || { echo "run_functional_sdf.sh: TOOL_MISSING: $t not on PATH" >&2; exit 1; }
done
# shellcheck source=../../../sim/env.sh
source sim/env.sh >/dev/null || { echo "run_functional_sdf.sh: PDK environment refused (see env.sh error above)" >&2; exit 1; }
python3 -I "$dir/check_sdf_exports.py"
mkdir -p "$out_dir"

run() { # $1 = case, $2 = evidence output, $3 = annotated | control, $4 = expected SDF file (annotated only)
  local req="$dir/.fv-$1.request.json" out="$2" mode="$3" expected_sdf="${4:-}"
  local -a expect=(--control)
  local want="the zero-delay control without options.sdf"
  if [[ "$mode" == annotated ]]; then
    expect=(--sdf "$expected_sdf")
    want="$expected_sdf with corner=typ, scope=dut and all entries"
  fi
  python3 -I "$dir/make_fv_request.py" "$1" --pdk-dir "$SKY130_VARIANT_DIR" --out "$req"
  # check_fv_annotation.py prints the reason. An annotated request must name the
  # reviewed export and pass no compiler arguments: klt appends them after its
  # own -T typ, so a later -T would change the delay mode behind the report.
  python3 -I "$dir/check_fv_annotation.py" request "$req" "${expect[@]}" \
    || { echo "run_functional_sdf.sh: $1: expected $want; klt was not run" >&2; exit 1; }
  mkdir -p "$scratch"
  local rc=0
  klt functional-verification "$req" -o "$scratch/out-$1" --format json \
    > "$out.tmp" || rc=$?
  # exit 0 = all pass, 3 = ran clean with failing tests (a recordable outcome,
  # issue #206); anything else means the run itself failed and no report was
  # written.
  if [[ $rc -ne 0 && $rc -ne 3 ]] || ! jq -e 'has("status")' "$out.tmp" >/dev/null 2>&1; then
    echo "run_functional_sdf.sh: $1: klt functional-verification exited $rc without a report" >&2
    rm -f "$out.tmp"
    exit 1
  fi
  # The annotation mode, SDF file, delay corner, and scope must match the
  # request before any report is written: a corner report is only valid if
  # environment.sdf.annotated is true with all entries and the expected corner
  # and scope, and names the reviewed export itself rather than a same-named
  # file elsewhere; the zero-delay control only if environment.sdf is null. A
  # mismatched report is rejected, never moved into evidence/.
  python3 -I "$dir/check_fv_annotation.py" report "$out.tmp" "${expect[@]}" \
    || { echo "run_functional_sdf.sh: $1: expected $want; the report was not published" >&2; rm -f "$out.tmp"; exit 1; }
  mv "$out.tmp" "$out"
  echo "run_functional_sdf.sh: $1 -> $out: $(jq -r '"\(.status) \(.passed_count)/\(.test_count) tests"' "$out")"
}

run fv-sdf-tt          "$out_dir/item7-digital.json"              annotated sram_ctrl.tt_025C_1v80.sdf
run fv-sdf-ss          "$out_dir/item7-digital-ss-n40C-1v28.json" annotated sram_ctrl.ss_n40C_1v28.sdf
run fv-zero-delay-tt   "$out_dir/item7-digital-unannotated.json"  control
