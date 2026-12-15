//! Candidate C in Rust: a bitmap sidecar over the promise table (DESIGN.md).

use std::path::PathBuf;
use std::sync::{Arc, OnceLock};
use std::time::Instant;

use axum::Router;
use axum::body::Bytes;
use axum::extract::State;
use axum::http::{StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use promise::{Dataset, RequestError, error_json, parse_query};

mod engine;
#[cfg(test)]
mod tests;
use engine::Engine;

type Ready = Arc<OnceLock<Arc<Engine>>>;

fn json(status: StatusCode, body: String) -> Response {
    (status, [(header::CONTENT_TYPE, "application/json")], body).into_response()
}

fn fail(e: RequestError) -> Response {
    json(StatusCode::BAD_REQUEST, error_json(e.0))
}

fn not_ready() -> Response {
    json(StatusCode::SERVICE_UNAVAILABLE, error_json("not_ready"))
}

async fn listing(State(ready): State<Ready>, body: Bytes) -> Response {
    let Some(e) = ready.get() else { return not_ready() };
    match parse_query(&body).and_then(|q| e.listing(&q)) {
        Ok((r, view)) => {
            let mut out = String::with_capacity(16 << 10);
            view.table.write_json(&mut out, &r);
            json(StatusCode::OK, out)
        }
        Err(err) => fail(err),
    }
}

async fn stock_events(State(ready): State<Ready>, body: Bytes) -> Response {
    let Some(e) = ready.get() else { return not_ready() };
    match e.ds.parse_events(&body) {
        Ok(events) => {
            e.apply_events(&events);
            json(StatusCode::ACCEPTED, String::new())
        }
        Err(err) => fail(err),
    }
}

async fn rate_tables(State(ready): State<Ready>, body: Bytes) -> Response {
    let Some(e) = ready.get() else { return not_ready() };
    let req: serde_json::Value = serde_json::from_slice(&body).unwrap_or_default();
    let (Some(service), Some(path)) = (req["service"].as_str(), req["path"].as_str()) else {
        return fail(RequestError("bad_request"));
    };
    let (e, service, path) = (e.clone(), service.to_string(), PathBuf::from(path));
    // Reading and validating the file takes a while at L: off the async workers.
    match tokio::task::spawn_blocking(move || e.replace_service(&service, &path)).await {
        Ok(Ok(())) => json(StatusCode::ACCEPTED, String::new()),
        Ok(Err(err)) => fail(err),
        Err(_) => fail(RequestError("bad_request")),
    }
}

async fn is_ready(State(ready): State<Ready>) -> Response {
    match ready.get() {
        Some(_) => json(StatusCode::OK, r#"{"ready":true}"#.into()),
        None => json(StatusCode::SERVICE_UNAVAILABLE, r#"{"ready":false}"#.into()),
    }
}

fn arg(name: &str) -> Option<String> {
    let args: Vec<String> = std::env::args().collect();
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1).cloned())
}

#[tokio::main]
async fn main() {
    let data = arg("--data").expect("--data");
    let listen = arg("--listen").unwrap_or_else(|| "127.0.0.1:8080".into());
    let ready: Ready = Arc::new(OnceLock::new());

    let loader = ready.clone();
    std::thread::spawn(move || {
        let t0 = Instant::now();
        let (ds, rates) = Dataset::load(&data).unwrap_or_else(|e| panic!("{data}: {e}"));
        eprintln!("{ds} loaded in {:.0?}", t0.elapsed());
        let e = Engine::new(Arc::new(ds), rates);
        let v = e.view();
        eprintln!(
            "ready in {:.0?}: {} zones, {} weight classes",
            t0.elapsed(),
            v.table.zones.len(),
            v.table.classes()
        );
        let _ = loader.set(e);
    });

    let app = Router::new()
        .route("/listing", post(listing))
        .route("/stock-events", post(stock_events))
        .route("/rate-tables", post(rate_tables))
        .route("/ready", get(is_ready))
        .with_state(ready);
    let listener = tokio::net::TcpListener::bind(&listen).await.expect("listen");
    axum::serve(listener, app)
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
