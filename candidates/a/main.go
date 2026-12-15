// Command a is candidate A at S (protocol amendment 3): every document carries its exact
// tier per (slot, method) as postal key ranges, materialized for the run's day (DESIGN.md).
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"io"
	"log"
	"net/http"
	"os"
	"os/signal"
	"sync"
	"sync/atomic"
	"syscall"
	"time"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

func handler(ready *atomic.Pointer[Service]) http.Handler {
	write := func(w http.ResponseWriter, status int, body []byte) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		_, _ = w.Write(body)
	}
	fail := func(w http.ResponseWriter, err error) {
		var re *promise.RequestError
		if errors.As(err, &re) {
			status := http.StatusBadRequest
			if re == errNotMaterialized {
				status = http.StatusServiceUnavailable
			}
			write(w, status, promise.ErrorJSON(re.Code))
			return
		}
		log.Print(err)
		write(w, http.StatusInternalServerError, promise.ErrorJSON("internal"))
	}
	body := func(w http.ResponseWriter, r *http.Request) (*Service, []byte, bool) {
		s := ready.Load()
		if s == nil {
			write(w, http.StatusServiceUnavailable, promise.ErrorJSON("not_ready"))
			return nil, nil, false
		}
		b, err := io.ReadAll(r.Body)
		if err != nil {
			write(w, http.StatusBadRequest, promise.ErrorJSON("bad_request"))
			return nil, nil, false
		}
		return s, b, true
	}
	var rmu sync.Mutex // one rate table change at a time

	mux := http.NewServeMux()
	mux.HandleFunc("POST /listing", func(w http.ResponseWriter, r *http.Request) {
		s, b, ok := body(w, r)
		if !ok {
			return
		}
		q, err := promise.ParseQuery(b)
		if err != nil {
			fail(w, err)
			return
		}
		res, t, err := s.Listing(q)
		if err != nil {
			fail(w, err)
			return
		}
		write(w, http.StatusOK, t.AppendJSON(make([]byte, 0, 16<<10), res))
	})
	mux.HandleFunc("POST /stock-events", func(w http.ResponseWriter, r *http.Request) {
		s, b, ok := body(w, r)
		if !ok {
			return
		}
		events, err := s.ds.ParseEvents(b)
		if err != nil {
			fail(w, err)
			return
		}
		if err := s.ApplyEvents(events); err != nil {
			fail(w, err)
			return
		}
		write(w, http.StatusAccepted, nil)
	})
	mux.HandleFunc("POST /rate-tables", func(w http.ResponseWriter, r *http.Request) {
		s, b, ok := body(w, r)
		if !ok {
			return
		}
		var req struct{ Service, Path string }
		if json.Unmarshal(b, &req) != nil || req.Service == "" || req.Path == "" {
			write(w, http.StatusBadRequest, promise.ErrorJSON("bad_request"))
			return
		}
		rmu.Lock()
		rates, err := s.ds.ReplaceService(s.view.Load().table.Rates, req.Service, req.Path)
		if err != nil {
			rmu.Unlock()
			fail(w, err)
			return
		}
		go func() {
			defer rmu.Unlock()
			t0 := time.Now()
			if err := s.Rebuild(promise.NewTable(s.ds, rates)); err != nil {
				log.Printf("rebuild after the %s change failed: %v", req.Service, err)
				return
			}
			log.Printf("rate tables of %s: rematerialized and swapped in %s", req.Service, time.Since(t0).Round(time.Millisecond))
		}()
		write(w, http.StatusAccepted, nil)
	})
	mux.HandleFunc("GET /ready", func(w http.ResponseWriter, r *http.Request) {
		if ready.Load() == nil {
			write(w, http.StatusServiceUnavailable, []byte(`{"ready":false}`))
			return
		}
		write(w, http.StatusOK, []byte(`{"ready":true}`))
	})
	return mux
}

func main() {
	data := flag.String("data", "", "dataset directory")
	listen := flag.String("listen", "127.0.0.1:8080", "address to listen on")
	url := flag.String("opensearch", "http://127.0.0.1:19201", "OpenSearch URL")
	window := flag.String("window", "2027-03-08T08:00:00-03:00", "start of the materialized day (the workload clock, docs/workloads.md)")
	flag.Parse()

	var ready atomic.Pointer[Service]
	srv := &http.Server{Addr: *listen, Handler: handler(&ready)}
	go func() {
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatal(err)
		}
	}()
	go func() {
		t0 := time.Now()
		from, err := time.Parse(time.RFC3339, *window)
		if err != nil {
			log.Fatal(err)
		}
		ds, err := promise.Load(*data)
		if err != nil {
			log.Fatal(err)
		}
		o := NewOS(*url)
		version, err := o.WaitUp(5 * time.Minute)
		if err != nil {
			log.Fatal(err)
		}
		s := &Service{os: o, ds: ds, slots: NewSlots(ds, from, 24*time.Hour), pos: positions(ds)}
		log.Printf("%s loaded, OpenSearch %s up, %d slots, after %s", ds, version, len(s.slots.Instants()), time.Since(t0).Round(time.Millisecond))
		if err := s.Rebuild(promise.NewTable(ds, &ds.Rates)); err != nil {
			log.Fatal(err)
		}
		v := s.view.Load()
		log.Printf("materialized %d profiles into %s, ready after %s", len(v.mat.cache), v.index, time.Since(t0).Round(time.Millisecond))
		ready.Store(s)
	}()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGTERM, os.Interrupt)
	<-stop
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
}
