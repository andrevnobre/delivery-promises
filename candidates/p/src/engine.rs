//! Tier sets per query, cached by the query's tier table and kept fresh from a change log
//! (DESIGN.md). Stock and rate table handling follow candidates/c-rust/src/engine.rs.

use std::collections::{HashMap, HashSet, VecDeque};
use std::path::Path;
use std::sync::atomic::Ordering::Relaxed;
use std::sync::atomic::{AtomicU64, AtomicUsize};
use std::sync::mpsc;
use std::sync::{Arc, Mutex, RwLock};

use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as B64;
use promise::calendar::{MAX_TIER, tier};
use promise::{Dataset, Event, NUM_METHODS, Query, Rates, RequestError, Slice, Table};
use roaring::RoaringBitmap;

pub const TIERS: usize = MAX_TIER + 1;
const NONE: u8 = 255;
/// Changed SKUs remembered for catching up cache entries. An entry further behind is rebuilt.
const LOG_CAP: usize = 1 << 20;

/// Everything that depends on the rate tables, swapped whole.
pub struct View {
    pub table: Table,
    pub generation: u64,
}

/// The locations where each SKU is in stock, and the change log. The SKU numbers are the
/// search's `items.sku`.
struct Stocked {
    /// The initial stock as CSR: SKU s is in stock at `at[start[s]..start[s + 1]]`.
    start: Vec<u32>,
    at: Vec<u16>,
    /// SKUs an event has touched, with where they are in stock now.
    moved: HashMap<u32, Box<[u16]>>,
    moved_bits: Vec<u64>,
    /// Events applied so far; `log` holds the SKUs of the last `log.len()` of them.
    seq: u64,
    log: VecDeque<u32>,
}

impl Stocked {
    fn at(&self, sku: usize) -> &[u16] {
        if self.moved_bits[sku >> 6] >> (sku & 63) & 1 == 1 {
            return &self.moved[&(sku as u32)];
        }
        &self.at[self.start[sku] as usize..self.start[sku + 1] as usize]
    }
}

/// The tiers of one tier table, as the search needs them.
pub struct Sets {
    /// Each SKU's best tier, or NONE.
    best: Vec<u8>,
    /// SKUs per tier.
    counts: [u64; TIERS],
    /// The tiers as a 4-bit code per SKU, 12 - tier, one bitmap per bit, in base64 (None
    /// when empty). Built when first asked for after a change.
    planes: Option<[Option<Arc<str>>; PLANES]>,
    /// Base64 of E_0 ∪ … ∪ E_t, built when a filter first asks for it.
    upto: [Option<Option<Arc<str>>>; TIERS],
}

pub const PLANES: usize = 4;

/// A tier's code in the planes: faster tiers score higher. A SKU in no plane scores 1 in
/// OpenSearch (`boost_mode: replace` with no function matching), so codes start at 2, and
/// 0 or 1 means no tier.
pub fn code(t: usize) -> usize {
    TIERS + 1 - t
}

struct Entry {
    generation: u64,
    seq: u64,
    tiers: Arc<Vec<u8>>,
    sets: Sets,
}

/// A cache slot. The cache reads `used` and `bytes` without locking the entry, so a slow
/// catch-up never holds the cache.
struct Slot {
    used: AtomicU64,
    bytes: AtomicUsize,
    entry: Mutex<Entry>,
}

#[derive(Default)]
struct Cache {
    generation: u64,
    entries: HashMap<Arc<Vec<u8>>, Arc<Slot>>,
    clock: u64,
}

impl Cache {
    fn bytes(&self) -> usize {
        self.entries.values().map(|s| s.bytes.load(Relaxed)).sum()
    }
}

pub struct Engine {
    pub ds: Arc<Dataset>,
    pub tokens: HashSet<String>,
    stocked: RwLock<Stocked>,
    view: RwLock<Arc<View>>,
    latest: Mutex<(Arc<Rates>, mpsc::Sender<Arc<Rates>>)>,
    cache: Mutex<Cache>,
    budget: usize,
    /// Threads for one build on a miss.
    threads: usize,
    /// Cache hits, misses, and time spent building on a miss, for the log.
    pub hits: AtomicU64,
    pub misses: AtomicU64,
    pub miss_micros: AtomicU64,
}

/// What a query needs before calling the search.
pub struct Prepared {
    pub view: Arc<View>,
    pub slice: Slice,
    /// Base64 of each non-empty plane, with its bit.
    pub planes: Vec<(usize, Arc<str>)>,
    /// Which tiers have SKUs anywhere in the catalog.
    pub present: [bool; TIERS],
    /// For a `fastest` page past the search's window only: each non-empty exact set, and
    /// every SKU with a tier.
    pub deep: Option<(Vec<(usize, Arc<str>)>, Option<Arc<str>>)>,
    /// Base64 of the eligible set the filter keeps; None when the query doesn't filter.
    pub keep: Option<Option<Arc<str>>>,
}

fn encode(b: &RoaringBitmap) -> Option<Arc<str>> {
    if b.is_empty() {
        return None;
    }
    let mut raw = Vec::with_capacity(b.serialized_size());
    b.serialize_into(&mut raw).expect("serialize");
    Some(B64.encode(raw).into())
}

/// Bit j of each SKU's tier code, as little-endian bytes (`from_lsb0_bytes`), for a run of
/// SKUs starting at a multiple of 8.
fn fill_planes(best: &[u8], planes: &mut [&mut [u8]; PLANES]) {
    for (i, eight) in best.chunks(8).enumerate() {
        let mut b = [0u8; PLANES];
        for (k, &t) in eight.iter().enumerate() {
            if t != NONE {
                let c = code(t as usize);
                for (j, x) in b.iter_mut().enumerate() {
                    *x |= ((c >> j & 1) as u8) << k;
                }
            }
        }
        for j in 0..PLANES {
            planes[j][i] = b[j];
        }
    }
}

fn plane_bytes(n: usize) -> [Vec<u8>; PLANES] {
    std::array::from_fn(|_| vec![0u8; n.div_ceil(8)])
}

fn encode_planes(bytes: [Vec<u8>; PLANES]) -> [Option<Arc<str>>; PLANES] {
    bytes.map(|b| encode(&RoaringBitmap::from_lsb0_bytes(0, &b)))
}

impl Sets {
    fn bytes(&self) -> usize {
        let b = |s: &Option<Arc<str>>| s.as_ref().map_or(0, |s| s.len());
        self.best.len() + self.planes.iter().flatten().map(b).sum::<usize>() + self.upto.iter().flatten().map(b).sum::<usize>()
    }

    fn set(&mut self, sku: usize, new: u8) -> bool {
        let old = self.best[sku];
        if old == new {
            return false;
        }
        if old != NONE {
            self.counts[old as usize] -= 1;
        }
        if new != NONE {
            self.counts[new as usize] += 1;
        }
        self.best[sku] = new;
        self.planes = None;
        self.upto = Default::default();
        true
    }

    fn planes(&mut self) -> Vec<(usize, Arc<str>)> {
        let best = &self.best;
        let planes = self.planes.get_or_insert_with(|| {
            let mut bytes = plane_bytes(best.len());
            let [a, b, c, d] = &mut bytes;
            fill_planes(best, &mut [a, b, c, d]);
            encode_planes(bytes)
        });
        (0..PLANES).filter_map(|j| planes[j].clone().map(|s| (j, s))).collect()
    }

    fn select(&self, keep: impl Fn(u8) -> bool) -> RoaringBitmap {
        let it = self.best.iter().enumerate().filter(|&(_, &t)| t != NONE && keep(t));
        RoaringBitmap::from_sorted_iter(it.map(|(s, _)| s as u32)).expect("sorted")
    }

    fn upto(&mut self, max: usize) -> Option<Arc<str>> {
        if let Some(s) = &self.upto[max] {
            return s.clone();
        }
        let s = encode(&self.select(|t| t as usize <= max));
        self.upto[max] = Some(s.clone());
        s
    }

    /// Each non-empty exact set, for deep pages.
    fn exact(&self) -> Vec<(usize, Arc<str>)> {
        (0..TIERS)
            .filter(|&t| self.counts[t] > 0)
            .filter_map(|t| encode(&self.select(|x| x as usize == t)).map(|s| (t, s)))
            .collect()
    }
}

impl Engine {
    pub fn new(ds: Arc<Dataset>, rates: Rates, tokens: HashSet<String>, budget: usize, threads: usize) -> Arc<Engine> {
        let n = ds.skus.len();
        let (mut start, mut at) = (Vec::with_capacity(n + 1), vec![]);
        let mut buf = vec![];
        start.push(0);
        for sku in 0..n {
            buf.clear();
            ds.stock.entries(sku, &mut buf);
            at.extend(buf.iter().filter(|e| e.qty >= 1).map(|e| e.loc));
            start.push(at.len() as u32);
        }

        let rates = Arc::new(rates);
        let view = View {
            table: Table::new(ds.clone(), rates.clone()),
            generation: 0,
        };
        let (tx, rx) = mpsc::channel::<Arc<Rates>>();
        let e = Arc::new(Engine {
            ds,
            tokens,
            stocked: RwLock::new(Stocked {
                start,
                at,
                moved: HashMap::new(),
                moved_bits: vec![0; n.div_ceil(64)],
                seq: 0,
                log: VecDeque::new(),
            }),
            view: RwLock::new(Arc::new(view)),
            latest: Mutex::new((rates, tx)),
            cache: Mutex::new(Cache::default()),
            budget,
            threads,
            hits: AtomicU64::new(0),
            misses: AtomicU64::new(0),
            miss_micros: AtomicU64::new(0),
        });

        let weak = Arc::downgrade(&e);
        std::thread::spawn(move || {
            for rates in rx {
                let Some(e) = weak.upgrade() else { return };
                let t0 = std::time::Instant::now();
                let generation = e.view().generation + 1;
                let v = Arc::new(View {
                    table: Table::new(e.ds.clone(), rates),
                    generation,
                });
                // The cache belongs to the old tables: drop it with the swap.
                let mut cache = e.cache.lock().unwrap();
                *e.view.write().unwrap() = v;
                *cache = Cache {
                    generation,
                    ..Cache::default()
                };
                drop(cache);
                eprintln!("rate tables swapped in {:.0?}", t0.elapsed());
            }
        });
        e
    }

    /// Cache entries and their bytes, for the log.
    pub fn cache_size(&self) -> (usize, usize) {
        let c = self.cache.lock().unwrap();
        (c.entries.len(), c.bytes())
    }

    pub fn view(&self) -> Arc<View> {
        self.view.read().unwrap().clone()
    }

    pub fn apply_events(&self, events: &[Event]) {
        let mut st = self.stocked.write().unwrap();
        let mut buf = vec![];
        for ev in events {
            self.ds.stock.set(ev.sku, ev.loc, ev.qty);
            buf.clear();
            self.ds.stock.entries(ev.sku, &mut buf);
            let now = buf.iter().filter(|e| e.qty >= 1).map(|e| e.loc).collect();
            st.moved.insert(ev.sku as u32, now);
            st.moved_bits[ev.sku >> 6] |= 1 << (ev.sku & 63);
            if st.log.len() == LOG_CAP {
                st.log.pop_front();
            }
            st.log.push_back(ev.sku as u32);
            st.seq += 1;
        }
    }

    pub fn replace_service(&self, service: &str, path: &Path) -> Result<(), RequestError> {
        let mut latest = self.latest.lock().unwrap();
        let rates = Arc::new(self.ds.replace_service(&latest.0, service, path)?);
        latest.0 = rates.clone();
        latest.1.send(rates).map_err(|_| RequestError("bad_request"))?;
        Ok(())
    }

    /// Validates the query and gets its tier sets, from the cache or built now.
    pub fn prepare(&self, token: &str, q: &Query) -> Result<Prepared, RequestError> {
        if !self.tokens.contains(token) {
            return Err(RequestError("unknown_query"));
        }
        let v = self.view();
        let (sl, tiers) = self.tier_table(&v, q)?;
        let tiers = Arc::new(tiers);

        let slot = self.entry(&v, tiers);
        let mut e = slot.entry.lock().unwrap();
        let filter = q.max_tier.is_some() || q.methods.is_some();
        let keep = filter.then(|| e.sets.upto(q.max_tier.unwrap_or(MAX_TIER)));
        let planes = e.sets.planes();
        let present = std::array::from_fn(|t| e.sets.counts[t] > 0);
        let deep = (q.fastest && q.offset + q.limit > crate::search::WINDOW).then(|| (e.sets.exact(), e.sets.upto(MAX_TIER)));
        slot.bytes.store(e.sets.bytes(), Relaxed);
        drop(e);
        Ok(Prepared {
            view: v,
            slice: sl,
            planes,
            present,
            deep,
            keep,
        })
    }

    /// The query's (location, weight class) → best tier table, methods applied.
    fn tier_table(&self, v: &View, q: &Query) -> Result<(Slice, Vec<u8>), RequestError> {
        let t = &v.table;
        let (_, zone) = t.resolve(&q.postal_code)?;
        let sl = t.slice(zone, &q.now);
        let (n_loc, nc) = (self.ds.locations.len(), t.classes());
        let mut tiers = vec![NONE; n_loc * nc];
        for l in 0..n_loc {
            for k in 0..nc {
                let mut best = NONE;
                for m in 0..NUM_METHODS {
                    if q.methods.is_some_and(|w| !w[m]) {
                        continue;
                    }
                    if let Some(o) = sl.at(l, k, m) {
                        best = best.min(tier(sl.today, o.date) as u8);
                    }
                }
                tiers[l * nc + k] = best;
            }
        }
        Ok((sl, tiers))
    }

    /// Hit rates an LRU cache of the given sizes would get on these queries (tuning).
    pub fn bench_keys(&self, qs: &[Query], sizes: &[usize]) {
        let v = self.view();
        let keys: Vec<Vec<u8>> = qs.iter().filter_map(|q| self.tier_table(&v, q).ok().map(|x| x.1)).collect();
        let distinct: HashSet<&Vec<u8>> = keys.iter().collect();
        eprintln!("{} queries, {} distinct tier tables", keys.len(), distinct.len());
        for &cap in sizes {
            let mut used: HashMap<&Vec<u8>, usize> = HashMap::new();
            let mut hits = 0;
            for (i, k) in keys.iter().enumerate() {
                if used.contains_key(k) {
                    hits += 1;
                } else if used.len() >= cap {
                    let old = *used.iter().min_by_key(|(_, t)| **t).unwrap().0;
                    used.remove(old);
                }
                used.insert(k, i);
            }
            eprintln!("  {cap} entries: {:.1}% hits", 100.0 * hits as f64 / keys.len() as f64);
        }
    }

    /// Times the build on the given queries' tier tables, and checks it against a plain
    /// location-by-location reference (tuning).
    pub fn bench_miss(&self, qs: &[Query], threads: usize) {
        let v = self.view();
        let st = self.stocked.read().unwrap();
        let (mut took, mut worst, mut bytes) = (0.0f64, 0.0f64, 0usize);
        for (i, q) in qs.iter().enumerate() {
            let Ok((_, tiers)) = self.tier_table(&v, q) else { continue };
            let t0 = std::time::Instant::now();
            let mut sets = self.build(&v, &tiers, &st, threads);
            let dt = t0.elapsed().as_secs_f64();
            (took, worst) = (took + dt, worst.max(dt));
            bytes += sets.planes().iter().map(|(_, s)| s.len()).sum::<usize>();
            if threads == 1 {
                let nc = v.table.classes();
                for sku in 0..self.ds.skus.len() {
                    let k = v.table.class_of[sku] as usize;
                    let want = st.at(sku).iter().map(|&l| tiers[l as usize * nc + k]).min().unwrap_or(NONE);
                    assert_eq!(sets.best[sku], want, "query {i}, sku {sku}");
                }
            }
        }
        let n = qs.len() as f64;
        eprintln!(
            "{} queries, {threads} threads: build {:.1} ms (worst {:.1}), planes {:.2} MB base64",
            qs.len(),
            took / n * 1e3,
            worst * 1e3,
            bytes as f64 / n / 1e6
        );
    }
    /// The cache slot for a tier table, current with every event applied so far.
    fn entry(&self, v: &View, tiers: Arc<Vec<u8>>) -> Arc<Slot> {
        let found = {
            let mut c = self.cache.lock().unwrap();
            c.clock += 1;
            let now = c.clock;
            c.entries.get(&tiers).cloned().inspect(|s| s.used.store(now, Relaxed))
        };
        if let Some(slot) = found {
            let mut e = slot.entry.lock().unwrap();
            if e.generation == v.generation && self.catch_up(v, &mut e) {
                drop(e);
                self.hits.fetch_add(1, Relaxed);
                return slot;
            }
        }
        let t0 = std::time::Instant::now();
        let st = self.stocked.read().unwrap();
        let sets = self.build(v, &tiers, &st, self.threads);
        let slot = Arc::new(Slot {
            used: AtomicU64::new(0),
            bytes: AtomicUsize::new(sets.bytes()),
            entry: Mutex::new(Entry {
                generation: v.generation,
                seq: st.seq,
                tiers: tiers.clone(),
                sets,
            }),
        });
        drop(st);
        self.insert(v, tiers, slot.clone());
        self.misses.fetch_add(1, Relaxed);
        self.miss_micros.fetch_add(t0.elapsed().as_micros() as u64, Relaxed);
        slot
    }

    fn insert(&self, v: &View, tiers: Arc<Vec<u8>>, slot: Arc<Slot>) {
        let mut c = self.cache.lock().unwrap();
        if c.generation != v.generation {
            return; // the tables changed meanwhile: this entry is only good for this query
        }
        c.clock += 1;
        slot.used.store(c.clock, Relaxed);
        c.entries.insert(tiers, slot);
        let mut bytes = c.bytes();
        while bytes > self.budget && c.entries.len() > 1 {
            let (k, s) = c.entries.iter().min_by_key(|(_, s)| s.used.load(Relaxed)).unwrap();
            let (k, b) = (k.clone(), s.bytes.load(Relaxed));
            c.entries.remove(&k);
            bytes -= b;
        }
    }

    /// Moves the SKUs changed since the entry was current to their new tier. False when the
    /// log no longer reaches back that far.
    fn catch_up(&self, v: &View, e: &mut Entry) -> bool {
        let st = self.stocked.read().unwrap();
        let behind = (st.seq - e.seq) as usize;
        if behind == 0 {
            return true;
        }
        if behind > st.log.len() {
            return false;
        }
        let nc = v.table.classes();
        for &sku in st.log.range(st.log.len() - behind..) {
            let k = v.table.class_of[sku as usize] as usize;
            let new = st
                .at(sku as usize)
                .iter()
                .map(|&l| e.tiers[l as usize * nc + k])
                .min()
                .unwrap_or(NONE);
            e.sets.set(sku as usize, new);
        }
        e.seq = st.seq;
        true
    }

    /// Every SKU in order, split across threads in runs of 65,536: a SKU's tier is the best
    /// over the locations where it is in stock. The planes are filled in the same pass.
    fn build(&self, v: &View, tiers: &[u8], st: &Stocked, threads: usize) -> Sets {
        let nc = v.table.classes();
        let class_of = &v.table.class_of;
        let n = self.ds.skus.len();
        let per = n.div_ceil(1 << 16).div_ceil(threads.max(1)) << 16;
        let mut best = vec![NONE; n];
        let mut bytes = plane_bytes(n);
        let counts = {
            let [p0, p1, p2, p3] = &mut bytes;
            let runs = best
                .chunks_mut(per)
                .zip(p0.chunks_mut(per / 8))
                .zip(p1.chunks_mut(per / 8))
                .zip(p2.chunks_mut(per / 8))
                .zip(p3.chunks_mut(per / 8));
            std::thread::scope(|sc| {
                let hs: Vec<_> = runs
                    .enumerate()
                    .map(|(r, ((((b, a0), a1), a2), a3))| {
                        sc.spawn(move || {
                            let lo = r * per;
                            let mut counts = [0u64; TIERS];
                            for (i, x) in b.iter_mut().enumerate() {
                                let k = class_of[lo + i] as usize;
                                let mut m = NONE;
                                for &l in st.at(lo + i) {
                                    m = m.min(tiers[l as usize * nc + k]);
                                }
                                *x = m;
                                if m != NONE {
                                    counts[m as usize] += 1;
                                }
                            }
                            fill_planes(b, &mut [a0, a1, a2, a3]);
                            counts
                        })
                    })
                    .collect();
                hs.into_iter().map(|h| h.join().unwrap()).fold([0u64; TIERS], |mut acc, c| {
                    for t in 0..TIERS {
                        acc[t] += c[t];
                    }
                    acc
                })
            })
        };
        Sets {
            best,
            counts,
            planes: Some(encode_planes(bytes)),
            upto: Default::default(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every tier gets a code from 2 to 12 that fits the planes, and the planes give it back.
    #[test]
    fn planes_encode_every_tier() {
        let best: Vec<u8> = (0..200u32)
            .map(|s| if s % 20 < TIERS as u32 { (s % 20) as u8 } else { NONE })
            .collect();
        let mut counts = [0u64; TIERS];
        best.iter().filter(|&&t| t != NONE).for_each(|&t| counts[t as usize] += 1);
        let mut sets = Sets {
            best,
            counts,
            planes: None,
            upto: Default::default(),
        };
        let planes = sets.planes();
        let decode = |s: &str| RoaringBitmap::deserialize_from(&B64.decode(s).unwrap()[..]).unwrap();
        let planes: Vec<(usize, RoaringBitmap)> = planes.iter().map(|(j, s)| (*j, decode(s))).collect();
        for sku in 0..200u32 {
            let got: usize = planes.iter().filter(|(_, p)| p.contains(sku)).map(|(j, _)| 1 << j).sum();
            let t = sets.best[sku as usize];
            let want = if t == NONE { 0 } else { code(t as usize) };
            assert!(want == 0 || (2..1 << PLANES).contains(&want));
            assert_eq!(got, want, "sku {sku}");
        }
        let upto = decode(&sets.upto(3).unwrap());
        assert_eq!(upto.len(), 40);
        assert_eq!(sets.exact().len(), TIERS);
        assert!(sets.set(5, NONE) && sets.counts[5] == 9);
    }
}
