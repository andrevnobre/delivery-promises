//! The promise table (docs/promise-table.md): zones with their rate views (R), weight
//! classes, a cache of the date chain (D), and E built per query for one zone.

use std::collections::HashMap;
use std::sync::{Arc, RwLock};

use chrono::{DateTime, FixedOffset};

use crate::calendar::{Day, tier};
use crate::dataset::{Dataset, NUM_METHODS, Rates};
use crate::stock::StockEntry;
use crate::zones::{Zones, build_zones};

/// One way to deliver, as the section 7 comparison tuple. Locations and services are
/// indexes into id-sorted lists, so comparing indexes compares ids.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Choice {
    pub date: Day,
    pub price: i32,
    pub priority: i32,
    pub loc: u16,
    pub svc: u16,
}

pub struct Table {
    pub ds: Arc<Dataset>,
    pub rates: Arc<Rates>,
    pub zones: Zones,
    edges: Vec<Vec<i32>>,
    /// SKU → weight class.
    pub class_of: Vec<u8>,
    /// Class → per service, the weights it stands for: (lo, hi].
    class_lo: Vec<Vec<i64>>,
    class_hi: Vec<Vec<i64>>,
    /// Per (location, service): for each start day seen, the arrival by transit days.
    /// One lock per pair, so readers on different pairs never share a cache line.
    arrivals: Vec<RwLock<Vec<ArrivalRun>>>,
    max_transit: Vec<i16>,
}

/// A start day and its arrival by transit days.
type ArrivalRun = (Day, Box<[Day]>);

const INF: i64 = 1 << 62;

impl Table {
    pub fn new(ds: Arc<Dataset>, rates: impl Into<Arc<Rates>>) -> Table {
        let rates: Arc<Rates> = rates.into();
        let zones = build_zones(&ds, &rates);
        let n_svc = ds.services.len();
        assert!(n_svc <= 16, "at most 16 services");
        let mut edges: Vec<Vec<i32>> = vec![vec![]; n_svc];
        for i in 0..rates.len() {
            edges[rates.service[i] as usize].extend([rates.wmin[i], rates.wmax[i]]);
        }
        for d in &ds.drawn.tables {
            for r in &d.rows {
                edges[d.svc as usize].extend([r.wmin, r.wmax]);
            }
        }
        for e in &mut edges {
            e.sort_unstable();
            e.dedup();
        }
        let mut t = Table {
            ds,
            rates,
            zones,
            edges,
            class_of: vec![],
            class_lo: vec![],
            class_hi: vec![],
            arrivals: vec![],
            max_transit: vec![],
        };
        let n_svc = t.ds.services.len();
        t.arrivals = (0..t.ds.locations.len() * n_svc).map(|_| RwLock::new(vec![])).collect();
        t.max_transit = vec![0; n_svc];
        for i in 0..t.rates.len() {
            let s = t.rates.service[i] as usize;
            t.max_transit[s] = t.max_transit[s].max(t.rates.transit[i]);
        }
        for d in &t.ds.drawn.tables {
            for r in &d.rows {
                t.max_transit[d.svc as usize] = t.max_transit[d.svc as usize].max(r.transit);
            }
        }
        t.classify();
        t
    }

    /// Per SKU and service, the position p of the billable weight among the band edges
    /// (edges[p-1] < weight <= edges[p]); the tuple over services is the weight class.
    fn classify(&mut self) {
        let ds = &self.ds;
        let n = ds.skus.len();
        let mut ids: HashMap<[u8; 16], u8> = HashMap::new();
        let mut class_of = Vec::with_capacity(n);
        for i in 0..n {
            let mut key = [0u8; 16];
            for (s, svc) in ds.services.iter().enumerate() {
                let w = ds.skus.billable_weight(i, svc);
                key[s] = self.edges[s].partition_point(|&e| (e as i64) < w) as u8;
            }
            let next = ids.len();
            let c = *ids.entry(key).or_insert_with(|| {
                assert!(next < 255, "more than 255 weight classes");
                let (mut lo, mut hi) = (vec![], vec![]);
                for (s, &p) in key.iter().enumerate().take(ds.services.len()) {
                    let p = p as usize;
                    lo.push(if p > 0 { self.edges[s][p - 1] as i64 } else { -INF });
                    hi.push(if p < self.edges[s].len() { self.edges[s][p] as i64 } else { INF });
                }
                self.class_lo.push(lo);
                self.class_hi.push(hi);
                next as u8
            });
            class_of.push(c);
        }
        self.class_of = class_of;
    }

    pub fn classes(&self) -> usize {
        self.class_lo.len()
    }

    fn arrival(&self, loc: usize, svc: usize, start: Day, transit: i16) -> Day {
        let cell = &self.arrivals[loc * self.ds.services.len() + svc];
        if let Some((_, days)) = cell.read().unwrap().iter().find(|(s, _)| *s == start) {
            return days[transit as usize];
        }
        let ds = &self.ds;
        let (l, s) = (&ds.locations[loc], &ds.services[svc]);
        let days: Box<[Day]> = (0..=self.max_transit[svc]).map(|k| ds.arrival(start, l, s, k as u32)).collect();
        let d = days[transit as usize];
        let mut w = cell.write().unwrap();
        if !w.iter().any(|(s, _)| *s == start) {
            w.push((start, days));
        }
        d
    }

    /// E for one query: per (location, class, method), the best choice at the zone and now.
    pub fn slice(&self, zone: usize, now: &DateTime<FixedOffset>) -> Slice {
        let (ds, z) = (&self.ds, &self.zones);
        let dest = z.leaf[zone] as usize;
        let nc = self.classes();
        let mut sl = Slice {
            zone,
            dest,
            today: ds.today(now, dest),
            n_class: nc,
            best: vec![None; ds.locations.len() * nc * NUM_METHODS],
        };
        let mut starts: Vec<Option<Day>> = vec![None; ds.locations.len()];
        for v in z.views(zone) {
            let (loc, svc) = (z.view_loc[v] as usize, z.view_svc[v] as usize);
            let l = &ds.locations[loc];
            let start = *starts[loc].get_or_insert_with(|| ds.start_day(l, now));
            let s = &ds.services[svc];
            let bands = z.view_bands(v);
            for c in 0..nc {
                let (lo, hi) = (self.class_lo[c][svc], self.class_hi[c][svc]);
                // Rows never overlap: at most one band holds the class.
                let Some(&row) = bands.iter().find(|&&row| {
                    let row = row as usize;
                    self.rates.wmin[row] as i64 <= lo && hi <= self.rates.wmax[row] as i64
                }) else {
                    continue;
                };
                let row = row as usize;
                let arrival = self.arrival(loc, svc, start, self.rates.transit[row]);
                let o = Choice {
                    date: ds.at_destination(arrival, s, dest),
                    price: self.rates.price[row],
                    priority: l.priority,
                    loc: loc as u16,
                    svc: svc as u16,
                };
                let k = (loc * nc + c) * NUM_METHODS + s.method;
                if sl.best[k].is_none_or(|b| o < b) {
                    sl.best[k] = Some(o);
                }
            }
        }
        sl
    }
}

impl Table {
    /// Phase 7: adds the drawn options at a point to a slice. `holds(area)` says whether the
    /// area (by index into `ds.drawn`) contains the point, with the areas as they stand now:
    /// how that's found (a scan, a grid, cells) is the caller's design. Per drawn table and
    /// weight class, the first row in the table's order (transit, price, area id) whose area
    /// holds the point and whose band holds the class is the table's option (geo protocol,
    /// section 3); then it competes like any postal option.
    pub fn add_drawn(&self, sl: &mut Slice, now: &DateTime<FixedOffset>, holds: impl Fn(u32) -> bool) {
        let ds = &self.ds;
        let nc = self.classes();
        for d in &ds.drawn.tables {
            let rows: Vec<&crate::geo::DrawnRow> = d.rows.iter().filter(|r| holds(r.area)).collect();
            if rows.is_empty() {
                continue;
            }
            let (loc, svc) = (d.loc as usize, d.svc as usize);
            let (l, s) = (&ds.locations[loc], &ds.services[svc]);
            let start = ds.start_day(l, now);
            for c in 0..nc {
                let (lo, hi) = (self.class_lo[c][svc], self.class_hi[c][svc]);
                let Some(r) = rows.iter().find(|r| r.wmin as i64 <= lo && hi <= r.wmax as i64) else {
                    continue;
                };
                let arrival = self.arrival(loc, svc, start, r.transit);
                let o = Choice {
                    date: ds.at_destination(arrival, s, sl.dest),
                    price: r.price,
                    priority: l.priority,
                    loc: loc as u16,
                    svc: svc as u16,
                };
                let k = (loc * nc + c) * NUM_METHODS + s.method;
                if sl.best[k].is_none_or(|b| o < b) {
                    sl.best[k] = Some(o);
                }
            }
        }
    }
}

pub struct Slice {
    pub zone: usize,
    /// Leaf area of the destination.
    pub dest: usize,
    /// Today at the destination.
    pub today: Day,
    n_class: usize,
    best: Vec<Option<Choice>>,
}

impl Slice {
    pub fn at(&self, loc: usize, class: usize, method: usize) -> Option<Choice> {
        self.best[(loc * self.n_class + class) * NUM_METHODS + method]
    }

    /// Per method, the best choice over the SKU's locations with stock >= 1.
    pub fn promise(&self, class: usize, stock: &[StockEntry]) -> [Option<Choice>; NUM_METHODS] {
        let mut out = [None; NUM_METHODS];
        for e in stock.iter().filter(|e| e.qty >= 1) {
            let base = (e.loc as usize * self.n_class + class) * NUM_METHODS;
            for (m, slot) in out.iter_mut().enumerate() {
                if let Some(o) = self.best[base + m]
                    && slot.is_none_or(|b| o < b)
                {
                    *slot = Some(o);
                }
            }
        }
        out
    }

    /// The best tier over the shown methods, None if none delivers.
    pub fn best_tier(&self, class: usize, stock: &[StockEntry], methods: Option<&[bool; NUM_METHODS]>) -> Option<usize> {
        let mut best: Option<usize> = None;
        for e in stock.iter().filter(|e| e.qty >= 1) {
            let base = (e.loc as usize * self.n_class + class) * NUM_METHODS;
            for m in 0..NUM_METHODS {
                if methods.is_some_and(|w| !w[m]) {
                    continue;
                }
                if let Some(o) = self.best[base + m] {
                    let t = tier(self.today, o.date);
                    if best.is_none_or(|b| t < b) {
                        best = Some(t);
                    }
                }
            }
        }
        best
    }
}
