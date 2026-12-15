package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"testing"
	"time"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

var root = filepath.Join("..", "..")

func load(t testing.TB, name string) *promise.Dataset {
	dir := filepath.Join(root, "data", "generated", name)
	if _, err := os.Stat(filepath.Join(dir, "manifest.json")); err != nil {
		t.Skipf("no dataset %s", name)
	}
	ds, err := promise.Load(dir)
	if err != nil {
		t.Fatal(err)
	}
	return ds
}

func file(t testing.TB, name, f string) string {
	p := filepath.Join(root, "data", "workloads", name, f)
	if _, err := os.Stat(p); err != nil {
		t.Skipf("no %s", p)
	}
	return p
}

func lines(t testing.TB, path string) [][]byte {
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	var out [][]byte
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 1<<20), 64<<20)
	for sc.Scan() {
		out = append(out, append([]byte(nil), sc.Bytes()...))
	}
	return out
}

func answer(e *Engine, body []byte) map[string]any {
	status, out := 200.0, []byte(nil)
	q, err := promise.ParseQuery(body)
	if err == nil {
		var r promise.Result
		var t *promise.Table
		if r, t, err = e.Listing(q); err == nil {
			out = t.AppendJSON(nil, r)
		}
	}
	var re *promise.RequestError
	if errors.As(err, &re) {
		status, out = 400, promise.ErrorJSON(re.Code)
	} else if err != nil {
		panic(err)
	}
	var b any
	json.Unmarshal(out, &b)
	return map[string]any{"status": status, "body": b}
}

func TestExpectedAnswers(t *testing.T) {
	for _, name := range []string{"S-42", "M-42", "L-42"} {
		t.Run(name, func(t *testing.T) {
			if testing.Short() && name[0] != 'S' {
				t.Skip("short")
			}
			exp := file(t, name, "expected.jsonl")
			e := NewEngine(load(t, name))
			want := lines(t, exp)
			var took []time.Duration
			for i, line := range lines(t, file(t, name, "correctness.jsonl")) {
				var c struct{ Query json.RawMessage }
				json.Unmarshal(line, &c)
				t0 := time.Now()
				got := answer(e, c.Query)
				took = append(took, time.Since(t0))
				var w map[string]any
				json.Unmarshal(want[i], &w)
				delete(w, "id")
				if !reflect.DeepEqual(got, w) {
					s, _ := json.Marshal(got)
					t.Fatalf("query %d: %s\n got %.600s\nwant %.600s", i, c.Query, s, want[i])
				}
			}
			sort.Slice(took, func(a, b int) bool { return took[a] < took[b] })
			t.Logf("%d of %d equal; one thread: p50 %s p99 %s max %s", len(want), len(want),
				took[len(took)/2].Round(time.Microsecond), took[len(took)*99/100].Round(time.Microsecond), took[len(took)-1].Round(time.Microsecond))
		})
	}
}

func TestStockEventProbes(t *testing.T) {
	e := NewEngine(load(t, "S-42"))
	type probe struct {
		Event         int
		Query         json.RawMessage
		SKU           string
		Before, After any
	}
	var probes []probe
	for _, l := range lines(t, file(t, "S-42", "w2-probes.jsonl")) {
		var p probe
		json.Unmarshal(l, &p)
		probes = append(probes, p)
	}
	item := func(p probe) any {
		page := answer(e, p.Query)["body"].(map[string]any)["page"].([]any)
		for _, it := range page {
			if it.(map[string]any)["sku"] == p.SKU {
				return it
			}
		}
		t.Fatalf("%s not on its page", p.SKU)
		return nil
	}
	n, next := 0, 0
	for _, l := range lines(t, file(t, "S-42", "w2-events.tsv")) {
		_, body, _ := bytes.Cut(l, []byte("\t"))
		events, err := e.ds.ParseEvents(body)
		if err != nil {
			t.Fatal(err)
		}
		for _, ev := range events {
			probed := next < len(probes) && probes[next].Event == n
			if probed && !reflect.DeepEqual(item(probes[next]), probes[next].Before) {
				t.Fatalf("probe %d before", next)
			}
			e.ApplyEvents([]promise.Event{ev})
			if probed {
				if !reflect.DeepEqual(item(probes[next]), probes[next].After) {
					t.Fatalf("probe %d after", next)
				}
				next++
			}
			n++
		}
	}
	if next != len(probes) || next == 0 {
		t.Fatalf("checked %d of %d probes", next, len(probes))
	}
}

func TestRateTableProbes(t *testing.T) {
	e := NewEngine(load(t, "S-42"))
	probes := lines(t, file(t, "S-42", "w3-probes.jsonl"))
	check := func(which string) {
		for i, l := range probes {
			var p map[string]json.RawMessage
			json.Unmarshal(l, &p)
			var want any
			json.Unmarshal(p[which], &want)
			if got := answer(e, p["query"])["body"].(map[string]any)["page"]; !reflect.DeepEqual(got, want) {
				t.Fatalf("probe %d %s", i, which)
			}
		}
	}
	check("before")
	if _, err := e.ReplaceService("nope", "x"); err == nil {
		t.Fatal("unknown service accepted")
	}
	swap, err := e.ReplaceService("post", file(t, "S-42", "w3-post.parquet"))
	if err != nil {
		t.Fatal(err)
	}
	check("before") // nothing changes until the swap
	swap()
	check("after")
}
