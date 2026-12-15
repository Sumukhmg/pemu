#!/bin/sh
# Quick IHP CMOS5L area estimate:  tools/area.sh <top> <src.v>...   (LIB=path to stdcell .lib)
# Std-cell area only; SRAM macros are black boxes (RM_IHPSG13_1P_64x16_c2: 15240 um^2 each).
LIB=${LIB:-$HOME/tools/ihp/sg13cmos5l_stdcell_typ_1p20V_25C.lib}
top=$1; shift
yosys -p "read_verilog $*; synth -top $top -flatten; dfflibmap -liberty $LIB; abc -liberty $LIB; opt_clean; stat -liberty $LIB" \
  | grep -E "cells$|Chip area|dfrbpq_1$"
