# c-rust

Candidate C in Rust: a bitmap sidecar over the promise table of `lib/rust`. It has the same design as `c-go`; [DESIGN.md](DESIGN.md) lists the differences.

    cargo build --release && target/release/c-rust --data ../../data/generated/M-42 --listen 127.0.0.1:8080
    cargo test --release                   # against S, if it was generated
    PROMISE_FULL=1 cargo test --release    # also M and L

Through the harness:

    cd ../../harness && uv run python -m promise_harness run c-rust M --quick
