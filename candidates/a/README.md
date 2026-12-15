# a

Candidate A, at S only (protocol amendment 3): every document carries its exact tier per (slot, method) as postal key ranges. [DESIGN.md](DESIGN.md) has the measured sizes that rule it out at M and L, and the S results. It needs Docker: `start.sh` starts OpenSearch 3.10.1 (container `dp-a-opensearch`, port 19201).

    go run ./sizes ../../data/generated/M-42     # what materializing would take, without OpenSearch
    cd ../../harness && uv run python -m promise_harness run a S --quick
