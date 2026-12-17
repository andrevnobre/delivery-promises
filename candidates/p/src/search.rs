//! Calls to the shop's search (the OpenSearch stand-in, index `items`): the request of
//! DESIGN.md, and deep pages by counting.

use std::fmt::Write;
use std::time::Instant;

use promise::calendar::MAX_TIER;
use promise::{Query, RequestError};
use serde_json::Value;

use crate::engine::{Prepared, TIERS};

/// OpenSearch's default `index.max_result_window`, which P may not change.
pub const WINDOW: usize = 10_000;

/// What the search cost one query (the X-Search-* headers).
#[derive(Default, Debug)]
pub struct Cost {
    pub calls: u32,
    pub bytes: usize,
    pub micros: u64,
}

pub struct Search {
    client: reqwest::Client,
    url: String,
    /// Ranks are 0..n: the range a deep page searches.
    n: u64,
}

pub struct Answer {
    pub total: usize,
    pub tier_counts: [usize; MAX_TIER + 1],
    pub skus: Vec<u32>,
}

const SEARCH_FAILED: RequestError = RequestError("search_failed");

fn bitmap(b64: &str) -> String {
    format!(r#"{{"terms":{{"sku":["{b64}"],"value_type":"bitmap"}}}}"#)
}

/// `bool` with the token and the given filters, minus `not`.
fn clauses(token: &str, filter: &[String], not: &[String]) -> String {
    let mut s = format!(r#"{{"bool":{{"filter":[{{"term":{{"q":"{token}"}}}}"#);
    for f in filter {
        s.push(',');
        s.push_str(f);
    }
    s.push(']');
    if !not.is_empty() {
        s.push_str(r#","must_not":["#);
        s.push_str(&not.join(","));
        s.push(']');
    }
    s.push_str("}}");
    s
}

fn skus_of(r: &Value) -> Result<Vec<u32>, RequestError> {
    let hits = r["hits"]["hits"].as_array().ok_or(SEARCH_FAILED)?;
    hits.iter()
        .map(|h| h["fields"]["sku"][0].as_u64().map(|x| x as u32).ok_or(SEARCH_FAILED))
        .collect()
}

impl Search {
    pub fn new(url: &str, n: usize) -> Search {
        Search {
            n: n as u64,
            client: reqwest::Client::builder().pool_max_idle_per_host(256).build().expect("http client"),
            url: url.trim_end_matches('/').to_string(),
        }
    }

    async fn post(&self, path: &str, body: String, cost: &mut Cost) -> Result<Value, RequestError> {
        let t0 = Instant::now();
        cost.calls += 1;
        cost.bytes += body.len();
        let resp = self
            .client
            .post(format!("{}{}", self.url, path))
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
        serde_json::from_slice(&bytes).map_err(|_| SEARCH_FAILED)
    }

    /// The page, `total` and `tier_counts` of a search listing.
    pub async fn listing(&self, token: &str, q: &Query, p: &Prepared, cost: &mut Cost) -> Result<Answer, RequestError> {
        // The filter keeps nothing (tiers exist, but none within max_tier): only the counts.
        let none_kept = matches!(p.keep, Some(None));
        let deep = q.offset + q.limit > WINDOW && !none_kept;
        let tiers = !p.planes.is_empty();
        let keep: Vec<String> = match &p.keep {
            Some(Some(k)) => vec![bitmap(k)],
            _ => vec![],
        };
        let mut b = String::with_capacity(p.planes.iter().map(|e| e.1.len()).sum::<usize>() + 1024);
        let (from, size) = if deep || none_kept { (0, 0) } else { (q.offset, q.limit) };
        let _ = write!(
            b,
            r#"{{"from":{from},"size":{size},"track_total_hits":true,"_source":false,"docvalue_fields":["sku"],"query":"#
        );
        if tiers {
            // Each SKU scores its tier's code (DESIGN.md): the sum of the planes holding it.
            let _ = write!(
                b,
                r#"{{"function_score":{{"query":{{"constant_score":{{"filter":{{"term":{{"q":"{token}"}}}},"boost":0}}}},"functions":["#
            );
            for (i, (j, s)) in p.planes.iter().enumerate() {
                if i > 0 {
                    b.push(',');
                }
                let _ = write!(b, r#"{{"filter":{},"weight":{}}}"#, bitmap(s), 1 << j);
            }
            b.push_str(r#"],"score_mode":"sum","boost_mode":"replace"}},"aggs":{"t":{"terms":{"script":{"source":"_score"},"size":16}}}"#);
        } else {
            b.push_str(&clauses(token, &[], &[]));
        }
        if q.fastest && tiers {
            b.push_str(r#","sort":[{"_score":"desc"},{"rank":"asc"}]"#);
        } else {
            b.push_str(r#","sort":[{"rank":"asc"}],"track_scores":true"#);
        }
        if let Some(k) = keep.first() {
            let _ = write!(b, r#","post_filter":{k}"#);
        }
        b.push('}');

        let r = self.post("/items/_search", b, cost).await?;
        self.parse(r, q, p, deep, none_kept, token, &keep, cost)
            .await
            .inspect_err(|_| eprintln!("search: unexpected answer"))
    }

    #[allow(clippy::too_many_arguments)]
    async fn parse(
        &self,
        r: Value,
        q: &Query,
        p: &Prepared,
        deep: bool,
        none_kept: bool,
        token: &str,
        keep: &[String],
        cost: &mut Cost,
    ) -> Result<Answer, RequestError> {
        let tiers = !p.planes.is_empty();
        let mut total = r["hits"]["total"]["value"].as_u64().ok_or(SEARCH_FAILED)? as usize;
        if none_kept {
            total = 0;
        }
        let mut tier_counts = [0usize; MAX_TIER + 1];
        if tiers {
            let Some(buckets) = r["aggregations"]["t"]["buckets"].as_array() else {
                eprintln!("search: no tier buckets in {}", &r.to_string()[..r.to_string().len().min(800)]);
                return Err(SEARCH_FAILED);
            };
            for bucket in buckets {
                // A script's terms come back as strings ("8.0").
                let key = &bucket["key"];
                let c = key
                    .as_f64()
                    .or_else(|| key.as_str().and_then(|k| k.parse().ok()))
                    .ok_or(SEARCH_FAILED)? as usize;
                let n = bucket["doc_count"].as_u64().ok_or(SEARCH_FAILED)? as usize;
                if (2..=TIERS + 1).contains(&c) {
                    tier_counts[TIERS + 1 - c] = n;
                } else if c > 1 {
                    return Err(SEARCH_FAILED);
                }
            }
        }
        let skus = if !deep {
            skus_of(&r)?
        } else {
            self.deep(token, q, p, keep, total, &tier_counts, cost).await?
        };
        Ok(Answer { total, tier_counts, skus })
    }

    /// A page past the window. The listing is split in buckets in its order (one for
    /// relevance; tier by tier, then the SKUs with no tier, for `fastest`), and each part
    /// of the page is found inside its bucket by counting.
    #[allow(clippy::too_many_arguments)]
    async fn deep(
        &self,
        token: &str,
        q: &Query,
        p: &Prepared,
        keep: &[String],
        total: usize,
        tier_counts: &[usize; MAX_TIER + 1],
        cost: &mut Cost,
    ) -> Result<Vec<u32>, RequestError> {
        let mut buckets: Vec<(Vec<String>, Vec<String>, usize)> = vec![];
        match &p.deep {
            Some((exact, all)) if !p.planes.is_empty() => {
                let filter = p.keep.is_some();
                for (t, s) in exact {
                    if filter && q.max_tier.is_some_and(|m| *t > m) {
                        continue;
                    }
                    buckets.push((vec![bitmap(s)], vec![], tier_counts[*t]));
                }
                if !filter {
                    let eligible: usize = tier_counts.iter().sum();
                    let not = all.iter().map(|s| bitmap(s)).collect();
                    buckets.push((vec![], not, total - eligible));
                }
            }
            _ => buckets.push((keep.to_vec(), vec![], total)),
        }
        let (mut skip, mut need) = (q.offset, q.limit.min(total.saturating_sub(q.offset)));
        let mut out = Vec::with_capacity(need);
        for (filter, not, n) in &buckets {
            if need == 0 {
                break;
            }
            if skip >= *n {
                skip -= n;
                continue;
            }
            let take = need.min(n - skip);
            out.extend(self.slice(token, filter, not, skip, take, cost).await?);
            need -= take;
            skip = 0;
        }
        Ok(out)
    }

    /// `take` matches from `skip` on, in rank order, inside one bucket.
    async fn slice(
        &self,
        token: &str,
        filter: &[String],
        not: &[String],
        skip: usize,
        take: usize,
        cost: &mut Cost,
    ) -> Result<Vec<u32>, RequestError> {
        let page = |from: usize, extra: Option<String>| {
            let mut f = filter.to_vec();
            f.extend(extra);
            format!(
                r#"{{"from":{from},"size":{take},"track_total_hits":false,"_source":false,"docvalue_fields":["sku"],"query":{},"sort":[{{"rank":"asc"}}]}}"#,
                clauses(token, &f, not)
            )
        };
        if skip + take <= WINDOW {
            return skus_of(&self.post("/items/_search", page(skip, None), cost).await?);
        }
        // The smallest rank r with more than `skip` matches at rank <= r.
        let (mut lo, mut hi) = (0u64, self.n);
        while lo < hi {
            let mid = (lo + hi) / 2;
            let mut f = filter.to_vec();
            f.push(format!(r#"{{"range":{{"rank":{{"lte":{mid}}}}}}}"#));
            let body = format!(r#"{{"query":{}}}"#, clauses(token, &f, not));
            let n = self.post("/items/_count", body, cost).await?["count"]
                .as_u64()
                .ok_or(SEARCH_FAILED)?;
            if n as usize > skip { hi = mid } else { lo = mid + 1 }
        }
        let from_rank = format!(r#"{{"range":{{"rank":{{"gte":{lo}}}}}}}"#);
        skus_of(&self.post("/items/_search", page(0, Some(from_rank)), cost).await?)
    }
}
