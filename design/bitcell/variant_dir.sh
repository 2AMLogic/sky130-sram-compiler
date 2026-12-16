#!/usr/bin/env bash
# The sky130A variant dir for the DRC runners, resolved in one place.
# Usage (sourced, never executed):
#   . design/bitcell/variant_dir.sh
#   sky130_drc_variant_dir <caller> || exit 1   # sets PDK_DIR in the caller
# Resolution, in order: SKY130_VARIANT_DIR, then PDK_ROOT/PDK (PDK is the
# variant NAME -- e.g. sky130A, the ciel/volare convention sim/env.sh exports;
# it is never read as a directory), then ~/.ciel/sky130A.
# Callers:
#   design/bitcell/three_deck_drc.sh   -> the mr deck file
#   verification/marker/run_checks.sh  -> build_cases.py's <pdk_sky130A_dir>
# One function, so the marker fixtures and the mr deck cannot come from
# different installs. A non-absolute dir prints "<caller>: PDK_DIR='...' is not
# an absolute variant dir (...)" to stderr and returns 1; whether the mr deck
# exists is three_deck_drc.sh's check. sim/env.sh is the simulation resolver
# (revision pin, model files) under a different contract.

sky130_drc_variant_dir() {  # sky130_drc_variant_dir <caller>
  PDK_DIR=${SKY130_VARIANT_DIR:-${PDK_ROOT:-$HOME/.ciel}/${PDK:-sky130A}}
  case $PDK_DIR in
    /*) ;;
    *) echo "$1: PDK_DIR='$PDK_DIR' is not an absolute variant dir (override with SKY130_VARIANT_DIR=<.../sky130A>)" >&2; return 1;;
  esac
}
