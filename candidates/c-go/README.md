# c-go

Candidate C in Go: a bitmap sidecar over the promise table of `lib/go`. See [DESIGN.md](DESIGN.md).

    go build -o bin/c-go . && bin/c-go --data ../../data/generated/M-42 --listen 127.0.0.1:8080
    go test -short ./...    # against S, if it was generated
    go test ./...           # also M and L

Through the harness:

    cd ../../harness && uv run python -m promise_harness run c-go M --quick
