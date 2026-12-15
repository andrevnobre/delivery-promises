package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestInterface(t *testing.T) {
	srv := httptest.NewServer(handler())
	defer srv.Close()

	cases := []struct {
		method, path, body string
		status             int
	}{
		{"GET", "/ready", "", 200},
		{"POST", "/listing", `{"category":"c-00000000","postal_code":"01310100","now":"2027-03-08T10:15:00-03:00","sort":"relevance","offset":0,"limit":48}`, 200},
		{"POST", "/stock-events", `{"events":[]}`, 202},
		{"POST", "/rate-tables", `{"service":"economy","path":"/x.parquet"}`, 202},
		{"GET", "/listing", "", 405},
	}
	for _, c := range cases {
		req, _ := http.NewRequest(c.method, srv.URL+c.path, strings.NewReader(c.body))
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		if resp.StatusCode != c.status {
			t.Errorf("%s %s: got %d, want %d", c.method, c.path, resp.StatusCode, c.status)
		}
		if c.path == "/listing" && c.status == 200 {
			var out struct {
				Total      int               `json:"total"`
				TierCounts []int             `json:"tier_counts"`
				Page       []json.RawMessage `json:"page"`
			}
			if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
				t.Fatal(err)
			}
			if len(out.TierCounts) != 11 || len(out.Page) != 48 {
				t.Errorf("listing shape: %d tier counts, %d items", len(out.TierCounts), len(out.Page))
			}
		}
		resp.Body.Close()
	}
}
