package promise

import (
	"sort"
	"sync/atomic"
	"time"
)

// Option is one way to deliver: the section 7 comparison tuple. Location and service
// are indexes into id-sorted slices, so comparing indexes compares ids.
type Option struct {
	Date     Day
	Price    int32
	Priority int16
	Loc      int16
	Svc      int16
	Set      bool
}

// Less: earliest date, then lowest price, priority, location id, service id.
func (a Option) Less(b Option) bool {
	if !b.Set {
		return a.Set
	}
	if !a.Set {
		return false
	}
	if a.Date != b.Date {
		return a.Date < b.Date
	}
	if a.Price != b.Price {
		return a.Price < b.Price
	}
	if a.Priority != b.Priority {
		return a.Priority < b.Priority
	}
	if a.Loc != b.Loc {
		return a.Loc < b.Loc
	}
	return a.Svc < b.Svc
}

// Table: zones (with the R layer as their views), weight classes, and a cache of the
// date chain (D). E is computed per query by Slice. Immutable once built: a rate change
// builds a new Table.
type Table struct {
	DS    *Dataset
	Rates *Rates
	Zones *Zones

	edges    [][]int32 // service → sorted band edges
	ClassOf  []uint8   // SKU → weight class
	classPos [][]int   // class → per service, position among the edges
	classLo  [][]int64 // class → per service, (lo, hi]: the weights the class stands for
	classHi  [][]int64

	// arrivals: per (location, service), the dates by transit days for each start day
	// seen so far. Read without locks; a miss computes a whole run and appends a copy.
	arrivals   []atomic.Pointer[[]arrivalRun]
	maxTransit []int // per service
}

type arrivalRun struct {
	start Day
	days  []Day // index: transit days
}

const inf = int64(1) << 62

func NewTable(ds *Dataset, r *Rates) *Table {
	t := &Table{DS: ds, Rates: r, Zones: BuildZones(ds, r)}
	nSvc := len(ds.Services)
	t.arrivals = make([]atomic.Pointer[[]arrivalRun], len(ds.Locations)*nSvc)
	t.maxTransit = make([]int, nSvc)
	for i := 0; i < r.Len(); i++ {
		t.maxTransit[r.Service[i]] = max(t.maxTransit[r.Service[i]], int(r.Transit[i]))
	}
	sets := make([]map[int32]bool, nSvc)
	for s := range sets {
		sets[s] = map[int32]bool{}
	}
	for i := 0; i < r.Len(); i++ {
		sets[r.Service[i]][r.WMin[i]] = true
		sets[r.Service[i]][r.WMax[i]] = true
	}
	t.edges = make([][]int32, nSvc)
	for s, set := range sets {
		for e := range set {
			t.edges[s] = append(t.edges[s], e)
		}
		sort.Slice(t.edges[s], func(a, b int) bool { return t.edges[s][a] < t.edges[s][b] })
	}
	t.classify()
	return t
}

// classify: per SKU and service, p = position of the billable weight among the edges
// (edges[p-1] < weight <= edges[p]); the tuple over services is the weight class.
func (t *Table) classify() {
	ds := t.DS
	n := ds.SKUs.Len()
	t.ClassOf = make([]uint8, n)
	ids := map[string]uint8{}
	key := make([]byte, len(ds.Services))
	for i := 0; i < n; i++ {
		for s := range ds.Services {
			w := ds.SKUs.BillableWeight(i, &ds.Services[s])
			e := t.edges[s]
			key[s] = byte(sort.Search(len(e), func(k int) bool { return int64(e[k]) >= w }))
		}
		c, ok := ids[string(key)]
		if !ok {
			if len(ids) == 255 {
				panic("more than 255 weight classes")
			}
			c = uint8(len(ids))
			ids[string(key)] = c
			pos := make([]int, len(key))
			lo := make([]int64, len(key))
			hi := make([]int64, len(key))
			for s, p := range key {
				pos[s] = int(p)
				lo[s], hi[s] = -inf, inf
				if p > 0 {
					lo[s] = int64(t.edges[s][p-1])
				}
				if int(p) < len(t.edges[s]) {
					hi[s] = int64(t.edges[s][p])
				}
			}
			t.classPos = append(t.classPos, pos)
			t.classLo = append(t.classLo, lo)
			t.classHi = append(t.classHi, hi)
		}
		t.ClassOf[i] = c
	}
}

func (t *Table) Classes() int { return len(t.classPos) }

// arrival: steps 2 to 4 (no destination yet), cached per (location, service, start day).
func (t *Table) arrival(loc, svc int, start Day, transit int) Day {
	p := &t.arrivals[loc*len(t.DS.Services)+svc]
	if runs := p.Load(); runs != nil {
		for _, r := range *runs {
			if r.start == start {
				return r.days[transit]
			}
		}
	}
	ds := t.DS
	l, s := &ds.Locations[loc], &ds.Services[svc]
	locOK := func(d Day) bool { return ds.locationBusinessDay(d, l) }
	carOK := func(d Day) bool { return ds.carrierWorkingDay(d, s) }
	ready := moveForward(start, l.Handling, locOK)
	dispatch := ready
	if !carOK(ready) {
		dispatch = nextDayWhere(ready, carOK)
	}
	run := arrivalRun{start: start, days: make([]Day, t.maxTransit[svc]+1)}
	run.days[0] = dispatch
	for k := 1; k < len(run.days); k++ {
		run.days[k] = nextDayWhere(run.days[k-1], carOK)
	}
	for {
		old := p.Load()
		var next []arrivalRun
		if old != nil {
			next = append(next, *old...)
		}
		next = append(next, run)
		if p.CompareAndSwap(old, &next) {
			return run.days[transit]
		}
	}
}

// delivery: step 5 on top of the cached arrival.
func (t *Table) delivery(loc, svc int, start Day, transit int, dest int) Day {
	a := t.arrival(loc, svc, start, transit)
	ds := t.DS
	if !ds.Areas.HolidayAt(a, dest) {
		return a
	}
	s := &ds.Services[svc]
	return nextDayWhere(a, func(d Day) bool { return ds.carrierWorkingDay(d, s) && !ds.Areas.HolidayAt(d, dest) })
}

// Slice is E for one query: per (location, weight class, method), the best option from
// that location at the query's zone and now.
type Slice struct {
	Zone   int
	Dest   int // leaf area of the destination
	Today  Day // at the destination
	nClass int
	best   []Option
}

func (sl *Slice) At(loc, class, method int) Option {
	return sl.best[(loc*sl.nClass+class)*NumMethods+method]
}

// Slice builds E for a zone at now.
func (t *Table) Slice(zone int, now time.Time) *Slice {
	ds, z := t.DS, t.Zones
	dest := int(z.Leaf[zone])
	nc := t.Classes()
	sl := &Slice{Zone: zone, Dest: dest, Today: ds.Today(now, dest), nClass: nc, best: make([]Option, len(ds.Locations)*nc*NumMethods)}
	starts := make([]Day, len(ds.Locations))
	have := make([]bool, len(ds.Locations))
	from, to := z.Views(zone)
	for v := from; v < to; v++ {
		loc, svc := int(z.ViewLoc[v]), int(z.ViewSvc[v])
		if !have[loc] {
			starts[loc] = ds.StartDay(&ds.Locations[loc], now)
			have[loc] = true
		}
		l, s := &ds.Locations[loc], &ds.Services[svc]
		bands := z.ViewBands(v)
		for c := 0; c < nc; c++ {
			lo, hi := t.classLo[c][svc], t.classHi[c][svc]
			for _, row := range bands {
				if int64(t.Rates.WMin[row]) <= lo && hi <= int64(t.Rates.WMax[row]) {
					o := Option{
						Date:     t.delivery(loc, svc, starts[loc], int(t.Rates.Transit[row]), dest),
						Price:    t.Rates.Price[row],
						Priority: int16(l.Priority),
						Loc:      int16(loc),
						Svc:      int16(svc),
						Set:      true,
					}
					k := (loc*nc+c)*NumMethods + s.Method
					if o.Less(sl.best[k]) {
						sl.best[k] = o
					}
					break // rows never overlap: one band holds the class
				}
			}
		}
	}
	return sl
}

// Promise of one SKU from the slice: per method the smallest option over its stocked
// locations. Entries with quantity < 1 don't count.
func (sl *Slice) Promise(class int, stock []StockEntry) [NumMethods]Option {
	var out [NumMethods]Option
	for _, e := range stock {
		if e.Qty < 1 {
			continue
		}
		base := (int(e.Loc)*sl.nClass + class) * NumMethods
		for m := 0; m < NumMethods; m++ {
			if o := sl.best[base+m]; o.Less(out[m]) {
				out[m] = o
			}
		}
	}
	return out
}

// Edges of a service's weight bands, sorted. Band p holds the weights in
// (edges[p-1], edges[p]]; a rate row covers the bands between its weight_min and weight_max.
func (t *Table) Edges(svc int) []int32 { return t.edges[svc] }

// Offers calls fn for every rate row offered at the zone (one per location, service and
// band), with its delivery date at now. Restricted services are already left out.
func (t *Table) Offers(zone int, now time.Time, fn func(loc, svc int, row int32, date Day)) {
	ds, z := t.DS, t.Zones
	dest := int(z.Leaf[zone])
	starts := map[int]Day{}
	from, to := z.Views(zone)
	for v := from; v < to; v++ {
		loc, svc := int(z.ViewLoc[v]), int(z.ViewSvc[v])
		start, ok := starts[loc]
		if !ok {
			start = ds.StartDay(&ds.Locations[loc], now)
			starts[loc] = start
		}
		for _, row := range z.ViewBands(v) {
			fn(loc, svc, row, t.delivery(loc, svc, start, int(t.Rates.Transit[row]), dest))
		}
	}
}
