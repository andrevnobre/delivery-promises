#!/bin/bash
# Runs on the instance: the Phase 6 seed 42 measurement (search-protocol.md, #42). Builds
# the search stand-in's indexes with the protocol heap, then runs P at M and L, one at a
# time. Progress in ~/logs/progress.
set -u
. ~/.profile
cd ~/delivery-promises/harness
uv sync -q
for ds in golden M-42 L-42; do
  echo "search build $ds start $(date -u +%FT%TZ)" >> ~/logs/progress
  uv run python -m promise_harness search build "$ds" > ~/logs/search-build-"$ds".log 2>&1
  echo "search build $ds exit $? $(date -u +%FT%TZ)" >> ~/logs/progress
done
for run in "p M" "p L"; do
  set -- $run
  echo "$1 $2 search start $(date -u +%FT%TZ)" >> ~/logs/progress
  uv run python -m promise_harness run "$1" "$2" --seed 42 --final --search --yes > ~/logs/"$1-$2"-search.log 2>&1
  echo "$1 $2 search exit $? $(date -u +%FT%TZ)" >> ~/logs/progress
done
echo "done $(date -u +%FT%TZ)" >> ~/logs/progress
