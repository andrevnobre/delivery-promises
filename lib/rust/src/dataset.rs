//! Reading a generated dataset (docs/dataset-format.md, format 2).

use std::collections::{HashMap, HashSet};
use std::fs::File;
use std::path::{Path, PathBuf};

use arrow_array::{Array, Date32Array, Int64Array, ListArray, RecordBatch, StringArray};
use chrono_tz::Tz;
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;

use crate::Error;
use crate::calendar::{Day, WEEKDAY_NAMES};
use crate::geo::{Drawn, DrawnRow, DrawnTable, Polygon};
use crate::postal::Intervals;
use crate::stock::Stock;

pub const SAME_DAY: usize = 0;
pub const EXPRESS: usize = 1;
pub const STANDARD: usize = 2;
pub const NUM_METHODS: usize = 3;
pub const METHOD_NAMES: [&str; NUM_METHODS] = ["same_day", "express", "standard"];

pub fn method_index(name: &str) -> Option<usize> {
    METHOD_NAMES.iter().position(|m| *m == name)
}

macro_rules! fail {
    ($($t:tt)*) => { return Err(format!($($t)*).into()) };
}

#[derive(Debug, Clone)]
pub struct Location {
    pub id: String,
    pub kind: String,
    pub area: usize,
    pub weekdays: [bool; 7],
    pub cutoff_secs: u32,
    pub handling: u32,
    pub priority: i32,
    pub tz: Tz,
}

#[derive(Debug, Clone)]
pub struct Service {
    pub id: String,
    pub carrier: String,
    pub method: usize,
    pub weekdays: [bool; 7],
    pub cubic_divisor: i64,
    pub restricted: Vec<(i64, i64)>,
}

/// Rate rows as columns; services and origins are indexes.
#[derive(Debug, Clone, Default)]
pub struct Rates {
    pub service: Vec<u16>,
    pub origin: Vec<u16>,
    pub start: Vec<i64>,
    pub end: Vec<i64>,
    pub wmin: Vec<i32>,
    pub wmax: Vec<i32>,
    pub price: Vec<i32>,
    pub transit: Vec<i16>,
}

impl Rates {
    pub fn len(&self) -> usize {
        self.start.len()
    }

    pub fn is_empty(&self) -> bool {
        self.start.is_empty()
    }

    pub(crate) fn push_from(&mut self, from: &Rates, i: usize) {
        self.service.push(from.service[i]);
        self.origin.push(from.origin[i]);
        self.start.push(from.start[i]);
        self.end.push(from.end[i]);
        self.wmin.push(from.wmin[i]);
        self.wmax.push(from.wmax[i]);
        self.price.push(from.price[i]);
        self.transit.push(from.transit[i]);
    }
}

#[derive(Debug, Default)]
pub struct Areas {
    pub id: Vec<String>,
    pub index: HashMap<String, usize>,
    pub parent: Vec<Option<usize>>,
    /// Inherited time zone; None only above the leaves.
    pub tz: Vec<Option<Tz>>,
    pub tz_name: Vec<String>,
    /// Postal key → leaf area.
    pub leaves: Intervals,
    holidays: Vec<DaySet>,
    national: DaySet,
    /// Leaf → area class: same time zone and holidays.
    pub class: Vec<u32>,
    pub classes: usize,
}

impl Areas {
    pub fn holiday_at(&self, d: Day, leaf: usize) -> bool {
        self.holidays[leaf].has(d)
    }

    pub fn national(&self, d: Day) -> bool {
        self.national.has(d)
    }
}

/// A bitset of days from `lo`: holidays are looked up for every option of every query,
/// and a hash lookup was a large part of building a slice.
#[derive(Debug, Default, Clone)]
struct DaySet {
    lo: Day,
    bits: Vec<u64>,
}

impl DaySet {
    fn new<'a>(days: impl IntoIterator<Item = &'a Day>) -> Self {
        let days: Vec<Day> = days.into_iter().copied().collect();
        let (Some(&lo), Some(&hi)) = (days.iter().min(), days.iter().max()) else {
            return Self::default();
        };
        let mut bits = vec![0u64; ((hi - lo) / 64 + 1) as usize];
        for d in days {
            bits[((d - lo) / 64) as usize] |= 1 << ((d - lo) % 64);
        }
        Self { lo, bits }
    }

    fn has(&self, d: Day) -> bool {
        let i = d - self.lo;
        i >= 0 && ((i / 64) as usize) < self.bits.len() && self.bits[(i / 64) as usize] & (1 << (i % 64)) != 0
    }
}

/// Many short strings in one buffer, sorted, found by binary search.
#[derive(Debug, Default)]
pub struct StringTable {
    buf: Vec<u8>,
    offs: Vec<u32>,
}

impl StringTable {
    pub fn len(&self) -> usize {
        self.offs.len().saturating_sub(1)
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    pub fn get(&self, i: usize) -> &str {
        // Only valid UTF-8 is ever pushed.
        std::str::from_utf8(&self.buf[self.offs[i] as usize..self.offs[i + 1] as usize]).unwrap()
    }

    pub fn find(&self, s: &str) -> Option<usize> {
        let n = self.len();
        let (mut lo, mut hi) = (0, n);
        while lo < hi {
            let mid = (lo + hi) / 2;
            if self.get(mid) < s {
                lo = mid + 1;
            } else {
                hi = mid;
            }
        }
        (lo < n && self.get(lo) == s).then_some(lo)
    }

    fn push(&mut self, s: &str) {
        if self.offs.is_empty() {
            self.offs.push(0);
        }
        self.buf.extend_from_slice(s.as_bytes());
        self.offs.push(self.buf.len() as u32);
    }
}

#[derive(Debug, Default)]
pub struct Skus {
    pub ids: StringTable,
    pub weight: Vec<i32>,
    pub length: Vec<i32>,
    pub width: Vec<i32>,
    pub height: Vec<i32>,
    pub category: Vec<u32>,
}

impl Skus {
    pub fn len(&self) -> usize {
        self.ids.len()
    }

    pub fn is_empty(&self) -> bool {
        self.ids.is_empty()
    }

    /// Billable weight with a service's cubic divisor (domain section 4).
    pub fn billable_weight(&self, i: usize, svc: &Service) -> i64 {
        let volume = self.length[i] as i64 * self.width[i] as i64 * self.height[i] as i64 * 1000;
        let cubic = (volume + svc.cubic_divisor - 1) / svc.cubic_divisor;
        (self.weight[i] as i64).max(cubic)
    }
}

pub struct Dataset {
    pub dir: PathBuf,
    pub areas: Areas,
    /// Sorted by id, so comparing indexes compares ids.
    pub locations: Vec<Location>,
    pub loc_index: HashMap<String, usize>,
    pub services: Vec<Service>,
    pub svc_index: HashMap<String, usize>,
    pub skus: Skus,
    pub categories: Vec<String>,
    pub cat_index: HashMap<String, usize>,
    /// Per category: SKU indexes, relevance descending.
    pub cat_members: Vec<Vec<u32>>,
    pub stock: Stock,
    /// Phase 7: drawn areas and tables (empty unless loaded with `load_geo`).
    pub drawn: Drawn,
}

// -- reading --------------------------------------------------------------------------

fn batches(path: &Path, columns: &[&str]) -> Result<Vec<RecordBatch>, Error> {
    let mut out = Vec::new();
    each_batch(path, columns, |b| {
        out.push(b.clone());
        Ok(())
    })?;
    Ok(out)
}

/// Streams batches one at a time, for the big files.
fn each_batch(path: &Path, columns: &[&str], mut f: impl FnMut(&RecordBatch) -> Result<(), Error>) -> Result<(), Error> {
    let name = path.file_name().unwrap_or_default().to_string_lossy().to_string();
    let file = File::open(path).map_err(|e| format!("{name}: {e}"))?;
    let builder = ParquetRecordBatchReaderBuilder::try_new(file).map_err(|e| format!("{name}: {e}"))?;
    let mask = parquet::arrow::ProjectionMask::columns(builder.parquet_schema(), columns.iter().copied());
    let reader = builder
        .with_projection(mask)
        .with_batch_size(64 * 1024)
        .build()
        .map_err(|e| format!("{name}: {e}"))?;
    for b in reader {
        f(&b.map_err(|e| format!("{name}: {e}"))?)?;
    }
    Ok(())
}

fn col<'a, T: 'static>(b: &'a RecordBatch, name: &str) -> Result<&'a T, Error> {
    let c = b.column_by_name(name).ok_or_else(|| format!("no column {name}"))?;
    c.as_any()
        .downcast_ref::<T>()
        .ok_or_else(|| format!("column {name}: unexpected type {}", c.data_type()).into())
}

fn strs<'a>(b: &'a RecordBatch, name: &str) -> Result<&'a StringArray, Error> {
    col::<StringArray>(b, name)
}

fn ints<'a>(b: &'a RecordBatch, name: &str) -> Result<&'a Int64Array, Error> {
    col::<Int64Array>(b, name)
}

fn weekdays(list: &ListArray, i: usize) -> Result<[bool; 7], Error> {
    let v = list.value(i);
    let names = v.as_any().downcast_ref::<StringArray>().ok_or("working_weekdays: not strings")?;
    let mut w = [false; 7];
    for n in names.iter().flatten() {
        match WEEKDAY_NAMES.iter().position(|x| *x == n) {
            Some(k) => w[k] = true,
            None => fail!("unknown weekday {n}"),
        }
    }
    Ok(w)
}

impl Dataset {
    /// Reads a dataset directory; the rate rows come back separately, as they're replaceable.
    pub fn load(dir: impl AsRef<Path>) -> Result<(Dataset, Rates), Error> {
        Self::load_with(dir, false)
    }

    /// `load` plus Phase 7's geo_* files: dark stores join the locations, drawn services the
    /// services, their stock the stock, and `drawn` holds the areas and drawn tables. A
    /// dataset without them (the postal golden cases) loads as with `load`.
    pub fn load_geo(dir: impl AsRef<Path>) -> Result<(Dataset, Rates), Error> {
        let geo = dir.as_ref().join("geo_areas.parquet").exists();
        Self::load_with(dir, geo)
    }

    fn load_with(dir: impl AsRef<Path>, geo: bool) -> Result<(Dataset, Rates), Error> {
        let dir = dir.as_ref().to_path_buf();
        let manifest: serde_json::Value = serde_json::from_slice(&std::fs::read(dir.join("manifest.json"))?)?;
        if manifest["format"] != 2 || manifest["country"] != "BR" {
            fail!(
                "unsupported dataset: format {}, country {}",
                manifest["format"],
                manifest["country"]
            );
        }
        let mut ds = Dataset {
            dir,
            areas: Areas::default(),
            locations: vec![],
            loc_index: HashMap::new(),
            services: vec![],
            svc_index: HashMap::new(),
            skus: Skus::default(),
            categories: vec![],
            cat_index: HashMap::new(),
            cat_members: vec![],
            stock: Stock::default(),
            drawn: Drawn::default(),
        };
        let (locs, svcs): (&[&str], &[&str]) = if geo {
            (&["locations.parquet", "geo_locations.parquet"], &["services.parquet", "geo_services.parquet"])
        } else {
            (&["locations.parquet"], &["services.parquet"])
        };
        ds.load_areas()?;
        ds.load_locations(locs)?;
        ds.load_services(svcs)?;
        let rates = ds.read_rates(&ds.dir.join("rate_rows.parquet"), |_, _| Ok(true))?;
        ds.load_skus()?;
        ds.load_stock(if geo { &["stock.parquet", "geo_stock.parquet"] } else { &["stock.parquet"] })?;
        if geo {
            ds.load_drawn()?;
        }
        Ok((ds, rates))
    }

    /// The search query tokens (`search_queries.parquet` ids), not what they match.
    pub fn search_tokens(&self) -> Result<HashSet<String>, Error> {
        let mut out = HashSet::new();
        for b in batches(&self.path("search_queries.parquet"), &["id"])? {
            let id = strs(&b, "id")?;
            out.extend((0..b.num_rows()).map(|i| id.value(i).to_string()));
        }
        Ok(out)
    }

    fn path(&self, name: &str) -> PathBuf {
        self.dir.join(name)
    }

    fn load_areas(&mut self) -> Result<(), Error> {
        let a = &mut self.areas;
        let mut own_tz: Vec<Option<String>> = vec![];
        let mut parents: Vec<Option<String>> = vec![];
        for b in batches(&self.dir.join("areas.parquet"), &["id", "parent", "time_zone"])? {
            let (id, parent, tz) = (strs(&b, "id")?, strs(&b, "parent")?, strs(&b, "time_zone")?);
            for i in 0..b.num_rows() {
                a.index.insert(id.value(i).to_string(), a.id.len());
                a.id.push(id.value(i).to_string());
                parents.push((!parent.is_null(i)).then(|| parent.value(i).to_string()));
                own_tz.push((!tz.is_null(i)).then(|| tz.value(i).to_string()));
            }
        }
        let n = a.id.len();
        for (i, p) in parents.iter().enumerate() {
            a.parent.push(match p {
                None => None,
                Some(p) => match a.index.get(p) {
                    Some(&k) => Some(k),
                    None => fail!("area {}: unknown parent {p}", a.id[i]),
                },
            });
        }
        let ancestors = |i: usize| {
            let mut chain = vec![i];
            let mut j = i;
            while let Some(p) = a.parent[j] {
                if chain.len() > n {
                    break; // a cycle; caught by the checks on ranges below as no time zone
                }
                chain.push(p);
                j = p;
            }
            chain
        };
        let chains: Vec<Vec<usize>> = (0..n).map(ancestors).collect();
        for chain in &chains {
            let name = chain.iter().find_map(|&j| own_tz[j].clone()).unwrap_or_default();
            a.tz.push(if name.is_empty() {
                None
            } else {
                Some(name.parse::<Tz>().map_err(|e| format!("time zone {name}: {e}"))?)
            });
            a.tz_name.push(name);
        }

        let mut ranges: Vec<(i64, i64, usize)> = vec![];
        for b in batches(&self.dir.join("area_ranges.parquet"), &["area", "key_start", "key_end"])? {
            let (area, s, e) = (strs(&b, "area")?, ints(&b, "key_start")?, ints(&b, "key_end")?);
            for i in 0..b.num_rows() {
                let Some(&leaf) = a.index.get(area.value(i)) else {
                    fail!("postal range on unknown area {}", area.value(i))
                };
                if a.tz[leaf].is_none() {
                    fail!("area {} has no time zone", area.value(i));
                }
                ranges.push((s.value(i), e.value(i), leaf));
            }
        }
        ranges.sort();
        for (k, &(s, e, leaf)) in ranges.iter().enumerate() {
            if k > 0 && s <= ranges[k - 1].1 {
                fail!("postal ranges overlap at {s}");
            }
            a.leaves.push(s, e, leaf as u32);
        }

        let mut own: Vec<Vec<Day>> = vec![vec![]; n];
        for b in batches(&self.dir.join("holidays.parquet"), &["date", "area"])? {
            let (date, area) = (col::<Date32Array>(&b, "date")?, strs(&b, "area")?);
            for i in 0..b.num_rows() {
                let Some(&k) = a.index.get(area.value(i)) else {
                    fail!("holiday on unknown area {}", area.value(i))
                };
                own[k].push(date.value(i));
            }
        }
        let root = (0..n).find(|&i| a.parent[i].is_none()).ok_or("no root area")?;
        a.national = DaySet::new(&own[root]);
        let mut classes: HashMap<(String, Vec<Day>), u32> = HashMap::new();
        for chain in &chains {
            let set: HashSet<Day> = chain.iter().flat_map(|&j| own[j].iter().copied()).collect();
            let mut days: Vec<Day> = set.iter().copied().collect();
            days.sort();
            let i = a.holidays.len();
            let next = classes.len() as u32;
            let c = *classes.entry((a.tz_name[i].clone(), days)).or_insert(next);
            a.class.push(c);
            a.holidays.push(DaySet::new(&set));
        }
        a.classes = classes.len();
        Ok(())
    }

    fn load_locations(&mut self, files: &[&str]) -> Result<(), Error> {
        let mut locs = vec![];
        let cols = ["id", "kind", "area", "working_weekdays", "cutoff", "handling_days", "priority"];
        for b in files.iter().map(|f| batches(&self.path(f), &cols)).collect::<Result<Vec<_>, _>>()?.concat() {
            let (id, kind, area, wd) = (
                strs(&b, "id")?,
                strs(&b, "kind")?,
                strs(&b, "area")?,
                col::<ListArray>(&b, "working_weekdays")?,
            );
            let (cutoff, handling, priority) = (strs(&b, "cutoff")?, ints(&b, "handling_days")?, ints(&b, "priority")?);
            for i in 0..b.num_rows() {
                let Some(&a) = self.areas.index.get(area.value(i)) else {
                    fail!("location {}: unknown area {}", id.value(i), area.value(i))
                };
                let cut = chrono::NaiveTime::parse_from_str(cutoff.value(i), "%H:%M")
                    .map_err(|e| format!("location {}: cutoff: {e}", id.value(i)))?;
                use chrono::Timelike;
                locs.push(Location {
                    id: id.value(i).to_string(),
                    kind: kind.value(i).to_string(),
                    area: a,
                    weekdays: weekdays(wd, i)?,
                    cutoff_secs: cut.num_seconds_from_midnight(),
                    handling: handling.value(i) as u32,
                    priority: priority.value(i) as i32,
                    tz: self.areas.tz[a].ok_or_else(|| format!("location {}: area without a time zone", id.value(i)))?,
                });
            }
        }
        locs.sort_by(|a, b| a.id.cmp(&b.id));
        self.loc_index = locs.iter().enumerate().map(|(i, l)| (l.id.clone(), i)).collect();
        self.locations = locs;
        Ok(())
    }

    fn load_services(&mut self, files: &[&str]) -> Result<(), Error> {
        let mut svcs = vec![];
        let cols = ["id", "carrier", "method", "working_weekdays", "cubic_divisor"];
        for b in files.iter().map(|f| batches(&self.path(f), &cols)).collect::<Result<Vec<_>, _>>()?.concat() {
            let (id, carrier, method, wd, div) = (
                strs(&b, "id")?,
                strs(&b, "carrier")?,
                strs(&b, "method")?,
                col::<ListArray>(&b, "working_weekdays")?,
                ints(&b, "cubic_divisor")?,
            );
            for i in 0..b.num_rows() {
                let Some(m) = method_index(method.value(i)) else {
                    fail!("service {}: unknown method {}", id.value(i), method.value(i))
                };
                svcs.push(Service {
                    id: id.value(i).to_string(),
                    carrier: carrier.value(i).to_string(),
                    method: m,
                    weekdays: weekdays(wd, i)?,
                    cubic_divisor: div.value(i),
                    restricted: vec![],
                });
            }
        }
        svcs.sort_by(|a, b| a.id.cmp(&b.id));
        self.svc_index = svcs.iter().enumerate().map(|(i, s)| (s.id.clone(), i)).collect();
        for b in batches(&self.path("restricted.parquet"), &["service", "key_start", "key_end"])? {
            let (svc, s, e) = (strs(&b, "service")?, ints(&b, "key_start")?, ints(&b, "key_end")?);
            for i in 0..b.num_rows() {
                let Some(&k) = self.svc_index.get(svc.value(i)) else {
                    fail!("restricted range for unknown service {}", svc.value(i))
                };
                svcs[k].restricted.push((s.value(i), e.value(i)));
            }
        }
        self.services = svcs;
        Ok(())
    }

    /// Reads rate rows (rate_rows.parquet schema). `check(service, origin)` keeps a row,
    /// skips it, or fails the read; unknown services and origins of kept rows are errors.
    pub fn read_rates(&self, path: &Path, mut check: impl FnMut(&str, &str) -> Result<bool, Error>) -> Result<Rates, Error> {
        let mut r = Rates::default();
        let cols = [
            "service",
            "origin",
            "key_start",
            "key_end",
            "weight_min",
            "weight_max",
            "price",
            "transit_days",
        ];
        each_batch(path, &cols, |b| {
            let (svc, origin) = (strs(b, "service")?, strs(b, "origin")?);
            let (ks, ke, wmin, wmax, price, transit) = (
                ints(b, "key_start")?,
                ints(b, "key_end")?,
                ints(b, "weight_min")?,
                ints(b, "weight_max")?,
                ints(b, "price")?,
                ints(b, "transit_days")?,
            );
            for i in 0..b.num_rows() {
                if !check(svc.value(i), origin.value(i))? {
                    continue;
                }
                let Some(&s) = self.svc_index.get(svc.value(i)) else {
                    fail!("rate row for unknown service {}", svc.value(i))
                };
                let Some(&o) = self.loc_index.get(origin.value(i)) else {
                    fail!("rate row from unknown location {}", origin.value(i))
                };
                let (w0, w1, p, t, s0, s1) = (
                    wmin.value(i),
                    wmax.value(i),
                    price.value(i),
                    transit.value(i),
                    ks.value(i),
                    ke.value(i),
                );
                if !(0 <= w0 && w0 < w1) || t < 0 || p < 0 || s0 > s1 {
                    fail!("invalid rate row {i} of {}", path.display());
                }
                r.service.push(s as u16);
                r.origin.push(o as u16);
                r.start.push(s0);
                r.end.push(s1);
                r.wmin.push(w0 as i32);
                r.wmax.push(w1 as i32);
                r.price.push(p as i32);
                r.transit.push(t as i16);
            }
            Ok(())
        })?;
        Ok(r)
    }

    fn load_skus(&mut self) -> Result<(), Error> {
        for b in batches(&self.path("categories.parquet"), &["id"])? {
            let id = strs(&b, "id")?;
            for i in 0..b.num_rows() {
                self.cat_index.insert(id.value(i).to_string(), self.categories.len());
                self.categories.push(id.value(i).to_string());
            }
        }
        let mut relevance: Vec<i64> = vec![];
        let s = &mut self.skus;
        let cat_index = &self.cat_index;
        let cols = ["id", "weight", "length", "width", "height", "category", "relevance"];
        each_batch(&self.dir.join("skus.parquet"), &cols, |b| {
            let (id, cat) = (strs(b, "id")?, strs(b, "category")?);
            let (w, l, wd, h, rel) = (
                ints(b, "weight")?,
                ints(b, "length")?,
                ints(b, "width")?,
                ints(b, "height")?,
                ints(b, "relevance")?,
            );
            for i in 0..b.num_rows() {
                if !s.is_empty() && id.value(i) <= s.ids.get(s.len() - 1) {
                    fail!("skus.parquet is not sorted by id at {}", id.value(i));
                }
                let Some(&c) = cat_index.get(cat.value(i)) else {
                    fail!("sku {}: unknown category {}", id.value(i), cat.value(i))
                };
                s.ids.push(id.value(i));
                s.weight.push(w.value(i) as i32);
                s.length.push(l.value(i) as i32);
                s.width.push(wd.value(i) as i32);
                s.height.push(h.value(i) as i32);
                s.category.push(c as u32);
                relevance.push(rel.value(i));
            }
            Ok(())
        })?;
        let mut members: Vec<Vec<u32>> = vec![vec![]; self.categories.len()];
        for (i, &c) in self.skus.category.iter().enumerate() {
            members[c as usize].push(i as u32);
        }
        for m in &mut members {
            m.sort_by(|&a, &b| relevance[b as usize].cmp(&relevance[a as usize]));
        }
        self.cat_members = members;
        Ok(())
    }

    fn load_stock(&mut self, files: &[&str]) -> Result<(), Error> {
        let mut parts = files.iter().map(|f| self.read_stock(f));
        let mut stock = parts.next().ok_or("no stock file")??;
        for more in parts {
            stock = merge_stock(&stock, &more?);
        }
        self.stock = Stock::new(stock.0, stock.1, stock.2);
        Ok(())
    }

    /// One stock file (sorted by SKU, like skus.parquet) as CSR: (start per SKU, location, quantity).
    fn read_stock(&self, file: &str) -> Result<(Vec<u32>, Vec<u16>, Vec<i32>), Error> {
        let n = self.skus.len();
        let mut start = vec![0u32; n + 1];
        let (mut loc, mut qty): (Vec<u16>, Vec<i32>) = (vec![], vec![]);
        let mut i = 0; // SKU cursor
        let (skus, loc_index) = (&self.skus, &self.loc_index);
        each_batch(&self.dir.join(file), &["sku", "location", "available"], |b| {
            let (sku, l, avail) = (strs(b, "sku")?, strs(b, "location")?, ints(b, "available")?);
            for k in 0..b.num_rows() {
                let id = sku.value(k);
                while i < n && skus.ids.get(i) < id {
                    i += 1;
                    start[i] = loc.len() as u32;
                }
                if i >= n || skus.ids.get(i) != id {
                    fail!("stock for unknown sku {id} (or stock.parquet not sorted)");
                }
                let Some(&li) = loc_index.get(l.value(k)) else {
                    fail!("stock at unknown location {}", l.value(k))
                };
                loc.push(li as u16);
                qty.push(avail.value(k) as i32);
            }
            Ok(())
        })?;
        while i < n {
            i += 1;
            start[i] = loc.len() as u32;
        }
        Ok((start, loc, qty))
    }

    /// geo_areas.parquet and geo_rate_rows.parquet (Phase 7).
    fn load_drawn(&mut self) -> Result<(), Error> {
        let mut areas: Vec<(String, Polygon)> = vec![];
        for b in batches(&self.path("geo_areas.parquet"), &["id", "lat", "lng"])? {
            let (id, lat, lng) = (strs(&b, "id")?, col::<ListArray>(&b, "lat")?, col::<ListArray>(&b, "lng")?);
            let list = |l: &ListArray, i: usize| -> Result<Vec<i64>, Error> {
                let v = l.value(i);
                let a = v.as_any().downcast_ref::<Int64Array>().ok_or("geo_areas: coordinates are not int64")?;
                Ok(a.values().to_vec())
            };
            for i in 0..b.num_rows() {
                let p = Polygon::new(list(lat, i)?, list(lng, i)?).map_err(|e| format!("area {}: {e}", id.value(i)))?;
                areas.push((id.value(i).to_string(), p));
            }
        }
        areas.sort_by(|a, b| a.0.cmp(&b.0));
        let mut d = Drawn {
            area_index: areas.iter().enumerate().map(|(i, a)| (a.0.clone(), i as u32)).collect(),
            ..Drawn::default()
        };
        (d.area_ids, d.initial) = areas.into_iter().unzip();
        let mut tables: HashMap<(u16, u16), Vec<DrawnRow>> = HashMap::new();
        let cols = ["service", "origin", "area", "weight_min", "weight_max", "price", "transit_days"];
        for b in batches(&self.path("geo_rate_rows.parquet"), &cols)? {
            let (svc, origin, area) = (strs(&b, "service")?, strs(&b, "origin")?, strs(&b, "area")?);
            let (wmin, wmax, price, transit) = (ints(&b, "weight_min")?, ints(&b, "weight_max")?, ints(&b, "price")?, ints(&b, "transit_days")?);
            for i in 0..b.num_rows() {
                let Some(&s) = self.svc_index.get(svc.value(i)) else { fail!("drawn row for unknown service {}", svc.value(i)) };
                let Some(&o) = self.loc_index.get(origin.value(i)) else { fail!("drawn row from unknown location {}", origin.value(i)) };
                let Some(&a) = d.area_index.get(area.value(i)) else { fail!("drawn row for unknown area {}", area.value(i)) };
                let (w0, w1, p, t) = (wmin.value(i), wmax.value(i), price.value(i), transit.value(i));
                if !(0 <= w0 && w0 < w1) || t < 0 || p < 0 {
                    fail!("invalid drawn row {i}");
                }
                tables.entry((o as u16, s as u16)).or_default().push(DrawnRow {
                    area: a,
                    wmin: w0 as i32,
                    wmax: w1 as i32,
                    price: p as i32,
                    transit: t as i16,
                });
            }
        }
        let mut list: Vec<DrawnTable> = tables
            .into_iter()
            .map(|((loc, svc), mut rows)| {
                rows.sort_by_key(|r| (r.transit, r.price, r.area));
                DrawnTable { loc, svc, rows }
            })
            .collect();
        list.sort_by_key(|t| (t.loc, t.svc));
        d.tables = list;
        self.drawn = d;
        Ok(())
    }

    pub fn sku_index(&self, id: &str) -> Option<usize> {
        self.skus.ids.find(id)
    }
}

/// Two stock CSRs over the same SKUs merged, per SKU the first's entries then the second's.
fn merge_stock(a: &(Vec<u32>, Vec<u16>, Vec<i32>), b: &(Vec<u32>, Vec<u16>, Vec<i32>)) -> (Vec<u32>, Vec<u16>, Vec<i32>) {
    let n = a.0.len() - 1;
    let mut start = Vec::with_capacity(n + 1);
    let (mut loc, mut qty) = (Vec::with_capacity(a.1.len() + b.1.len()), Vec::with_capacity(a.2.len() + b.2.len()));
    start.push(0);
    for i in 0..n {
        for s in [a, b] {
            let r = s.0[i] as usize..s.0[i + 1] as usize;
            loc.extend_from_slice(&s.1[r.clone()]);
            qty.extend_from_slice(&s.2[r]);
        }
        start.push(loc.len() as u32);
    }
    (start, loc, qty)
}

impl std::fmt::Display for Dataset {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "dataset {}: {} areas, {} locations, {} services, {} SKUs, {} categories",
            self.dir.file_name().unwrap_or_default().to_string_lossy(),
            self.areas.id.len(),
            self.locations.len(),
            self.services.len(),
            self.skus.len(),
            self.categories.len()
        )
    }
}
