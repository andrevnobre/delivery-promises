//! Drawn areas keyed by H3 cell (DESIGN.md). H3 is only an index: a cell's conservative
//! box is classified exactly against each area with `Polygon::classify_box`, so an area is
//! listed as holding a whole cell only when it holds every point of the cell's box.

use std::collections::{HashMap, HashSet, VecDeque};

use h3o::{CellIndex, LatLng, Resolution};
use promise::{Point, Polygon};

/// A cell's box in millionths of a degree: (lat_lo, lat_hi, lng_lo, lng_hi), containing
/// the whole cell.
pub type CellBox = (i64, i64, i64, i64);

/// Widening of a cell's vertex box on each side, as a share of its size: an H3 edge is a
/// great-circle arc and bulges slightly outside the straight line between its vertices.
const MARGIN: f64 = 0.05;

pub fn cell_box(c: CellIndex) -> CellBox {
    let (mut la0, mut la1, mut ln0, mut ln1) = (f64::MAX, f64::MIN, f64::MAX, f64::MIN);
    for v in c.boundary().iter() {
        la0 = la0.min(v.lat());
        la1 = la1.max(v.lat());
        ln0 = ln0.min(v.lng());
        ln1 = ln1.max(v.lng());
    }
    let (dla, dln) = ((la1 - la0) * MARGIN + 1e-6, (ln1 - ln0) * MARGIN + 1e-6);
    let micro = |x: f64| x * 1e6;
    (
        micro(la0 - dla).floor() as i64,
        micro(la1 + dla).ceil() as i64,
        micro(ln0 - dln).floor() as i64,
        micro(ln1 + dln).ceil() as i64,
    )
}

pub fn cell_of(p: Point, res: Resolution) -> Option<CellIndex> {
    LatLng::new(p.lat as f64 / 1e6, p.lng as f64 / 1e6).ok().map(|ll| ll.to_cell(res))
}

fn in_box(b: CellBox, p: Point) -> bool {
    b.0 <= p.lat && p.lat <= b.1 && b.2 <= p.lng && p.lng <= b.3
}

fn boxes_meet(a: CellBox, b: (i64, i64, i64, i64)) -> bool {
    !(a.1 < b.0 || b.1 < a.0 || a.3 < b.2 || b.3 < a.2)
}

#[derive(Default, Clone)]
pub struct Entry {
    /// Areas that hold every point of the cell.
    pub inside: Vec<u32>,
    /// Areas whose edge crosses the cell's box: tested exactly per query.
    pub edge: Vec<u32>,
}

pub struct Index {
    pub res: Resolution,
    pub polys: Vec<Polygon>,
    cells: HashMap<CellIndex, Entry>,
    /// Per area, the cells it is listed in (to take it out on an area event).
    listed: Vec<Vec<CellIndex>>,
    boxes: HashMap<CellIndex, CellBox>,
}

/// What a lookup found: the areas that hold the point, sorted, and the exact tests made.
pub struct Found {
    pub areas: Vec<u32>,
    pub tests: usize,
    pub fallback: bool,
}

impl Index {
    pub fn new(polys: Vec<Polygon>, res: Resolution) -> Index {
        let n = polys.len();
        let mut ix = Index {
            res,
            polys,
            cells: HashMap::new(),
            listed: vec![vec![]; n],
            boxes: HashMap::new(),
        };
        for a in 0..n {
            ix.insert(a as u32);
        }
        ix
    }

    pub fn cells(&self) -> usize {
        self.cells.len()
    }

    fn boxed(&mut self, c: CellIndex) -> CellBox {
        *self.boxes.entry(c).or_insert_with(|| cell_box(c))
    }

    /// Every cell whose box meets the area's bounding box: a flood fill from the cell of
    /// the box's centre (the cells meeting a box are connected).
    fn cells_over(&mut self, a: u32) -> Vec<CellIndex> {
        let b = self.polys[a as usize].bbox;
        let centre = Point {
            lat: (b.0 + b.1) / 2,
            lng: (b.2 + b.3) / 2,
        };
        let Some(start) = cell_of(centre, self.res) else { return vec![] };
        let (mut seen, mut out, mut queue) = (HashSet::from([start]), vec![], VecDeque::from([start]));
        while let Some(c) = queue.pop_front() {
            if !boxes_meet(self.boxed(c), b) {
                continue;
            }
            out.push(c);
            for n in c.grid_disk::<Vec<_>>(1) {
                if seen.insert(n) {
                    queue.push_back(n);
                }
            }
        }
        out
    }

    fn insert(&mut self, a: u32) {
        let mut listed = vec![];
        for c in self.cells_over(a) {
            let b = self.boxed(c);
            let Some(state) = (match self.polys[a as usize].classify_box(b.0, b.1, b.2, b.3) {
                Some(false) => None,
                Some(true) => Some(true),
                None => Some(false),
            }) else {
                continue;
            };
            let e = self.cells.entry(c).or_default();
            let list = if state { &mut e.inside } else { &mut e.edge };
            if let Err(i) = list.binary_search(&a) {
                list.insert(i, a);
            }
            listed.push(c);
        }
        self.listed[a as usize] = listed;
    }

    /// An area event: the area leaves every cell of its old shape and is classified anew.
    pub fn replace(&mut self, a: u32, p: Polygon) {
        for c in std::mem::take(&mut self.listed[a as usize]) {
            if let Some(e) = self.cells.get_mut(&c) {
                e.inside.retain(|&x| x != a);
                e.edge.retain(|&x| x != a);
                if e.inside.is_empty() && e.edge.is_empty() {
                    self.cells.remove(&c);
                }
            }
        }
        self.polys[a as usize] = p;
        self.insert(a);
    }

    /// The areas that hold a point. Areas listed as holding the whole cell need no test;
    /// the others get the exact test. If the point isn't in its cell's box (H3 and the box
    /// disagree; shouldn't happen), every area whose bounding box holds it is tested.
    pub fn holding(&self, p: Point) -> Found {
        let cell = cell_of(p, self.res);
        let b = cell.map(|c| self.boxes.get(&c).copied().unwrap_or_else(|| cell_box(c)));
        let Some(c) = cell.filter(|_| b.is_some_and(|b| in_box(b, p))) else {
            return self.scan(p);
        };
        let Some(e) = self.cells.get(&c) else {
            return Found {
                areas: vec![],
                tests: 0,
                fallback: false,
            };
        };
        let mut areas = e.inside.clone();
        let mut tests = 0;
        for &a in &e.edge {
            tests += 1;
            if self.polys[a as usize].contains(p) {
                areas.push(a);
            }
        }
        areas.sort_unstable();
        Found {
            areas,
            tests,
            fallback: false,
        }
    }

    /// Every area whose bounding box holds the point, tested exactly.
    pub fn scan(&self, p: Point) -> Found {
        let mut tests = 0;
        let areas = (0..self.polys.len() as u32)
            .filter(|&a| {
                let poly = &self.polys[a as usize];
                if !poly.in_bbox(p) {
                    return false;
                }
                tests += 1;
                poly.contains(p)
            })
            .collect();
        Found {
            areas,
            tests,
            fallback: true,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn square(lat: i64, lng: i64, r: i64) -> Polygon {
        Polygon::new(vec![lat - r, lat - r, lat + r, lat + r], vec![lng - r, lng + r, lng + r, lng - r]).unwrap()
    }

    /// Against the exact scan on many points, before and after an area event.
    #[test]
    fn same_areas_as_the_exact_scan() {
        let (lat, lng) = (-23_550_000, -46_630_000);
        let mut polys = vec![square(lat, lng, 10_000), square(lat, lng, 30_000), square(lat + 20_000, lng + 20_000, 15_000)];
        let c: Vec<(i64, i64)> = (0..40)
            .map(|k| {
                let a = k as f64 / 40.0 * std::f64::consts::TAU;
                (lat + (25_000.0 * a.sin()) as i64, lng + 40_000 + (25_000.0 * a.cos()) as i64)
            })
            .collect();
        polys.push(Polygon::new(c.iter().map(|x| x.0).collect(), c.iter().map(|x| x.1).collect()).unwrap());
        let mut ix = Index::new(polys, Resolution::Nine);
        let mut s: u64 = 9;
        let mut rnd = move || {
            s ^= s << 13;
            s ^= s >> 7;
            s ^= s << 17;
            s
        };
        for round in 0..2 {
            let (mut inside_hits, mut tested) = (0, 0);
            for _ in 0..50_000 {
                let p = Point {
                    lat: lat - 50_000 + (rnd() % 100_000) as i64,
                    lng: lng - 50_000 + (rnd() % 120_000) as i64,
                };
                let f = ix.holding(p);
                assert!(!f.fallback, "point outside its cell's box: {p:?}");
                assert_eq!(f.areas, ix.scan(p).areas, "{p:?} round {round}");
                inside_hits += f.areas.len();
                tested += f.tests;
            }
            assert!(inside_hits > tested, "the index should spare most tests: {inside_hits} hits, {tested} tests");
            ix.replace(1, square(lat, lng, 18_000));
        }
    }
}
