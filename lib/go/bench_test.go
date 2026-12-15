package promise

import (
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"testing"
	"time"
)

// TestLoadCost reports load time, table build time and heap for a scale (PROMISE_SCALE, default M-42).
func TestLoadCost(t *testing.T) {
	name := os.Getenv("PROMISE_SCALE")
	if name == "" {
		t.Skip("set PROMISE_SCALE")
	}
	t0 := time.Now()
	ds := dataset(t, name)
	load := time.Since(t0)
	t0 = time.Now()
	table := NewTable(ds, &ds.Rates)
	build := time.Since(t0)
	runtime.GC()
	var m runtime.MemStats
	runtime.ReadMemStats(&m)
	t.Logf("%s: load %s, table %s (%d zones, %d weight classes), heap %.2f GB",
		ds, load.Round(time.Millisecond), build.Round(time.Millisecond), table.Zones.Len(), table.Classes(), float64(m.HeapAlloc)/1e9)

	queries := readLines(t, filepath.Join(root, "data", "workloads", name, "correctness.jsonl"))
	var took []time.Duration
	for pass := 0; pass < 2; pass++ { // the first pass fills the date cache
		took = took[:0]
		for _, line := range queries {
			var c struct {
				Query json.RawMessage `json:"query"`
			}
			json.Unmarshal(line, &c)
			t0 := time.Now()
			q, err := ParseQuery(c.Query)
			if err == nil {
				if r, err := table.Listing(q, ds.Stock); err == nil {
					table.AppendJSON(nil, r)
				}
			}
			took = append(took, time.Since(t0))
		}
	}
	sort.Slice(took, func(a, b int) bool { return took[a] < took[b] })
	p := func(q float64) time.Duration { return took[int(q*float64(len(took)-1))].Round(time.Microsecond) }
	t.Logf("one query, one thread: p50 %s, p90 %s, p99 %s, max %s", p(0.5), p(0.9), p(0.99), took[len(took)-1].Round(time.Microsecond))
}
