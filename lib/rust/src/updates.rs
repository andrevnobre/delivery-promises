//! Stock events and rate table replacement (docs/candidate-interface.md).

use std::path::Path;

use serde_json::Value;

use crate::dataset::{Dataset, Rates};
use crate::listing::RequestError;
use crate::stock::Stock;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Event {
    pub sku: usize,
    pub loc: usize,
    pub qty: i32,
}

impl Dataset {
    /// Validates a /stock-events batch as a whole: an unknown location or SKU, or a bad
    /// quantity, rejects all of it.
    pub fn parse_events(&self, body: &[u8]) -> Result<Vec<Event>, RequestError> {
        const BAD: RequestError = RequestError("bad_request");
        let v: Value = serde_json::from_slice(body).map_err(|_| BAD)?;
        let events = v.get("events").and_then(Value::as_array).ok_or(BAD)?;
        let mut out = Vec::with_capacity(events.len());
        for e in events {
            let loc = e
                .get("location")
                .and_then(Value::as_str)
                .and_then(|l| self.loc_index.get(l))
                .ok_or(RequestError("unknown_location"))?;
            let qty = e
                .get("available")
                .and_then(Value::as_i64)
                .filter(|&q| (0..=i32::MAX as i64).contains(&q))
                .ok_or(BAD)?;
            let sku = e
                .get("sku")
                .and_then(Value::as_str)
                .and_then(|s| self.sku_index(s))
                .ok_or(RequestError("unknown_sku"))?;
            out.push(Event {
                sku,
                loc: *loc,
                qty: qty as i32,
            });
        }
        Ok(out)
    }

    /// Every rate table of one service replaced by the rows in a Parquet file (W3).
    /// `old` is not changed.
    pub fn replace_service(&self, old: &Rates, service: &str, path: &Path) -> Result<Rates, RequestError> {
        let s = *self.svc_index.get(service).ok_or(RequestError("unknown_service"))?;
        let mut other_service = false;
        let mut unknown_origin = false;
        let new = self
            .read_rates(path, |svc, origin| {
                if svc != service {
                    other_service = true;
                    return Ok(false);
                }
                if !self.loc_index.contains_key(origin) {
                    unknown_origin = true;
                    return Ok(false);
                }
                Ok(true)
            })
            .map_err(|_| RequestError("bad_request"))?;
        if other_service {
            return Err(RequestError("bad_request"));
        }
        if unknown_origin {
            return Err(RequestError("unknown_location"));
        }
        let mut out = Rates::default();
        for i in 0..old.len() {
            if old.service[i] as usize != s {
                out.push_from(old, i);
            }
        }
        for i in 0..new.len() {
            out.push_from(&new, i);
        }
        Ok(out)
    }
}

impl Stock {
    pub fn apply(&self, events: &[Event]) {
        for e in events {
            self.set(e.sku, e.loc, e.qty);
        }
    }
}
