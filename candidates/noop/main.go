// Command noop is the no-op candidate (docs/candidate-interface.md): it speaks the
// candidate interface but does no work, so a run against it measures the harness's
// own overhead. It reads no dataset; --data is accepted and ignored.
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"
)

// page builds one fixed response with a full page of 48 items, so the bytes on the
// wire are close to a real candidate's.
func page() []byte {
	type method struct {
		Tier  int `json:"tier"`
		Price int `json:"price"`
	}
	type item struct {
		SKU      string            `json:"sku"`
		BestTier *int              `json:"best_tier"`
		Methods  map[string]method `json:"methods"`
	}
	items := make([]item, 48)
	for i := range items {
		tier := i % 4
		items[i] = item{
			SKU:      fmt.Sprintf("sku-%08d", i),
			BestTier: &tier,
			Methods: map[string]method{
				"standard": {Tier: tier + 2, Price: 1590 + 10*i},
				"express":  {Tier: tier, Price: 2890 + 10*i},
			},
		}
	}
	b, err := json.Marshal(map[string]any{
		"total":       1530,
		"tier_counts": []int{0, 812, 402, 210, 61, 20, 9, 4, 2, 1, 9},
		"page":        items,
	})
	if err != nil {
		panic(err)
	}
	return b
}

func handler() http.Handler {
	listing := page()
	ready := []byte(`{"ready":true}`)
	write := func(w http.ResponseWriter, r *http.Request, status int, body []byte) {
		_, _ = io.Copy(io.Discard, r.Body) // read the request like a real candidate would
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		_, _ = w.Write(body)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("POST /listing", func(w http.ResponseWriter, r *http.Request) { write(w, r, http.StatusOK, listing) })
	mux.HandleFunc("POST /stock-events", func(w http.ResponseWriter, r *http.Request) { write(w, r, http.StatusAccepted, nil) })
	mux.HandleFunc("POST /rate-tables", func(w http.ResponseWriter, r *http.Request) { write(w, r, http.StatusAccepted, nil) })
	mux.HandleFunc("GET /ready", func(w http.ResponseWriter, r *http.Request) { write(w, r, http.StatusOK, ready) })
	return mux
}

func main() {
	flag.String("data", "", "dataset directory (ignored)")
	listen := flag.String("listen", "127.0.0.1:8080", "address to listen on")
	flag.Parse()

	srv := &http.Server{Addr: *listen, Handler: handler()}
	go func() {
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatal(err)
		}
	}()
	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGTERM, os.Interrupt)
	<-stop
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
}
