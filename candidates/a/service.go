package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"math"
	"sync"
	"sync/atomic"
	"time"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

// view: the promise table, its materializer and the index built from them. Swapped whole.
type view struct {
	table *promise.Table
	mat   *Materializer
	index string
}

type Service struct {
	os    *OS
	ds    *promise.Dataset
	slots *Slots
	pos   []position
	view  atomic.Pointer[view]

	build   sync.Mutex   // one rebuild at a time
	mu      sync.Mutex   // stock events and index swaps
	pending map[int]bool // SKUs changed while a new index is being built
	gen     int          // index generation
}

var errNotMaterialized = &promise.RequestError{Code: "not_materialized"}

type searchResponse struct {
	Hits struct {
		Total struct{ Value int } `json:"total"`
		Hits  []struct {
			ID     string `json:"_id"`
			Source struct {
				Locs []string `json:"locs"`
			} `json:"_source"`
		} `json:"hits"`
	} `json:"hits"`
	Aggregations struct {
		Scores struct {
			Buckets []struct {
				Key      float64 `json:"key"`
				DocCount int     `json:"doc_count"`
			} `json:"buckets"`
		} `json:"scores"`
	} `json:"aggregations"`
	Error json.RawMessage `json:"error"`
}

// Listing: the score of a document is 11 - (its materialized best tier at the query's
// slot and postal key), from range fields; then the same two searches as B.
func (s *Service) Listing(q promise.Query) (promise.Result, *promise.Table, error) {
	var r promise.Result
	v := s.view.Load()
	t := v.table
	if _, ok := s.ds.CatIndex[q.Category]; !ok {
		return r, t, &promise.RequestError{Code: "unknown_category"}
	}
	key, zone, err := t.Resolve(q.PostalCode)
	if err != nil {
		if errors.Is(err, promise.ErrInvalidPostalCode) {
			return r, t, &promise.RequestError{Code: "invalid_postal_code"}
		}
		return r, t, &promise.RequestError{Code: "unknown_postal_code"}
	}
	slot := s.slots.Of(q.Now)
	if slot < 0 {
		// Outside the materialized day: materialize this slot for every document first.
		if err := s.MaterializeAt(q.Now); err != nil {
			return r, t, err
		}
		if slot = s.slots.Of(q.Now); slot < 0 {
			return r, t, errNotMaterialized
		}
		v = s.view.Load()
		t = v.table
	}
	mt, filtered := promise.MaxTier, q.MaxTier >= 0 || q.Methods != nil
	if q.MaxTier >= 0 {
		mt = q.MaxTier
	}
	var tiers, upTo []any // per tier its clauses; upTo: any clause of tiers <= mt
	for tier := 0; tier <= promise.MaxTier; tier++ {
		var should []any
		for m := 0; m < promise.NumMethods; m++ {
			if q.Methods == nil || q.Methods[m] {
				should = append(should, map[string]any{"term": map[string]any{field(slot, m, tier): key}})
			}
		}
		if tier <= mt {
			upTo = append(upTo, should...)
		}
		tiers = append(tiers, map[string]any{"constant_score": map[string]any{
			"filter": map[string]any{"bool": map[string]any{"should": should, "minimum_should_match": 1}},
			"boost":  promise.MaxTier + 1 - tier,
		}})
	}
	catFilter := map[string]any{"term": map[string]any{"cat": q.Category}}
	query := map[string]any{"bool": map[string]any{
		"filter": []any{catFilter},
		"should": []any{map[string]any{"dis_max": map[string]any{"queries": tiers, "tie_breaker": 0}}},
	}}
	counts := map[string]any{
		"size": 0, "query": query, "track_total_hits": true,
		"aggs": map[string]any{"scores": map[string]any{"histogram": map[string]any{"script": map[string]any{"source": "_score"}, "interval": 1, "min_doc_count": 1}}},
	}
	// As in B after tuning: the page scores only to sort by tier, and its total comes from
	// the counts; the index is sorted by (cat, rank), so a rank-sorted page stops early.
	page := map[string]any{"from": q.Offset, "size": q.Limit, "track_total_hits": false, "_source": []string{"locs"}}
	switch {
	case q.Fastest:
		page["query"] = query
		if filtered {
			page["min_score"] = float64(promise.MaxTier+1-mt) - 0.5
		}
		page["sort"] = []any{map[string]any{"_score": "desc"}, map[string]any{"rank": "asc"}}
	case filtered:
		var f any = map[string]any{"match_none": map[string]any{}}
		if len(upTo) > 0 {
			f = map[string]any{"bool": map[string]any{"should": upTo, "minimum_should_match": 1}}
		}
		page["query"] = map[string]any{"bool": map[string]any{"filter": []any{catFilter, f}}}
		page["sort"] = []any{map[string]any{"rank": "asc"}}
	default:
		page["query"] = catFilter
		page["sort"] = []any{map[string]any{"rank": "asc"}}
	}
	var body []byte
	for _, part := range []any{map[string]any{}, counts, map[string]any{}, page} {
		b, _ := json.Marshal(part)
		body = append(append(body, b...), '\n')
	}
	var resp struct{ Responses []searchResponse }
	if err := s.os.Do("POST", "/"+v.index+"/_msearch", "application/x-ndjson", body, &resp); err != nil {
		return r, t, err
	}
	if len(resp.Responses) != 2 || resp.Responses[0].Error != nil || resp.Responses[1].Error != nil {
		return r, t, fmt.Errorf("msearch: %+v", resp.Responses)
	}
	for _, b := range resp.Responses[0].Aggregations.Scores.Buckets {
		if k := int(math.Round(b.Key)); k >= 1 && k <= promise.MaxTier+1 {
			r.TierCounts[promise.MaxTier+1-k] += b.DocCount
		}
	}
	if r.Total = resp.Responses[0].Hits.Total.Value; filtered {
		r.Total = 0
		for tier := 0; tier <= mt; tier++ {
			r.Total += r.TierCounts[tier]
		}
	}
	pg := resp.Responses[1].Hits
	sl := t.Slice(zone, q.Now)
	var entries []promise.StockEntry
	for _, h := range pg.Hits {
		sku := s.ds.SKUIndex(h.ID)
		if sku < 0 {
			return r, t, fmt.Errorf("unknown SKU %s in the index", h.ID)
		}
		entries = entries[:0]
		for _, l := range h.Source.Locs {
			entries = append(entries, promise.StockEntry{Loc: int16(s.ds.LocIndex[l]), Qty: 1})
		}
		r.Page = append(r.Page, sl.Item(t, sku, entries, q.Methods))
	}
	return r, t, nil
}

// ApplyEvents: each touched SKU's document is rematerialized and reindexed whole.
func (s *Service) ApplyEvents(events []promise.Event) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.ds.Stock.Apply(events)
	v := s.view.Load()
	touched := map[int]bool{}
	for _, e := range events {
		touched[e.SKU] = true
		if s.pending != nil {
			s.pending[e.SKU] = true
		}
	}
	return s.reindex(v, touched)
}

func (s *Service) reindex(v *view, skus map[int]bool) error {
	var buf []byte
	var entries []promise.StockEntry
	for sku := range skus {
		entries = s.ds.Stock.Entries(sku, entries[:0])
		buf = appendIndex(buf, s.ds.SKUs.IDs.At(sku), doc(s.ds, v.mat, s.pos[sku].cat, s.pos[sku].rank, sku, entries))
	}
	if len(buf) == 0 {
		return nil
	}
	return s.os.Bulk("/"+v.index+"/_bulk", buf)
}

// Rebuild materializes a new table into a new index, then swaps. SKUs changed by stock
// events meanwhile are reindexed into the new index before the swap.
func (s *Service) Rebuild(t *promise.Table) error {
	s.build.Lock()
	defer s.build.Unlock()
	return s.rebuild(t)
}

// MaterializeAt adds the slot of an instant and rebuilds the index with it.
func (s *Service) MaterializeAt(now time.Time) error {
	s.build.Lock()
	defer s.build.Unlock()
	if s.slots.Of(now) >= 0 {
		return nil // built while waiting
	}
	t0 := time.Now()
	s.slots.Add(now)
	if err := s.rebuild(s.view.Load().table); err != nil {
		return err
	}
	log.Printf("materialized a new slot (%s) in %s", now.Format(time.RFC3339), time.Since(t0).Round(time.Millisecond))
	return nil
}

func (s *Service) rebuild(t *promise.Table) error {
	s.mu.Lock()
	s.gen++
	name := fmt.Sprintf("skus-%d", s.gen)
	s.pending = map[int]bool{}
	s.mu.Unlock()
	nv := &view{table: t, mat: NewMaterializer(t, s.slots), index: name}
	if err := BuildIndex(s.os, s.ds, nv.mat, s.pos, name, len(nv.mat.slices)); err != nil {
		return err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if err := s.reindex(nv, s.pending); err != nil {
		return err
	}
	if err := s.os.JSON("POST", "/"+name+"/_refresh", nil, nil); err != nil {
		return err
	}
	old := s.view.Swap(nv)
	s.pending = nil
	if old != nil {
		go s.os.JSON("DELETE", "/"+old.index, nil, nil)
	}
	return nil
}
