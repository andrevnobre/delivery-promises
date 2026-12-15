// Command b is candidate B: OpenSearch documents carry their stocked locations, and the
// query turns the postal code into "locations that reach this zone within t days" (DESIGN.md).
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
			write(w, http.StatusBadRequest, promise.ErrorJSON(re.Code))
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
		if err := ApplyEvents(s.os, s.ds, events); err != nil {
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
		rates, err := s.ds.ReplaceService(s.table.Load().Rates, req.Service, req.Path)
		if err != nil {
			rmu.Unlock()
			fail(w, err)
			return
		}
		go func() {
			defer rmu.Unlock()
			t0 := time.Now()
			s.table.Store(promise.NewTable(s.ds, rates))
			log.Printf("rate tables of %s swapped in %s", req.Service, time.Since(t0).Round(time.Millisecond))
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
	url := flag.String("opensearch", "http://127.0.0.1:19200", "OpenSearch URL")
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
		ds, err := promise.Load(*data)
		if err != nil {
			log.Fatal(err)
		}
		o := NewOS(*url)
		version, err := o.WaitUp(5 * time.Minute)
		if err != nil {
			log.Fatal(err)
		}
		log.Printf("%s loaded, OpenSearch %s up, after %s", ds, version, time.Since(t0).Round(time.Millisecond))
		if err := Build(o, ds); err != nil {
			log.Fatal(err)
		}
		log.Printf("indexed %d SKUs after %s", ds.SKUs.Len(), time.Since(t0).Round(time.Millisecond))
		s := &Service{os: o, ds: ds}
		s.table.Store(promise.NewTable(ds, &ds.Rates))
		ds.Stock = nil // stock lives in OpenSearch from here on
		ready.Store(s)
		log.Printf("ready after %s", time.Since(t0).Round(time.Millisecond))
	}()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGTERM, os.Interrupt)
	<-stop
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
}
