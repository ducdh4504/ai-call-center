package api

import (
	"net/url"
	"strconv"
	"testing"
)

func TestHistoryPageValidation(t *testing.T) {
	for _, size := range []int{5, 10, 20, 50, 100} {
		f, err := parseHistory(url.Values{"page_size": {strconv.Itoa(size)}})
		if err != nil || f.Size != size || f.Page != 1 {
			t.Fatalf("size %d: %+v %v", size, f, err)
		}
	}
	for _, query := range []string{"page=0", "page_size=25", "q=%27%3B", "type=external", "from=2026-03-02&to=2026-03-01", "caller=9999"} {
		params, err := url.ParseQuery(query)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := parseHistory(params); err == nil {
			t.Errorf("accepted %s", query)
		}
	}
}

func TestHistoryHumanExtensionFilters(t *testing.T) {
	for n := 1001; n <= 1008; n++ {
		extension := strconv.Itoa(n)
		if _, err := parseHistory(url.Values{"caller": {extension}, "callee": {extension}}); err != nil {
			t.Fatalf("rejected %s: %v", extension, err)
		}
	}
	for _, extension := range []string{"1000", "1009", "10010", "1008*"} {
		if _, err := parseHistory(url.Values{"caller": {extension}}); err == nil {
			t.Fatalf("accepted caller %s", extension)
		}
		if _, err := parseHistory(url.Values{"callee": {extension}}); err == nil {
			t.Fatalf("accepted callee %s", extension)
		}
	}
}
