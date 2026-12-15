package promise

import (
	"sync"
	"sync/atomic"
)

type StockEntry struct {
	Loc int16
	Qty int32
}

// Stock: SKU → locations with their available quantity. The initial state is a compact
// CSR; a SKU touched by an event gets its own slice (copy on write), so readers holding
// an older slice never see it change under them.
type Stock struct {
	mu    sync.RWMutex
	start []int32
	loc   []int16
	qty   []int32
	over  map[int32][]StockEntry
	dirty []atomic.Uint64 // bit per SKU: has an entry in over (read without the lock)
}

func (s *Stock) isDirty(sku int) bool {
	return s.dirty[sku>>6].Load()&(1<<(sku&63)) != 0
}

// newStock from a CSR: start has one entry per SKU plus one.
func newStock(start []int32, loc []int16, qty []int32) *Stock {
	return &Stock{start: start, loc: loc, qty: qty, over: map[int32][]StockEntry{}, dirty: make([]atomic.Uint64, (len(start)-1+63)/64)}
}

// Entries appends the SKU's stock entries (quantity 0 included) to buf.
func (s *Stock) Entries(sku int, buf []StockEntry) []StockEntry {
	if s.isDirty(sku) {
		s.mu.RLock()
		o := s.over[int32(sku)]
		s.mu.RUnlock()
		return append(buf, o...)
	}
	for k := s.start[sku]; k < s.start[sku+1]; k++ {
		buf = append(buf, StockEntry{s.loc[k], s.qty[k]})
	}
	return buf
}

// Set the available quantity of a SKU at a location (a stock event). A missing row is created.
func (s *Stock) Set(sku, loc int, qty int32) {
	s.mu.Lock()
	defer s.mu.Unlock()
	cur, ok := s.over[int32(sku)]
	if !ok {
		for k := s.start[sku]; k < s.start[sku+1]; k++ {
			cur = append(cur, StockEntry{s.loc[k], s.qty[k]})
		}
	}
	next := make([]StockEntry, 0, len(cur)+1)
	found := false
	for _, e := range cur {
		if int(e.Loc) == loc {
			e.Qty = qty
			found = true
		}
		next = append(next, e)
	}
	if !found {
		next = append(next, StockEntry{int16(loc), qty})
	}
	s.over[int32(sku)] = next
	w := &s.dirty[sku>>6]
	w.Store(w.Load() | 1<<(sku&63)) // only writers change bits, under the lock
}
