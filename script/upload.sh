#!/bin/sh
# For missing.miner --after. Use a dedicated checkout of your answers repository.
# script/upload.sh data/miner/public ../answers
set -eu
[ "$#" = 2 ] || { echo "usage: script/upload.sh PUBLIC CHECKOUT" >&2; exit 2; }
exec python3 -I "$(dirname "$0")/upload.py" "$1" "$2"
