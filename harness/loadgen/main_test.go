package main

import (
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func schedule(t *testing.T, rate, seconds int) string {
	t.Helper()
	var b strings.Builder
	gap := 1_000_000 / rate
	for i := 0; i < rate*seconds; i++ {
		fmt.Fprintf(&b, "%d\t{\"i\":%d}\n", i*gap, i)
	}
	p := filepath.Join(t.TempDir(), "w1-test.tsv")
	if err := os.WriteFile(p, []byte(b.String()), 0o644); err != nil {
		t.Fatal(err)
	}
	return p
}

func server(delay time.Duration) *httptest.Server {
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(delay)
		w.Write([]byte(`{}`))
	}))
}

// A fast server: latency close to service time, every request measured.
func TestFastTarget(t *testing.T) {
	srv := server(0)
	defer srv.Close()
	res, err := run(Config{Target: srv.URL, Path: "/listing", Speed: 1, Workers: 8}, schedule(t, 200, 1))
	if err != nil {
		t.Fatal(err)
	}
	if res.Measured != 200 || res.Errors != 0 {
		t.Fatalf("measured %d, errors %d", res.Measured, res.Errors)
	}
	if res.Latency.P99 > 20_000 {
		t.Errorf("p99 %d µs against an instant server", res.Latency.P99)
	}
}

// One connection, 100 req/s, 20 ms per request: the server can do 50 req/s, so a queue
// builds. Latency from the scheduled time must show it; time on the wire must not.
func TestNoCoordinatedOmission(t *testing.T) {
	srv := server(20 * time.Millisecond)
	defer srv.Close()
	res, err := run(Config{Target: srv.URL, Path: "/listing", Speed: 1, Workers: 1}, schedule(t, 100, 2))
	if err != nil {
		t.Fatal(err)
	}
	if res.ServiceTime.P99 > 60_000 {
		t.Errorf("service p99 %d µs, want about 20 ms", res.ServiceTime.P99)
	}
	// The last request waits behind ~100 others: about 2 s.
	if res.Latency.Max < 1_500_000 {
		t.Errorf("max latency %d µs: queueing is hidden", res.Latency.Max)
	}
}

func TestWarmupIsDiscarded(t *testing.T) {
	srv := server(0)
	defer srv.Close()
	res, err := run(Config{Target: srv.URL, Path: "/listing", Speed: 1, Workers: 4, Warmup: 500 * time.Millisecond}, schedule(t, 100, 1))
	if err != nil {
		t.Fatal(err)
	}
	if res.Measured != 50 {
		t.Errorf("measured %d, want 50", res.Measured)
	}
}

func TestErrorsCount(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, `{"error":"bad_request"}`, 400)
	}))
	defer srv.Close()
	res, err := run(Config{Target: srv.URL, Path: "/listing", Speed: 1, Workers: 4}, schedule(t, 100, 1))
	if err != nil {
		t.Fatal(err)
	}
	if res.Errors != 100 || !strings.Contains(res.ErrorSample, "400") {
		t.Errorf("errors %d, sample %q", res.Errors, res.ErrorSample)
	}
}

func TestRequestLog(t *testing.T) {
	srv := server(0)
	defer srv.Close()
	log := filepath.Join(t.TempDir(), "log.csv")
	res, err := run(Config{Target: srv.URL, Path: "/listing", Speed: 1, Workers: 4, Warmup: 500 * time.Millisecond, Log: log}, schedule(t, 100, 1))
	if err != nil {
		t.Fatal(err)
	}
	b, _ := os.ReadFile(log)
	lines := strings.Split(strings.TrimSpace(string(b)), "\n")
	if len(lines) != 101 || res.StartUnixUs == 0 { // header + every request, warm-up included
		t.Fatalf("%d lines, start %d", len(lines), res.StartUnixUs)
	}
}

func TestSearchHeaders(t *testing.T) {
	var n atomic.Int64
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.Copy(io.Discard, r.Body)
		calls := n.Add(1) % 4 // one in four answered by the shortcut
		w.Header().Set("X-Search-Calls", strconv.FormatInt(calls, 10))
		w.Header().Set("X-Search-Bytes", strconv.FormatInt(1000*calls, 10))
		w.Header().Set("X-Search-Micros", "250")
		w.WriteHeader(200)
	}))
	defer srv.Close()
	res, err := run(Config{Target: srv.URL, Path: "/listing", Speed: 1, Workers: 4}, schedule(t, 200, 1))
	if err != nil {
		t.Fatal(err)
	}
	s := res.Search
	if s == nil || s.Reported != res.Measured {
		t.Fatalf("search stats missing: %+v", s)
	}
	if s.ShortcutShare < 0.2 || s.ShortcutShare > 0.3 || s.Calls.Max != 3 || s.Micros.P50 != 250 {
		t.Fatalf("unexpected search stats: %+v", s)
	}
}

func TestNoSearchHeaders(t *testing.T) {
	srv := server(0)
	defer srv.Close()
	res, err := run(Config{Target: srv.URL, Path: "/listing", Speed: 1, Workers: 4}, schedule(t, 100, 1))
	if err != nil || res.Search != nil {
		t.Fatalf("expected no search stats: %v %+v", err, res.Search)
	}
}
