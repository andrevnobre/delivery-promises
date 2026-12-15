package main

import (
	"encoding/json"
	"fmt"
	"sync"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

// mapping: one document per SKU with its category, rank, stocked locations (for the
// page's items) and one integer_range field per (slot, method, tier).
func mapping(slots int) map[string]any {
	props := map[string]any{
		"cat":  map[string]any{"type": "keyword"},
		"rank": map[string]any{"type": "integer"},
		"locs": map[string]any{"type": "keyword", "index": false},
	}
	for s := 0; s < slots; s++ {
		for m := 0; m < promise.NumMethods; m++ {
			for t := 0; t <= promise.MaxTier; t++ {
				props[field(s, m, t)] = map[string]any{"type": "long_range"}
			}
		}
	}
	return map[string]any{
		"settings": map[string]any{
			"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "1s",
			"max_result_window": 1_000_000, "mapping.total_fields.limit": 10_000,
			"sort.field": []string{"cat", "rank"}, "sort.order": []string{"asc", "asc"},
		},
		"mappings": map[string]any{"dynamic": "strict", "properties": props},
	}
}

// doc renders one SKU's document.
func doc(ds *promise.Dataset, m *Materializer, cat, rank, sku int, entries []promise.StockEntry) []byte {
	d := map[string]any{"cat": ds.Categories[cat], "rank": rank}
	locs := []string{}
	for _, e := range entries {
		if e.Qty >= 1 {
			locs = append(locs, ds.Locations[e.Loc].ID)
		}
	}
	d["locs"] = locs
	for f, rs := range m.For(sku, entries) {
		vals := make([]map[string]int64, len(rs))
		for i, r := range rs {
			vals[i] = map[string]int64{"gte": r[0], "lte": r[1]}
		}
		d[f] = vals
	}
	b, _ := json.Marshal(d)
	return b
}

// position of every SKU: (category, rank).
type position struct{ cat, rank int }

func positions(ds *promise.Dataset) []position {
	p := make([]position, ds.SKUs.Len())
	for c, members := range ds.CatMembers {
		for r, sku := range members {
			p[sku] = position{c, r}
		}
	}
	return p
}

// BuildIndex creates `name` and loads every SKU's document.
func BuildIndex(o *OS, ds *promise.Dataset, m *Materializer, pos []position, name string, slots int) error {
	_ = o.JSON("DELETE", "/"+name, nil, nil)
	if err := o.JSON("PUT", "/"+name, mapping(slots), nil); err != nil {
		return err
	}
	jobs := make(chan []byte, 4)
	var first error
	var once sync.Once
	var wg sync.WaitGroup
	for w := 0; w < 4; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for b := range jobs {
				if err := o.Bulk("/"+name+"/_bulk", b); err != nil {
					once.Do(func() { first = err })
				}
			}
		}()
	}
	var buf []byte
	var entries []promise.StockEntry
	for sku := 0; sku < ds.SKUs.Len(); sku++ {
		entries = ds.Stock.Entries(sku, entries[:0])
		buf = appendIndex(buf, ds.SKUs.IDs.At(sku), doc(ds, m, pos[sku].cat, pos[sku].rank, sku, entries))
		if len(buf) > 20<<20 {
			jobs <- buf
			buf = nil
		}
	}
	if len(buf) > 0 {
		jobs <- buf
	}
	close(jobs)
	wg.Wait()
	if first != nil {
		return first
	}
	if err := o.JSON("POST", "/"+name+"/_refresh", nil, nil); err != nil {
		return err
	}
	var count struct{ Count int }
	if err := o.JSON("GET", "/"+name+"/_count", nil, &count); err != nil {
		return err
	}
	if count.Count != ds.SKUs.Len() {
		return fmt.Errorf("indexed %d of %d SKUs", count.Count, ds.SKUs.Len())
	}
	return nil
}

func appendIndex(buf []byte, id string, body []byte) []byte {
	meta, _ := json.Marshal(map[string]any{"index": map[string]any{"_id": id}})
	return append(append(append(append(buf, meta...), '\n'), body...), '\n')
}
