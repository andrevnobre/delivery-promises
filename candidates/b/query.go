package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"sort"
	"strconv"
	"sync/atomic"
	"time"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

// Service answers the interface from OpenSearch plus an in-memory promise table, which
// is the only thing a rate table change replaces.
type Service struct {
	os    *OS
	ds    *promise.Dataset
	table atomic.Pointer[promise.Table]
}

type band struct {
	svc, p int
}

// levels: per tier t, per (service, band), the locations whose best offer for that band
// at the zone has tier exactly t (methods filtered). A document's best tier is the
// smallest t for which it has a stocked location in a band that holds its weight.
func levels(t *promise.Table, zone int, now time.Time, methods *[promise.NumMethods]bool) [promise.MaxTier + 1]map[band][]string {
	ds := t.DS
	today := ds.Today(now, int(t.Zones.Leaf[zone]))
	best := map[band]map[int]int{} // (svc, band) → location → best tier
	t.Offers(zone, now, func(loc, svc int, row int32, date promise.Day) {
		if methods != nil && !methods[ds.Services[svc].Method] {
			return
		}
		tier := promise.Tier(today, date)
		e := t.Edges(svc)
		wmin, wmax := t.Rates.WMin[row], t.Rates.WMax[row]
		// Bands p with wmin <= edges[p-1] and edges[p] <= wmax.
		for p := sort.Search(len(e), func(k int) bool { return e[k] > wmin }); p < len(e) && e[p] <= wmax; p++ {
			if p == 0 {
				continue
			}
			b := band{svc, p}
			m := best[b]
			if m == nil {
				m = map[int]int{}
				best[b] = m
			}
			if old, ok := m[loc]; !ok || tier < old {
				m[loc] = tier
			}
		}
	})
	var out [promise.MaxTier + 1]map[band][]string
	for b, m := range best {
		for loc, tier := range m {
			if out[tier] == nil {
				out[tier] = map[band][]string{}
			}
			out[tier][b] = append(out[tier][b], ds.Locations[loc].ID)
		}
	}
	return out
}

// scoreQuery: a dis_max over tiers, each a constant score of 11 - t, so a document
// scores 11 - (its best tier), or 0 when nothing delivers.
func scoreQuery(t *promise.Table, lv [promise.MaxTier + 1]map[band][]string) map[string]any {
	var queries []any
	for tier, bands := range lv {
		if len(bands) == 0 {
			continue
		}
		keys := make([]band, 0, len(bands))
		for b := range bands {
			keys = append(keys, b)
		}
		sort.Slice(keys, func(i, j int) bool {
			return keys[i].svc < keys[j].svc || keys[i].svc == keys[j].svc && keys[i].p < keys[j].p
		})
		var should []any
		for _, b := range keys {
			e := t.Edges(b.svc)
			should = append(should, map[string]any{"bool": map[string]any{"filter": []any{
				map[string]any{"range": map[string]any{"w" + strconv.Itoa(b.svc): map[string]any{"gt": e[b.p-1], "lte": e[b.p]}}},
				map[string]any{"terms": map[string]any{"locs": bands[b]}},
			}}})
		}
		queries = append(queries, map[string]any{"constant_score": map[string]any{
			"filter": map[string]any{"bool": map[string]any{"should": should, "minimum_should_match": 1}},
			"boost":  promise.MaxTier + 1 - tier,
		}})
	}
	return map[string]any{"dis_max": map[string]any{"queries": queries, "tie_breaker": 0}}
}

type hit struct {
	ID     string  `json:"_id"`
	Score  float64 `json:"_score"`
	Source struct {
		Locs []string `json:"locs"`
	} `json:"_source"`
}

type searchResponse struct {
	Hits struct {
		Total struct{ Value int } `json:"total"`
		Hits  []hit               `json:"hits"`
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

// Listing answers a /listing query with two searches in one _msearch: the category's
// tier counts (a histogram of scores), and the page (min_score for the filters).
func (s *Service) Listing(q promise.Query) (promise.Result, *promise.Table, error) {
	var r promise.Result
	t := s.table.Load()
	if _, ok := s.ds.CatIndex[q.Category]; !ok {
		return r, t, &promise.RequestError{Code: "unknown_category"}
	}
	_, zone, err := t.Resolve(q.PostalCode)
	if err != nil {
		if errors.Is(err, promise.ErrInvalidPostalCode) {
			return r, t, &promise.RequestError{Code: "invalid_postal_code"}
		}
		return r, t, &promise.RequestError{Code: "unknown_postal_code"}
	}
	score := scoreQuery(t, levels(t, zone, q.Now, q.Methods))
	query := map[string]any{"bool": map[string]any{
		"filter": []any{map[string]any{"term": map[string]any{"cat": q.Category}}},
		"should": []any{score},
	}}
	counts := map[string]any{
		"size": 0, "query": query, "track_total_hits": true,
		"aggs": map[string]any{"scores": map[string]any{"histogram": map[string]any{"script": map[string]any{"source": "_score"}, "interval": 1, "min_doc_count": 1}}},
	}
	page := map[string]any{
		"from": q.Offset, "size": q.Limit, "query": query, "track_total_hits": true, "track_scores": true,
		"_source": []string{"locs"},
	}
	if q.MaxTier >= 0 || q.Methods != nil {
		mt := promise.MaxTier
		if q.MaxTier >= 0 {
			mt = q.MaxTier
		}
		page["min_score"] = float64(promise.MaxTier+1-mt) - 0.5
	}
	if q.Fastest {
		page["sort"] = []any{map[string]any{"_score": "desc"}, map[string]any{"rank": "asc"}}
	} else {
		page["sort"] = []any{map[string]any{"rank": "asc"}}
	}
	var body []byte
	for _, part := range []any{map[string]any{}, counts, map[string]any{}, page} {
		b, _ := json.Marshal(part)
		body = append(append(body, b...), '\n')
	}
	var resp struct{ Responses []searchResponse }
	if err := s.os.Do("POST", "/"+index+"/_msearch", "application/x-ndjson", body, &resp); err != nil {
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
	pg := resp.Responses[1].Hits
	r.Total = pg.Total.Value
	sl := t.Slice(zone, q.Now)
	r.Page = make([]promise.Item, 0, len(pg.Hits))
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
