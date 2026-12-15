package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"sort"
	"testing"
	"time"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

// TestProbeVariants times query variants against a running OpenSearch (PROBE_OS, e.g.
// http://127.0.0.1:19200) loaded with PROMISE_SCALE, over the first W1 queries, one at a time.
// A tuning tool: it only reports.
func TestProbeVariants(t *testing.T) {
	url, name := os.Getenv("PROBE_OS"), os.Getenv("PROMISE_SCALE")
	if url == "" || name == "" {
		t.Skip("set PROBE_OS and PROMISE_SCALE")
	}
	ds, err := promise.Load(filepath.Join("..", "..", "data", "generated", name))
	if err != nil {
		t.Fatal(err)
	}
	table := promise.NewTable(ds, &ds.Rates)
	f, err := os.Open(filepath.Join("..", "..", "data", "workloads", name, "w1-0100.tsv"))
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	var qs []promise.Query
	sc := bufio.NewScanner(f)
	sc.Buffer(nil, 1<<20)
	for sc.Scan() && len(qs) < 400 {
		_, body, _ := bytes.Cut(sc.Bytes(), []byte("\t"))
		if q, err := promise.ParseQuery(body); err == nil {
			qs = append(qs, q)
		}
	}
	o := NewOS(url)
	for _, v := range probeVariants {
		if only := os.Getenv("PROBE_ONLY"); only != "" && only != v.name {
			continue
		}
		var took []time.Duration
		for _, q := range qs {
			_, zone, err := table.Resolve(q.PostalCode)
			if err != nil {
				continue
			}
			parts := v.parts(table, zone, q)
			var body []byte
			for _, p := range parts {
				b, _ := json.Marshal(p)
				body = append(append(append(body, "{}\n"...), b...), '\n')
			}
			t0 := time.Now()
			var resp json.RawMessage
			if err := o.Do("POST", "/"+index+"/_msearch", "application/x-ndjson", body, &resp); err != nil {
				t.Fatal(err)
			}
			took = append(took, time.Since(t0))
		}
		sort.Slice(took, func(a, b int) bool { return took[a] < took[b] })
		p := func(x float64) time.Duration { return took[int(x*float64(len(took)-1))].Round(10 * time.Microsecond) }
		t.Logf("%-16s n %d  p50 %8s  p90 %8s  p99 %8s", v.name, len(took), p(0.5), p(0.9), p(0.99))
	}
}

type probeVariant struct {
	name  string
	parts func(t *promise.Table, zone int, q promise.Query) []any
}

var probeCat = func(q promise.Query) string { return q.Category }

func baseQuery(t *promise.Table, zone int, q promise.Query) map[string]any {
	return map[string]any{"bool": map[string]any{
		"filter": []any{map[string]any{"term": map[string]any{"cat": q.Category}}},
		"should": []any{scoreQuery(t, probeCat(q), levels(t, zone, q.Now, q.Methods))},
	}}
}

func countsPart(t *promise.Table, zone int, q promise.Query) any {
	return map[string]any{
		"size": 0, "query": baseQuery(t, zone, q), "track_total_hits": true,
		"aggs": map[string]any{"scores": map[string]any{"histogram": map[string]any{"script": map[string]any{"source": "_score"}, "interval": 1, "min_doc_count": 1}}},
	}
}

func pagePart(t *promise.Table, zone int, q promise.Query) any {
	p := map[string]any{"from": q.Offset, "size": q.Limit, "query": baseQuery(t, zone, q), "track_total_hits": true, "track_scores": true, "_source": []string{"locs"}}
	if q.Fastest {
		p["sort"] = []any{map[string]any{"_score": "desc"}, map[string]any{"rank": "asc"}}
	} else {
		p["sort"] = []any{map[string]any{"rank": "asc"}}
	}
	return p
}

// singlePart: one search; the aggregation sees the whole category, post_filter keeps the
// page's tiers (tier <= max: some clause of those tiers matches).
func singlePart(t *promise.Table, zone int, q promise.Query) any {
	lv := levels(t, zone, q.Now, q.Methods)
	p := map[string]any{
		"from": q.Offset, "size": q.Limit, "track_total_hits": true, "track_scores": true, "_source": []string{"locs"},
		"query": map[string]any{"bool": map[string]any{
			"filter": []any{map[string]any{"term": map[string]any{"cat": q.Category}}},
			"should": []any{scoreQuery(t, q.Category, lv)},
		}},
		"aggs": map[string]any{"scores": map[string]any{"histogram": map[string]any{"script": map[string]any{"source": "_score"}, "interval": 1, "min_doc_count": 1}}},
	}
	if q.MaxTier >= 0 || q.Methods != nil {
		mt := promise.MaxTier
		if q.MaxTier >= 0 {
			mt = q.MaxTier
		}
		var keep [promise.MaxTier + 1]map[band][]string
		copy(keep[:mt+1], lv[:mt+1])
		p["post_filter"] = map[string]any{"match_none": map[string]any{}}
		for _, b := range keep {
			if len(b) > 0 {
				p["post_filter"] = scoreQuery(t, q.Category, keep)
				break
			}
		}
	}
	if q.Fastest {
		p["sort"] = []any{map[string]any{"_score": "desc"}, map[string]any{"rank": "asc"}}
	} else {
		p["sort"] = []any{map[string]any{"rank": "asc"}}
	}
	return p
}

var probeVariants = []probeVariant{
	{"single", func(t *promise.Table, z int, q promise.Query) []any { return []any{singlePart(t, z, q)} }},
	{"full", func(t *promise.Table, z int, q promise.Query) []any {
		return []any{countsPart(t, z, q), pagePart(t, z, q)}
	}},
	{"counts", func(t *promise.Table, z int, q promise.Query) []any { return []any{countsPart(t, z, q)} }},
	{"page", func(t *promise.Table, z int, q promise.Query) []any { return []any{pagePart(t, z, q)} }},
	{"full-locs", func(t *promise.Table, z int, q promise.Query) []any {
		probeCat = func(promise.Query) string { return "" }
		defer func() { probeCat = func(q promise.Query) string { return q.Category } }()
		return []any{countsPart(t, z, q), pagePart(t, z, q)}
	}},
	{"cat-only", func(t *promise.Table, z int, q promise.Query) []any {
		return []any{map[string]any{"size": 20, "track_total_hits": true, "query": map[string]any{"term": map[string]any{"cat": q.Category}}, "sort": []any{map[string]any{"rank": "asc"}}}}
	}},
}

// TestProbeProfile writes the OpenSearch profile of the page search of the slowest of the
// first W1 queries to PROBE_OUT.
func TestProbeProfile(t *testing.T) {
	url, name, out := os.Getenv("PROBE_OS"), os.Getenv("PROMISE_SCALE"), os.Getenv("PROBE_OUT")
	if url == "" || name == "" || out == "" {
		t.Skip("set PROBE_OS, PROMISE_SCALE and PROBE_OUT")
	}
	ds, err := promise.Load(filepath.Join("..", "..", "data", "generated", name))
	if err != nil {
		t.Fatal(err)
	}
	table := promise.NewTable(ds, &ds.Rates)
	f, _ := os.Open(filepath.Join("..", "..", "data", "workloads", name, "w1-0100.tsv"))
	defer f.Close()
	sc := bufio.NewScanner(f)
	sc.Buffer(nil, 1<<20)
	o := NewOS(url)
	var worst []byte
	var worstT time.Duration
	for n := 0; sc.Scan() && n < 400; n++ {
		_, body, _ := bytes.Cut(sc.Bytes(), []byte("\t"))
		q, err := promise.ParseQuery(body)
		if err != nil {
			continue
		}
		_, zone, err := table.Resolve(q.PostalCode)
		if err != nil {
			continue
		}
		p := pagePart(table, zone, q).(map[string]any)
		b, _ := json.Marshal(p)
		t0 := time.Now()
		var resp json.RawMessage
		o.Do("POST", "/"+index+"/_search", "application/json", b, &resp)
		if d := time.Since(t0); d > worstT {
			p["profile"] = true
			worst, _ = json.Marshal(p)
			worstT = d
		}
	}
	var resp json.RawMessage
	if err := o.Do("POST", "/"+index+"/_search", "application/json", worst, &resp); err != nil {
		t.Fatal(err)
	}
	os.WriteFile(out, resp, 0o644)
	t.Logf("slowest %s, profile in %s", worstT, out)
}
