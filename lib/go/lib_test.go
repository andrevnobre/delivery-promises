package promise

import (
	"bufio"
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"testing"
	"time"
)

var root = filepath.Join("..", "..")

func dataset(t testing.TB, name string) *Dataset {
	dir := filepath.Join(root, "data", "generated", name)
	if _, err := os.Stat(filepath.Join(dir, "manifest.json")); err != nil {
		t.Skipf("no dataset %s: run the generator first", name)
	}
	ds, err := Load(dir)
	if err != nil {
		t.Fatal(err)
	}
	return ds
}

func TestBrazilKey(t *testing.T) {
	for raw, want := range map[string]int64{"01310-100": 1310100, "01.310-100": 1310100, "01310100": 1310100, " 01310 100": 1310100} {
		if k, err := BrazilKey(raw); err != nil || k != want {
			t.Errorf("%q: %d %v", raw, k, err)
		}
	}
	for _, raw := range []string{"0131010", "013101000", "01310-10a", ""} {
		if _, err := BrazilKey(raw); err != ErrInvalidPostalCode {
			t.Errorf("%q accepted", raw)
		}
	}
}

func TestDays(t *testing.T) {
	d := DayOf(time.Date(2027, 3, 8, 23, 0, 0, 0, time.UTC))
	if d.String() != "2027-03-08" || d.Weekday() != 0 {
		t.Fatal(d, d.Weekday())
	}
	now, err := ParseNow("2027-03-08T10:00-03:00")
	if err != nil || now.UTC().Hour() != 13 {
		t.Fatal(now, err)
	}
	if _, err := ParseNow("2027-03-08T10:00:00"); err == nil {
		t.Fatal("a time without an offset was accepted")
	}
}

func TestParseQuery(t *testing.T) {
	ok := `{"category":"c","postal_code":"01310100","now":"2027-03-08T10:00:00-03:00"}`
	q, err := ParseQuery([]byte(ok))
	if err != nil || q.Limit != 48 || q.MaxTier != -1 || q.Methods != nil || q.Fastest {
		t.Fatal(q, err)
	}
	for _, body := range []string{
		`[]`, `{"category":"c","postal_code":"01310100"}`,
		`{"category":"c","postal_code":"01310100","now":"2027-03-08T10:00:00"}`,
		`{"category":"c","postal_code":"01310100","now":"2027-03-08T10:00:00Z","limit":0}`,
		`{"category":"c","postal_code":"01310100","now":"2027-03-08T10:00:00Z","limit":1001}`,
		`{"category":"c","postal_code":"01310100","now":"2027-03-08T10:00:00Z","limit":4.5}`,
		`{"category":"c","postal_code":"01310100","now":"2027-03-08T10:00:00Z","sort":"cheapest"}`,
		`{"category":"c","postal_code":"01310100","now":"2027-03-08T10:00:00Z","max_tier":11}`,
		`{"category":"c","postal_code":"01310100","now":"2027-03-08T10:00:00Z","methods":["drone"]}`,
		`{"category":1,"postal_code":"01310100","now":"2027-03-08T10:00:00Z"}`,
	} {
		if _, err := ParseQuery([]byte(body)); err == nil {
			t.Errorf("accepted %s", body)
		}
	}
}

// Zones equal the reference's counts (docs/promise-table.md, Sizes).
func TestZonesLikeTheReference(t *testing.T) {
	for name, want := range map[string][2]int{"S-42": {6466, 7196}, "M-42": {6663, 7254}} {
		t.Run(name, func(t *testing.T) {
			if testing.Short() && name[0] != 'S' {
				t.Skip("short")
			}
			ds := dataset(t, name)
			z := BuildZones(ds, &ds.Rates)
			if z.Len() != want[0] || len(z.Intervals.Start) != want[1] {
				t.Fatalf("zones %d intervals %d, want %v", z.Len(), len(z.Intervals.Start), want)
			}
		})
	}
}

// Every correctness query equals the expected answer (computed by the harness from the oracle's rules).
func TestExpectedAnswers(t *testing.T) {
	for _, name := range []string{"S-42", "M-42", "M-7", "L-42"} {
		t.Run(name, func(t *testing.T) {
			if testing.Short() && name[0] != 'S' {
				t.Skip("short")
			}
			exp := filepath.Join(root, "data", "workloads", name, "expected.jsonl")
			if _, err := os.Stat(exp); err != nil {
				t.Skip("no expected answers")
			}
			ds := dataset(t, name)
			table := NewTable(ds, &ds.Rates)
			queries := readLines(t, filepath.Join(root, "data", "workloads", name, "correctness.jsonl"))
			want := readLines(t, exp)
			bad := 0
			for i, line := range queries {
				var c struct {
					Query json.RawMessage `json:"query"`
				}
				json.Unmarshal(line, &c)
				got := answer(table, ds.Stock, c.Query)
				var w map[string]any
				json.Unmarshal(want[i], &w)
				delete(w, "id")
				if !reflect.DeepEqual(got, w) {
					bad++
					if bad <= 3 {
						t.Errorf("query %d: %s\n got %v\nwant %v", i, c.Query, short(got), short(w))
					}
				}
			}
			if bad > 0 {
				t.Fatalf("%d of %d wrong", bad, len(queries))
			}
			t.Logf("%d of %d equal", len(queries), len(queries))
		})
	}
}

func answer(t *Table, st *Stock, body []byte) map[string]any {
	q, err := ParseQuery(body)
	var out []byte
	status := 200.0
	if err == nil {
		var r Result
		r, err = t.Listing(q, st)
		if err == nil {
			out = t.AppendJSON(nil, r)
		}
	}
	if err != nil {
		status, out = 400, ErrorJSON(err.(*RequestError).Code)
	}
	var b any
	if e := json.Unmarshal(out, &b); e != nil {
		panic(string(out))
	}
	return map[string]any{"status": status, "body": b}
}

func short(m map[string]any) string {
	s, _ := json.Marshal(m)
	if len(s) > 600 {
		s = s[:600]
	}
	return string(s)
}

func readLines(t testing.TB, path string) [][]byte {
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

func TestStockEvents(t *testing.T) {
	st := newStock([]int32{0, 2, 2}, []int16{0, 3}, []int32{5, 0})
	before := st.Entries(0, nil)
	st.Set(0, 3, 7)
	st.Set(1, 2, 1)
	if got := st.Entries(0, nil); !reflect.DeepEqual(got, []StockEntry{{0, 5}, {3, 7}}) {
		t.Fatal(got)
	}
	if got := st.Entries(1, nil); !reflect.DeepEqual(got, []StockEntry{{2, 1}}) {
		t.Fatal(got)
	}
	if !reflect.DeepEqual(before, []StockEntry{{0, 5}, {3, 0}}) {
		t.Fatal("a reader's slice changed")
	}
}
