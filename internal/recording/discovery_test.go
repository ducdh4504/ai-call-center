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
		"valid.ready":    []byte(`{"id":"valid","caller":"1002","callee":"1001","started":1,"answered":2,"ended":4}`),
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
	if err != nil || len(calls) != 1 || calls[0].ID != "valid" || calls[0].Caller != "1002" || calls[0].Duration != 2 {
		t.Fatalf("discovered calls=%+v error=%v", calls, err)
	}
}
