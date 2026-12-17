//! Reference W: the search's matches read in windows of 1,000, the promise applied to them
//! (README.md).

use std::collections::HashSet;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, OnceLock, RwLock, mpsc};
use std::time::Instant;

use axum::Router;
use axum::body::Bytes;
use axum::extract::State;
use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use promise::{Dataset, Rates, RequestError, Table, error_json, parse_search_query};
use serde_json::Value;

/// Matches asked for per round.
const WINDOW: usize = 1_000;
const SEARCH_FAILED: RequestError = RequestError("search_failed");

struct Ready {
    ds: Arc<Dataset>,
    tokens: HashSet<String>,
    table: RwLock<Arc<Table>>,
    latest: Mutex<(Arc<Rates>, mpsc::Sender<Arc<Rates>>)>,
    client: reqwest::Client,
    url: String,
}

type App = Arc<OnceLock<Arc<Ready>>>;

/// What the search cost one query (the X-Search-* headers).
#[derive(Default)]
struct Cost {
    calls: u32,
    bytes: usize,
    micros: u64,
}

fn json(status: StatusCode, body: String) -> Response {
    (status, [(header::CONTENT_TYPE, "application/json")], body).into_response()
}

fn fail(e: RequestError) -> Response {
    let status = if e.0 == "search_failed" { StatusCode::BAD_GATEWAY } else { StatusCode::BAD_REQUEST };
    json(status, error_json(e.0))
}

fn not_ready() -> Response {
    json(StatusCode::SERVICE_UNAVAILABLE, error_json("not_ready"))
}

/// Every SKU matching the token, in relevance order, one window at a time.
async fn matches(r: &Ready, token: &str, cost: &mut Cost) -> Result<Vec<u32>, RequestError> {
    let mut skus = vec![];
    let mut after: Option<i64> = None;
    loop {
        let after_clause = after.map_or(String::new(), |a| format!(r#","search_after":[{a}]"#));
        let body = format!(
            r#"{{"size":{WINDOW},"_source":false,"track_total_hits":false,"docvalue_fields":["sku"],"query":{{"term":{{"q":"{token}"}}}},"sort":[{{"rank":"asc"}}]{after_clause}}}"#
        );
        let t0 = Instant::now();
        cost.calls += 1;
        cost.bytes += body.len();
        let resp = r
            .client
            .post(format!("{}/items/_search", r.url))
            .header("content-type", "application/json")
            .body(body)
            .send()
            .await
            .map_err(|e| {
                eprintln!("search: {e}");
                SEARCH_FAILED
            })?;
        let status = resp.status();
        let bytes = resp.bytes().await.map_err(|_| SEARCH_FAILED)?;
        cost.bytes += bytes.len();
        cost.micros += t0.elapsed().as_micros() as u64;
        if !status.is_success() {
            eprintln!("search: {status}: {}", String::from_utf8_lossy(&bytes[..bytes.len().min(500)]));
            return Err(SEARCH_FAILED);
        }
        let v: Value = serde_json::from_slice(&bytes).map_err(|_| SEARCH_FAILED)?;
        let hits = v["hits"]["hits"].as_array().ok_or(SEARCH_FAILED)?;
        for h in hits {
            skus.push(h["fields"]["sku"][0].as_u64().ok_or(SEARCH_FAILED)? as u32);
        }
        if hits.len() < WINDOW {
            return Ok(skus);
        }
        after = Some(hits.last().unwrap()["sort"][0].as_i64().ok_or(SEARCH_FAILED)?);
    }
}

async fn answer(r: &Ready, body: &[u8], cost: &mut Cost) -> Result<String, RequestError> {
    let (token, q) = parse_search_query(body)?;
    if !r.tokens.contains(&token) {
        return Err(RequestError("unknown_query"));
    }
    let table = r.table.read().unwrap().clone();
    let (_, zone) = table.resolve(&q.postal_code)?;
    let skus = matches(r, &token, cost).await?;
    let sl = table.slice(zone, &q.now);
    let res = tokio::task::block_in_place(|| table.listing_of(&q, &sl, &skus, &r.ds.stock));
    let mut out = String::with_capacity(16 << 10);
    table.write_json(&mut out, &res);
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
    match r.ds.parse_events(&body) {
        Ok(events) => {
            for ev in &events {
                r.ds.stock.set(ev.sku, ev.loc, ev.qty);
            }
            json(StatusCode::ACCEPTED, String::new())
        }
        Err(err) => fail(err),
    }
}

async fn rate_tables(State(app): State<App>, body: Bytes) -> Response {
    let Some(r) = app.get() else { return not_ready() };
    let req: Value = serde_json::from_slice(&body).unwrap_or_default();
    let (Some(service), Some(path)) = (req["service"].as_str(), req["path"].as_str()) else {
        return fail(RequestError("bad_request"));
    };
    let (r, service, path) = (r.clone(), service.to_string(), PathBuf::from(path));
    let res = tokio::task::spawn_blocking(move || {
        let mut latest = r.latest.lock().unwrap();
        let rates = Arc::new(r.ds.replace_service(&latest.0, &service, &path)?);
        latest.0 = rates.clone();
        latest.1.send(rates).map_err(|_| RequestError("bad_request"))
    })
    .await;
    match res {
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

fn load(data: &str, search: &str) -> Arc<Ready> {
    let t0 = Instant::now();
    let (ds, rates) = Dataset::load(data).unwrap_or_else(|e| panic!("{data}: {e}"));
    let tokens = ds.search_tokens().unwrap_or_else(|e| panic!("{data}: {e}"));
    let ds = Arc::new(ds);
    let rates = Arc::new(rates);
    let table = Table::new(ds.clone(), rates.clone());
    eprintln!("{ds} and {} search tokens loaded in {:.0?}", tokens.len(), t0.elapsed());
    let (tx, rx) = mpsc::channel::<Arc<Rates>>();
    let r = Arc::new(Ready {
        ds,
        tokens,
        table: RwLock::new(Arc::new(table)),
        latest: Mutex::new((rates, tx)),
        client: reqwest::Client::builder().pool_max_idle_per_host(256).build().expect("http client"),
        url: search.trim_end_matches('/').to_string(),
    });
    // Rate table changes: rebuilt off the request path, swapped in whole.
    let weak = Arc::downgrade(&r);
    std::thread::spawn(move || {
        for rates in rx {
            let Some(r) = weak.upgrade() else { return };
            let t0 = Instant::now();
            let t = Arc::new(Table::new(r.ds.clone(), rates));
            *r.table.write().unwrap() = t;
            eprintln!("rate tables swapped in {:.0?}", t0.elapsed());
        }
    });
    r
}

#[tokio::main]
async fn main() {
    let data = arg("--data").expect("--data");
    let listen = arg("--listen").unwrap_or_else(|| "127.0.0.1:8080".into());
    let search = arg("--search").expect("--search");
    let app: App = Arc::new(OnceLock::new());

    let loader = app.clone();
    std::thread::spawn(move || {
        let _ = loader.set(load(&data, &search));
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
