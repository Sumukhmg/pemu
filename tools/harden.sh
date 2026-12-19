#!/bin/sh
# Harden the chip locally, like the TinyTapeout/tt-gds-action "gds" job (same LibreLane
# container, PDK version and template). Needs docker. Result: src/runs/wokwi/final, reports in
# src/runs/wokwi. Precheck and the final GDS for submission still come from GitHub Actions.
#   tools/harden.sh [extra librelane args, e.g. --to OpenROAD.GlobalRouting]
set -e
cd "$(dirname "$0")/.."
TT=a329b99ef7e38e8c7953c06e2a02fb94bf67dbdd  # tt-support-tools commit, for the DEF template
DEF=tt/tech/ihp-sg13cmos5l/def/tt_block_8x4_pgvdd.def
[ -s $DEF ] || { mkdir -p $(dirname $DEF)
  curl -fsSL --retry 9 -o $DEF.part https://raw.githubusercontent.com/TinyTapeout/tt-support-tools/$TT/${DEF#tt/}
  mv $DEF.part $DEF; }
python3 - <<'PY'
import json, re
info = open("info.yaml").read()
pairs = json.load(open("src/config.json"), object_pairs_hook=lambda p: {k: v for k, v in p if k != "//"})
die = re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)", open("tt/tech/ihp-sg13cmos5l/def/tt_block_8x4_pgvdd.def").read())
pairs.update(
    DESIGN_NAME=re.search(r'top_module:\s*"(\w+)"', info)[1],
    VERILOG_FILES=["dir::" + f for f in re.findall(r'^    - "(.+\.v)"', info, re.M)],
    DIE_AREA="0 0 %g %g" % (int(die[1]) / 1000, int(die[2]) / 1000),
    FP_DEF_TEMPLATE="dir::../tt/tech/ihp-sg13cmos5l/def/tt_block_8x4_pgvdd.def",
    VDD_PIN="VPWR", GND_PIN="VGND", RT_MAX_LAYER="Metal4")
json.dump(pairs, open("src/config_merged.json", "w"), indent=2)
PY
CIEL=${CIEL:-$HOME/.ciel}; mkdir -p "$CIEL"
exec docker run --rm -v "$PWD:/work" -v "$CIEL:/ciel" -w /work -e PYTHONPATH=/work ghcr.io/librelane/librelane:3.1.0rc1 \
  python3 -m librelane --pdk-root /ciel --pdk ihp-sg13cmos5l --run-tag wokwi --overwrite \
  --hide-progress-bar "$@" src/config_merged.json
