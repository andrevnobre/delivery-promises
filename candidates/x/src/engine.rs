//! Reference X (Phase 7, docs/geo-protocol.md section 6): C-rust's bitmap sidecar, frozen
//! in Phase 5, plus drawn areas tested exactly on every query. Areas are found through a
//! plain grid of bounding boxes; no H3. Not tuned: it puts a number on what an index buys.

use std::cell::RefCell;
use std::collections::HashMap;
use std::path::Path;
use std::sync::mpsc;
use std::sync::{Arc, Mutex, RwLock};

use promise::calendar::{MAX_TIER, tier};
use promise::listing::Item;
use promise::{Dataset, Event, ListingResult, NUM_METHODS, Point, Polygon, Query, Rates, RequestError, StockEntry, Table};
use roaring::RoaringBitmap;

/// Everything that depends on the rate tables, swapped whole.
pub struct View {
    pub table: Table,
    class_at_pos: Vec<u8>,
}

pub struct Engine {
    pub ds: Arc<Dataset>,
    pos_of: Vec<u32>,
    sku_at: Vec<u32>,
    cat_start: Vec<u32>,
    /// Location → positions with stock >= 1. Queries read-lock it for their whole scan and
    /// stock events write-lock it, so the bitmaps and the per-SKU quantities (ds.stock,
    /// used for the page's items) never disagree within a query.
    bits: RwLock<Vec<RoaringBitmap>>,
    view: RwLock<Arc<View>>,
    /// The latest accepted rates (maybe not built yet) and the builder's queue.
    latest: Mutex<(Arc<Rates>, mpsc::Sender<Arc<Rates>>)>,
    /// The drawn areas as they stand, and the grid over their bounding boxes.
    shapes: RwLock<Shapes>,
}

/// Grid cells of 0.05° (about 5.5 km): an area sits in every cell its bounding box touches.
const CELL: i64 = 50_000;

struct Shapes {
    polys: Vec<Polygon>,
    grid: HashMap<(i64, i64), Vec<u32>>,
}

fn cells(p: &Polygon) -> impl Iterator<Item = (i64, i64)> {
    let b = p.bbox;
    let (la, lb) = (b.0.div_euclid(CELL), b.1.div_euclid(CELL));
    let (na, nb) = (b.2.div_euclid(CELL), b.3.div_euclid(CELL));
    (la..=lb).flat_map(move |y| (na..=nb).map(move |x| (y, x)))
}

impl Shapes {
    fn new(polys: Vec<Polygon>) -> Shapes {
        let mut s = Shapes { polys, grid: HashMap::new() };
        for a in 0..s.polys.len() {
            for c in cells(&s.polys[a]) {
                s.grid.entry(c).or_default().push(a as u32);
            }
        }
        s
    }

    fn replace(&mut self, a: u32, p: Polygon) {
        for c in cells(&self.polys[a as usize]) {
            if let Some(v) = self.grid.get_mut(&c) {
                v.retain(|&x| x != a);
            }
        }
        for c in cells(&p) {
            self.grid.entry(c).or_default().push(a);
        }
        self.polys[a as usize] = p;
    }

    /// Areas that hold the point, sorted, and how many exact tests it took.
    fn holding(&self, p: Point) -> (Vec<u32>, usize) {
        let Some(list) = self.grid.get(&(p.lat.div_euclid(CELL), p.lng.div_euclid(CELL))) else {
            return (vec![], 0);
        };
        let mut tests = 0;
        let mut out: Vec<u32> = list
            .iter()
            .copied()
            .filter(|&a| {
                let poly = &self.polys[a as usize];
                if !poly.in_bbox(p) {
                    return false;
                }
                tests += 1;
                poly.contains(p)
            })
            .collect();
        out.sort_unstable();
        (out, tests)
    }
}

const NONE: u8 = 255;
const DROPPED: u8 = 254;

#[derive(Default)]
struct Scratch {
    tiers: Vec<u8>,
    reach: Vec<bool>,
    best: Vec<u8>,
    buf: Vec<StockEntry>,
}

thread_local! {
    static SCRATCH: RefCell<Scratch> = RefCell::new(Scratch::default());
}

fn build_view(ds: &Arc<Dataset>, sku_at: &[u32], rates: Arc<Rates>) -> View {
    let table = Table::new(ds.clone(), rates);
    let class_at_pos = sku_at.iter().map(|&sku| table.class_of[sku as usize]).collect();
    View { table, class_at_pos }
}

fn rank(b: u8) -> usize {
    if b == NONE { MAX_TIER + 1 } else { b as usize }
}

impl Engine {
    pub fn new(ds: Arc<Dataset>, rates: Rates) -> Arc<Engine> {
        let n = ds.skus.len();
        let mut pos_of = vec![0u32; n];
        let mut sku_at = Vec::with_capacity(n);
        let mut cat_start = Vec::with_capacity(ds.categories.len() + 1);
        for members in &ds.cat_members {
            cat_start.push(sku_at.len() as u32);
            for &sku in members {
                pos_of[sku as usize] = sku_at.len() as u32;
                sku_at.push(sku);
            }
        }
        cat_start.push(sku_at.len() as u32);

        // Positions in increasing order, so each location's list is sorted.
        let mut lists: Vec<Vec<u32>> = vec![vec![]; ds.locations.len()];
        let mut buf = vec![];
        for (pos, &sku) in sku_at.iter().enumerate() {
            buf.clear();
            ds.stock.entries(sku as usize, &mut buf);
            for e in buf.iter().filter(|e| e.qty >= 1) {
                lists[e.loc as usize].push(pos as u32);
            }
        }
        let bits = lists
            .into_iter()
            .map(|l| RoaringBitmap::from_sorted_iter(l).expect("sorted"))
            .collect();

        let shapes = RwLock::new(Shapes::new(ds.drawn.initial.clone()));
        let rates = Arc::new(rates);
        let view = build_view(&ds, &sku_at, rates.clone());
        let (tx, rx) = mpsc::channel::<Arc<Rates>>();
        let e = Arc::new(Engine {
            ds,
            pos_of,
            sku_at,
            cat_start,
            bits: RwLock::new(bits),
            view: RwLock::new(Arc::new(view)),
            latest: Mutex::new((rates, tx)),
            shapes,
        });

        // The builder: rate table changes, in the order they were accepted.
        let weak = Arc::downgrade(&e);
        std::thread::spawn(move || {
            for rates in rx {
                let Some(e) = weak.upgrade() else { return };
                let t0 = std::time::Instant::now();
                let v = Arc::new(build_view(&e.ds, &e.sku_at, rates));
                *e.view.write().unwrap() = v;
                eprintln!("rate tables swapped in {:.0?}", t0.elapsed());
            }
        });
        e
    }

    pub fn view(&self) -> Arc<View> {
        self.view.read().unwrap().clone()
    }

    pub fn apply_events(&self, events: &[Event]) {
        let mut bits = self.bits.write().unwrap();
        for ev in events {
            self.ds.stock.set(ev.sku, ev.loc, ev.qty);
            let pos = self.pos_of[ev.sku];
            if ev.qty >= 1 {
                bits[ev.loc].insert(pos);
            } else {
                bits[ev.loc].remove(pos);
            }
        }
    }

    /// An /area-events batch, already validated as a whole.
    pub fn apply_area_events(&self, events: Vec<(u32, Polygon)>) {
        let mut s = self.shapes.write().unwrap();
        for (a, p) in events {
            s.replace(a, p);
        }
    }

    /// Reads and validates the new tables now (an error is a 400), then queues the build.
    pub fn replace_service(&self, service: &str, path: &Path) -> Result<(), RequestError> {
        let mut latest = self.latest.lock().unwrap();
        let rates = Arc::new(self.ds.replace_service(&latest.0, service, path)?);
        latest.0 = rates.clone();
        latest.1.send(rates).map_err(|_| RequestError("bad_request"))?;
        Ok(())
    }

    /// A /listing query, exactly like promise::Table::listing_at; also the number of exact
    /// shape tests it made.
    pub fn listing(&self, q: &Query) -> Result<(ListingResult, Arc<View>, usize), RequestError> {
        let v = self.view();
        let t = &v.table;
        let c = *self.ds.cat_index.get(&q.category).ok_or(RequestError("unknown_category"))?;
        let (_, zone) = t.resolve(&q.postal_code)?;
        let mut sl = t.slice(zone, &q.now);
        let mut tests = 0;
        if let Some(p) = q.point {
            let (held, n) = self.shapes.read().unwrap().holding(p);
            tests = n;
            if !held.is_empty() {
                t.add_drawn(&mut sl, &q.now, |a| held.binary_search(&a).is_ok());
            }
        }
        let (n_loc, nc) = (self.ds.locations.len(), t.classes());

        SCRATCH.with_borrow_mut(|s| {
            s.tiers.clear();
            s.tiers.resize(n_loc * nc, NONE);
            s.reach.clear();
            s.reach.resize(n_loc, false);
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
                    s.tiers[l * nc + k] = best;
                    s.reach[l] |= best != NONE;
                }
            }

            let (lo, hi) = (self.cat_start[c], self.cat_start[c + 1]);
            s.best.clear();
            s.best.resize((hi - lo) as usize, NONE);
            let cls = &v.class_at_pos;
            let mut r = ListingResult::default();
            let page: Vec<u32>;
            {
                let bits = self.bits.read().unwrap();
                for l in (0..n_loc).filter(|&l| s.reach[l]) {
                    let row = &s.tiers[l * nc..(l + 1) * nc];
                    for p in bits[l].range(lo..hi) {
                        let b = &mut s.best[(p - lo) as usize];
                        *b = (*b).min(row[cls[p as usize] as usize]);
                    }
                }

                // Count, filter, sort and slice.
                let filter = q.max_tier.is_some() || q.methods.is_some();
                let mut per_rank = [0usize; MAX_TIER + 2];
                let mut kept = 0;
                for b in s.best.iter_mut() {
                    if *b != NONE {
                        r.tier_counts[*b as usize] += 1;
                    }
                    if filter && (*b == NONE || q.max_tier.is_some_and(|m| *b as usize > m)) {
                        *b = DROPPED;
                        continue;
                    }
                    per_rank[rank(*b)] += 1;
                    kept += 1;
                }
                r.total = kept;
                let from = q.offset.min(kept);
                let to = (from + q.limit).min(kept);
                let mut out = vec![0u32; to - from];
                if !q.fastest {
                    let kept_positions = s.best.iter().enumerate().filter(|(_, b)| **b != DROPPED);
                    for (k, (i, _)) in kept_positions.skip(from).take(to - from).enumerate() {
                        out[k] = self.sku_at[lo as usize + i];
                    }
                } else {
                    let mut next = [0usize; MAX_TIER + 2];
                    for k in 1..next.len() {
                        next[k] = next[k - 1] + per_rank[k - 1];
                    }
                    for (i, &b) in s.best.iter().enumerate() {
                        if b == DROPPED {
                            continue;
                        }
                        let k = rank(b);
                        if (from..to).contains(&next[k]) {
                            out[next[k] - from] = self.sku_at[lo as usize + i];
                        }
                        next[k] += 1;
                    }
                }
                page = out;

                // Items under the same read lock, so they agree with the scan.
                r.page = page
                    .iter()
                    .map(|&sku| -> Item {
                        s.buf.clear();
                        self.ds.stock.entries(sku as usize, &mut s.buf);
                        sl.item(t, sku as usize, &s.buf, q.methods.as_ref())
                    })
                    .collect();
            }
            Ok((r, v.clone(), tests))
        })
    }
}
