# p

Candidate P (Phase 6): the delivery promise as Roaring bitmaps pushed to the shop's search as filters. Built from `c-rust` and `lib/rust`; [DESIGN.md](DESIGN.md).

    cargo build --release
    target/release/p --data ../../data/generated/M-7 --listen 127.0.0.1:8080 --search http://127.0.0.1:19300
    cargo test --release

Through the harness (starts the search stand-in itself):

    cd ../../harness && uv run python -m promise_harness run p M --quick --search
