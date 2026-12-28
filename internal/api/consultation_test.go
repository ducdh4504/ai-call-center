package api

import (
	"context"
	"encoding/json"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"ai-call-center/internal/aau"
	"ai-call-center/internal/recording"
	"ai-call-center/internal/storage"
)

func TestConsultationAuthorizationQuotaAndFeedback(t *testing.T) {
	db, err := storage.Open(filepath.Join(t.TempDir(), "test.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	now := time.Now().UnixMilli()
	if err := db.AddAgentEvent(context.Background(), storage.AgentEvent{ID: "test-session", CallID: "test-call", Caller: "1008", Turn: 1, Stage: "stt", Status: "completed", At: now, Metrics: json.RawMessage("{}")}, storage.AgentTurn{Customer: "Học làm bánh"}); err != nil {
		t.Fatal(err)
	}
	gateway := aau.New(aau.Config{Enabled: true, URL: aau.Endpoint, Key: "private-aau-fixture", Turn: time.Minute, MaxCalls: 1})
	server := &Server{Pipeline: recording.Pipeline{Store: db}, AAU: gateway, AgentToken: "private-internal-test", FeedbackEnabled: true}
	routes := server.Handler()
	call := func(method, path, token, origin, body string) *httptest.ResponseRecorder {
		w := httptest.NewRecorder()
		r := httptest.NewRequest(method, "http://localhost"+path, strings.NewReader(body))
		if token != "" {
			r.Header.Set("Authorization", "Bearer "+token)
		}
		if origin != "" {
			r.Header.Set("Origin", origin)
		}
		routes.ServeHTTP(w, r)
		return w
	}
	request := `{"call_id":"test-call","turn":1,"name":"aau_match_academy_by_goal","arguments":{"goal_or_interest":"bánh"}}`
	path := "/api/internal/aau/call"
	if w := call("POST", path, "", "", request); w.Code != 401 {
		t.Fatalf("unauthorized: %d", w.Code)
	}
	if w := call("POST", path, server.AgentToken, "http://localhost", request); w.Code != 401 {
		t.Fatalf("browser call: %d", w.Code)
	}
	if w := call("POST", path, server.AgentToken, "", strings.Replace(request, "{", "{\"url\":\"https://elsewhere.invalid\",", 1)); w.Code != 400 {
		t.Fatalf("URL override: %d", w.Code)
	}
	if w := call("POST", path, server.AgentToken, "", request); w.Code != 502 {
		t.Fatalf("undiscovered call: %d", w.Code)
	}
	if w := call("POST", path, server.AgentToken, "", request); w.Code != 409 {
		t.Fatalf("quota: %d", w.Code)
	}
	feedback := "/api/agent/calls/test-call/feedback"
	if w := call("POST", feedback, "", "", `{"turn":1,"useful":false,"reason":"wrong_tool","comment":"Review this selection"}`); w.Code != 200 {
		t.Fatalf("feedback: %d", w.Code)
	}
	if w := call("POST", feedback, "", "", `{"turn":77,"useful":true}`); w.Code != 404 {
		t.Fatalf("unknown turn: %d", w.Code)
	}
	w := call("GET", "/api/agent/calls/test-call/consultation", "", "", "")
	if w.Code != 200 || !strings.Contains(w.Body.String(), "goal_or_interest") || !strings.Contains(w.Body.String(), "wrong_tool") ||
		strings.Contains(w.Body.String(), "bánh") || strings.Contains(w.Body.String(), "private-") {
		t.Fatalf("wrong diagnostic projection: %d", w.Code)
	}
	server.FeedbackEnabled = false
	if w := call("POST", feedback, "", "", `{"turn":1,"useful":true}`); w.Code != 403 {
		t.Fatalf("disabled feedback: %d", w.Code)
	}
}
