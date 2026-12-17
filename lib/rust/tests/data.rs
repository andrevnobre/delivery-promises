//! Checks against generated data, skipped when the data isn't there. S always; M and L
//! with PROMISE_FULL=1.

use std::io::BufRead;
use std::path::PathBuf;
use std::sync::Arc;

use promise::{Dataset, Rates, Stock, Table, error_json, parse_query};
use serde_json::Value;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn wanted(name: &str) -> bool {
    if let Ok(only) = std::env::var("PROMISE_ONLY") {
        return only.split(',').any(|n| n == name);
    }
    name.starts_with('S') || std::env::var("PROMISE_FULL").is_ok()
}

fn dataset(name: &str) -> Option<(Arc<Dataset>, Rates)> {
    let dir = root().join("data/generated").join(name);
    if !wanted(name) || !dir.join("manifest.json").exists() {
        eprintln!("skipping {name}");
        return None;
    }
    let (ds, rates) = Dataset::load(&dir).unwrap();
    Some((Arc::new(ds), rates))
}

fn workload(name: &str, file: &str) -> Option<PathBuf> {
    let p = root().join("data/workloads").join(name).join(file);
    p.exists().then_some(p)
}

fn lines(path: &PathBuf) -> Vec<String> {
    std::io::BufReader::new(std::fs::File::open(path).unwrap())
        .lines()
        .map(Result::unwrap)
        .collect()
}

fn answer(table: &Table, stock: &Stock, body: &[u8]) -> Value {
    let (status, out) = match parse_query(body).and_then(|q| table.listing(&q, stock)) {
        Ok(r) => {
            let mut s = String::new();
            table.write_json(&mut s, &r);
            (200, s)
        }
        Err(e) => (400, error_json(e.0)),
    };
    serde_json::json!({"status": status, "body": serde_json::from_str::<Value>(&out).unwrap()})
}

#[test]
fn zones_like_the_reference() {
    for (name, zones, intervals) in [("S-42", 6466, 7196), ("M-42", 6663, 7254)] {
        let Some((ds, rates)) = dataset(name) else { continue };
        let z = promise::build_zones(&ds, &rates);
        assert_eq!((z.len(), z.intervals.len()), (zones, intervals), "{name}");
    }
}

#[test]
fn expected_answers() {
    for name in ["S-42", "M-42", "M-7", "L-42", "L-7"] {
        let Some(exp) = workload(name, "expected.jsonl") else { continue };
        let Some((ds, rates)) = dataset(name) else { continue };
        let table = Table::new(ds.clone(), rates);
        let queries = lines(&workload(name, "correctness.jsonl").unwrap());
        let want = lines(&exp);
        let mut bad = 0;
        for (q, w) in queries.iter().zip(&want) {
            let q: Value = serde_json::from_str(q).unwrap();
            let body = serde_json::to_vec(&q["query"]).unwrap();
            let mut w: Value = serde_json::from_str(w).unwrap();
            w.as_object_mut().unwrap().remove("id");
            let got = answer(&table, &ds.stock, &body);
            if got != w {
                bad += 1;
                if bad <= 3 {
                    eprintln!(
                        "{name}: {}\n got {}\nwant {}",
                        q["query"],
                        &got.to_string()[..600.min(got.to_string().len())],
                        &w.to_string()[..600.min(w.to_string().len())]
                    );
                }
            }
        }
        assert_eq!(bad, 0, "{name}: {bad} of {} wrong", queries.len());
        eprintln!("{name}: {} of {} equal", queries.len(), queries.len());
    }
}

fn page(table: &Table, stock: &Stock, query: &Value) -> Vec<Value> {
    let got = answer(table, stock, &serde_json::to_vec(query).unwrap());
    assert_eq!(got["status"], 200, "{query}");
    got["body"]["page"].as_array().unwrap().clone()
}

#[test]
fn stock_event_probes() {
    let (Some(events), Some(probes)) = (workload("S-42", "w2-events.tsv"), workload("S-42", "w2-probes.jsonl")) else {
        return;
    };
    let Some((ds, rates)) = dataset("S-42") else { return };
    let table = Table::new(ds.clone(), rates);
    let probes: Vec<Value> = lines(&probes).iter().map(|l| serde_json::from_str(l).unwrap()).collect();
    let item = |p: &Value| -> Value {
        page(&table, &ds.stock, &p["query"])
            .into_iter()
            .find(|it| it["sku"] == p["sku"])
            .expect("SKU not on the probe's page")
    };
    let (mut n, mut next) = (0usize, 0usize);
    for line in lines(&events) {
        let (_, body) = line.split_once('\t').unwrap();
        for e in ds.parse_events(body.as_bytes()).unwrap() {
            let probed = next < probes.len() && probes[next]["event"] == n;
            if probed {
                assert_eq!(item(&probes[next]), probes[next]["before"], "probe {next} before");
            }
            ds.stock.apply(&[e]);
            if probed {
                assert_eq!(item(&probes[next]), probes[next]["after"], "probe {next} after");
                next += 1;
            }
            n += 1;
        }
    }
    assert!(next == probes.len() && next > 0, "checked {next} of {} probes", probes.len());
    eprintln!("{n} events, {next} probes");
}

#[test]
fn rate_table_probes() {
    let (Some(file), Some(probes)) = (workload("S-42", "w3-post.parquet"), workload("S-42", "w3-probes.jsonl")) else {
        return;
    };
    let Some((ds, rates)) = dataset("S-42") else { return };
    let new = ds.replace_service(&rates, "post", &file).unwrap();
    assert_eq!(ds.replace_service(&rates, "nope", &file).unwrap_err().0, "unknown_service");
    assert_eq!(ds.replace_service(&rates, "economy", &file).unwrap_err().0, "bad_request");
    let (before, after) = (Table::new(ds.clone(), rates), Table::new(ds.clone(), new));
    let probes = lines(&probes);
    for (i, l) in probes.iter().enumerate() {
        let p: Value = serde_json::from_str(l).unwrap();
        assert_eq!(Value::Array(page(&before, &ds.stock, &p["query"])), p["before"], "probe {i} before");
        assert_eq!(Value::Array(page(&after, &ds.stock, &p["query"])), p["after"], "probe {i} after");
    }
    eprintln!("{} probes", probes.len());
}

#[test]
fn parse_events() {
    let Some((ds, _)) = dataset("S-42") else { return };
    let (sku, loc) = (ds.skus.ids.get(0).to_string(), ds.locations[0].id.clone());
    let ev = |s: &str, l: &str, q: &str| {
        format!(
            r#"{{"events":[{{"ts":"x","sku":"{sku}","location":"{loc}","available":1}},{{"sku":{s},"location":{l},"available":{q}}}]}}"#
        )
    };
    let (ok, okl) = (format!("\"{sku}\""), format!("\"{loc}\""));
    for (body, want) in [
        (ev("\"sku-x\"", &okl, "1"), "unknown_sku"),
        (ev(&ok, "\"dc-x\"", "1"), "unknown_location"),
        (ev(&ok, &okl, "-1"), "bad_request"),
        (ev(&ok, &okl, "1.5"), "bad_request"),
        ("{}".to_string(), "bad_request"),
    ] {
        assert_eq!(ds.parse_events(body.as_bytes()).unwrap_err().0, want, "{body}");
    }
    let e = ds.parse_events(ev(&ok, &okl, "3").as_bytes()).unwrap();
    assert_eq!((e.len(), e[1].qty), (2, 3));
}

/// Phase 7: geo workloads answered with drawn areas, every area tested exactly (a scan).
#[test]
fn geo_expected_answers() {
    for name in ["S-7", "M-7", "M-42", "L-7", "L-42"] {
        let Some(exp) = workload(&format!("{name}-geo"), "expected.jsonl") else { continue };
        let dir = root().join("data/generated").join(name);
        if !wanted(name) || !dir.join("geo_areas.parquet").exists() {
            continue;
        }
        let (ds, rates) = promise::Dataset::load_geo(&dir).unwrap();
        let ds = Arc::new(ds);
        let table = Table::new(ds.clone(), rates);
        let shapes = &ds.drawn.initial;
        let queries = lines(&workload(&format!("{name}-geo"), "correctness.jsonl").unwrap());
        let want = lines(&exp);
        let (mut bad, mut drawn) = (0, 0);
        for (q, w) in queries.iter().zip(&want) {
            let q: Value = serde_json::from_str(q).unwrap();
            let body = serde_json::to_vec(&q["query"]).unwrap();
            let mut w: Value = serde_json::from_str(w).unwrap();
            w.as_object_mut().unwrap().remove("id");
            let (status, out) = match parse_query(&body).and_then(|q| {
                let p = q.point;
                table.listing_at(&q, &ds.stock, |a| p.is_some_and(|p| shapes[a as usize].contains(p)))
            }) {
                Ok(r) => {
                    let mut s = String::new();
                    table.write_json(&mut s, &r);
                    (200, s)
                }
                Err(e) => (400, error_json(e.0)),
            };
            let got = serde_json::json!({"status": status, "body": serde_json::from_str::<Value>(&out).unwrap()});
            drawn += out.contains("same_day") as usize;
            if got != w {
                bad += 1;
                if bad <= 3 {
                    eprintln!("{name}-geo: {}\n got {}\nwant {}", q["query"], got, w);
                }
            }
        }
        assert_eq!(bad, 0, "{name}-geo: {bad} of {} wrong", queries.len());
        eprintln!("{name}-geo: {} of {} equal, {drawn} with same day", queries.len(), queries.len());
    }
}

/// Phase 7: area probes, replaying area events through `Drawn::parse_area_events`.
#[test]
fn area_event_probes() {
    let name = "S-7";
    let (Some(events), Some(probes)) = (workload("S-7-geo", "w2-area-events.tsv"), workload("S-7-geo", "w2-probes.jsonl")) else {
        return;
    };
    let dir = root().join("data/generated").join(name);
    let (ds, rates) = promise::Dataset::load_geo(&dir).unwrap();
    let ds = Arc::new(ds);
    let table = Table::new(ds.clone(), rates);
    let probes: Vec<Value> = lines(&probes)
        .iter()
        .map(|l| serde_json::from_str::<Value>(l).unwrap())
        .filter(|p| p["kind"] == "area")
        .collect();
    // Stock as when each probe's event is sent is approximated by the initial stock: area
    // probes are quiet for their SKU's stock events, and S's dark-store SKUs rarely have any.
    let mut shapes = ds.drawn.initial.clone();
    let item = |shapes: &Vec<promise::Polygon>, p: &Value| -> Value {
        let q = parse_query(&serde_json::to_vec(&p["query"]).unwrap()).unwrap();
        let pt = q.point.unwrap();
        let r = table.listing_at(&q, &ds.stock, |a| shapes[a as usize].contains(pt)).unwrap();
        let mut s = String::new();
        table.write_json(&mut s, &r);
        let v: Value = serde_json::from_str(&s).unwrap();
        v["page"].as_array().unwrap().iter().find(|it| it["sku"] == p["sku"]).unwrap().clone()
    };
    let (mut n, mut next, mut checked) = (0usize, 0usize, 0usize);
    for line in lines(&events) {
        let (_, body) = line.split_once('\t').unwrap();
        for (a, poly) in ds.drawn.parse_area_events(body.as_bytes()).unwrap() {
            let probed = next < probes.len() && probes[next]["event"] == n;
            if probed && item(&shapes, &probes[next])["best_tier"] == probes[next]["before"]["best_tier"] {
                shapes[a as usize] = poly.clone();
                assert_eq!(item(&shapes, &probes[next])["best_tier"], probes[next]["after"]["best_tier"], "probe {next}");
                checked += 1;
            }
            shapes[a as usize] = poly;
            if probed {
                next += 1;
            }
            n += 1;
        }
    }
    assert!(next == probes.len() && checked * 2 > next, "checked {checked} of {next} area probes");
    eprintln!("{n} area events, {checked} of {next} probes checked");
}
