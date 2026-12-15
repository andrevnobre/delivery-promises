//! Load time, table build time and one-thread query latency for a scale:
//!     cargo run --release --example load_cost L-42

use std::io::BufRead;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};

use promise::{Dataset, Table, parse_query};

fn main() {
    let name = std::env::args().nth(1).unwrap_or_else(|| "M-42".into());
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let t0 = Instant::now();
    let (ds, rates) = Dataset::load(root.join("data/generated").join(&name)).expect("load");
    let load = t0.elapsed();
    let ds = Arc::new(ds);
    let t0 = Instant::now();
    let table = Table::new(ds.clone(), rates);
    let build = t0.elapsed();
    println!(
        "{ds}: load {load:.1?}, table {build:.1?} ({} zones, {} weight classes)",
        table.zones.len(),
        table.classes()
    );

    let f = std::fs::File::open(root.join("data/workloads").join(&name).join("correctness.jsonl")).expect("correctness.jsonl");
    let bodies: Vec<Vec<u8>> = std::io::BufReader::new(f)
        .lines()
        .map(|l| serde_json::to_vec(&serde_json::from_str::<serde_json::Value>(&l.unwrap()).unwrap()["query"]).unwrap())
        .collect();
    let mut took: Vec<Duration> = vec![];
    for _ in 0..2 {
        // the first pass fills the date cache
        took.clear();
        for b in &bodies {
            let t0 = Instant::now();
            if let Ok(r) = parse_query(b).and_then(|q| table.listing(&q, &ds.stock)) {
                let mut s = String::new();
                table.write_json(&mut s, &r);
            }
            took.push(t0.elapsed());
        }
    }
    took.sort();
    let p = |q: f64| took[(q * (took.len() - 1) as f64) as usize];
    println!(
        "one query, one thread: p50 {:.2?}, p90 {:.2?}, p99 {:.2?}, max {:.2?}",
        p(0.5),
        p(0.9),
        p(0.99),
        took[took.len() - 1]
    );
}
