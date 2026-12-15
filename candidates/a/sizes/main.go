// Command sizes measures what a fully materialized index (candidate A) would hold, for
// DESIGN.md: slots in the run's day, distinct stock profiles, and the size of each
// per-document representation on a sample of SKUs.
//
//	go run ./sizes ../../data/generated/M-42
package main

import (
	"fmt"
	"math/rand"
	"os"
	"sort"
	"strings"
	"time"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

func main() {
	ds, err := promise.Load(os.Args[1])
	if err != nil {
		panic(err)
	}
	t := promise.NewTable(ds, &ds.Rates)
	from := time.Date(2027, 3, 8, 8, 0, 0, 0, time.FixedZone("", -3*3600))
	to := from.Add(24 * time.Hour)

	// Slot boundaries: every minute where a location's start day or a destination's
	// "today" changes. The state is the vector of both.
	tzs := map[string]*time.Location{}
	for leaf, name := range ds.Areas.TZName {
		if name != "" && ds.Areas.TZ[leaf] != nil {
			tzs[name] = ds.Areas.TZ[leaf]
		}
	}
	state := func(now time.Time) string {
		var b strings.Builder
		for i := range ds.Locations {
			fmt.Fprint(&b, ds.StartDay(&ds.Locations[i], now), ",")
		}
		names := make([]string, 0, len(tzs))
		for n := range tzs {
			names = append(names, n)
		}
		sort.Strings(names)
		for _, n := range names {
			fmt.Fprint(&b, promise.DayOf(now.In(tzs[n])), ",")
		}
		return b.String()
	}
	var slots []time.Time // a representative instant per slot
	prev := ""
	for now := from; now.Before(to); now = now.Add(time.Minute) {
		if s := state(now); s != prev {
			slots = append(slots, now)
			prev = s
		}
	}
	fmt.Printf("%s\nslots in the day: %d (starting %v)\n", ds, len(slots), fmtTimes(slots))

	// Profiles: (stocked locations, weight class).
	type profile struct {
		key  string
		locs []int
		cls  int
		docs int
	}
	profiles := map[string]*profile{}
	var buf []promise.StockEntry
	var stocked []int
	for sku := 0; sku < ds.SKUs.Len(); sku++ {
		buf = ds.Stock.Entries(sku, buf[:0])
		var locs []int
		for _, e := range buf {
			if e.Qty >= 1 {
				locs = append(locs, int(e.Loc))
			}
		}
		if len(locs) == 0 {
			continue
		}
		stocked = append(stocked, sku)
		sort.Ints(locs)
		k := fmt.Sprint(locs, t.ClassOf[sku])
		p := profiles[k]
		if p == nil {
			p = &profile{key: k, locs: locs, cls: int(t.ClassOf[sku])}
			profiles[k] = p
		}
		p.docs++
	}
	fmt.Printf("SKUs with stock: %d of %d; distinct profiles: %d\n", len(stocked), ds.SKUs.Len(), len(profiles))

	// Per sampled SKU: tier per (slot, zone, method). Zones in key order, for runs.
	z := t.Zones
	order := z.Intervals.Value // zone of each interval, in key order
	rng := rand.New(rand.NewSource(7))
	sample := 300
	var cells, deliverable, runs float64
	slices := make([][]*promise.Slice, len(slots))
	for s, now := range slots {
		slices[s] = make([]*promise.Slice, z.Len())
		for zone := 0; zone < z.Len(); zone++ {
			slices[s][zone] = t.Slice(zone, now)
		}
	}
	for i := 0; i < sample; i++ {
		sku := stocked[rng.Intn(len(stocked))]
		buf = ds.Stock.Entries(sku, buf[:0])
		cls := int(t.ClassOf[sku])
		for s := range slots {
			for m := 0; m < promise.NumMethods; m++ {
				last := -2
				for _, zone := range order {
					sl := slices[s][zone]
					tier := -1
					for _, e := range buf {
						if e.Qty < 1 {
							continue
						}
						if o := sl.At(int(e.Loc), cls, m); o.Set {
							if x := promise.Tier(sl.Today, o.Date); tier < 0 || x < tier {
								tier = x
							}
						}
					}
					if tier != last {
						runs++
						last = tier
					}
				}
				for zone := 0; zone < z.Len(); zone++ {
					cells++
					sl := slices[s][zone]
					for _, e := range buf {
						if o := sl.At(int(e.Loc), cls, m); e.Qty >= 1 && o.Set {
							deliverable++
							break
						}
					}
				}
			}
		}
	}
	n := float64(len(stocked))
	per := func(x float64) float64 { return x / float64(sample) }
	fmt.Printf("per SKU (mean of %d): cells (slot × zone × method) %.0f, deliverable %.0f, key ranges of constant tier %.0f\n",
		sample, per(cells), per(deliverable), per(runs))
	fmt.Printf("whole catalog: tier tokens %.3g, key ranges %.3g\n", per(deliverable)*n, per(runs)*n)
	fmt.Printf("per profile instead of per SKU: tokens %.3g, key ranges %.3g\n", per(deliverable)*float64(len(profiles)), per(runs)*float64(len(profiles)))
}

func fmtTimes(ts []time.Time) string {
	var s []string
	for _, t := range ts {
		s = append(s, t.Format("15:04"))
	}
	return strings.Join(s, " ")
}
