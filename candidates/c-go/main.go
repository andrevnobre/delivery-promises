// Command c-go is candidate C in Go: a bitmap sidecar over the promise table (DESIGN.md).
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
	"sync/atomic"
	"syscall"
	"time"

	promise "github.com/andrevnobre/delivery-promises/lib/go"
)

func handler(engine *atomic.Pointer[Engine]) http.Handler {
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
		write(w, http.StatusBadRequest, promise.ErrorJSON("bad_request"))
	}
	body := func(w http.ResponseWriter, r *http.Request) (*Engine, []byte, bool) {
		e := engine.Load()
		if e == nil {
			write(w, http.StatusServiceUnavailable, promise.ErrorJSON("not_ready"))
			return nil, nil, false
		}
		b, err := io.ReadAll(r.Body)
		if err != nil {
			write(w, http.StatusBadRequest, promise.ErrorJSON("bad_request"))
			return nil, nil, false
		}
		return e, b, true
	}

	mux := http.NewServeMux()
	mux.HandleFunc("POST /listing", func(w http.ResponseWriter, r *http.Request) {
		e, b, ok := body(w, r)
		if !ok {
			return
		}
		q, err := promise.ParseQuery(b)
		if err != nil {
			fail(w, err)
			return
		}
		res, t, err := e.Listing(q)
		if err != nil {
			fail(w, err)
			return
		}
		write(w, http.StatusOK, t.AppendJSON(make([]byte, 0, 16<<10), res))
	})
	mux.HandleFunc("POST /stock-events", func(w http.ResponseWriter, r *http.Request) {
		e, b, ok := body(w, r)
		if !ok {
			return
		}
		events, err := e.ds.ParseEvents(b)
		if err != nil {
			fail(w, err)
			return
		}
		e.ApplyEvents(events)
		write(w, http.StatusAccepted, nil)
	})
	mux.HandleFunc("POST /rate-tables", func(w http.ResponseWriter, r *http.Request) {
		e, b, ok := body(w, r)
		if !ok {
			return
		}
		var req struct{ Service, Path string }
		if json.Unmarshal(b, &req) != nil || req.Service == "" || req.Path == "" {
			write(w, http.StatusBadRequest, promise.ErrorJSON("bad_request"))
			return
		}
		swap, err := e.ReplaceService(req.Service, req.Path)
		if err != nil {
			fail(w, err)
			return
		}
		go func() {
			t0 := time.Now()
			swap()
			log.Printf("rate tables of %s swapped in %s", req.Service, time.Since(t0).Round(time.Millisecond))
		}()
		write(w, http.StatusAccepted, nil)
	})
	mux.HandleFunc("GET /ready", func(w http.ResponseWriter, r *http.Request) {
		if engine.Load() == nil {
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
	flag.Parse()

	var engine atomic.Pointer[Engine]
	srv := &http.Server{Addr: *listen, Handler: handler(&engine)}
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
		log.Printf("%s loaded in %s", ds, time.Since(t0).Round(time.Millisecond))
		e := NewEngine(ds)
		engine.Store(e)
		log.Printf("ready in %s: %d zones, %d weight classes", time.Since(t0).Round(time.Millisecond), e.view.Load().table.Zones.Len(), e.view.Load().table.Classes())
	}()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGTERM, os.Interrupt)
	<-stop
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
}
