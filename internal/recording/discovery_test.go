package recording

import (
	"context"
	"os"
	"path/filepath"
	"testing"

	"ai-call-center/internal/storage"
)

func TestDiscoverRequiresPublishedMarkerAndNonemptyWAV(t *testing.T) {
	ctx := context.Background()
	dir := t.TempDir()
	db, err := storage.Open(filepath.Join(t.TempDir(), "test.sqlite"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	files := map[string][]byte{
		"open.wav":       make([]byte, 80),
		"open.tmp":       []byte(`{"id":"open","caller":"1001","callee":"1002","started":1,"answered":2,"ended":4}`),
		"empty.wav":      make([]byte, 44),
		"empty.ready":    []byte(`{"id":"empty","caller":"1002","callee":"1001","started":1,"answered":2,"ended":4}`),
		"valid.wav":      make([]byte, 80),
		"valid.ready":    []byte(`{"id":"valid","caller":"1003","callee":"1008","started":1,"answered":2,"ended":4}`),
		"mismatch.wav":   make([]byte, 80),
		"mismatch.ready": []byte(`{"id":"../valid","caller":"1002","callee":"1001","started":1,"answered":2,"ended":4}`),
	}
	for name, data := range files {
		if err := os.WriteFile(filepath.Join(dir, name), data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	for range 2 {
		if err := Discover(ctx, root, db); err != nil {
			t.Fatal(err)
		}
	}
	calls, err := db.List(ctx, 50, 0)
	if err != nil || len(calls) != 1 || calls[0].ID != "valid" || calls[0].Caller != "1003" || calls[0].Callee != "1008" || calls[0].Duration != 2 {
		t.Fatalf("discovered calls=%+v error=%v", calls, err)
	}
}

func TestDiscoverSIPRouteBoundaries(t *testing.T) {
	for _, route := range []struct {
		caller, callee string
		allowed        bool
	}{
		{"1001", "1008", true}, {"1008", "1001", true}, {"1003", "7000", true},
		{"9101", "9102", true}, {"9101", "7000", true},
		{"1000", "1008", false}, {"1008", "1009", false}, {"1008", "1008", false},
		{"1008", "9101", false}, {"1008", "9102", false}, {"9102", "7000", false},
		{"9101", "1008", false}, {"1008", "10031", false},
	} {
		if got := valid(marker{Caller: route.caller, Callee: route.callee, Started: 1, Answered: 2, Ended: 4}); got != route.allowed {
			t.Errorf("%s -> %s allowed = %t, want %t", route.caller, route.callee, got, route.allowed)
		}
	}
}
