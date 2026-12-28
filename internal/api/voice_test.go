package api

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"

	"ai-call-center/internal/demo"
	"ai-call-center/internal/recording"
	"ai-call-center/internal/storage"
)

func TestVoiceProfilesPersistAndRestoreEnvironmentDefaults(t *testing.T) {
	file := filepath.Join(t.TempDir(), "calls.sqlite")
	const token = "private-voice-profile-fixture"
	defaults := storage.VoiceProfiles{Consultant: "Mai Anh", Customer: "Minh Đức"}
	providers, err := demo.NewProviders(demo.ProviderConfig{VoiceDefaults: defaults})
	if err != nil {
		t.Fatal(err)
	}
	open := func() (*storage.Store, http.Handler) {
		t.Helper()
		db, err := storage.Open(file)
		if err != nil {
			t.Fatal(err)
		}
		return db, (&Server{Pipeline: recording.Pipeline{Store: db},
			Lab: &demo.Runner{Providers: providers, Store: db}, AgentToken: token}).Handler()
	}
	db, handler := open()
	defer func() { db.Close() }()
	request := func(method, path, body, auth string, wantStatus int) *httptest.ResponseRecorder {
		t.Helper()
		req := httptest.NewRequest(method, "http://localhost"+path, strings.NewReader(body))
		if body != "" {
			req.Header.Set("Content-Type", "application/json")
		}
		if auth != "" {
			req.Header.Set("Authorization", "Bearer "+auth)
		}
		res := httptest.NewRecorder()
		handler.ServeHTTP(res, req)
		if res.Code != wantStatus {
			t.Fatalf("%s %s: HTTP %d, want %d", method, path, res.Code, wantStatus)
		}
		return res
	}
	const path = "/api/voice/profiles"
	const internalPath = "/api/internal/voice/profile"
	request(http.MethodGet, internalPath, "", "", 401)
	request(http.MethodPost, path, `{"consultant":"unknown","customer":"Minh Đức"}`, "", 400)
	saved := `{"consultant":"Ngọc Trân","customer":"Quang Sơn"}`
	request(http.MethodPost, path, saved, "", 200)
	if err := db.Close(); err != nil {
		t.Fatal(err)
	}
	db, handler = open()
	response := request(http.MethodGet, internalPath, "", token, 200)
	var consultant map[string]string
	if err := json.Unmarshal(response.Body.Bytes(), &consultant); err != nil || consultant["voice"] != "Ngọc Trân" {
		t.Fatalf("consultant snapshot after reopening: %v (%v)", consultant, err)
	}
	response = request(http.MethodPost, path+"/reset", "{}", "", 200)
	var restored struct{ Profiles storage.VoiceProfiles }
	if err := json.Unmarshal(response.Body.Bytes(), &restored); err != nil || restored.Profiles != defaults {
		t.Fatalf("restored profiles: %+v (%v)", restored, err)
	}
}
