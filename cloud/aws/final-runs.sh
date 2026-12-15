#!/bin/bash
# Runs on the instance: the seed 42 measurement, every candidate and scale, one at a time
# (protocol section 3 and amendment 4). Progress in ~/logs/progress.
set -u
. ~/.profile
cd ~/delivery-promises/harness
uv sync -q
for run in "noop M" "noop L" "c-go M" "c-rust M" "b M" "c-go L" "c-rust L" "b L" "a S"; do
  set -- $run
  echo "$1 $2 start $(date -u +%FT%TZ)" >> ~/logs/progress
  uv run python -m promise_harness run "$1" "$2" --seed 42 --final --yes > ~/logs/"$1-$2".log 2>&1
  echo "$1 $2 exit $? $(date -u +%FT%TZ)" >> ~/logs/progress
done
uv run python -m promise_harness report > ~/logs/report.log 2>&1
echo "done $(date -u +%FT%TZ)" >> ~/logs/progress
