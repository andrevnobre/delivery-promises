//! SKU → locations with their available quantity, with stock events on top.

use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, RwLock};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StockEntry {
    pub loc: u16,
    pub qty: i32,
}

/// The initial state is a compact CSR. A SKU touched by an event gets its own shared
/// slice (copy on write), and a bit in `dirty` that readers check without locking.
#[derive(Debug, Default)]
pub struct Stock {
    start: Vec<u32>,
    loc: Vec<u16>,
    qty: Vec<i32>,
    over: RwLock<HashMap<u32, Arc<[StockEntry]>>>,
    dirty: Vec<AtomicU64>,
}

impl Stock {
    /// `start` has one entry per SKU plus one.
    pub fn new(start: Vec<u32>, loc: Vec<u16>, qty: Vec<i32>) -> Stock {
        let n = start.len().saturating_sub(1);
        Stock {
            start,
            loc,
            qty,
            over: RwLock::new(HashMap::new()),
            dirty: (0..n.div_ceil(64)).map(|_| AtomicU64::new(0)).collect(),
        }
    }

    fn is_dirty(&self, sku: usize) -> bool {
        self.dirty[sku >> 6].load(Ordering::Acquire) & (1 << (sku & 63)) != 0
    }

    /// Appends the SKU's entries (quantity 0 included) to `buf`.
    pub fn entries(&self, sku: usize, buf: &mut Vec<StockEntry>) {
        if self.is_dirty(sku)
            && let Some(o) = self.over.read().unwrap().get(&(sku as u32))
        {
            buf.extend_from_slice(o);
            return;
        }
        let (a, b) = (self.start[sku] as usize, self.start[sku + 1] as usize);
        buf.extend((a..b).map(|k| StockEntry {
            loc: self.loc[k],
            qty: self.qty[k],
        }));
    }

    /// Sets the quantity of a SKU at a location; a missing row is created.
    pub fn set(&self, sku: usize, loc: usize, qty: i32) {
        let mut over = self.over.write().unwrap();
        let mut cur: Vec<StockEntry> = match over.get(&(sku as u32)) {
            Some(o) => o.to_vec(),
            None => {
                let mut v = vec![];
                let (a, b) = (self.start[sku] as usize, self.start[sku + 1] as usize);
                v.extend((a..b).map(|k| StockEntry {
                    loc: self.loc[k],
                    qty: self.qty[k],
                }));
                v
            }
        };
        match cur.iter_mut().find(|e| e.loc as usize == loc) {
            Some(e) => e.qty = qty,
            None => cur.push(StockEntry { loc: loc as u16, qty }),
        }
        over.insert(sku as u32, cur.into());
        // Set the bit after the entry is in the map (both under the write lock).
        self.dirty[sku >> 6].fetch_or(1 << (sku & 63), Ordering::Release);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn events_copy_on_write() {
        let st = Stock::new(vec![0, 2, 2], vec![0, 3], vec![5, 0]);
        let mut before = vec![];
        st.entries(0, &mut before);
        st.set(0, 3, 7);
        st.set(1, 2, 1);
        let mut got = vec![];
        st.entries(0, &mut got);
        assert_eq!(got, vec![StockEntry { loc: 0, qty: 5 }, StockEntry { loc: 3, qty: 7 }]);
        got.clear();
        st.entries(1, &mut got);
        assert_eq!(got, vec![StockEntry { loc: 2, qty: 1 }]);
        assert_eq!(before, vec![StockEntry { loc: 0, qty: 5 }, StockEntry { loc: 3, qty: 0 }]);
    }
}
