// Package promise is the shared Go library of the candidates (docs/promise-table.md):
// it reads a generated dataset (docs/dataset-format.md), builds postal zones and the
// promise table, keeps stock, and answers the candidate interface's listing query
// (docs/candidate-interface.md) exactly as the oracle does.
package promise

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"github.com/parquet-go/parquet-go"
)

// Methods, in the order used for arrays. Names as in the interface.
const (
	SameDay = iota
	Express
	Standard
	NumMethods
)

var MethodNames = [NumMethods]string{"same_day", "express", "standard"}

func MethodIndex(name string) int { return indexOf(MethodNames[:], name) }

type Location struct {
	ID       string
	Kind     string
	Area     int // leaf area index
	Weekdays [7]bool
	Cutoff   time.Duration // since local midnight
	Handling int
	Priority int
	TZ       *time.Location
}

type Service struct {
	ID           string
	Carrier      string
	Method       int
	Weekdays     [7]bool
	CubicDivisor int64
	Restricted   [][2]int64
}

// Rates holds rate rows as columns. Services and origins are indexes.
type Rates struct {
	Service []int16
	Origin  []int16
	Start   []int64
	End     []int64
	WMin    []int32
	WMax    []int32
	Price   []int32
	Transit []int16
}

func (r *Rates) Len() int { return len(r.Start) }

type Areas struct {
	ID       []string
	Index    map[string]int
	Parent   []int
	TZ       []*time.Location // inherited
	TZName   []string
	Leaves   Intervals // postal key → leaf area index
	holidays []daySet
	national daySet
	Class    []int32 // leaf → area class (time zone name and holiday set)
	Classes  int
}

func (a *Areas) HolidayAt(d Day, leaf int) bool { return a.holidays[leaf].has(d) }
func (a *Areas) National(d Day) bool            { return a.national.has(d) }

// daySet is a bitset of days from lo: holidays are looked up for every option of every
// query, and a map lookup was a tenth of building a slice.
type daySet struct {
	lo   Day
	bits []uint64
}

func newDaySet(days []Day) daySet {
	if len(days) == 0 {
		return daySet{}
	}
	lo, hi := days[0], days[0]
	for _, d := range days {
		lo, hi = min(lo, d), max(hi, d)
	}
	s := daySet{lo: lo, bits: make([]uint64, (hi-lo)/64+1)}
	for _, d := range days {
		s.bits[(d-lo)/64] |= 1 << ((d - lo) % 64)
	}
	return s
}

func (s daySet) has(d Day) bool {
	i := d - s.lo
	return i >= 0 && int(i/64) < len(s.bits) && s.bits[i/64]&(1<<(i%64)) != 0
}

type Dataset struct {
	Dir        string
	Manifest   map[string]any
	Areas      Areas
	Locations  []Location // sorted by ID
	LocIndex   map[string]int
	Services   []Service // sorted by ID
	SvcIndex   map[string]int
	Rates      Rates
	SKUs       SKUs
	Categories []string
	CatIndex   map[string]int
	CatMembers [][]int32 // per category: SKU indexes, relevance descending
	Stock      *Stock
}

type SKUs struct {
	IDs      StringTable // sorted
	Weight   []int32
	Length   []int32
	Width    []int32
	Height   []int32
	Category []int32
}

func (s *SKUs) Len() int { return s.IDs.Len() }

// BillableWeight with a service's cubic divisor (domain section 4; model.Sku.billable_weight).
func (s *SKUs) BillableWeight(i int, svc *Service) int64 {
	volume := int64(s.Length[i]) * int64(s.Width[i]) * int64(s.Height[i]) * 1000
	cubic := (volume + svc.CubicDivisor - 1) / svc.CubicDivisor
	if w := int64(s.Weight[i]); w > cubic {
		return w
	}
	return cubic
}

// StringTable stores many short strings in one buffer, sorted, for lookup by binary search.
type StringTable struct {
	buf  []byte
	offs []uint32 // len = n+1
}

func (t *StringTable) Len() int { return len(t.offs) - 1 }
func (t *StringTable) At(i int) string {
	return string(t.buf[t.offs[i]:t.offs[i+1]])
}
func (t *StringTable) bytesAt(i int) []byte { return t.buf[t.offs[i]:t.offs[i+1]] }
func (t *StringTable) Find(s string) int {
	n := t.Len()
	i := sort.Search(n, func(i int) bool { return string(t.bytesAt(i)) >= s })
	if i < n && string(t.bytesAt(i)) == s {
		return i
	}
	return -1
}
func (t *StringTable) add(s string) {
	if t.offs == nil {
		t.offs = []uint32{0}
	}
	t.buf = append(t.buf, s...)
	t.offs = append(t.offs, uint32(len(t.buf)))
}

// -- reading -------------------------------------------------------------------------

func readAll[T any](path string) ([]T, error) {
	rows, err := parquet.ReadFile[T](path)
	if err != nil {
		return nil, fmt.Errorf("%s: %w", filepath.Base(path), err)
	}
	return rows, nil
}

// readBatches streams a big file in batches, to keep memory flat.
func readBatches[T any](path string, each func([]T) error) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		return err
	}
	pf, err := parquet.OpenFile(f, st.Size())
	if err != nil {
		return fmt.Errorf("%s: %w", filepath.Base(path), err)
	}
	r := parquet.NewGenericReader[T](pf)
	defer r.Close()
	buf := make([]T, 64*1024)
	for {
		n, err := r.Read(buf)
		if n > 0 {
			if e := each(buf[:n]); e != nil {
				return e
			}
		}
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return fmt.Errorf("%s: %w", filepath.Base(path), err)
		}
	}
}

type areaRow struct {
	ID     string  `parquet:"id"`
	Parent *string `parquet:"parent,optional"`
	TZ     *string `parquet:"time_zone,optional"`
}
type rangeRow struct {
	Area  string `parquet:"area"`
	Start int64  `parquet:"key_start"`
	End   int64  `parquet:"key_end"`
}
type holidayRow struct {
	Date int32  `parquet:"date,date"`
	Area string `parquet:"area"`
}
type locationRow struct {
	ID       string   `parquet:"id"`
	Kind     string   `parquet:"kind"`
	Area     string   `parquet:"area"`
	Weekdays []string `parquet:"working_weekdays,list"`
	Cutoff   string   `parquet:"cutoff"`
	Handling int64    `parquet:"handling_days"`
	Priority int64    `parquet:"priority"`
}
type serviceRow struct {
	ID       string   `parquet:"id"`
	Carrier  string   `parquet:"carrier"`
	Method   string   `parquet:"method"`
	Weekdays []string `parquet:"working_weekdays,list"`
	Divisor  int64    `parquet:"cubic_divisor"`
	Currency string   `parquet:"currency"`
}
type restrictedRow struct {
	Service string `parquet:"service"`
	Start   int64  `parquet:"key_start"`
	End     int64  `parquet:"key_end"`
}
type RateRow struct {
	Service string `parquet:"service"`
	Origin  string `parquet:"origin"`
	Start   int64  `parquet:"key_start"`
	End     int64  `parquet:"key_end"`
	WMin    int64  `parquet:"weight_min"`
	WMax    int64  `parquet:"weight_max"`
	Price   int64  `parquet:"price"`
	Transit int64  `parquet:"transit_days"`
}
type skuRow struct {
	ID        string `parquet:"id"`
	Weight    int64  `parquet:"weight"`
	Length    int64  `parquet:"length"`
	Width     int64  `parquet:"width"`
	Height    int64  `parquet:"height"`
	Category  string `parquet:"category"`
	Relevance int64  `parquet:"relevance"`
}
type categoryRow struct {
	ID string `parquet:"id"`
}
type stockRow struct {
	SKU       string `parquet:"sku"`
	Location  string `parquet:"location"`
	Available int64  `parquet:"available"`
}

// Load reads a dataset directory (format 2).
func Load(dir string) (*Dataset, error) {
	ds := &Dataset{Dir: dir}
	raw, err := os.ReadFile(filepath.Join(dir, "manifest.json"))
	if err != nil {
		return nil, err
	}
	if err := json.Unmarshal(raw, &ds.Manifest); err != nil {
		return nil, err
	}
	if f, _ := ds.Manifest["format"].(float64); f != 2 || ds.Manifest["country"] != "BR" {
		return nil, fmt.Errorf("unsupported dataset: format %v, country %v", ds.Manifest["format"], ds.Manifest["country"])
	}
	steps := []func() error{ds.loadAreas, ds.loadLocations, ds.loadServices, ds.loadRates, ds.loadSKUs, ds.loadStock}
	for _, step := range steps {
		if err := step(); err != nil {
			return nil, err
		}
	}
	return ds, nil
}

func (ds *Dataset) path(name string) string { return filepath.Join(ds.Dir, name) }

func (ds *Dataset) loadAreas() error {
	rows, err := readAll[areaRow](ds.path("areas.parquet"))
	if err != nil {
		return err
	}
	a := &ds.Areas
	a.Index = map[string]int{}
	for i, r := range rows {
		a.ID = append(a.ID, r.ID)
		a.Index[r.ID] = i
	}
	a.Parent = make([]int, len(rows))
	tzName := make([]string, len(rows))
	for i, r := range rows {
		a.Parent[i] = -1
		if r.Parent != nil {
			p, ok := a.Index[*r.Parent]
			if !ok {
				return fmt.Errorf("area %s: unknown parent %s", r.ID, *r.Parent)
			}
			a.Parent[i] = p
		}
		if r.TZ != nil {
			tzName[i] = *r.TZ
		}
	}
	a.TZ = make([]*time.Location, len(rows))
	a.TZName = make([]string, len(rows))
	zones := map[string]*time.Location{}
	for i := range rows {
		for j := i; j >= 0; j = a.Parent[j] {
			if tzName[j] != "" {
				a.TZName[i] = tzName[j]
				break
			}
		}
		if a.TZName[i] == "" {
			continue // only the root may lack one; leaves are checked below
		}
		if zones[a.TZName[i]] == nil {
			loc, err := time.LoadLocation(a.TZName[i])
			if err != nil {
				return err
			}
			zones[a.TZName[i]] = loc
		}
		a.TZ[i] = zones[a.TZName[i]]
	}

	ranges, err := readAll[rangeRow](ds.path("area_ranges.parquet"))
	if err != nil {
		return err
	}
	sort.Slice(ranges, func(i, j int) bool { return ranges[i].Start < ranges[j].Start })
	for i, r := range ranges {
		leaf, ok := a.Index[r.Area]
		if !ok {
			return fmt.Errorf("postal range on unknown area %s", r.Area)
		}
		if a.TZ[leaf] == nil {
			return fmt.Errorf("area %s has no time zone", r.Area)
		}
		if i > 0 && r.Start <= ranges[i-1].End {
			return fmt.Errorf("postal ranges overlap at %d", r.Start)
		}
		a.Leaves.Start = append(a.Leaves.Start, r.Start)
		a.Leaves.End = append(a.Leaves.End, r.End)
		a.Leaves.Value = append(a.Leaves.Value, int32(leaf))
	}

	hols, err := readAll[holidayRow](ds.path("holidays.parquet"))
	if err != nil {
		return err
	}
	own := make([][]Day, len(rows))
	for _, h := range hols {
		i, ok := a.Index[h.Area]
		if !ok {
			return fmt.Errorf("holiday on unknown area %s", h.Area)
		}
		own[i] = append(own[i], Day(h.Date))
	}
	root := -1
	for i, p := range a.Parent {
		if p < 0 {
			root = i
		}
	}
	a.national = newDaySet(own[root])
	a.holidays = make([]daySet, len(rows))
	a.Class = make([]int32, len(rows))
	classes := map[string]int32{}
	for i := range rows {
		set := map[Day]bool{}
		var days []int
		var all []Day
		for j := i; j >= 0; j = a.Parent[j] {
			for _, d := range own[j] {
				if !set[d] {
					set[d] = true
					days = append(days, int(d))
					all = append(all, d)
				}
			}
		}
		a.holidays[i] = newDaySet(all)
		sort.Ints(days)
		key := fmt.Sprint(a.TZName[i], days)
		c, ok := classes[key]
		if !ok {
			c = int32(len(classes))
			classes[key] = c
		}
		a.Class[i] = c
	}
	a.Classes = len(classes)
	return nil
}

func (ds *Dataset) loadLocations() error {
	rows, err := readAll[locationRow](ds.path("locations.parquet"))
	if err != nil {
		return err
	}
	sort.Slice(rows, func(i, j int) bool { return rows[i].ID < rows[j].ID })
	ds.LocIndex = map[string]int{}
	for i, r := range rows {
		area, ok := ds.Areas.Index[r.Area]
		if !ok {
			return fmt.Errorf("location %s: unknown area %s", r.ID, r.Area)
		}
		wd, err := parseWeekdays(r.Weekdays)
		if err != nil {
			return err
		}
		cut, err := time.Parse("15:04", r.Cutoff)
		if err != nil {
			return fmt.Errorf("location %s: cutoff: %w", r.ID, err)
		}
		ds.Locations = append(ds.Locations, Location{
			ID: r.ID, Kind: r.Kind, Area: area, Weekdays: wd,
			Cutoff:   time.Duration(cut.Hour())*time.Hour + time.Duration(cut.Minute())*time.Minute,
			Handling: int(r.Handling), Priority: int(r.Priority), TZ: ds.Areas.TZ[area],
		})
		ds.LocIndex[r.ID] = i
	}
	return nil
}

func (ds *Dataset) loadServices() error {
	rows, err := readAll[serviceRow](ds.path("services.parquet"))
	if err != nil {
		return err
	}
	sort.Slice(rows, func(i, j int) bool { return rows[i].ID < rows[j].ID })
	ds.SvcIndex = map[string]int{}
	for i, r := range rows {
		m := MethodIndex(r.Method)
		if m < 0 {
			return fmt.Errorf("service %s: unknown method %s", r.ID, r.Method)
		}
		wd, err := parseWeekdays(r.Weekdays)
		if err != nil {
			return err
		}
		ds.Services = append(ds.Services, Service{ID: r.ID, Carrier: r.Carrier, Method: m, Weekdays: wd, CubicDivisor: r.Divisor})
		ds.SvcIndex[r.ID] = i
	}
	res, err := readAll[restrictedRow](ds.path("restricted.parquet"))
	if err != nil {
		return err
	}
	for _, r := range res {
		i, ok := ds.SvcIndex[r.Service]
		if !ok {
			return fmt.Errorf("restricted range for unknown service %s", r.Service)
		}
		ds.Services[i].Restricted = append(ds.Services[i].Restricted, [2]int64{r.Start, r.End})
	}
	return nil
}

// ReadRates reads rate rows in the rate_rows.parquet schema.
func (ds *Dataset) ReadRates(path string) (Rates, error) { return ds.readRates(path, nil) }

// readRates with an optional check per row: keep it, skip it, or fail.
func (ds *Dataset) readRates(path string, check func(*RateRow) (bool, error)) (Rates, error) {
	var r Rates
	err := readBatches(path, func(rows []RateRow) error {
		for k := range rows {
			x := &rows[k]
			if check != nil {
				keep, err := check(x)
				if err != nil {
					return err
				}
				if !keep {
					continue
				}
			}
			s, ok := ds.SvcIndex[x.Service]
			if !ok {
				return fmt.Errorf("rate row for unknown service %s", x.Service)
			}
			o, ok := ds.LocIndex[x.Origin]
			if !ok {
				return fmt.Errorf("rate row from unknown location %s", x.Origin)
			}
			if !(0 <= x.WMin && x.WMin < x.WMax) || x.Transit < 0 || x.Price < 0 || x.Start > x.End {
				return fmt.Errorf("invalid rate row %+v", *x)
			}
			r.Service = append(r.Service, int16(s))
			r.Origin = append(r.Origin, int16(o))
			r.Start = append(r.Start, x.Start)
			r.End = append(r.End, x.End)
			r.WMin = append(r.WMin, int32(x.WMin))
			r.WMax = append(r.WMax, int32(x.WMax))
			r.Price = append(r.Price, int32(x.Price))
			r.Transit = append(r.Transit, int16(x.Transit))
		}
		return nil
	})
	return r, err
}

func (ds *Dataset) loadRates() error {
	r, err := ds.ReadRates(ds.path("rate_rows.parquet"))
	ds.Rates = r
	return err
}

func (ds *Dataset) loadSKUs() error {
	cats, err := readAll[categoryRow](ds.path("categories.parquet"))
	if err != nil {
		return err
	}
	ds.CatIndex = map[string]int{}
	for i, c := range cats {
		ds.Categories = append(ds.Categories, c.ID)
		ds.CatIndex[c.ID] = i
	}
	var relevance []int64
	s := &ds.SKUs
	prev := ""
	err = readBatches(ds.path("skus.parquet"), func(rows []skuRow) error {
		for _, r := range rows {
			if s.IDs.Len() > 0 && r.ID <= prev {
				return fmt.Errorf("skus.parquet is not sorted by id at %s", r.ID)
			}
			prev = r.ID
			c, ok := ds.CatIndex[r.Category]
			if !ok {
				return fmt.Errorf("sku %s: unknown category %s", r.ID, r.Category)
			}
			s.IDs.add(r.ID)
			s.Weight = append(s.Weight, int32(r.Weight))
			s.Length = append(s.Length, int32(r.Length))
			s.Width = append(s.Width, int32(r.Width))
			s.Height = append(s.Height, int32(r.Height))
			s.Category = append(s.Category, int32(c))
			relevance = append(relevance, r.Relevance)
		}
		return nil
	})
	if err != nil {
		return err
	}
	ds.CatMembers = make([][]int32, len(cats))
	for i, c := range s.Category {
		ds.CatMembers[c] = append(ds.CatMembers[c], int32(i))
	}
	for _, m := range ds.CatMembers {
		sort.Slice(m, func(a, b int) bool { return relevance[m[a]] > relevance[m[b]] })
	}
	return nil
}

func (ds *Dataset) loadStock() error {
	n := ds.SKUs.Len()
	st := newStock(make([]int32, n+1), nil, nil)
	i := 0 // SKU cursor: stock.parquet is sorted by SKU, like skus.parquet
	err := readBatches(ds.path("stock.parquet"), func(rows []stockRow) error {
		for _, r := range rows {
			for i < n && ds.SKUs.IDs.At(i) < r.SKU {
				i++
				st.start[i] = int32(len(st.loc))
			}
			if i >= n || ds.SKUs.IDs.At(i) != r.SKU {
				return fmt.Errorf("stock for unknown sku %s (or stock.parquet not sorted)", r.SKU)
			}
			l, ok := ds.LocIndex[r.Location]
			if !ok {
				return fmt.Errorf("stock at unknown location %s", r.Location)
			}
			st.loc = append(st.loc, int16(l))
			st.qty = append(st.qty, int32(r.Available))
		}
		return nil
	})
	for i < n {
		i++
		st.start[i] = int32(len(st.loc))
	}
	ds.Stock = st
	return err
}

// SKUIndex finds a SKU by id, or -1.
func (ds *Dataset) SKUIndex(id string) int { return ds.SKUs.IDs.Find(id) }

func (ds *Dataset) String() string {
	return fmt.Sprintf("dataset %s: %d areas, %d locations, %d services, %d rate rows, %d SKUs, %d categories",
		strings.TrimSuffix(filepath.Base(ds.Dir), "/"), len(ds.Areas.ID), len(ds.Locations), len(ds.Services),
		ds.Rates.Len(), ds.SKUs.Len(), len(ds.Categories))
}
