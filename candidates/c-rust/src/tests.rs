//! The engine against the expected answers and the W2/W3 probes (as candidates/c-go).
//! S always; M and L with PROMISE_FULL=1.

use std::io::BufRead;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};

use promise::{Dataset, error_json, parse_query};
use serde_json::Value;

use crate::engine::Engine;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn engine(name: &str) -> Option<Arc<Engine>> {
    let dir = root().join("data/generated").join(name);
    if !(name.starts_with('S') || std::env::var("PROMISE_FULL").is_ok()) || !dir.join("manifest.json").exists() {
        eprintln!("skipping {name}");
        return None;
    }
    let (ds, rates) = Dataset::load(&dir).unwrap();
    Some(Engine::new(Arc::new(ds), rates))
}

fn workload(name: &str, file: &str) -> Option<PathBuf> {
    let p = root().join("data/workloads").join(name).join(file);
    p.exists().then_some(p)
}

fn lines(p: &PathBuf) -> Vec<String> {
    std::io::BufReader::new(std::fs::File::open(p).unwrap())
        .lines()
        .map(Result::unwrap)
        .collect()
}

fn answer(e: &Engine, body: &[u8]) -> Value {
    let (status, out) = match parse_query(body).and_then(|q| e.listing(&q)) {
        Ok((r, v)) => {
            let mut s = String::new();
            v.table.write_json(&mut s, &r);
            (200, s)
        }
        Err(err) => (400, error_json(err.0)),
    };
    serde_json::json!({"status": status, "body": serde_json::from_str::<Value>(&out).unwrap()})
}

fn page(e: &Engine, query: &Value) -> Value {
    answer(e, &serde_json::to_vec(query).unwrap())["body"]["page"].clone()
}

#[test]
fn expected_answers() {
    for name in ["S-42", "M-42", "L-42"] {
        let Some(exp) = workload(name, "expected.jsonl") else { continue };
        let Some(e) = engine(name) else { continue };
        let want = lines(&exp);
        let mut took = vec![];
        for (i, l) in lines(&workload(name, "correctness.jsonl").unwrap()).iter().enumerate() {
            let q: Value = serde_json::from_str(l).unwrap();
            let body = serde_json::to_vec(&q["query"]).unwrap();
            let t0 = Instant::now();
            let got = answer(&e, &body);
            took.push(t0.elapsed());
            let mut w: Value = serde_json::from_str(&want[i]).unwrap();
            w.as_object_mut().unwrap().remove("id");
            assert!(
                got == w,
                "{name} query {i}: {}\n got {:.600}\nwant {:.600}",
                q["query"],
                got.to_string(),
                w.to_string()
            );
        }
        took.sort();
        let p = |q: f64| took[(q * (took.len() - 1) as f64) as usize];
        eprintln!(
            "{name}: {} of {} equal; one thread: p50 {:.0?} p99 {:.0?} max {:.0?}",
            want.len(),
            want.len(),
            p(0.5),
            p(0.99),
            took[took.len() - 1]
        );
    }
}

#[test]
fn stock_event_probes() {
    let (Some(events), Some(probes)) = (workload("S-42", "w2-events.tsv"), workload("S-42", "w2-probes.jsonl")) else {
        return;
    };
    let Some(e) = engine("S-42") else { return };
    let probes: Vec<Value> = lines(&probes).iter().map(|l| serde_json::from_str(l).unwrap()).collect();
    let item = |p: &Value| -> Value {
        page(&e, &p["query"])
            .as_array()
            .unwrap()
            .iter()
            .find(|it| it["sku"] == p["sku"])
            .expect("SKU on its page")
            .clone()
    };
    let (mut n, mut next) = (0usize, 0usize);
    for line in lines(&events) {
        let (_, body) = line.split_once('\t').unwrap();
        for ev in e.ds.parse_events(body.as_bytes()).unwrap() {
            let probed = next < probes.len() && probes[next]["event"] == n;
            if probed {
                assert_eq!(item(&probes[next]), probes[next]["before"], "probe {next} before");
            }
            e.apply_events(&[ev]);
            if probed {
                assert_eq!(item(&probes[next]), probes[next]["after"], "probe {next} after");
                next += 1;
            }
            n += 1;
        }
    }
    assert!(next == probes.len() && next > 0);
}

#[test]
fn rate_table_probes() {
    let (Some(file), Some(probes)) = (workload("S-42", "w3-post.parquet"), workload("S-42", "w3-probes.jsonl")) else {
        return;
    };
    let Some(e) = engine("S-42") else { return };
    let probes: Vec<Value> = lines(&probes).iter().map(|l| serde_json::from_str(l).unwrap()).collect();
    let all = |which: &str| probes.iter().all(|p| page(&e, &p["query"]) == p[which]);
    assert!(all("before"));
    assert_eq!(e.replace_service("nope", &file).unwrap_err().0, "unknown_service");
    assert_eq!(e.replace_service("economy", &file).unwrap_err().0, "bad_request");
    let t0 = Instant::now();
    e.replace_service("post", &file).unwrap();
    while !all("after") {
        // Every probe either "before" or "after", never a mix within a page.
        for p in &probes {
            let got = page(&e, &p["query"]);
            assert!(got == p["before"] || got == p["after"]);
        }
        assert!(t0.elapsed() < Duration::from_secs(30), "never swapped");
        std::thread::sleep(Duration::from_millis(5));
    }
}
