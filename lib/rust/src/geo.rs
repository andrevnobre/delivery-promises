//! Drawn delivery areas (Phase 7; docs/geo-protocol.md, domain section 11): polygons, the
//! exact point test, and the drawn rate tables. A port of `promise_ref.drawn`.
//!
//! Coordinates are integer millionths of a degree. Edges are straight lines in (longitude,
//! latitude), the ring closing from the last vertex to the first. Inside includes the
//! boundary. Every test is integer arithmetic (i128), so the answer is the reference's.

use std::collections::HashMap;

use serde_json::Value;

use crate::listing::RequestError;

pub const LAT_MAX: i64 = 90_000_000;
pub const LNG_MAX: i64 = 180_000_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct Point {
    pub lat: i64,
    pub lng: i64,
}

impl Point {
    pub fn valid(&self) -> bool {
        (-LAT_MAX..=LAT_MAX).contains(&self.lat) && (-LNG_MAX..=LNG_MAX).contains(&self.lng)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Polygon {
    pub lat: Vec<i64>,
    pub lng: Vec<i64>,
    /// (lat_min, lat_max, lng_min, lng_max)
    pub bbox: (i64, i64, i64, i64),
}

/// > 0 if p is left of a→b, < 0 if right, 0 on the line. x is longitude, y latitude.
fn cross(ax: i64, ay: i64, bx: i64, by: i64, px: i64, py: i64) -> i128 {
    (bx - ax) as i128 * (py - ay) as i128 - (px - ax) as i128 * (by - ay) as i128
}

fn on_segment(ax: i64, ay: i64, bx: i64, by: i64, px: i64, py: i64) -> bool {
    cross(ax, ay, bx, by, px, py) == 0
        && ax.min(bx) <= px
        && px <= ax.max(bx)
        && ay.min(by) <= py
        && py <= ay.max(by)
}

impl Polygon {
    /// A simple polygon, or why not (the checks of `promise_ref.drawn.validate`).
    pub fn new(lat: Vec<i64>, lng: Vec<i64>) -> Result<Polygon, String> {
        let n = lat.len();
        if n != lng.len() {
            return Err("lat and lng lengths differ".into());
        }
        if n < 3 {
            return Err("fewer than 3 vertices".into());
        }
        let pts: Vec<(i64, i64)> = (0..n).map(|i| (lng[i], lat[i])).collect();
        if !pts.iter().all(|&(x, y)| (Point { lat: y, lng: x }).valid()) {
            return Err("coordinate out of range".into());
        }
        let mut seen: Vec<(i64, i64)> = pts.clone();
        seen.sort_unstable();
        seen.dedup();
        if seen.len() != n {
            return Err("repeated vertex".into());
        }
        for i in 0..n {
            let (a, b, c) = (pts[(i + n - 1) % n], pts[i], pts[(i + 1) % n]);
            if cross(a.0, a.1, b.0, b.1, c.0, c.1) == 0
                && (on_segment(a.0, a.1, b.0, b.1, c.0, c.1) || on_segment(b.0, b.1, c.0, c.1, a.0, a.1))
            {
                return Err(format!("edges fold back at vertex {i}"));
            }
        }
        if n == 3 {
            let (a, b, c) = (pts[0], pts[1], pts[2]);
            if cross(a.0, a.1, b.0, b.1, c.0, c.1) == 0 {
                return Err("degenerate triangle".into());
            }
        } else {
            let edge = |i: usize| (pts[i], pts[(i + 1) % n]);
            let bb = |i: usize| {
                let (a, b) = edge(i);
                (a.0.min(b.0), a.0.max(b.0), a.1.min(b.1), a.1.max(b.1))
            };
            let boxes: Vec<_> = (0..n).map(bb).collect();
            for i in 0..n {
                for j in i + 2..n {
                    if i == 0 && j == n - 1 {
                        continue;
                    }
                    let (bi, bj) = (boxes[i], boxes[j]);
                    if bi.1 < bj.0 || bj.1 < bi.0 || bi.3 < bj.2 || bj.3 < bi.2 {
                        continue;
                    }
                    let ((a, b), (c, d)) = (edge(i), edge(j));
                    if segments_touch(a, b, c, d) {
                        return Err(format!("edges {i} and {j} touch"));
                    }
                }
            }
        }
        let bbox = (
            *lat.iter().min().unwrap(),
            *lat.iter().max().unwrap(),
            *lng.iter().min().unwrap(),
            *lng.iter().max().unwrap(),
        );
        Ok(Polygon { lat, lng, bbox })
    }

    pub fn in_bbox(&self, p: Point) -> bool {
        let b = self.bbox;
        b.0 <= p.lat && p.lat <= b.1 && b.2 <= p.lng && p.lng <= b.3
    }

    /// Exact point-in-polygon, boundary inclusive (crossing number, integer orientation tests).
    pub fn contains(&self, p: Point) -> bool {
        if !self.in_bbox(p) {
            return false;
        }
        let (xs, ys, x, y) = (&self.lng, &self.lat, p.lng, p.lat);
        let n = xs.len();
        let mut inside = false;
        for i in 0..n {
            let j = if i + 1 == n { 0 } else { i + 1 };
            let (ax, ay, bx, by) = (xs[i], ys[i], xs[j], ys[j]);
            if on_segment(ax, ay, bx, by, x, y) {
                return true;
            }
            if ay <= y && y < by {
                if cross(ax, ay, bx, by, x, y) > 0 {
                    inside = !inside;
                }
            } else if by <= y && y < ay && cross(ax, ay, bx, by, x, y) < 0 {
                inside = !inside;
            }
        }
        inside
    }

    /// How a closed box (lat_lo..=lat_hi, lng_lo..=lng_hi) relates to the polygon, exactly:
    /// `Some(true)` every point of the box is inside, `Some(false)` none is, `None` an edge
    /// crosses or touches it. For candidates that index areas by cells.
    pub fn classify_box(&self, lat_lo: i64, lat_hi: i64, lng_lo: i64, lng_hi: i64) -> Option<bool> {
        let b = self.bbox;
        if b.1 < lat_lo || lat_hi < b.0 || b.3 < lng_lo || lng_hi < b.2 {
            return Some(false);
        }
        let n = self.lat.len();
        let corners = [(lng_lo, lat_lo), (lng_hi, lat_lo), (lng_hi, lat_hi), (lng_lo, lat_hi)];
        for i in 0..n {
            let j = if i + 1 == n { 0 } else { i + 1 };
            let (a, c) = ((self.lng[i], self.lat[i]), (self.lng[j], self.lat[j]));
            // A vertex in the box, or an edge touching a side of the box: boundary.
            if lng_lo <= a.0 && a.0 <= lng_hi && lat_lo <= a.1 && a.1 <= lat_hi {
                return None;
            }
            for k in 0..4 {
                if segments_touch(a, c, corners[k], corners[(k + 1) % 4]) {
                    return None;
                }
            }
        }
        // No edge meets the box: it is all inside or all outside, like any one point of it.
        Some(self.contains(Point { lat: lat_lo, lng: lng_lo }))
    }
}

fn segments_touch(a: (i64, i64), b: (i64, i64), c: (i64, i64), d: (i64, i64)) -> bool {
    let d1 = cross(c.0, c.1, d.0, d.1, a.0, a.1);
    let d2 = cross(c.0, c.1, d.0, d.1, b.0, b.1);
    let d3 = cross(a.0, a.1, b.0, b.1, c.0, c.1);
    let d4 = cross(a.0, a.1, b.0, b.1, d.0, d.1);
    if ((d1 > 0 && d2 < 0) || (d1 < 0 && d2 > 0)) && ((d3 > 0 && d4 < 0) || (d3 < 0 && d4 > 0)) {
        return true;
    }
    on_segment(c.0, c.1, d.0, d.1, a.0, a.1)
        || on_segment(c.0, c.1, d.0, d.1, b.0, b.1)
        || on_segment(a.0, a.1, b.0, b.1, c.0, c.1)
        || on_segment(a.0, a.1, b.0, b.1, d.0, d.1)
}

/// A row of a drawn table (geo protocol section 3).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DrawnRow {
    pub area: u32,
    pub wmin: i32,
    pub wmax: i32,
    pub price: i32,
    pub transit: i16,
}

/// One drawn service's table from one origin, rows in the order that settles overlaps:
/// fewest transit days, lowest price, lowest area id (area indexes follow id order).
#[derive(Debug, Clone)]
pub struct DrawnTable {
    pub loc: u16,
    pub svc: u16,
    pub rows: Vec<DrawnRow>,
}

/// The drawn areas and tables of a dataset (empty without geo files).
#[derive(Debug, Default, Clone)]
pub struct Drawn {
    /// Sorted, so comparing indexes compares ids.
    pub area_ids: Vec<String>,
    pub area_index: HashMap<String, u32>,
    /// The shapes as loaded; area events replace them in the candidate's own state.
    pub initial: Vec<Polygon>,
    pub tables: Vec<DrawnTable>,
}

impl Drawn {
    pub fn is_empty(&self) -> bool {
        self.tables.is_empty()
    }

    /// A /area-events batch, validated as a whole: an unknown area (`unknown_area`) or a
    /// polygon that isn't simple (`invalid_area`) rejects all of it.
    pub fn parse_area_events(&self, body: &[u8]) -> Result<Vec<(u32, Polygon)>, RequestError> {
        const BAD: RequestError = RequestError("bad_request");
        let v: Value = serde_json::from_slice(body).map_err(|_| BAD)?;
        let events = v.get("events").and_then(Value::as_array).ok_or(BAD)?;
        let mut out = Vec::with_capacity(events.len());
        for e in events {
            let area = e
                .get("area")
                .and_then(Value::as_str)
                .and_then(|a| self.area_index.get(a))
                .ok_or(RequestError("unknown_area"))?;
            let ints = |k: &str| -> Option<Vec<i64>> { e.get(k)?.as_array()?.iter().map(Value::as_i64).collect() };
            let (Some(lat), Some(lng)) = (ints("lat"), ints("lng")) else {
                return Err(RequestError("invalid_area"));
            };
            out.push((*area, Polygon::new(lat, lng).map_err(|_| RequestError("invalid_area"))?));
        }
        Ok(out)
    }
}

/// The optional `point` of a /listing body: exactly {"lat": int, "lng": int} in range, or
/// `invalid_point`.
pub fn parse_point(v: Option<&Value>) -> Result<Option<Point>, RequestError> {
    const BAD: RequestError = RequestError("invalid_point");
    let Some(v) = v else { return Ok(None) };
    if v.is_null() {
        return Ok(None);
    }
    let o = v.as_object().ok_or(BAD)?;
    if o.len() != 2 {
        return Err(BAD);
    }
    let int = |k: &str| o.get(k).filter(|x| x.is_i64() || x.is_u64()).and_then(Value::as_i64).ok_or(BAD);
    let p = Point {
        lat: int("lat")?,
        lng: int("lng")?,
    };
    if !p.valid() {
        return Err(BAD);
    }
    Ok(Some(p))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn poly(pts: &[(i64, i64)]) -> Polygon {
        Polygon::new(pts.iter().map(|p| p.0).collect(), pts.iter().map(|p| p.1).collect()).unwrap()
    }

    #[test]
    fn square_and_c_shape() {
        let sq = poly(&[(0, 0), (0, 10), (10, 10), (10, 0)]);
        for (lat, lng, want) in [
            (5, 5, true),
            (0, 0, true),
            (0, 5, true),
            (10, 5, true),
            (5, 10, true),
            (5, 0, true),
            (5, 11, false),
            (11, 5, false),
            (-1, -1, false),
            (10, 11, false),
        ] {
            assert_eq!(sq.contains(Point { lat, lng }), want, "square ({lat}, {lng})");
        }
        let c = poly(&[(0, 0), (0, 10), (3, 10), (3, 3), (7, 3), (7, 10), (10, 10), (10, 0)]);
        for (lat, lng, want) in [
            (1, 5, true),
            (5, 2, true),
            (5, 5, false),
            (5, 3, true),
            (3, 7, true),
            (7, 10, true),
            (5, 10, false),
            (3, 10, true),
        ] {
            assert_eq!(c.contains(Point { lat, lng }), want, "C ({lat}, {lng})");
        }
    }

    #[test]
    fn invalid_polygons() {
        for (lat, lng) in [
            (vec![0, 0], vec![0, 1]),
            (vec![0, 0, 0], vec![0, 1, 2]),
            (vec![0, 0, 10, 10], vec![0, 10, 0, 10]),
            (vec![0, 0, 10, 0], vec![0, 10, 10, 0]),
            (vec![0, 0, 0, 10], vec![0, 10, 5, 0]),
            (vec![0, 0, 5, 10, 10, 5], vec![0, 10, 10, 10, 0, 10]),
            (vec![0, 0, 91_000_000], vec![0, 10, 0]),
        ] {
            assert!(Polygon::new(lat.clone(), lng.clone()).is_err(), "{lat:?} {lng:?}");
        }
    }

    /// Crossing counts with exact rationals, independent of `contains`.
    fn brute(p: &Polygon, q: Point) -> bool {
        let n = p.lat.len();
        for i in 0..n {
            let j = (i + 1) % n;
            if on_segment(p.lng[i], p.lat[i], p.lng[j], p.lat[j], q.lng, q.lat) {
                return true;
            }
        }
        let mut hits = 0;
        for i in 0..n {
            let j = (i + 1) % n;
            let (ay, ax, by, bx) = (p.lat[i] as i128, p.lng[i] as i128, p.lat[j] as i128, p.lng[j] as i128);
            let (y, x) = (q.lat as i128, q.lng as i128);
            if (ay > y) != (by > y) {
                // x_cross = ax + (y - ay) (bx - ax) / (by - ay) > x, without dividing
                let (num, den) = ((y - ay) * (bx - ax), by - ay);
                let lhs = (ax - x) * den + num;
                if (lhs > 0) == (den > 0) && lhs != 0 {
                    hits += 1;
                }
            }
        }
        hits % 2 == 1
    }

    #[test]
    fn random_star_polygons_against_brute_force() {
        let mut s: u64 = 5;
        let mut rnd = move || {
            s ^= s << 13;
            s ^= s >> 7;
            s ^= s << 17;
            s
        };
        let mut checked = 0;
        for _ in 0..300 {
            let n = 3 + (rnd() % 28) as usize;
            let mut angles: Vec<f64> = (0..n).map(|_| (rnd() % 10_000) as f64 / 10_000.0 * std::f64::consts::TAU).collect();
            angles.sort_by(f64::total_cmp);
            let r = |_: f64, k: u64| 100.0 * (0.3 + 0.7 * (k % 1000) as f64 / 1000.0);
            let pts: Vec<(i64, i64)> = angles
                .iter()
                .map(|&a| {
                    let rr = r(a, rnd());
                    ((rr * a.sin()).round() as i64, (rr * a.cos()).round() as i64)
                })
                .collect();
            let Ok(p) = Polygon::new(pts.iter().map(|x| x.0).collect(), pts.iter().map(|x| x.1).collect()) else {
                continue;
            };
            for _ in 0..50 {
                let q = Point {
                    lat: (rnd() % 221) as i64 - 110,
                    lng: (rnd() % 221) as i64 - 110,
                };
                assert_eq!(p.contains(q), brute(&p, q), "{pts:?} {q:?}");
                checked += 1;
            }
            for &(lat, lng) in &pts {
                assert!(p.contains(Point { lat, lng }));
            }
            // Boxes: classify_box agrees with every point of small boxes.
            for _ in 0..20 {
                let (la, ln) = ((rnd() % 221) as i64 - 110, (rnd() % 221) as i64 - 110);
                let (h, w) = ((rnd() % 6) as i64, (rnd() % 6) as i64);
                let all: Vec<bool> = (la..=la + h)
                    .flat_map(|y| (ln..=ln + w).map(move |x| (y, x)))
                    .map(|(y, x)| p.contains(Point { lat: y, lng: x }))
                    .collect();
                match p.classify_box(la, la + h, ln, ln + w) {
                    Some(v) => assert!(all.iter().all(|&b| b == v), "box claimed all {v}"),
                    None => {} // boundary: allowed whatever the points say
                }
            }
        }
        assert!(checked > 5_000);
    }

    #[test]
    fn points() {
        let p = |s: &str| parse_point(Some(&serde_json::from_str::<Value>(s).unwrap()));
        assert_eq!(p(r#"{"lat":-23550000,"lng":-46630000}"#).unwrap(), Some(Point { lat: -23550000, lng: -46630000 }));
        assert_eq!(parse_point(None).unwrap(), None);
        for bad in [
            r#"{"lat":91000000,"lng":0}"#,
            r#"{"lat":1.5,"lng":0}"#,
            r#"{"lat":1}"#,
            r#"{"lat":1,"lng":2,"x":3}"#,
            r#"[1,2]"#,
            r#""here""#,
        ] {
            assert_eq!(p(bad).unwrap_err(), RequestError("invalid_point"), "{bad}");
        }
    }
}
