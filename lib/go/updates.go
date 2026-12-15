package promise

import (
	"encoding/json"
	"errors"
	"strconv"
)

// Event is a parsed stock event: SKU and location as indexes.
type Event struct {
	SKU, Loc int
	Qty      int32
}

// ParseEvents validates a /stock-events body as a whole (docs/candidate-interface.md):
// any unknown SKU or location, or a bad quantity, rejects the batch.
func (ds *Dataset) ParseEvents(body []byte) ([]Event, error) {
	var b struct {
		Events []struct {
			SKU       *string         `json:"sku"`
			Location  *string         `json:"location"`
			Available json.RawMessage `json:"available"`
		} `json:"events"`
	}
	if err := json.Unmarshal(body, &b); err != nil || b.Events == nil {
		return nil, bad("bad_request")
	}
	out := make([]Event, 0, len(b.Events))
	for _, e := range b.Events {
		loc := -1
		if e.Location != nil {
			if l, ok := ds.LocIndex[*e.Location]; ok {
				loc = l
			}
		}
		if loc < 0 {
			return nil, bad("unknown_location")
		}
		q, err := strconv.ParseInt(string(e.Available), 10, 32)
		if err != nil || q < 0 {
			return nil, bad("bad_request")
		}
		sku := -1
		if e.SKU != nil {
			sku = ds.SKUIndex(*e.SKU)
		}
		if sku < 0 {
			return nil, bad("unknown_sku")
		}
		out = append(out, Event{sku, loc, int32(q)})
	}
	return out, nil
}

// Apply events in order.
func (s *Stock) Apply(events []Event) {
	for _, e := range events {
		s.Set(e.SKU, e.Loc, e.Qty)
	}
}

// ReplaceService: every rate table of one service replaced by the rows in a Parquet file
// with the rate_rows schema (W3). The old Rates are not changed.
func (ds *Dataset) ReplaceService(old *Rates, service, path string) (*Rates, error) {
	s, ok := ds.SvcIndex[service]
	if !ok {
		return nil, bad("unknown_service")
	}
	var unknownOrigin bool
	repl, err := ds.readRates(path, func(row *RateRow) (bool, error) {
		if row.Service != service {
			return false, bad("bad_request")
		}
		if _, ok := ds.LocIndex[row.Origin]; !ok {
			unknownOrigin = true
			return false, nil
		}
		return true, nil
	})
	var re *RequestError
	switch {
	case errors.As(err, &re):
		return nil, err
	case err != nil:
		return nil, bad("bad_request")
	case unknownOrigin:
		return nil, bad("unknown_location")
	}
	out := &Rates{}
	for i := 0; i < old.Len(); i++ {
		if int(old.Service[i]) != s {
			out.append(old, i)
		}
	}
	for i := 0; i < repl.Len(); i++ {
		out.append(&repl, i)
	}
	return out, nil
}

func (r *Rates) append(from *Rates, i int) {
	r.Service = append(r.Service, from.Service[i])
	r.Origin = append(r.Origin, from.Origin[i])
	r.Start = append(r.Start, from.Start[i])
	r.End = append(r.End, from.End[i])
	r.WMin = append(r.WMin, from.WMin[i])
	r.WMax = append(r.WMax, from.WMax[i])
	r.Price = append(r.Price, from.Price[i])
	r.Transit = append(r.Transit, from.Transit[i])
}
