package promise

import (
	"math"
	"sort"
)

// Zones: postal keys where every rate table offers the same bands (services restricted
// at the key left out) and the destination has the same time zone and holidays
// (docs/promise-table.md; promise_ref.zones with include_area=True). Zone ids are in
// order of first appearance along the keys, as in the reference.
type Zones struct {
	Intervals Intervals // key → zone
	Leaf      []int32   // zone → a leaf area inside it
	Class     []int32   // zone → destination area class

	viewStart []int32 // zone → first view; len zones+1
	ViewSvc   []int16
	ViewLoc   []int16
	bandStart []int32 // view → first band; len views+1
	Bands     []int32 // rate row indexes, by weight_min within a view
}

func (z *Zones) Len() int { return len(z.Leaf) }

// Views of a zone: [from, to) into ViewSvc/ViewLoc.
func (z *Zones) Views(zone int) (int, int) { return int(z.viewStart[zone]), int(z.viewStart[zone+1]) }

// ViewBands of a view: rate row indexes.
func (z *Zones) ViewBands(v int) []int32 { return z.Bands[z.bandStart[v]:z.bandStart[v+1]] }

func (z *Zones) Find(key int64) (int, bool) {
	v, ok := z.Intervals.Find(key)
	return int(v), ok
}

type hash128 [2]uint64

func splitmix(x uint64) uint64 {
	x += 0x9e3779b97f4a7c15
	x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9
	x = (x ^ (x >> 27)) * 0x94d049bb133111eb
	return x ^ (x >> 31)
}

func (h hash128) add(x uint64) hash128 {
	return hash128{splitmix(h[0] ^ x), splitmix(h[1] ^ (x * 0x2545f4914f6cdd1d) ^ 0x632be59bd9b4e019)}
}

func (h hash128) xor(o hash128) hash128 { return hash128{h[0] ^ o[0], h[1] ^ o[1]} }

// BuildZones sweeps every range boundary. Per rate table the rows covering the current
// point are kept; a table's view hash is recomputed only when one of its rows starts or
// ends there. The zone signature is the XOR of the views of non-restricted services and
// the area class, so moving to the next point costs the tables touched, not all tables.
// 128-bit hashes make a collision (two different signatures, one zone) negligible; the
// zones are also checked against the reference's.
func BuildZones(ds *Dataset, r *Rates) *Zones {
	nSvc, nLoc := len(ds.Services), len(ds.Locations)
	tableOf := func(row int) int { return int(r.Service[row])*nLoc + int(r.Origin[row]) }
	nTables := nSvc * nLoc

	byStart := make([]int32, r.Len())
	byEnd := make([]int32, r.Len())
	for i := range byStart {
		byStart[i], byEnd[i] = int32(i), int32(i)
	}
	sort.Slice(byStart, func(a, b int) bool { return r.Start[byStart[a]] < r.Start[byStart[b]] })
	sort.Slice(byEnd, func(a, b int) bool { return r.End[byEnd[a]] < r.End[byEnd[b]] })

	// Small events: areas and restricted ranges. kind 0 = area (item = leaf), 1 = restricted (item = service).
	type ev struct {
		at         int64
		delta      int
		kind, item int
	}
	var small []ev
	for i := range ds.Areas.Leaves.Start {
		leaf := int(ds.Areas.Leaves.Value[i])
		small = append(small, ev{ds.Areas.Leaves.Start[i], +1, 0, leaf}, ev{ds.Areas.Leaves.End[i] + 1, -1, 0, leaf})
	}
	for s, svc := range ds.Services {
		for _, rg := range svc.Restricted {
			small = append(small, ev{rg[0], +1, 1, s}, ev{rg[1] + 1, -1, 1, s})
		}
	}
	sort.Slice(small, func(a, b int) bool { return small[a].at < small[b].at })

	active := make([][]int32, nTables) // rows covering the point, per table
	viewHash := make([]hash128, nTables)
	svcAcc := make([]hash128, nSvc)
	restricted := make([]int, nSvc)
	leafCount := map[int]int{}
	touched := make([]bool, nTables)
	var touchedList []int

	z := &Zones{}
	zoneOf := map[hash128]int32{}
	var lastSig hash128
	lastOpen := false
	z.viewStart = []int32{0}
	z.bandStart = []int32{0}

	snapshot := func(leaf int) {
		for t := 0; t < nTables; t++ {
			if len(active[t]) == 0 || restricted[t/nLoc] > 0 {
				continue
			}
			z.ViewSvc = append(z.ViewSvc, int16(t/nLoc))
			z.ViewLoc = append(z.ViewLoc, int16(t%nLoc))
			z.Bands = append(z.Bands, active[t]...)
			z.bandStart = append(z.bandStart, int32(len(z.Bands)))
		}
		z.viewStart = append(z.viewStart, int32(len(z.ViewSvc)))
		z.Leaf = append(z.Leaf, int32(leaf))
		z.Class = append(z.Class, ds.Areas.Class[leaf])
	}

	sortRows := func(rows []int32) {
		sort.Slice(rows, func(a, b int) bool {
			x, y := rows[a], rows[b]
			if r.WMin[x] != r.WMin[y] {
				return r.WMin[x] < r.WMin[y]
			}
			if r.WMax[x] != r.WMax[y] {
				return r.WMax[x] < r.WMax[y]
			}
			if r.Price[x] != r.Price[y] {
				return r.Price[x] < r.Price[y]
			}
			return r.Transit[x] < r.Transit[y]
		})
	}

	is, ie, ism := 0, 0, 0
	next := func() int64 {
		p := int64(math.MaxInt64)
		if is < len(byStart) {
			p = min(p, r.Start[byStart[is]])
		}
		if ie < len(byEnd) {
			p = min(p, r.End[byEnd[ie]]+1)
		}
		if ism < len(small) {
			p = min(p, small[ism].at)
		}
		return p
	}

	for p := next(); p != math.MaxInt64; {
		touchedList = touchedList[:0]
		touch := func(t int) {
			if !touched[t] {
				touched[t] = true
				touchedList = append(touchedList, t)
			}
		}
		for ie < len(byEnd) && r.End[byEnd[ie]]+1 == p {
			row := byEnd[ie]
			t := tableOf(int(row))
			rows := active[t]
			for k, x := range rows {
				if x == row {
					rows[k] = rows[len(rows)-1]
					active[t] = rows[:len(rows)-1]
					break
				}
			}
			touch(t)
			ie++
		}
		for is < len(byStart) && r.Start[byStart[is]] == p {
			row := byStart[is]
			t := tableOf(int(row))
			active[t] = append(active[t], row)
			touch(t)
			is++
		}
		for ism < len(small) && small[ism].at == p {
			e := small[ism]
			if e.kind == 0 {
				leafCount[e.item] += e.delta
				if leafCount[e.item] == 0 {
					delete(leafCount, e.item)
				}
			} else {
				restricted[e.item] += e.delta
			}
			ism++
		}
		for _, t := range touchedList {
			touched[t] = false
			old := viewHash[t]
			var h hash128
			if len(active[t]) > 0 {
				sortRows(active[t])
				h = hash128{uint64(t) + 1, uint64(t) + 7}
				for _, x := range active[t] {
					h = h.add(uint64(r.WMin[x])<<32 | uint64(uint32(r.WMax[x])))
					h = h.add(uint64(r.Price[x])<<32 | uint64(uint16(r.Transit[x])))
				}
			}
			viewHash[t] = h
			s := t / nLoc
			svcAcc[s] = svcAcc[s].xor(old).xor(h)
		}

		nextP := next()
		if len(leafCount) == 0 {
			lastOpen = false
			p = nextP
			continue
		}
		var leaf int
		for l := range leafCount {
			leaf = l
		}
		sig := hash128{0x5bd1e995, 0x1b873593}.add(uint64(ds.Areas.Class[leaf]) + 1)
		for s := 0; s < nSvc; s++ {
			if restricted[s] == 0 {
				sig = sig.xor(svcAcc[s])
			}
		}
		end := nextP - 1
		if nextP == math.MaxInt64 {
			end = p // cannot happen inside an area: its own end is a later point
		}
		id, ok := zoneOf[sig]
		if !ok {
			id = int32(len(z.Leaf))
			zoneOf[sig] = id
			snapshot(leaf)
		}
		n := len(z.Intervals.Start)
		if lastOpen && sig == lastSig && z.Intervals.End[n-1] == p-1 {
			z.Intervals.End[n-1] = end
		} else {
			z.Intervals.Start = append(z.Intervals.Start, p)
			z.Intervals.End = append(z.Intervals.End, end)
			z.Intervals.Value = append(z.Intervals.Value, id)
		}
		lastSig, lastOpen = sig, true
		p = nextP
	}
	return z
}
