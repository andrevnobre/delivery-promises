#!/bin/bash
# Runs on the instance: the Phase 7 seed 42 measurement (geo-protocol.md, #52). Runs each
# candidate and scale given, one at a time. Progress in ~/logs/progress.
#   final-geo-runs.sh                    # H and X at M and L
set -u
. ~/.profile
cd ~/delivery-promises/harness
uv sync -q
[ $# -gt 0 ] || set -- "h M" "x M" "h L" "x L"
for run in "$@"; do
  set -- $run
  echo "$1 $2 geo start $(date -u +%FT%TZ)" >> ~/logs/progress
  uv run python -m promise_harness run "$1" "$2" --seed 42 --final --geo --yes > ~/logs/"$1-$2"-geo.log 2>&1
  echo "$1 $2 geo exit $? $(date -u +%FT%TZ)" >> ~/logs/progress
done
echo "done $(date -u +%FT%TZ)" >> ~/logs/progress
