//! Candidate P: eligible sets pushed to the shop's search as bitmaps (DESIGN.md).

use std::path::PathBuf;
use std::sync::{Arc, OnceLock};
use std::time::Instant;

use axum::Router;
use axum::body::Bytes;
use axum::extract::State;
use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use promise::{Dataset, ListingResult, RequestError, error_json, parse_search_query};

mod engine;
mod search;
use engine::Engine;
use search::{Cost, Search};

struct Ready {
    engine: Arc<Engine>,
    search: Search,
}

type App = Arc<OnceLock<Ready>>;

fn json(status: StatusCode, body: String) -> Response {
    (status, [(header::CONTENT_TYPE, "application/json")], body).into_response()
}

fn fail(e: RequestError) -> Response {
    let status = if e.0 == "search_failed" {
        StatusCode::BAD_GATEWAY
    } else {
        StatusCode::BAD_REQUEST
    };
    json(status, error_json(e.0))
}

fn not_ready() -> Response {
    json(StatusCode::SERVICE_UNAVAILABLE, error_json("not_ready"))
}

/// A search listing: the tier sets (cached), then one call to the search, or none.
async fn answer(r: &Ready, body: &[u8], cost: &mut Cost) -> Result<String, RequestError> {
    let (token, q) = parse_search_query(body)?;
    // A cache miss scans the catalog (tens of ms at L): off the async worker's duty.
    let p = tokio::task::block_in_place(|| r.engine.prepare(&token, &q))?;
    let mut res = ListingResult::default();
    // The shortcut: the query filters and no SKU in the catalog has a tier, so `total`,
    // `tier_counts` and the page are all empty whatever the token matches.
    if !(p.keep.is_some() && !p.present.iter().any(|&x| x)) {
        let a = r.search.listing(&token, &q, &p, cost).await?;
        res.total = a.total;
        res.tier_counts = a.tier_counts;
        let mut buf = Vec::with_capacity(8);
        res.page = a
            .skus
            .iter()
            .map(|&sku| {
                buf.clear();
                r.engine.ds.stock.entries(sku as usize, &mut buf);
                p.slice.item(&p.view.table, sku as usize, &buf, q.methods.as_ref())
            })
            .collect();
    }
    let mut out = String::with_capacity(16 << 10);
    p.view.table.write_json(&mut out, &res);
    Ok(out)
}

async fn listing(State(app): State<App>, body: Bytes) -> Response {
    let Some(r) = app.get() else { return not_ready() };
    let mut cost = Cost::default();
    match answer(r, &body, &mut cost).await {
        Ok(out) => {
            let mut resp = json(StatusCode::OK, out);
            let h = resp.headers_mut();
            h.insert("x-search-calls", HeaderValue::from(cost.calls));
            h.insert("x-search-bytes", HeaderValue::from(cost.bytes as u64));
            h.insert("x-search-micros", HeaderValue::from(cost.micros));
            resp
        }
        Err(err) => fail(err),
    }
}

async fn stock_events(State(app): State<App>, body: Bytes) -> Response {
    let Some(r) = app.get() else { return not_ready() };
    match r.engine.ds.parse_events(&body) {
        Ok(events) => {
            r.engine.apply_events(&events);
            json(StatusCode::ACCEPTED, String::new())
        }
        Err(err) => fail(err),
    }
}

async fn rate_tables(State(app): State<App>, body: Bytes) -> Response {
    let Some(r) = app.get() else { return not_ready() };
    let req: serde_json::Value = serde_json::from_slice(&body).unwrap_or_default();
    let (Some(service), Some(path)) = (req["service"].as_str(), req["path"].as_str()) else {
        return fail(RequestError("bad_request"));
    };
    let (e, service, path) = (r.engine.clone(), service.to_string(), PathBuf::from(path));
    match tokio::task::spawn_blocking(move || e.replace_service(&service, &path)).await {
        Ok(Ok(())) => json(StatusCode::ACCEPTED, String::new()),
        Ok(Err(err)) => fail(err),
        Err(_) => fail(RequestError("bad_request")),
    }
}

async fn is_ready(State(app): State<App>) -> Response {
    match app.get() {
        Some(_) => json(StatusCode::OK, r#"{"ready":true}"#.into()),
        None => json(StatusCode::SERVICE_UNAVAILABLE, r#"{"ready":false}"#.into()),
    }
}

fn arg(name: &str) -> Option<String> {
    let args: Vec<String> = std::env::args().collect();
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1).cloned())
}

fn load(data: &str, search: &str, cache_bytes: usize, threads: usize) -> Ready {
    let t0 = Instant::now();
    let (ds, rates) = Dataset::load(data).unwrap_or_else(|e| panic!("{data}: {e}"));
    let tokens = ds.search_tokens().unwrap_or_else(|e| panic!("{data}: {e}"));
    eprintln!("{ds} and {} search tokens loaded in {:.0?}", tokens.len(), t0.elapsed());
    let n = ds.skus.len();
    let engine = Engine::new(Arc::new(ds), rates, tokens, cache_bytes, threads);
    eprintln!("ready in {:.0?}", t0.elapsed());
    let weak = Arc::downgrade(&engine);
    std::thread::spawn(move || {
        use std::sync::atomic::Ordering::Relaxed;
        let mut last = (0, 0);
        while let Some(e) = weak.upgrade() {
            let (h, m) = (e.hits.load(Relaxed), e.misses.load(Relaxed));
            if (h, m) != last {
                let (n, bytes) = e.cache_size();
                let per_miss = e.miss_micros.load(Relaxed) as f64 / m.max(1) as f64 / 1000.0;
                eprintln!(
                    "cache: {h} hits, {m} misses ({per_miss:.1} ms each), {n} entries, {:.0} MB",
                    bytes as f64 / 1e6
                );
                last = (h, m);
            }
            drop(e);
            std::thread::sleep(std::time::Duration::from_secs(10));
        }
    });
    Ready {
        engine,
        search: Search::new(search, n),
    }
}

#[tokio::main]
async fn main() {
    let data = arg("--data").expect("--data");
    let listen = arg("--listen").unwrap_or_else(|| "127.0.0.1:8080".into());
    let search = arg("--search").expect("--search");
    let threads: usize = arg("--build-threads").map_or(4, |x| x.parse().expect("--build-threads"));
    let cache_gb: f64 = arg("--cache-gb").map_or(1.0, |x| x.parse().expect("--cache-gb"));
    if let Some(file) = arg("--bench-keys") {
        let r = load(&data, &search, 0, 1);
        let qs: Vec<_> = std::fs::read_to_string(&file)
            .expect("--bench-keys")
            .lines()
            .map(|l| parse_search_query(l.split_once('\t').expect("tsv").1.as_bytes()).expect("query").1)
            .collect();
        r.engine.bench_keys(&qs, &[25, 50, 100, 200, 400, 1000, usize::MAX]);
        return;
    }
    if let Some(file) = arg("--bench-miss") {
        let r = load(&data, &search, 0, 1);
        let qs: Vec<_> = std::fs::read_to_string(&file)
            .expect("--bench-miss")
            .lines()
            .take(arg("--n").map_or(100, |x| x.parse().expect("--n")))
            .map(|l| {
                let v: serde_json::Value = serde_json::from_str(l).expect("json");
                parse_search_query(v["query"].to_string().as_bytes()).expect("query").1
            })
            .collect();
        for t in arg("--threads").unwrap_or("1,4,12".into()).split(',') {
            r.engine.bench_miss(&qs, t.parse().expect("--threads"));
        }
        return;
    }
    let app: App = Arc::new(OnceLock::new());

    let loader = app.clone();
    std::thread::spawn(move || {
        let _ = loader.set(load(&data, &search, (cache_gb * (1u64 << 30) as f64) as usize, threads));
    });

    let router = Router::new()
        .route("/listing", post(listing))
        .route("/stock-events", post(stock_events))
        .route("/rate-tables", post(rate_tables))
        .route("/ready", get(is_ready))
        .with_state(app);
    let listener = tokio::net::TcpListener::bind(&listen).await.expect("listen");
    axum::serve(listener, router)
        .with_graceful_shutdown(async {
            let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()).expect("signal");
            tokio::select! {
                _ = term.recv() => {},
                _ = tokio::signal::ctrl_c() => {},
            }
        })
        .await
        .expect("serve");
}
