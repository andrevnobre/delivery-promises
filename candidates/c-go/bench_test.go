package main

import (
	"bytes"
	"encoding/json"
	"os"
	"sort"
	"testing"
	"time"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

// BenchmarkListing over the tuning seed's correctness queries (PROMISE_SCALE, default M-7).
func BenchmarkListing(b *testing.B) {
	name := os.Getenv("PROMISE_SCALE")
	if name == "" {
		name = "M-7"
	}
	e := NewEngine(load(b, name))
	var qs []promise.Query
	src := os.Getenv("PROMISE_QUERIES") // "w1" (traffic-weighted) or correctness (default)
	if src == "w1" {
		for _, l := range lines(b, file(b, name, "w1-0100.tsv")) {
			if _, body, ok := bytes.Cut(l, []byte("\t")); ok {
				if q, err := promise.ParseQuery(body); err == nil {
					qs = append(qs, q)
				}
			}
		}
	} else {
		for _, l := range lines(b, file(b, name, "correctness.jsonl")) {
			var c struct{ Query json.RawMessage }
			json.Unmarshal(l, &c)
			if q, err := promise.ParseQuery(c.Query); err == nil {
				qs = append(qs, q)
			}
		}
	}
	b.ReportAllocs()
	b.ResetTimer()
	var out []byte
	for i := 0; i < b.N; i++ {
		r, t, err := e.Listing(qs[i%len(qs)])
		if err == nil {
			out = t.AppendJSON(out[:0], r)
		}
	}
}

// TestW1Latency: one-thread latency distribution over the W1 queries (PROMISE_SCALE, default M-7).
func TestW1Latency(t *testing.T) {
	if testing.Short() {
		t.Skip("short")
	}
	name := os.Getenv("PROMISE_SCALE")
	if name == "" {
		name = "M-7"
	}
	e := NewEngine(load(t, name))
	var took []time.Duration
	for _, l := range lines(t, file(t, name, "w1-0100.tsv")) {
		_, body, _ := bytes.Cut(l, []byte("\t"))
		q, err := promise.ParseQuery(body)
		if err != nil {
			continue
		}
		t0 := time.Now()
		r, tb, err := e.Listing(q)
		if err == nil {
			tb.AppendJSON(nil, r)
		}
		took = append(took, time.Since(t0))
	}
	sort.Slice(took, func(a, b int) bool { return took[a] < took[b] })
	p := func(q float64) time.Duration { return took[int(q*float64(len(took)-1))].Round(time.Microsecond) }
	t.Logf("%s, %d W1 queries, one thread: p50 %s p90 %s p99 %s max %s", name, len(took), p(0.5), p(0.9), p(0.99), took[len(took)-1].Round(time.Microsecond))
}

// BenchmarkSlice: building the promise table's slice alone, over the W1 queries.
func BenchmarkSlice(b *testing.B) {
	e := NewEngine(load(b, "M-7"))
	t := e.view.Load().table
	type zq struct {
		zone int
		q    promise.Query
	}
	var qs []zq
	for _, l := range lines(b, file(b, "M-7", "w1-0100.tsv")) {
		_, body, _ := bytes.Cut(l, []byte("\t"))
		if q, err := promise.ParseQuery(body); err == nil {
			if _, z, err := t.Resolve(q.PostalCode); err == nil {
				qs = append(qs, zq{z, q})
			}
		}
	}
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		x := qs[i%len(qs)]
		t.Slice(x.zone, x.q.Now)
	}
}
