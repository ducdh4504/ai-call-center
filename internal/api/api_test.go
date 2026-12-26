package api

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"

	"ai-call-center/internal/recording"
	"ai-call-center/internal/storage"
)

func TestStaticAndAPIRoutesShareTheServer(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "index.html"), []byte("dashboard test fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	db, err := storage.Open(filepath.Join(t.TempDir(), "test.sqlite"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	server := (&Server{Pipeline: recording.Pipeline{Store: db}, Web: dir}).Handler()
	for _, test := range []struct {
		method, url, origin string
		status              int
	}{
		{http.MethodGet, "http://localhost/", "", 200},
		{http.MethodGet, "http://127.0.0.1/api/health", "", 200},
		{http.MethodGet, "http://localhost/api/missing", "", 404},
		{http.MethodGet, "http://localhost/api/calls/%2Fetc/audio", "", 400},
		{http.MethodGet, "http://example.net/api/health", "", 403},
		{http.MethodPost, "http://localhost/api/transcriptions/upload", "https://example.net", 403},
	} {
		res := httptest.NewRecorder()
		req := httptest.NewRequest(test.method, test.url, nil)
		req.Header.Set("Origin", test.origin)
		server.ServeHTTP(res, req)
		if res.Code != test.status {
			t.Errorf("%s %s = %d, want %d", test.method, test.url, res.Code, test.status)
		}
	}
}
