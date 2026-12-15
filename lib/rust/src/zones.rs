//! Zones: postal keys where every rate table offers the same bands (services restricted at
//! the key left out) and the destination has the same time zone and holidays
//! (docs/promise-table.md). Zone ids in order of first appearance along the keys.

use std::collections::HashMap;

use crate::dataset::{Dataset, Rates};
use crate::postal::Intervals;

#[derive(Debug, Default)]
pub struct Zones {
    pub intervals: Intervals,
    /// Zone → a leaf area inside it.
    pub leaf: Vec<u32>,
    /// Zone → destination area class.
    pub class: Vec<u32>,
    view_start: Vec<u32>,
    pub view_svc: Vec<u16>,
    pub view_loc: Vec<u16>,
    band_start: Vec<u32>,
    /// Rate row indexes, by weight_min within a view.
    pub bands: Vec<u32>,
}

impl Zones {
    pub fn len(&self) -> usize {
        self.leaf.len()
    }

    pub fn is_empty(&self) -> bool {
        self.leaf.is_empty()
    }

    /// Views of a zone, as a range into view_svc / view_loc.
    pub fn views(&self, zone: usize) -> std::ops::Range<usize> {
        self.view_start[zone] as usize..self.view_start[zone + 1] as usize
    }

    pub fn view_bands(&self, v: usize) -> &[u32] {
        &self.bands[self.band_start[v] as usize..self.band_start[v + 1] as usize]
    }

    pub fn find(&self, key: i64) -> Option<usize> {
        self.intervals.find(key).map(|z| z as usize)
    }
}

type Hash = [u64; 2];

fn splitmix(mut x: u64) -> u64 {
    x = x.wrapping_add(0x9e37_79b9_7f4a_7c15);
    x = (x ^ (x >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
    x ^ (x >> 31)
}

fn add(h: Hash, x: u64) -> Hash {
    [
        splitmix(h[0] ^ x),
        splitmix(h[1] ^ x.wrapping_mul(0x2545_f491_4f6c_dd1d) ^ 0x632b_e59b_d9b4_e019),
    ]
}

fn xor(a: Hash, b: Hash) -> Hash {
    [a[0] ^ b[0], a[1] ^ b[1]]
}

/// Sweeps every range boundary. Per rate table, the rows covering the current point are
/// kept, and a table's hash is recomputed only when one of its rows starts or ends there.
/// The signature is the XOR of the non-restricted services' table hashes and the area
/// class, so a step costs the tables it touches. 128-bit hashes; the zone counts are
/// checked against the reference.
pub fn build_zones(ds: &Dataset, r: &Rates) -> Zones {
    let (n_svc, n_loc) = (ds.services.len(), ds.locations.len());
    let n_tables = n_svc * n_loc;
    let table_of = |row: usize| r.service[row] as usize * n_loc + r.origin[row] as usize;

    let mut by_start: Vec<u32> = (0..r.len() as u32).collect();
    let mut by_end = by_start.clone();
    by_start.sort_by_key(|&i| r.start[i as usize]);
    by_end.sort_by_key(|&i| r.end[i as usize]);

    // Areas (kind 0, item = leaf) and restricted ranges (kind 1, item = service).
    let mut small: Vec<(i64, i32, u8, usize)> = vec![];
    let lv = &ds.areas.leaves;
    for i in 0..lv.len() {
        let leaf = lv.value[i] as usize;
        small.push((lv.start[i], 1, 0, leaf));
        small.push((lv.end[i] + 1, -1, 0, leaf));
    }
    for (s, svc) in ds.services.iter().enumerate() {
        for &(a, b) in &svc.restricted {
            small.push((a, 1, 1, s));
            small.push((b + 1, -1, 1, s));
        }
    }
    small.sort_by_key(|e| e.0);

    let mut active: Vec<Vec<u32>> = vec![vec![]; n_tables];
    let mut view_hash: Vec<Hash> = vec![[0, 0]; n_tables];
    let mut svc_acc: Vec<Hash> = vec![[0, 0]; n_svc];
    let mut restricted = vec![0i32; n_svc];
    let mut leaf_count: HashMap<usize, i32> = HashMap::new();
    let mut touched = vec![false; n_tables];
    let mut touched_list: Vec<usize> = vec![];

    let mut z = Zones {
        view_start: vec![0],
        band_start: vec![0],
        ..Default::default()
    };
    let mut zone_of: HashMap<Hash, u32> = HashMap::new();
    let mut last: Option<Hash> = None;

    let (mut is, mut ie, mut ism) = (0, 0, 0);
    let next = |is: usize, ie: usize, ism: usize| -> i64 {
        let mut p = i64::MAX;
        if is < by_start.len() {
            p = p.min(r.start[by_start[is] as usize]);
        }
        if ie < by_end.len() {
            p = p.min(r.end[by_end[ie] as usize] + 1);
        }
        if ism < small.len() {
            p = p.min(small[ism].0);
        }
        p
    };

    let mut p = next(is, ie, ism);
    while p != i64::MAX {
        touched_list.clear();
        while ie < by_end.len() && r.end[by_end[ie] as usize] + 1 == p {
            let row = by_end[ie];
            let t = table_of(row as usize);
            if let Some(k) = active[t].iter().position(|&x| x == row) {
                active[t].swap_remove(k);
            }
            if !touched[t] {
                touched[t] = true;
                touched_list.push(t);
            }
            ie += 1;
        }
        while is < by_start.len() && r.start[by_start[is] as usize] == p {
            let row = by_start[is];
            let t = table_of(row as usize);
            active[t].push(row);
            if !touched[t] {
                touched[t] = true;
                touched_list.push(t);
            }
            is += 1;
        }
        while ism < small.len() && small[ism].0 == p {
            let (_, delta, kind, item) = small[ism];
            if kind == 0 {
                let c = leaf_count.entry(item).or_insert(0);
                *c += delta;
                if *c == 0 {
                    leaf_count.remove(&item);
                }
            } else {
                restricted[item] += delta;
            }
            ism += 1;
        }
        for &t in &touched_list {
            touched[t] = false;
            let old = view_hash[t];
            let mut h = [0, 0];
            if !active[t].is_empty() {
                active[t].sort_by_key(|&x| {
                    let x = x as usize;
                    (r.wmin[x], r.wmax[x], r.price[x], r.transit[x])
                });
                h = [t as u64 + 1, t as u64 + 7];
                for &x in &active[t] {
                    let x = x as usize;
                    h = add(h, (r.wmin[x] as u64) << 32 | r.wmax[x] as u32 as u64);
                    h = add(h, (r.price[x] as u64) << 32 | r.transit[x] as u16 as u64);
                }
            }
            view_hash[t] = h;
            let s = t / n_loc;
            svc_acc[s] = xor(xor(svc_acc[s], old), h);
        }

        let next_p = next(is, ie, ism);
        let Some(&leaf) = leaf_count.keys().next() else {
            last = None;
            p = next_p;
            continue;
        };
        let mut sig = add([0x5bd1_e995, 0x1b87_3593], ds.areas.class[leaf] as u64 + 1);
        for s in 0..n_svc {
            if restricted[s] == 0 {
                sig = xor(sig, svc_acc[s]);
            }
        }
        let end = if next_p == i64::MAX { p } else { next_p - 1 };
        let id = match zone_of.get(&sig) {
            Some(&id) => id,
            None => {
                let id = z.leaf.len() as u32;
                zone_of.insert(sig, id);
                for t in 0..n_tables {
                    if active[t].is_empty() || restricted[t / n_loc] > 0 {
                        continue;
                    }
                    z.view_svc.push((t / n_loc) as u16);
                    z.view_loc.push((t % n_loc) as u16);
                    z.bands.extend_from_slice(&active[t]);
                    z.band_start.push(z.bands.len() as u32);
                }
                z.view_start.push(z.view_svc.len() as u32);
                z.leaf.push(leaf as u32);
                z.class.push(ds.areas.class[leaf]);
                id
            }
        };
        let n = z.intervals.len();
        if last == Some(sig) && z.intervals.end[n - 1] == p - 1 {
            z.intervals.end[n - 1] = end;
        } else {
            z.intervals.push(p, end, id);
        }
        last = Some(sig);
        p = next_p;
    }
    z
}
