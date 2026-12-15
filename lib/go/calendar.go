package promise

import (
	"fmt"
	"time"
	_ "time/tzdata" // the same time zone rules on every machine
)

// Day is a calendar date: days since 1970-01-01.
type Day int32

func DayOf(t time.Time) Day {
	y, m, d := t.Date()
	return Day(time.Date(y, m, d, 0, 0, 0, 0, time.UTC).Unix() / 86400)
}

func (d Day) String() string { return time.Unix(int64(d)*86400, 0).UTC().Format("2006-01-02") }

// Weekday with Monday = 0, as in the dataset ("mon" .. "sun").
func (d Day) Weekday() int { return (int(d) + 3) % 7 }

var weekdayNames = []string{"mon", "tue", "wed", "thu", "fri", "sat", "sun"}

func parseWeekdays(names []string) ([7]bool, error) {
	var w [7]bool
	for _, n := range names {
		i := indexOf(weekdayNames, n)
		if i < 0 {
			return w, fmt.Errorf("unknown weekday %q", n)
		}
		w[i] = true
	}
	return w, nil
}

func indexOf(xs []string, x string) int {
	for i, v := range xs {
		if v == x {
			return i
		}
	}
	return -1
}

// MaxTier: tiers from 10 on are reported as 10 (domain section 7).
const MaxTier = 10

const searchLimit = 366

// nextDayWhere is the first day strictly after d for which ok holds.
func nextDayWhere(d Day, ok func(Day) bool) Day {
	for i := 0; i < searchLimit; i++ {
		d++
		if ok(d) {
			return d
		}
	}
	panic("no qualifying day within a year; check the calendars")
}

func moveForward(d Day, n int, ok func(Day) bool) Day {
	for i := 0; i < n; i++ {
		d = nextDayWhere(d, ok)
	}
	return d
}

func (ds *Dataset) locationBusinessDay(d Day, l *Location) bool {
	return l.Weekdays[d.Weekday()] && !ds.Areas.HolidayAt(d, l.Area)
}

func (ds *Dataset) carrierWorkingDay(d Day, s *Service) bool {
	return s.Weekdays[d.Weekday()] && !ds.Areas.National(d)
}

// StartDay is step 1 of domain section 6: today at the location if it's a business day
// and before the cutoff, otherwise the next business day. It changes only at the
// location's local midnight and cutoff.
func (ds *Dataset) StartDay(l *Location, now time.Time) Day {
	local := now.In(l.TZ)
	today := DayOf(local)
	h, m, s := local.Clock()
	sinceMidnight := time.Duration(h)*time.Hour + time.Duration(m)*time.Minute + time.Duration(s)*time.Second + time.Duration(local.Nanosecond())
	ok := func(d Day) bool { return ds.locationBusinessDay(d, l) }
	if ok(today) && sinceMidnight < l.Cutoff {
		return today
	}
	return nextDayWhere(today, ok)
}

// DeliveryFromStart is steps 2 to 5 of domain section 6.
func (ds *Dataset) DeliveryFromStart(start Day, l *Location, s *Service, transit int, destination int) Day {
	locOK := func(d Day) bool { return ds.locationBusinessDay(d, l) }
	carOK := func(d Day) bool { return ds.carrierWorkingDay(d, s) }
	ready := moveForward(start, l.Handling, locOK)
	dispatch := ready
	if !carOK(ready) {
		dispatch = nextDayWhere(ready, carOK)
	}
	arrival := moveForward(dispatch, transit, carOK)
	if !ds.Areas.HolidayAt(arrival, destination) {
		return arrival
	}
	return nextDayWhere(arrival, func(d Day) bool { return carOK(d) && !ds.Areas.HolidayAt(d, destination) })
}

// Tier of a delivery date for a query at now, destination leaf area (domain section 7).
func (ds *Dataset) Today(now time.Time, destination int) Day {
	return DayOf(now.In(ds.Areas.TZ[destination]))
}

func Tier(today, delivery Day) int {
	t := int(delivery - today)
	if t > MaxTier {
		return MaxTier
	}
	return t
}

// ParseNow accepts ISO 8601 with an offset, as the interface sends it ("…-03:00", "…Z"),
// with or without seconds and fractions. A time without an offset is an error.
func ParseNow(s string) (time.Time, error) {
	var err error
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00"} {
		var t time.Time
		if t, err = time.Parse(layout, s); err == nil {
			return t, nil
		}
	}
	return time.Time{}, err
}
