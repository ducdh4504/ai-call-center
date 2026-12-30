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
	event := storage.AgentEvent{ID: "event-1", CallID: callID, Caller: "1008", Turn: 1, Stage: "stt", Status: "completed",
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
	for _, caller := range []string{"1000", "1009", "9102"} {
		invalid := event
		invalid.Caller = caller
		if n := send(token, invalid); n != 400 {
			t.Fatalf("accepted caller %s with status %d", caller, n)
		}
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
	if err = db.Insert(ctx, storage.Call{ID: callID, Source: "sip", Caller: event.Caller, Callee: "7000", Started: event.At/1000 - 8,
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
	if err != nil || call.Caller != "1008" || !call.RecordingReady || call.Status != "ENDED" || call.Duration != 8 {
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

func TestGroundingDiagnosticsDoNotTrustLegacyVerifiedFlag(t *testing.T) {
	ctx := context.Background()
	db, err := storage.Open(filepath.Join(t.TempDir(), "calls.sqlite"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	for idx, metrics := range []string{`{"verified":true}`, `{"grounding":"reference_only"}`, `{"grounding":"structured_program_fields"}`} {
		event := storage.AgentEvent{ID: "grounding-" + string(rune('a'+idx)), CallID: "grounding-test", Caller: "1008",
			Turn: idx + 1, Stage: "mcp_answer", Status: "completed", At: time.Now().UnixMilli(), Metrics: json.RawMessage(metrics)}
		if err := db.AddAgentEvent(ctx, event, storage.AgentTurn{}); err != nil {
			t.Fatal(err)
		}
	}
	handler := (&Server{Pipeline: recording.Pipeline{Store: db}}).Handler()
	r := httptest.NewRequest(http.MethodGet, "http://localhost/api/agent/calls/grounding-test/diagnostics", nil)
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, r)
	var response struct {
		Turns []struct {
			Verified bool   `json:"verified_knowledge"`
			Status   string `json:"mcp_grounding"`
		}
	}
	if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &response) != nil || len(response.Turns) != 3 {
		t.Fatalf("unexpected diagnostics: HTTP %d", w.Code)
	}
	if response.Turns[0].Verified || response.Turns[1].Verified || !response.Turns[2].Verified ||
		response.Turns[1].Status != "reference_only" || strings.Contains(w.Body.String(), `"verified":true`) {
		t.Fatalf("unexpected grounding evidence: %s", w.Body.String())
	}
}

func TestConsultationDiagnosticsPreserveBoundedTrace(t *testing.T) {
	metrics := map[string]json.RawMessage{
		"skill_revision":       json.RawMessage(`"` + strings.Repeat("a", 64) + `"`),
		"selected_skill_ids":   json.RawMessage(`["tuition-advisor"]`),
		"argument_fields":      json.RawMessage(`["course_code"]`),
		"inference_count":      json.RawMessage(`9`),
		"inference_elapsed_ms": json.RawMessage(`81.25`),
		"business_calls":       json.RawMessage(`25`),
		"tool":                 json.RawMessage(`{"credential":"fixture-secret"}`),
		"reasoning":            json.RawMessage(`"private reasoning"`),
		"unresolved":           json.RawMessage(`["tuition", "arbitrary trace text"]`),
	}
	safe := make(map[string]json.RawMessage)
	copyConsultationMetrics("mcp_context", metrics, safe)
	for _, key := range []string{"skill_revision", "selected_skill_ids", "argument_fields", "inference_count", "inference_elapsed_ms"} {
		if string(safe[key]) != string(metrics[key]) {
			t.Errorf("dropped valid %s", key)
		}
	}
	for _, key := range []string{"business_calls", "tool", "reasoning", "unresolved"} {
		if safe[key] != nil {
			t.Errorf("preserved invalid %s", key)
		}
	}
	metrics["business_calls"] = json.RawMessage(`12`)
	copyConsultationMetrics("mcp_answer", metrics, safe)
	if string(safe["business_calls"]) != "12" {
		t.Fatal("dropped a valid R&D tool-call count")
	}
}
