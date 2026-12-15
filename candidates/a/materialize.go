package main

import (
	"fmt"
	"sort"
	"strings"
	"sync"
	"time"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

// Slots of the materialized window: the instants where some location's start day or
// some destination's "today" changes. Within a slot every tier is fixed, so a document
// can carry its tiers per slot.
type Slots struct {
	mu     sync.RWMutex
	ds     *promise.Dataset
	tzs    []*time.Location
	states map[string]int
	At     []time.Time // a representative instant per slot
}

func (s *Slots) state(now time.Time) string {
	var b strings.Builder
	for i := range s.ds.Locations {
		fmt.Fprint(&b, s.ds.StartDay(&s.ds.Locations[i], now), ",")
	}
	for _, tz := range s.tzs {
		fmt.Fprint(&b, promise.DayOf(now.In(tz)), ",")
	}
	return b.String()
}

// NewSlots scans the window minute by minute (cutoffs are whole minutes).
func NewSlots(ds *promise.Dataset, from time.Time, length time.Duration) *Slots {
	s := &Slots{ds: ds, states: map[string]int{}}
	names := map[string]*time.Location{}
	for leaf, n := range ds.Areas.TZName {
		if n != "" && ds.Areas.TZ[leaf] != nil {
			names[n] = ds.Areas.TZ[leaf]
		}
	}
	keys := make([]string, 0, len(names))
	for n := range names {
		keys = append(keys, n)
	}
	sort.Strings(keys)
	for _, n := range keys {
		s.tzs = append(s.tzs, names[n])
	}
	for now := from; now.Before(from.Add(length)); now = now.Add(time.Minute) {
		st := s.state(now)
		if _, ok := s.states[st]; !ok {
			s.states[st] = len(s.At)
			s.At = append(s.At, now)
		}
	}
	return s
}

// Of returns the slot of an instant, or -1 if it isn't materialized.
func (s *Slots) Of(now time.Time) int {
	st := s.state(now)
	s.mu.RLock()
	defer s.mu.RUnlock()
	if i, ok := s.states[st]; ok {
		return i
	}
	return -1
}

// Add the slot of an instant (a no-op if it's there).
func (s *Slots) Add(now time.Time) {
	st := s.state(now)
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, ok := s.states[st]; !ok {
		s.states[st] = len(s.At)
		s.At = append(s.At, now)
	}
}

// Instants: a copy of the representative instants.
func (s *Slots) Instants() []time.Time {
	s.mu.RLock()
	defer s.mu.RUnlock()
	return append([]time.Time(nil), s.At...)
}

// Ranges of one stock profile: per (slot, method, tier), the postal key ranges where
// the profile's best offer has that tier. Adjacent zones with the same tier merge, and
// so do zones separated only by keys outside every area (those are errors anyway).
type Ranges map[string][][2]int64

func field(slot, method, tier int) string { return fmt.Sprintf("r%d_%d_%d", slot, method, tier) }

// Materializer computes and caches Ranges per profile for one promise table.
type Materializer struct {
	t      *promise.Table
	slots  *Slots
	slices [][]*promise.Slice // slot → zone → slice
	mu     sync.Mutex
	cache  map[string]Ranges
}

func NewMaterializer(t *promise.Table, slots *Slots) *Materializer {
	m := &Materializer{t: t, slots: slots, cache: map[string]Ranges{}}
	at := slots.Instants()
	m.slices = make([][]*promise.Slice, len(at))
	var wg sync.WaitGroup
	for s, now := range at {
		m.slices[s] = make([]*promise.Slice, t.Zones.Len())
		wg.Add(1)
		go func(s int, now time.Time) {
			defer wg.Done()
			for z := range m.slices[s] {
				m.slices[s][z] = t.Slice(z, now)
			}
		}(s, now)
	}
	wg.Wait()
	return m
}

func profileKey(locs []int, cls int) string { return fmt.Sprint(locs, cls) }

// For returns the ranges of the SKU's profile (stocked locations and weight class).
func (m *Materializer) For(sku int, entries []promise.StockEntry) Ranges {
	var locs []int
	for _, e := range entries {
		if e.Qty >= 1 {
			locs = append(locs, int(e.Loc))
		}
	}
	sort.Ints(locs)
	cls := int(m.t.ClassOf[sku])
	key := profileKey(locs, cls)
	m.mu.Lock()
	r, ok := m.cache[key]
	m.mu.Unlock()
	if ok {
		return r
	}
	r = Ranges{}
	iv := m.t.Zones.Intervals
	for s := range m.slices {
		for meth := 0; meth < promise.NumMethods; meth++ {
			last, start, end := -2, int64(0), int64(0)
			flush := func() {
				if last >= 0 {
					f := field(s, meth, last)
					r[f] = append(r[f], [2]int64{start, end})
				}
			}
			for i, zone := range iv.Value {
				sl := m.slices[s][zone]
				tier := -1
				for _, l := range locs {
					if o := sl.At(l, cls, meth); o.Set {
						if x := promise.Tier(sl.Today, o.Date); tier < 0 || x < tier {
							tier = x
						}
					}
				}
				if tier == last {
					end = iv.End[i]
					continue
				}
				flush()
				last, start, end = tier, iv.Start[i], iv.End[i]
			}
			flush()
		}
	}
	m.mu.Lock()
	m.cache[key] = r
	m.mu.Unlock()
	return r
}
