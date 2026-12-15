# b

Candidate B: OpenSearch documents carry their stocked locations and billable weights. The query turns the postal code into "locations that reach this zone within t days" (see [DESIGN.md](DESIGN.md)). It needs Docker. `start.sh` starts OpenSearch 3.10.1 with its data in the work directory, and removes the container on exit.

    go build -o bin/b . && ./start.sh ../../data/generated/S-42 127.0.0.1:8080 /tmp/b-work
    PROMISE_SCALE=M-42 go test -run FilterSizes -v .    # filter sizes, no OpenSearch needed

Through the harness:

    cd ../../harness && uv run python -m promise_harness run b M --quick
