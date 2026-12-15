package main

import (
	"encoding/json"
	"fmt"
	"strconv"
	"sync"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

const index = "skus"

// Mapping: one document per SKU. locs holds the locations with stock >= 1; w<s> is the
// billable weight with service s's cubic divisor (s = index in the id-sorted services).
// Neither depends on rate tables, so a rate table change never reindexes.
func mapping(ds *promise.Dataset) map[string]any {
	props := map[string]any{
		"cat":  map[string]any{"type": "keyword"},
		"rank": map[string]any{"type": "integer"},
		"locs": map[string]any{"type": "keyword"},
		"cl":   map[string]any{"type": "keyword"}, // "<category>|<location>" per stocked location
	}
	for s := range ds.Services {
		props["w"+strconv.Itoa(s)] = map[string]any{"type": "integer"}
	}
	return map[string]any{
		"settings": map[string]any{
			"number_of_shards":   1,
			"number_of_replicas": 0,
			"refresh_interval":   "1s",
			"max_result_window":  1_000_000, // probes page deep into big categories
			"sort.field":         []string{"cat", "rank"},
			"sort.order":         []string{"asc", "asc"},
		},
		"mappings": map[string]any{"dynamic": "strict", "properties": props},
	}
}

// updateScript applies one stock event to a document's locs.
const updateScript = `String k = ctx._source.cat + '|' + params.l; if (params.on) { if (!ctx._source.locs.contains(params.l)) { ctx._source.locs.add(params.l); ctx._source.cl.add(k) } } else { ctx._source.locs.removeIf(x -> x == params.l); ctx._source.cl.removeIf(x -> x == k) }`

// Build creates the index and loads every SKU, in category and relevance order.
func Build(o *OS, ds *promise.Dataset) error {
	_ = o.JSON("DELETE", "/"+index, nil, nil)
	if err := o.JSON("PUT", "/"+index, mapping(ds), nil); err != nil {
		return err
	}
	if err := o.JSON("PUT", "/_scripts/stock", map[string]any{"script": map[string]any{"lang": "painless", "source": updateScript}}, nil); err != nil {
		return err
	}
	jobs := make(chan []byte, 8)
	errs := make(chan error, 8)
	var wg sync.WaitGroup
	for w := 0; w < 4; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for b := range jobs {
				if err := o.Bulk("/"+index+"/_bulk", b); err != nil {
					select {
					case errs <- err:
					default:
					}
				}
			}
		}()
	}
	var buf []byte
	var entries []promise.StockEntry
	n := 0
	for c, members := range ds.CatMembers {
		for rank, sku := range members {
			entries = ds.Stock.Entries(int(sku), entries[:0])
			locs, cl := []string{}, []string{}
			for _, e := range entries {
				if e.Qty >= 1 {
					locs = append(locs, ds.Locations[e.Loc].ID)
					cl = append(cl, ds.Categories[c]+"|"+ds.Locations[e.Loc].ID)
				}
			}
			doc := map[string]any{"cat": ds.Categories[c], "rank": rank, "locs": locs, "cl": cl}
			for s := range ds.Services {
				doc["w"+strconv.Itoa(s)] = ds.SKUs.BillableWeight(int(sku), &ds.Services[s])
			}
			meta, _ := json.Marshal(map[string]any{"index": map[string]any{"_id": ds.SKUs.IDs.At(int(sku))}})
			body, _ := json.Marshal(doc)
			buf = append(append(append(append(buf, meta...), '\n'), body...), '\n')
			if n++; n%5000 == 0 {
				jobs <- buf
				buf = nil
			}
		}
	}
	if len(buf) > 0 {
		jobs <- buf
	}
	close(jobs)
	wg.Wait()
	select {
	case err := <-errs:
		return err
	default:
	}
	if err := o.JSON("POST", "/"+index+"/_refresh", nil, nil); err != nil {
		return err
	}
	var count struct{ Count int }
	if err := o.JSON("GET", "/"+index+"/_count", nil, &count); err != nil {
		return err
	}
	if count.Count != ds.SKUs.Len() {
		return fmt.Errorf("indexed %d of %d SKUs", count.Count, ds.SKUs.Len())
	}
	return nil
}

// ApplyEvents sends a validated batch as scripted updates, in order.
func ApplyEvents(o *OS, ds *promise.Dataset, events []promise.Event) error {
	var buf []byte
	for _, e := range events {
		meta, _ := json.Marshal(map[string]any{"update": map[string]any{"_id": ds.SKUs.IDs.At(e.SKU)}})
		body, _ := json.Marshal(map[string]any{"script": map[string]any{"id": "stock", "params": map[string]any{"l": ds.Locations[e.Loc].ID, "on": e.Qty >= 1}}})
		buf = append(append(append(append(buf, meta...), '\n'), body...), '\n')
	}
	return o.Bulk("/"+index+"/_bulk", buf)
}
