package promise

import (
	"errors"
	"sort"
)

var (
	ErrInvalidPostalCode = errors.New("invalid_postal_code")
	ErrUnknownPostalCode = errors.New("unknown_postal_code")
)

// BrazilKey normalizes a CEP ("01310-100", "01.310-100", "01310100") and encodes it as
// its 8 digits read as an integer (domain section 1; promise_ref.countries.brazil).
func BrazilKey(raw string) (int64, error) {
	var key int64
	n := 0
	for _, r := range raw {
		switch {
		case r == '.' || r == '-' || r == ' ' || r == '\t' || r == '\n' || r == '\r' || r == '\v' || r == '\f':
			continue
		case r >= '0' && r <= '9':
			key = key*10 + int64(r-'0')
			n++
		default:
			return 0, ErrInvalidPostalCode
		}
	}
	if n != 8 {
		return 0, ErrInvalidPostalCode
	}
	return key, nil
}

// Intervals is a sorted list of disjoint closed key intervals, each with a value.
type Intervals struct {
	Start, End []int64
	Value      []int32
}

func (iv *Intervals) Find(key int64) (int32, bool) {
	i := sort.Search(len(iv.Start), func(i int) bool { return iv.Start[i] > key }) - 1
	if i >= 0 && key <= iv.End[i] {
		return iv.Value[i], true
	}
	return -1, false
}
