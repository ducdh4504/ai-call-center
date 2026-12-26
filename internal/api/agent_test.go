package api

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"ai-call-center/internal/recording"
	"ai-call-center/internal/storage"
)

func TestAgentEventsRequireTokenAndJoinFinalizedCall(t *testing.T) {
	ctx := context.Background()
	file := filepath.Join(t.TempDir(), "calls.sqlite")
	db, err := storage.Open(file)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { db.Close() }()
	const token = "private-test-token-123"
	const callID = "acc-1.25"
	s := (&Server{Pipeline: recording.Pipeline{Store: db}, AgentToken: token}).Handler()
	event := storage.AgentEvent{ID: "event-1", CallID: callID, Caller: "1001", Turn: 1, Stage: "stt", Status: "completed",
		At: time.Now().UnixMilli(), Metrics: json.RawMessage(`{"customer":"Xin chào","model":"viegem-asr","private_path":"/state/secret.wav"}`)}
	send := func(token string, event storage.AgentEvent) int {
		raw, err := json.Marshal(event)
		if err != nil {
			t.Fatal(err)
		}
		r := httptest.NewRequest(http.MethodPost, "http://localhost/api/agent/events", strings.NewReader(string(raw)))
		r.Header.Set("Authorization", "Bearer "+token)
		w := httptest.NewRecorder()
		s.ServeHTTP(w, r)
		return w.Code
	}
	if n := send("", event); n != 401 {
		t.Fatalf("unauthorized response %d", n)
	}
	for range 2 {
		if n := send(token, event); n != 204 {
			t.Fatalf("ingest status %d", n)
		}
	}
	event.ID, event.Stage, event.Status = "event-2", "llm", "failed"
	event.Code, event.Error = "http_503", "GPUStack returned HTTP 503."
	event.Metrics = json.RawMessage(`{"http_status":503,"model":"ornith"}`)
	if n := send(token, event); n != 204 {
		t.Fatalf("failure ingest status %d", n)
	}
	if err = db.Insert(ctx, storage.Call{ID: callID, Source: "sip", Caller: "1001", Callee: "7000", Started: event.At/1000 - 8,
		Answered: event.At/1000 - 8, Ended: event.At / 1000, Duration: 8, Extension: ".wav"}); err != nil {
		t.Fatal(err)
	}
	if err = db.Close(); err != nil {
		t.Fatal(err)
	}
	db, err = storage.Open(file)
	if err != nil {
		t.Fatal(err)
	}
	s = (&Server{Pipeline: recording.Pipeline{Store: db}, AgentToken: token}).Handler()
	call, err := db.AgentCall(ctx, callID)
	if err != nil || !call.RecordingReady || call.Status != "ENDED" || call.Duration != 8 {
		t.Fatalf("call=%+v error=%v", call, err)
	}
	turns, err := db.AgentTurns(ctx, callID)
	if err != nil || len(turns) != 1 || turns[0].Customer != "Xin chào" || turns[0].STT != "viegem-asr" {
		t.Fatalf("turns=%+v error=%v", turns, err)
	}
	r := httptest.NewRequest(http.MethodGet, "http://localhost/api/agent/calls/"+callID+"/diagnostics", nil)
	w := httptest.NewRecorder()
	s.ServeHTTP(w, r)
	body := w.Body.String()
	if w.Code != 200 || strings.Count(body, "event-1") != 1 || strings.Contains(body, "private_path") ||
		!strings.Contains(body, `"failure_stage":"llm"`) || !strings.Contains(body, "UNAVAILABLE") {
		t.Fatalf("diagnostics %d %s", w.Code, body)
	}
}
