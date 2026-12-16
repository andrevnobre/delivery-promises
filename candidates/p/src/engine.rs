//! Tier sets per query, cached by the query's tier table and kept fresh from a change log
//! (DESIGN.md). Stock and rate table handling follow candidates/c-rust/src/engine.rs.

use std::cell::RefCell;
use std::collections::{HashMap, HashSet, VecDeque};
use std::path::Path;
use std::sync::mpsc;
use std::sync::atomic::Ordering::Relaxed;
use std::sync::atomic::{AtomicU64, AtomicUsize};
use std::sync::{Arc, Mutex, RwLock};

use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as B64;
use promise::calendar::{MAX_TIER, tier};
use promise::{Dataset, Event, NUM_METHODS, Query, Rates, RequestError, Slice, StockEntry, Table};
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

/// Stock bitmaps in SKU numbers (the search's `items.sku`), and the change log.
struct Stocked {
    bits: Vec<RoaringBitmap>,
    /// Events applied so far; `log` holds the SKUs of the last `log.len()` of them.
    seq: u64,
    log: VecDeque<u32>,
}

/// The tier sets of one tier table, as the search needs them.
pub struct Sets {
    /// Disjoint: the SKUs whose best tier is exactly t.
    pub exact: [RoaringBitmap; TIERS],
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
    /// Cache hits, misses, and time spent building on a miss, for the log.
    pub hits: AtomicU64,
    pub misses: AtomicU64,
    pub miss_micros: AtomicU64,
}

#[derive(Default)]
struct Scratch {
    best: Vec<u8>,
    buf: Vec<StockEntry>,
}

thread_local! {
    static SCRATCH: RefCell<Scratch> = RefCell::new(Scratch::default());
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

impl Sets {
    fn new(exact: [RoaringBitmap; TIERS]) -> Sets {
        let mut s = Sets {
            exact,
            planes: None,
            upto: Default::default(),
        };
        s.planes();
        s
    }

    fn bytes(&self) -> usize {
        let b = |s: &Option<Arc<str>>| s.as_ref().map_or(0, |s| s.len());
        self.exact.iter().map(|e| e.serialized_size()).sum::<usize>()
            + self.planes.iter().flatten().map(b).sum::<usize>()
            + self.upto.iter().flatten().map(b).sum::<usize>()
    }

    fn planes(&mut self) -> Vec<(usize, Arc<str>)> {
        let exact = &self.exact;
        let planes = self.planes.get_or_insert_with(|| {
            std::array::from_fn(|j| {
                let mut p = RoaringBitmap::new();
                for t in (0..TIERS).filter(|&t| code(t) >> j & 1 == 1) {
                    p |= &exact[t];
                }
                encode(&p)
            })
        });
        (0..PLANES).filter_map(|j| planes[j].clone().map(|s| (j, s))).collect()
    }

    fn upto(&mut self, max: usize) -> Option<Arc<str>> {
        if let Some(s) = &self.upto[max] {
            return s.clone();
        }
        let mut u = RoaringBitmap::new();
        for t in 0..=max {
            u |= &self.exact[t];
        }
        let s = encode(&u);
        self.upto[max] = Some(s.clone());
        s
    }
}

impl Engine {
    pub fn new(ds: Arc<Dataset>, rates: Rates, tokens: HashSet<String>, budget: usize) -> Arc<Engine> {
        let mut lists: Vec<Vec<u32>> = vec![vec![]; ds.locations.len()];
        let mut buf = vec![];
        for sku in 0..ds.skus.len() {
            buf.clear();
            ds.stock.entries(sku, &mut buf);
            for e in buf.iter().filter(|e| e.qty >= 1) {
                lists[e.loc as usize].push(sku as u32);
            }
        }
        let bits = lists
            .into_iter()
            .map(|l| RoaringBitmap::from_sorted_iter(l).expect("sorted"))
            .collect();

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
                bits,
                seq: 0,
                log: VecDeque::new(),
            }),
            view: RwLock::new(Arc::new(view)),
            latest: Mutex::new((rates, tx)),
            cache: Mutex::new(Cache::default()),
            budget,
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
        for ev in events {
            self.ds.stock.set(ev.sku, ev.loc, ev.qty);
            if ev.qty >= 1 {
                st.bits[ev.loc].insert(ev.sku as u32);
            } else {
                st.bits[ev.loc].remove(ev.sku as u32);
            }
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
        let tiers = Arc::new(tiers);

        let slot = self.entry(&v, tiers);
        let mut e = slot.entry.lock().unwrap();
        let filter = q.max_tier.is_some() || q.methods.is_some();
        let keep = filter.then(|| e.sets.upto(q.max_tier.unwrap_or(MAX_TIER)));
        let planes = e.sets.planes();
        let present = std::array::from_fn(|t| !e.sets.exact[t].is_empty());
        let deep = (q.fastest && q.offset + q.limit > crate::search::WINDOW).then(|| {
            let exact = (0..TIERS).filter_map(|t| encode(&e.sets.exact[t]).map(|s| (t, s))).collect();
            (exact, e.sets.upto(MAX_TIER))
        });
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
        let sets = self.build(v, &tiers, &st);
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

    /// Moves the SKUs changed since the entry was current to their new sets. False when the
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
        let mut changed = [false; TIERS];
        SCRATCH.with_borrow_mut(|s| {
            for &sku in st.log.range(st.log.len() - behind..) {
                s.buf.clear();
                self.ds.stock.entries(sku as usize, &mut s.buf);
                let class = v.table.class_of[sku as usize] as usize;
                let new = s
                    .buf
                    .iter()
                    .filter(|x| x.qty >= 1)
                    .map(|x| e.tiers[x.loc as usize * nc + class])
                    .min()
                    .unwrap_or(NONE);
                let old = (0..TIERS).find(|&t| e.sets.exact[t].contains(sku)).map_or(NONE, |t| t as u8);
                if old == new {
                    continue;
                }
                if old != NONE {
                    e.sets.exact[old as usize].remove(sku);
                    changed[old as usize] = true;
                }
                if new != NONE {
                    e.sets.exact[new as usize].insert(sku);
                    changed[new as usize] = true;
                }
            }
        });
        e.seq = st.seq;
        drop(st);
        if changed.iter().any(|&c| c) {
            e.sets.planes = None;
            e.sets.upto = Default::default();
        }
        true
    }

    /// One pass over every location that reaches the zone: a SKU's tier is the best over
    /// its locations with stock (C-rust's scan, over the whole catalog).
    fn build(&self, v: &View, tiers: &[u8], st: &Stocked) -> Sets {
        let nc = v.table.classes();
        let class_of = &v.table.class_of;
        SCRATCH.with_borrow_mut(|s| {
            s.best.clear();
            s.best.resize(self.ds.skus.len(), NONE);
            for (l, bits) in st.bits.iter().enumerate() {
                let row = &tiers[l * nc..(l + 1) * nc];
                if row.iter().all(|&t| t == NONE) {
                    continue;
                }
                for sku in bits {
                    let b = &mut s.best[sku as usize];
                    *b = (*b).min(row[class_of[sku as usize] as usize]);
                }
            }
            let mut lists: [Vec<u32>; TIERS] = Default::default();
            for (sku, &b) in s.best.iter().enumerate() {
                if b != NONE {
                    lists[b as usize].push(sku as u32);
                }
            }
            Sets::new(lists.map(|l| RoaringBitmap::from_sorted_iter(l).expect("sorted")))
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every tier gets a code from 2 to 12 that fits the planes, and the planes give it back.
    #[test]
    fn planes_encode_every_tier() {
        let exact: [RoaringBitmap; TIERS] = std::array::from_fn(|t| RoaringBitmap::from_iter([t as u32, 100 + t as u32]));
        let mut sets = Sets::new(exact);
        let planes = sets.planes();
        let decode = |s: &str| RoaringBitmap::deserialize_from(&B64.decode(s).unwrap()[..]).unwrap();
        let planes: Vec<(usize, RoaringBitmap)> = planes.iter().map(|(j, s)| (*j, decode(s))).collect();
        for t in 0..TIERS {
            let c = code(t);
            assert!((2..1 << PLANES).contains(&c));
            let got: usize = planes.iter().filter(|(_, p)| p.contains(t as u32)).map(|(j, _)| 1 << j).sum();
            assert_eq!(got, c, "tier {t}");
        }
        let upto = decode(&sets.upto(3).unwrap());
        assert_eq!(upto.len(), 8);
    }
}
