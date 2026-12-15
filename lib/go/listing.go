package promise

import (
	"bytes"
	"encoding/json"
	"errors"
	"strconv"
	"time"
)

// MaxLimit is the largest page a listing may ask for (docs/candidate-interface.md).
const MaxLimit = 1000

// RequestError is a 400 with an error code from docs/candidate-interface.md.
type RequestError struct{ Code string }

func (e *RequestError) Error() string { return e.Code }

func bad(code string) error { return &RequestError{code} }

type Query struct {
	Category   string
	PostalCode string
	Now        time.Time
	Fastest    bool
	Offset     int
	Limit      int
	MaxTier    int               // -1: no filter
	Methods    *[NumMethods]bool // nil: every method
}

// ParseQuery validates a /listing body the way the harness's parse_listing does.
func ParseQuery(body []byte) (Query, error) {
	q := Query{Limit: 48, MaxTier: -1}
	var raw map[string]json.RawMessage
	if err := json.Unmarshal(body, &raw); err != nil || raw == nil {
		return q, bad("bad_request")
	}
	str := func(name string, dst *string) bool {
		v, ok := raw[name]
		return ok && json.Unmarshal(v, dst) == nil && v[0] == '"'
	}
	var now string
	if !str("category", &q.Category) || !str("postal_code", &q.PostalCode) || !str("now", &now) {
		return q, bad("bad_request")
	}
	t, err := ParseNow(now)
	if err != nil {
		return q, bad("bad_request")
	}
	q.Now = t
	if v, ok := raw["sort"]; ok {
		var s string
		if json.Unmarshal(v, &s) != nil || (s != "relevance" && s != "fastest") {
			return q, bad("bad_request")
		}
		q.Fastest = s == "fastest"
	}
	integer := func(name string, dst *int) bool {
		v, ok := raw[name]
		if !ok {
			return true
		}
		n, err := strconv.Atoi(string(bytes.TrimSpace(v)))
		if err != nil {
			return false
		}
		*dst = n
		return true
	}
	if !integer("offset", &q.Offset) || !integer("limit", &q.Limit) || q.Offset < 0 || q.Limit < 1 || q.Limit > MaxLimit {
		return q, bad("bad_request")
	}
	if v, ok := raw["max_tier"]; ok && !isNull(v) {
		if !integer("max_tier", &q.MaxTier) || q.MaxTier < 0 || q.MaxTier > MaxTier {
			return q, bad("bad_request")
		}
	}
	if v, ok := raw["methods"]; ok && !isNull(v) {
		var names []string
		if json.Unmarshal(v, &names) != nil || names == nil {
			return q, bad("bad_request")
		}
		var set [NumMethods]bool
		for _, n := range names {
			m := MethodIndex(n)
			if m < 0 {
				return q, bad("bad_request")
			}
			set[m] = true
		}
		q.Methods = &set
	}
	return q, nil
}

func isNull(v json.RawMessage) bool { return string(bytes.TrimSpace(v)) == "null" }

// Item is one SKU of a listing: its best tier over the shown methods (-1: undeliverable)
// and the options of those methods.
type Item struct {
	SKU      int
	BestTier int
	Options  [NumMethods]Option
	Tiers    [NumMethods]int
}

type Result struct {
	Page       []Item
	Total      int
	TierCounts [MaxTier + 1]int
}

// Resolve a postal code to its key, zone and destination leaf.
func (t *Table) Resolve(code string) (key int64, zone int, err error) {
	key, err = BrazilKey(code)
	if err != nil {
		return 0, 0, err
	}
	if _, ok := t.DS.Areas.Leaves.Find(key); !ok {
		return 0, 0, ErrUnknownPostalCode
	}
	zone, ok := t.Zones.Find(key)
	if !ok {
		return 0, 0, ErrUnknownPostalCode
	}
	return key, zone, nil
}

// Item of one SKU from a slice: the shown methods, their tiers and the best tier.
func (sl *Slice) Item(t *Table, sku int, stock []StockEntry, methods *[NumMethods]bool) Item {
	it := Item{SKU: sku, BestTier: -1}
	opts := sl.Promise(int(t.ClassOf[sku]), stock)
	for m := 0; m < NumMethods; m++ {
		if !opts[m].Set || (methods != nil && !methods[m]) {
			continue
		}
		it.Options[m] = opts[m]
		tier := Tier(sl.Today, opts[m].Date)
		it.Tiers[m] = tier
		if it.BestTier < 0 || tier < it.BestTier {
			it.BestTier = tier
		}
	}
	return it
}

// BestTier of one SKU over the shown methods, -1 if none delivers. Equal to Item(...).BestTier.
func (sl *Slice) BestTier(class int, stock []StockEntry, methods *[NumMethods]bool) int {
	best := -1
	for _, e := range stock {
		if e.Qty < 1 {
			continue
		}
		base := (int(e.Loc)*sl.nClass + class) * NumMethods
		for m := 0; m < NumMethods; m++ {
			o := sl.best[base+m]
			if !o.Set || (methods != nil && !methods[m]) {
				continue
			}
			if tier := Tier(sl.Today, o.Date); best < 0 || tier < best {
				best = tier
			}
		}
	}
	return best
}

// Listing answers a query with stock (domain section 8; oracle.assemble): every SKU of
// the category in relevance order, counted, filtered, sorted and sliced.
func (t *Table) Listing(q Query, stock *Stock) (Result, error) {
	var r Result
	c, ok := t.DS.CatIndex[q.Category]
	if !ok {
		return r, bad("unknown_category")
	}
	_, zone, err := t.Resolve(q.PostalCode)
	switch {
	case errors.Is(err, ErrInvalidPostalCode):
		return r, bad("invalid_postal_code")
	case err != nil:
		return r, bad("unknown_postal_code")
	}
	sl := t.Slice(zone, q.Now)
	members := t.DS.CatMembers[c]
	// Pass 1: best tier per SKU, compactly. Full items are built for the page only.
	type hit struct {
		sku  int32
		tier int8
	}
	hits := make([]hit, 0, len(members))
	var buf []StockEntry
	filter := q.MaxTier >= 0 || q.Methods != nil
	var perTier [MaxTier + 2]int // fastest: counts of kept SKUs per rank
	for _, sku := range members {
		buf = stock.Entries(int(sku), buf[:0])
		tier := sl.BestTier(int(t.ClassOf[sku]), buf, q.Methods)
		if tier >= 0 {
			r.TierCounts[tier]++
		}
		if filter && (tier < 0 || (q.MaxTier >= 0 && tier > q.MaxTier)) {
			continue
		}
		hits = append(hits, hit{sku, int8(tier)})
		perTier[rank(tier)]++
	}
	r.Total = len(hits)
	lo := min(q.Offset, len(hits))
	hi := min(lo+q.Limit, len(hits))
	page := make([]int32, 0, hi-lo)
	if !q.Fastest {
		for _, h := range hits[lo:hi] {
			page = append(page, h.sku)
		}
	} else {
		// A stable sort by rank is a counting sort: rank k starts after all lower ranks.
		var next [MaxTier + 2]int
		for k := 1; k < len(next); k++ {
			next[k] = next[k-1] + perTier[k-1]
		}
		page = page[:hi-lo]
		for _, h := range hits {
			k := rank(int(h.tier))
			if pos := next[k]; pos >= lo && pos < hi {
				page[pos-lo] = h.sku
			}
			next[k]++
		}
	}
	r.Page = make([]Item, len(page))
	for i, sku := range page {
		buf = stock.Entries(int(sku), buf[:0])
		r.Page[i] = sl.Item(t, int(sku), buf, q.Methods)
	}
	return r, nil
}

func rank(tier int) int {
	if tier < 0 {
		return MaxTier + 1
	}
	return tier
}

// AppendJSON writes a result as the interface's response body.
func (t *Table) AppendJSON(b []byte, r Result) []byte {
	b = append(b, `{"total":`...)
	b = strconv.AppendInt(b, int64(r.Total), 10)
	b = append(b, `,"tier_counts":[`...)
	for i, n := range r.TierCounts {
		if i > 0 {
			b = append(b, ',')
		}
		b = strconv.AppendInt(b, int64(n), 10)
	}
	b = append(b, `],"page":[`...)
	for i, it := range r.Page {
		if i > 0 {
			b = append(b, ',')
		}
		b = append(b, `{"sku":"`...)
		b = append(b, t.DS.SKUs.IDs.bytesAt(it.SKU)...)
		b = append(b, `","best_tier":`...)
		if it.BestTier < 0 {
			b = append(b, "null"...)
		} else {
			b = strconv.AppendInt(b, int64(it.BestTier), 10)
		}
		b = append(b, `,"methods":{`...)
		first := true
		for m := 0; m < NumMethods; m++ {
			if !it.Options[m].Set {
				continue
			}
			if !first {
				b = append(b, ',')
			}
			first = false
			b = append(b, '"')
			b = append(b, MethodNames[m]...)
			b = append(b, `":{"tier":`...)
			b = strconv.AppendInt(b, int64(it.Tiers[m]), 10)
			b = append(b, `,"price":`...)
			b = strconv.AppendInt(b, int64(it.Options[m].Price), 10)
			b = append(b, '}')
		}
		b = append(b, "}}"...)
	}
	return append(b, "]}"...)
}

// ErrorJSON is the body of a 400.
func ErrorJSON(code string) []byte { return []byte(`{"error":"` + code + `"}`) }
