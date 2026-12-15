package main

import (
	"bufio"
	"encoding/json"
	"os"
	"path/filepath"
	"sort"
	"testing"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

// TestFilterSizes reports how big the per-query filters get (PROMISE_SCALE, e.g. L-42):
// terms (location ids) across all tiers and bands, and the score query's JSON size.
func TestFilterSizes(t *testing.T) {
	name := os.Getenv("PROMISE_SCALE")
	if name == "" {
		t.Skip("set PROMISE_SCALE")
	}
	ds, err := promise.Load(filepath.Join("..", "..", "data", "generated", name))
	if err != nil {
		t.Fatal(err)
	}
	table := promise.NewTable(ds, &ds.Rates)
	f, err := os.Open(filepath.Join("..", "..", "data", "workloads", name, "correctness.jsonl"))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	var terms, clauses, bytes []int
	sc := bufio.NewScanner(f)
	for n := 0; sc.Scan() && n < 500; n++ {
		var c struct{ Query json.RawMessage }
		json.Unmarshal(sc.Bytes(), &c)
		q, err := promise.ParseQuery(c.Query)
		if err != nil {
			continue
		}
		_, zone, err := table.Resolve(q.PostalCode)
		if err != nil {
			continue
		}
		lv := levels(table, zone, q.Now, q.Methods)
		nt, nc := 0, 0
		for _, bands := range lv {
			for _, locs := range bands {
				nt += len(locs)
				nc++
			}
		}
		b, _ := json.Marshal(scoreQuery(table, q.Category, lv))
		terms, clauses, bytes = append(terms, nt), append(clauses, nc), append(bytes, len(b))
	}
	p := func(x []int, q float64) int { sort.Ints(x); return x[int(q*float64(len(x)-1))] }
	t.Logf("%s over %d queries: terms p50 %d max %d; (tier, band) clauses p50 %d max %d; score query JSON p50 %d B max %d B",
		name, len(terms), p(terms, 0.5), p(terms, 1), p(clauses, 0.5), p(clauses, 1), p(bytes, 0.5), p(bytes, 1))
}
