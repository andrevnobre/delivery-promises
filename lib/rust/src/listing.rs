//! The /listing query (docs/candidate-interface.md; domain section 8).

use std::fmt::Write;

use chrono::{DateTime, FixedOffset};
use serde_json::Value;

use crate::calendar::{MAX_TIER, parse_now, tier};
use crate::dataset::{METHOD_NAMES, NUM_METHODS, method_index};
use crate::geo::{Point, parse_point};
use crate::postal::{PostalError, brazil_key};
use crate::stock::{Stock, StockEntry};
use crate::table::{Choice, Slice, Table};

pub const MAX_LIMIT: i64 = 1000;

/// A 400 with an error code from the interface.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RequestError(pub &'static str);

impl std::fmt::Display for RequestError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.0)
    }
}

impl std::error::Error for RequestError {}

pub fn error_json(code: &str) -> String {
    format!(r#"{{"error":"{code}"}}"#)
}

#[derive(Debug, Clone)]
pub struct Query {
    pub category: String,
    pub postal_code: String,
    pub now: DateTime<FixedOffset>,
    pub fastest: bool,
    pub offset: usize,
    pub limit: usize,
    pub max_tier: Option<usize>,
    pub methods: Option<[bool; NUM_METHODS]>,
    /// Phase 7: the buyer's point, if given.
    pub point: Option<Point>,
}

const BAD: RequestError = RequestError("bad_request");

/// Validates a /listing body the way the harness's parse_listing does.
pub fn parse_query(body: &[u8]) -> Result<Query, RequestError> {
    let v: Value = serde_json::from_slice(body).map_err(|_| BAD)?;
    parse_fields(v.as_object().ok_or(BAD)?, "category")
}

/// A search listing (Phase 6): `search` instead of `category`, never both. Returns the
/// token and the query, whose `category` is empty.
pub fn parse_search_query(body: &[u8]) -> Result<(String, Query), RequestError> {
    let v: Value = serde_json::from_slice(body).map_err(|_| BAD)?;
    let o = v.as_object().ok_or(BAD)?;
    if o.contains_key("category") {
        return Err(BAD);
    }
    let mut q = parse_fields(o, "search")?;
    Ok((std::mem::take(&mut q.category), q))
}

fn parse_fields(o: &serde_json::Map<String, Value>, list: &str) -> Result<Query, RequestError> {
    let s = |name| o.get(name).and_then(Value::as_str).ok_or(BAD);
    let (category, postal_code, now) = (s(list)?, s("postal_code")?, s("now")?);
    let now = parse_now(now).ok_or(BAD)?;
    let fastest = match o.get("sort") {
        None => false,
        Some(Value::String(x)) if x == "relevance" => false,
        Some(Value::String(x)) if x == "fastest" => true,
        _ => return Err(BAD),
    };
    let int = |name, default: i64| match o.get(name) {
        None => Ok(default),
        Some(x) => x.as_i64().ok_or(BAD),
    };
    let (offset, limit) = (int("offset", 0)?, int("limit", 48)?);
    if offset < 0 || !(1..=MAX_LIMIT).contains(&limit) {
        return Err(BAD);
    }
    let max_tier = match o.get("max_tier") {
        None | Some(Value::Null) => None,
        Some(x) => match x.as_i64() {
            Some(t) if (0..=MAX_TIER as i64).contains(&t) => Some(t as usize),
            _ => return Err(BAD),
        },
    };
    let methods = match o.get("methods") {
        None | Some(Value::Null) => None,
        Some(Value::Array(names)) => {
            let mut set = [false; NUM_METHODS];
            for n in names {
                set[n.as_str().and_then(method_index).ok_or(BAD)?] = true;
            }
            Some(set)
        }
        _ => return Err(BAD),
    };
    let point = parse_point(o.get("point"))?;
    Ok(Query {
        category: category.to_string(),
        postal_code: postal_code.to_string(),
        now,
        fastest,
        offset: offset as usize,
        limit: limit as usize,
        max_tier,
        methods,
        point,
    })
}

/// One SKU of a page: the shown methods with their tiers, and the best tier.
#[derive(Debug, Clone)]
pub struct Item {
    pub sku: usize,
    pub best_tier: Option<usize>,
    pub methods: [Option<(Choice, usize)>; NUM_METHODS],
}

#[derive(Debug, Clone, Default)]
pub struct ListingResult {
    pub page: Vec<Item>,
    pub total: usize,
    pub tier_counts: [usize; MAX_TIER + 1],
}

fn rank(t: Option<usize>) -> usize {
    t.unwrap_or(MAX_TIER + 1)
}

impl Slice {
    pub fn item(&self, table: &Table, sku: usize, stock: &[StockEntry], methods: Option<&[bool; NUM_METHODS]>) -> Item {
        let opts = self.promise(table.class_of[sku] as usize, stock);
        let mut it = Item {
            sku,
            best_tier: None,
            methods: [None; NUM_METHODS],
        };
        for m in 0..NUM_METHODS {
            let Some(o) = opts[m] else { continue };
            if methods.is_some_and(|w| !w[m]) {
                continue;
            }
            let t = tier(self.today, o.date);
            it.methods[m] = Some((o, t));
            if it.best_tier.is_none_or(|b| t < b) {
                it.best_tier = Some(t);
            }
        }
        it
    }
}

impl Table {
    /// Postal code → (key, zone).
    pub fn resolve(&self, code: &str) -> Result<(i64, usize), RequestError> {
        let key = brazil_key(code).map_err(|e| match e {
            PostalError::Invalid => RequestError("invalid_postal_code"),
            PostalError::Unknown => RequestError("unknown_postal_code"),
        })?;
        self.ds.areas.leaves.find(key).ok_or(RequestError("unknown_postal_code"))?;
        let zone = self.zones.find(key).ok_or(RequestError("unknown_postal_code"))?;
        Ok((key, zone))
    }

    /// Every SKU of the category in relevance order: counted, filtered, sorted, sliced
    /// (oracle.assemble). Full items are built for the page only.
    pub fn listing(&self, q: &Query, stock: &Stock) -> Result<ListingResult, RequestError> {
        let c = *self.ds.cat_index.get(&q.category).ok_or(RequestError("unknown_category"))?;
        let (_, zone) = self.resolve(&q.postal_code)?;
        let sl = self.slice(zone, &q.now);
        Ok(self.listing_of(q, &sl, &self.ds.cat_members[c], stock))
    }

    /// Phase 7: a category listing with drawn areas, `holds(area)` answering for the query's
    /// point (see `add_drawn`); without a point, drawn services offer nothing.
    pub fn listing_at(&self, q: &Query, stock: &Stock, holds: impl Fn(u32) -> bool) -> Result<ListingResult, RequestError> {
        let c = *self.ds.cat_index.get(&q.category).ok_or(RequestError("unknown_category"))?;
        let (_, zone) = self.resolve(&q.postal_code)?;
        let mut sl = self.slice(zone, &q.now);
        if q.point.is_some() {
            self.add_drawn(&mut sl, &q.now, holds);
        }
        Ok(self.listing_of(q, &sl, &self.ds.cat_members[c], stock))
    }

    /// The listing of any SKUs given in relevance order (a category's, or a search's
    /// matches), for the query's zone and time already resolved into `sl`.
    pub fn listing_of(&self, q: &Query, sl: &Slice, members: &[u32], stock: &Stock) -> ListingResult {
        let mut r = ListingResult::default();
        let methods = q.methods.as_ref();
        let filter = q.max_tier.is_some() || methods.is_some();
        let mut hits: Vec<(u32, u8)> = Vec::with_capacity(members.len());
        let mut per_rank = [0usize; MAX_TIER + 2];
        let mut buf = Vec::with_capacity(8);
        for &sku in members {
            buf.clear();
            stock.entries(sku as usize, &mut buf);
            let t = sl.best_tier(self.class_of[sku as usize] as usize, &buf, methods);
            if let Some(t) = t {
                r.tier_counts[t] += 1;
            }
            if filter && (t.is_none() || q.max_tier.is_some_and(|m| t.unwrap() > m)) {
                continue;
            }
            hits.push((sku, rank(t) as u8));
            per_rank[rank(t)] += 1;
        }
        r.total = hits.len();
        let lo = q.offset.min(hits.len());
        let hi = (lo + q.limit).min(hits.len());
        let page: Vec<u32> = if !q.fastest {
            hits[lo..hi].iter().map(|h| h.0).collect()
        } else {
            // A stable sort by rank is a counting sort: rank k starts after all lower ranks.
            let mut next = [0usize; MAX_TIER + 2];
            for k in 1..next.len() {
                next[k] = next[k - 1] + per_rank[k - 1];
            }
            let mut page = vec![0u32; hi - lo];
            for &(sku, k) in &hits {
                let pos = next[k as usize];
                if (lo..hi).contains(&pos) {
                    page[pos - lo] = sku;
                }
                next[k as usize] += 1;
            }
            page
        };
        r.page = page
            .into_iter()
            .map(|sku| {
                buf.clear();
                stock.entries(sku as usize, &mut buf);
                sl.item(self, sku as usize, &buf, methods)
            })
            .collect();
        r
    }

    /// The response body.
    pub fn write_json(&self, out: &mut String, r: &ListingResult) {
        let _ = write!(out, r#"{{"total":{},"tier_counts":["#, r.total);
        for (i, n) in r.tier_counts.iter().enumerate() {
            if i > 0 {
                out.push(',');
            }
            let _ = write!(out, "{n}");
        }
        out.push_str(r#"],"page":["#);
        for (i, it) in r.page.iter().enumerate() {
            if i > 0 {
                out.push(',');
            }
            let _ = write!(out, r#"{{"sku":"{}","best_tier":"#, self.ds.skus.ids.get(it.sku));
            match it.best_tier {
                Some(t) => {
                    let _ = write!(out, "{t}");
                }
                None => out.push_str("null"),
            }
            out.push_str(r#","methods":{"#);
            let mut first = true;
            for (m, x) in it.methods.iter().enumerate() {
                let Some((o, t)) = x else { continue };
                if !first {
                    out.push(',');
                }
                first = false;
                let _ = write!(out, r#""{}":{{"tier":{t},"price":{}}}"#, METHOD_NAMES[m], o.price);
            }
            out.push_str("}}");
        }
        out.push_str("]}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn queries() {
        let q = parse_query(br#"{"category":"c","postal_code":"01310100","now":"2027-03-08T10:00:00-03:00"}"#).unwrap();
        assert!(q.limit == 48 && q.offset == 0 && q.max_tier.is_none() && q.methods.is_none() && !q.fastest);
        let base = r#""category":"c","postal_code":"01310100","now":"2027-03-08T10:00:00Z""#;
        for extra in [
            r#","limit":0"#,
            r#","limit":1001"#,
            r#","limit":4.5"#,
            r#","limit":48.0"#,
            r#","sort":"cheapest""#,
            r#","sort":null"#,
            r#","max_tier":11"#,
            r#","methods":["drone"]"#,
            r#","methods":"express""#,
            r#","offset":-1"#,
        ] {
            assert_eq!(parse_query(format!("{{{base}{extra}}}").as_bytes()).unwrap_err(), BAD, "{extra}");
        }
        for body in [
            "[]",
            r#"{"category":1,"postal_code":"01310100","now":"2027-03-08T10:00:00Z"}"#,
            r#"{"category":"c","postal_code":"1","now":"2027-03-08T10:00:00"}"#,
        ] {
            assert!(parse_query(body.as_bytes()).is_err(), "{body}");
        }
        let q = parse_query(format!(r#"{{{base},"max_tier":null,"methods":["express"],"sort":"fastest"}}"#).as_bytes()).unwrap();
        assert!(q.fastest && q.max_tier.is_none() && q.methods == Some([false, true, false]));
    }
}
