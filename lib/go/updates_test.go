package promise

import (
	"bufio"
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

type probeQuery struct {
	Event  int             `json:"event"`
	Query  json.RawMessage `json:"query"`
	SKU    string          `json:"sku"`
	Before json.RawMessage `json:"before"`
	After  json.RawMessage `json:"after"`
}

func workloads(t *testing.T, name, file string) string {
	p := filepath.Join(root, "data", "workloads", name, file)
	if _, err := os.Stat(p); err != nil {
		t.Skipf("no %s", p)
	}
	return p
}

func pageItems(t *testing.T, table *Table, st *Stock, query []byte) []any {
	got := answer(table, st, query)
	if got["status"] != 200.0 {
		t.Fatalf("%s: %v", query, got)
	}
	return got["body"].(map[string]any)["page"].([]any)
}

func asAny(raw json.RawMessage) any {
	var v any
	json.Unmarshal(raw, &v)
	return v
}

// W2: replaying the events in order, each probe's SKU changes from "before" to "after" at its event.
func TestStockEventProbes(t *testing.T) {
	ds := dataset(t, "S-42")
	table := NewTable(ds, &ds.Rates)
	var probes []probeQuery
	for _, line := range readLines(t, workloads(t, "S-42", "w2-probes.jsonl")) {
		var p probeQuery
		json.Unmarshal(line, &p)
		probes = append(probes, p)
	}
	item := func(p probeQuery) any {
		for _, it := range pageItems(t, table, ds.Stock, p.Query) {
			if it.(map[string]any)["sku"] == p.SKU {
				return it
			}
		}
		t.Fatalf("%s not on the probe's page", p.SKU)
		return nil
	}
	f, _ := os.Open(workloads(t, "S-42", "w2-events.tsv"))
	defer f.Close()
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 1<<20), 64<<20)
	n, next := 0, 0
	for sc.Scan() {
		_, body, _ := bytes.Cut(sc.Bytes(), []byte("\t"))
		events, err := ds.ParseEvents(body)
		if err != nil {
			t.Fatal(err)
		}
		for _, e := range events {
			probed := next < len(probes) && probes[next].Event == n
			if probed {
				if got := item(probes[next]); !reflect.DeepEqual(got, asAny(probes[next].Before)) {
					t.Fatalf("probe %d before: %v, want %s", next, got, probes[next].Before)
				}
			}
			ds.Stock.Apply([]Event{e})
			if probed {
				if got := item(probes[next]); !reflect.DeepEqual(got, asAny(probes[next].After)) {
					t.Fatalf("probe %d after: %v, want %s", next, got, probes[next].After)
				}
				next++
			}
			n++
		}
	}
	if next != len(probes) || next == 0 {
		t.Fatalf("checked %d of %d probes", next, len(probes))
	}
	t.Logf("%d events, %d probes", n, next)
}

// W3: each probe's page goes from "before" to "after" when the service's tables are replaced.
func TestRateTableProbes(t *testing.T) {
	ds := dataset(t, "S-42")
	before := NewTable(ds, &ds.Rates)
	rates, err := ds.ReplaceService(&ds.Rates, "post", workloads(t, "S-42", "w3-post.parquet"))
	if err != nil {
		t.Fatal(err)
	}
	after := NewTable(ds, rates)
	lines := readLines(t, workloads(t, "S-42", "w3-probes.jsonl"))
	for i, line := range lines {
		var p probeQuery
		json.Unmarshal(line, &p)
		for _, c := range []struct {
			table *Table
			want  json.RawMessage
		}{{before, p.Before}, {after, p.After}} {
			if got := pageItems(t, c.table, ds.Stock, p.Query); !reflect.DeepEqual(any(got), asAny(c.want)) {
				t.Fatalf("probe %d: page differs", i)
			}
		}
	}
	if _, err := ds.ReplaceService(&ds.Rates, "nope", ""); err == nil || err.Error() != "unknown_service" {
		t.Fatal(err)
	}
	if _, err := ds.ReplaceService(&ds.Rates, "economy", workloads(t, "S-42", "w3-post.parquet")); err == nil || err.Error() != "bad_request" {
		t.Fatal("rows of another service accepted", err)
	}
	t.Logf("%d probes", len(lines))
}

func TestParseEvents(t *testing.T) {
	ds := dataset(t, "S-42")
	sku, loc := ds.SKUs.IDs.At(0), ds.Locations[0].ID
	ev := func(s, l, q string) []byte {
		return []byte(`{"events":[{"ts":"x","sku":"` + sku + `","location":"` + loc + `","available":1},{"sku":` + s + `,"location":` + l + `,"available":` + q + `}]}`)
	}
	ok := `"` + sku + `"`
	okl := `"` + loc + `"`
	for body, want := range map[string]string{
		string(ev(`"sku-x"`, okl, "1")): "unknown_sku",
		string(ev(ok, `"dc-x"`, "1")):   "unknown_location",
		string(ev(ok, okl, "-1")):       "bad_request",
		string(ev(ok, okl, "1.5")):      "bad_request",
		`{}`:                            "bad_request",
	} {
		if _, err := ds.ParseEvents([]byte(body)); err == nil || err.Error() != want {
			t.Errorf("%s: %v, want %s", body, err, want)
		}
	}
	if e, err := ds.ParseEvents(ev(ok, okl, "3")); err != nil || len(e) != 2 || e[1].Qty != 3 {
		t.Fatal(e, err)
	}
}
