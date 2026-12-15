package main

import (
	"sync"
	"sync/atomic"

	"github.com/RoaringBitmap/roaring/v2"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

// Engine is the bitmap sidecar (DESIGN.md). SKUs are renumbered into positions ordered by
// (category, relevance), so a category is a contiguous range of positions. Each location
// has a bitmap of the positions with stock >= 1. A query turns the promise table's slice
// into "tier per (location, weight class)" and scatters it over the category's range.
type Engine struct {
	ds *promise.Dataset

	posOf    []int32 // SKU → position
	skuAt    []int32 // position → SKU
	catStart []int32 // category → first position; len categories+1

	// mu: queries hold it for reading, stock events for writing, so a query never sees
	// the bitmaps and the per-SKU stock disagree.
	mu    sync.RWMutex
	bits  []*roaring.Bitmap // location → positions with stock >= 1
	stock *promise.Stock    // quantities per SKU, for the page's items

	view atomic.Pointer[view] // swapped whole on a rate table change
	rmu  sync.Mutex           // one rate table change at a time
}

// view is everything that depends on the rate tables.
type view struct {
	rates      *promise.Rates
	table      *promise.Table
	classAtPos []uint8 // position → weight class
}

func NewEngine(ds *promise.Dataset) *Engine {
	e := &Engine{ds: ds, stock: ds.Stock}
	n := ds.SKUs.Len()
	e.posOf = make([]int32, n)
	e.skuAt = make([]int32, 0, n)
	e.catStart = make([]int32, 0, len(ds.Categories)+1)
	for _, members := range ds.CatMembers {
		e.catStart = append(e.catStart, int32(len(e.skuAt)))
		for _, sku := range members {
			e.posOf[sku] = int32(len(e.skuAt))
			e.skuAt = append(e.skuAt, sku)
		}
	}
	e.catStart = append(e.catStart, int32(len(e.skuAt)))

	// Positions are visited in increasing order, so each location's list is sorted.
	lists := make([][]uint32, len(ds.Locations))
	var buf []promise.StockEntry
	for pos, sku := range e.skuAt {
		buf = e.stock.Entries(int(sku), buf[:0])
		for _, s := range buf {
			if s.Qty >= 1 {
				lists[s.Loc] = append(lists[s.Loc], uint32(pos))
			}
		}
	}
	e.bits = make([]*roaring.Bitmap, len(ds.Locations))
	for l, list := range lists {
		b := roaring.New()
		b.AddMany(list)
		b.RunOptimize()
		e.bits[l] = b
		lists[l] = nil
	}
	e.view.Store(e.newView(&ds.Rates))
	return e
}

func (e *Engine) newView(r *promise.Rates) *view {
	t := promise.NewTable(e.ds, r)
	cls := make([]uint8, len(e.skuAt))
	for pos, sku := range e.skuAt {
		cls[pos] = t.ClassOf[sku]
	}
	return &view{rates: r, table: t, classAtPos: cls}
}

// ApplyEvents applies a validated batch to the bitmaps and the per-SKU stock together.
func (e *Engine) ApplyEvents(events []promise.Event) {
	e.mu.Lock()
	defer e.mu.Unlock()
	for _, ev := range events {
		e.stock.Set(ev.SKU, ev.Loc, ev.Qty)
		pos := uint32(e.posOf[ev.SKU])
		if ev.Qty >= 1 {
			e.bits[ev.Loc].Add(pos)
		} else {
			e.bits[ev.Loc].Remove(pos)
		}
	}
}

// ReplaceService reads and validates the new tables now (an error is a 400), and returns
// a function that builds the new view and swaps it in.
func (e *Engine) ReplaceService(service, path string) (func(), error) {
	e.rmu.Lock()
	r, err := e.ds.ReplaceService(e.view.Load().rates, service, path)
	if err != nil {
		e.rmu.Unlock()
		return nil, err
	}
	return func() {
		defer e.rmu.Unlock()
		e.view.Store(e.newView(r))
	}, nil
}

const none = uint8(255)

// scratch buffers per query, reused.
type scratch struct {
	tiers []uint8 // (location, class) → best tier over the shown methods, or none
	reach []bool  // location → reaches the zone with some class
	best  []uint8 // position in the category → best tier, or none
	buf   []promise.StockEntry
}

var scratchPool = sync.Pool{New: func() any { return &scratch{} }}

func grow[T any](s []T, n int) []T {
	if cap(s) < n {
		return make([]T, n)
	}
	return s[:n]
}

// Listing answers a /listing query (domain section 8), exactly like promise.Table.Listing.
func (e *Engine) Listing(q promise.Query) (promise.Result, *promise.Table, error) {
	var r promise.Result
	v := e.view.Load()
	t := v.table
	c, ok := e.ds.CatIndex[q.Category]
	if !ok {
		return r, t, &promise.RequestError{Code: "unknown_category"}
	}
	_, zone, err := t.Resolve(q.PostalCode)
	if err != nil {
		if err == promise.ErrInvalidPostalCode {
			return r, t, &promise.RequestError{Code: "invalid_postal_code"}
		}
		return r, t, &promise.RequestError{Code: "unknown_postal_code"}
	}
	sl := t.Slice(zone, q.Now)

	s := scratchPool.Get().(*scratch)
	defer scratchPool.Put(s)
	nLoc, nc := len(e.ds.Locations), t.Classes()
	s.tiers = grow(s.tiers, nLoc*nc)
	s.reach = grow(s.reach, nLoc)
	for l := 0; l < nLoc; l++ {
		s.reach[l] = false
		for k := 0; k < nc; k++ {
			best := none
			for m := 0; m < promise.NumMethods; m++ {
				if q.Methods != nil && !q.Methods[m] {
					continue
				}
				if o := sl.At(l, k, m); o.Set {
					if tier := uint8(promise.Tier(sl.Today, o.Date)); tier < best {
						best = tier
					}
				}
			}
			s.tiers[l*nc+k] = best
			if best != none {
				s.reach[l] = true
			}
		}
	}

	lo, hi := uint32(e.catStart[c]), uint32(e.catStart[c+1])
	s.best = grow(s.best, int(hi-lo))
	for i := range s.best {
		s.best[i] = none
	}
	cls := v.classAtPos

	e.mu.RLock()
	defer e.mu.RUnlock()
	for l := 0; l < nLoc; l++ {
		if !s.reach[l] {
			continue
		}
		row := s.tiers[l*nc : (l+1)*nc]
		it := e.bits[l].Iterator()
		it.AdvanceIfNeeded(lo)
		for it.HasNext() {
			p := it.Next()
			if p >= hi {
				break
			}
			if tier := row[cls[p]]; tier < s.best[p-lo] {
				s.best[p-lo] = tier
			}
		}
	}

	// Count, filter, sort and slice, as promise.Table.Listing does.
	filter := q.MaxTier >= 0 || q.Methods != nil
	var perRank [promise.MaxTier + 2]int
	kept := 0
	for i, b := range s.best {
		if b != none {
			r.TierCounts[b]++
		}
		if filter && (b == none || (q.MaxTier >= 0 && int(b) > q.MaxTier)) {
			s.best[i] = none - 1 // dropped
			continue
		}
		perRank[rank(b)]++
		kept++
	}
	r.Total = kept
	from := min(q.Offset, kept)
	to := min(from+q.Limit, kept)
	page := make([]int32, to-from)
	if !q.Fastest {
		k := 0
		for i, b := range s.best {
			if b == none-1 {
				continue
			}
			if k >= from && k < to {
				page[k-from] = e.skuAt[int(lo)+i]
			}
			k++
			if k >= to {
				break
			}
		}
	} else {
		var next [promise.MaxTier + 2]int
		for k := 1; k < len(next); k++ {
			next[k] = next[k-1] + perRank[k-1]
		}
		for i, b := range s.best {
			if b == none-1 {
				continue
			}
			k := rank(b)
			if pos := next[k]; pos >= from && pos < to {
				page[pos-from] = e.skuAt[int(lo)+i]
			}
			next[k]++
		}
	}
	r.Page = make([]promise.Item, len(page))
	for i, sku := range page {
		s.buf = e.stock.Entries(int(sku), s.buf[:0])
		r.Page[i] = sl.Item(t, int(sku), s.buf, q.Methods)
	}
	return r, t, nil
}

func rank(b uint8) int {
	if b == none {
		return promise.MaxTier + 1
	}
	return int(b)
}
