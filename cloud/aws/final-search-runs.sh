#!/bin/bash
# Runs on the instance: the Phase 6 seed 42 measurement (search-protocol.md, #42). Builds
# the search stand-in's indexes the runs need, with the protocol heap, then runs each
# candidate and scale given, one at a time. Progress in ~/logs/progress.
#   final-search-runs.sh "p M" "p L"     # P (done on 2026-12-17)
#   final-search-runs.sh "w M"           # the reference W
set -u
. ~/.profile
cd ~/delivery-promises/harness
uv sync -q
[ $# -gt 0 ] || set -- "p M" "p L"
for ds in golden $(for run in "$@"; do set -- $run; echo "$2-42"; done | sort -u); do
  echo "search build $ds start $(date -u +%FT%TZ)" >> ~/logs/progress
  uv run python -m promise_harness search build "$ds" > ~/logs/search-build-"$ds".log 2>&1
  echo "search build $ds exit $? $(date -u +%FT%TZ)" >> ~/logs/progress
done
for run in "$@"; do
  set -- $run
  echo "$1 $2 search start $(date -u +%FT%TZ)" >> ~/logs/progress
  uv run python -m promise_harness run "$1" "$2" --seed 42 --final --search --yes > ~/logs/"$1-$2"-search.log 2>&1
  echo "$1 $2 search exit $? $(date -u +%FT%TZ)" >> ~/logs/progress
done
echo "done $(date -u +%FT%TZ)" >> ~/logs/progress
