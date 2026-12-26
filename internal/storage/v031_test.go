package storage

import (
	"context"
	"errors"
	"fmt"
	"path/filepath"
	"strings"
	"testing"
)

func TestV031HistoryFiltersAndPagePlans(t *testing.T) {
	s, err := Open(filepath.Join(t.TempDir(), "history.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	ctx := context.Background()
	for i := 0; i < 12; i++ {
		if err := s.Insert(ctx, Call{ID: fmt.Sprintf("sip-%02d", i), Source: "sip", Caller: "1001", Callee: "1002", Started: int64(i/2 + 100), Extension: ".wav"}); err != nil {
			t.Fatal(err)
		}
	}
	if err := s.Insert(ctx, Call{ID: "demo-1", Source: "sip", Caller: "9101", Callee: "9102", Started: 200, Extension: ".wav"}); err != nil {
		t.Fatal(err)
	}
	if _, err := s.db.Exec(`INSERT INTO transcription_jobs(call_id,model,language,recording_limit,chunk_seconds,status,created_at,updated_at)
		VALUES('sip-11','viegem-asr','auto',300,25,'COMPLETED',105,105)`); err != nil {
		t.Fatal(err)
	}
	f := HistoryFilter{Size: 5, Page: 2, Type: "human", Caller: "1001", Query: "1002", Status: Pending, From: 100, Before: 106}
	p, err := s.CallPage(ctx, f)
	if err != nil || p.Total != 12 || p.Pages != 3 || p.First != 6 || p.Last != 10 || p.Items[0].ID != "sip-06" {
		t.Fatalf("page=%+v error=%v", p, err)
	}
	f.Model = "viegem-asr"
	p, err = s.CallPage(ctx, f)
	if err != nil || p.Total != 1 || p.Page != 1 || p.Items[0].ID != "sip-11" {
		t.Fatalf("model page=%+v error=%v", p, err)
	}
	for _, plan := range []struct{ query, index string }{
		{"SELECT id FROM calls ORDER BY started DESC,id DESC LIMIT 10", "calls_started"},
		{"SELECT call_id FROM transcription_jobs WHERE model='viegem-asr' AND call_id='sip-11'", "jobs_model_call"},
		{"SELECT id FROM agent_calls ORDER BY started_ms DESC,id DESC LIMIT 10", "agent_calls_started"},
		{"SELECT event_id FROM agent_events WHERE call_id='demo-1' ORDER BY at_ms DESC,seq DESC LIMIT 10", "agent_events_call"},
	} {
		var id, parent, unused int
		var detail string
		if err := s.db.QueryRow("EXPLAIN QUERY PLAN "+plan.query).Scan(&id, &parent, &unused, &detail); err != nil || !strings.Contains(detail, plan.index) {
			t.Fatalf("%s: %s (%v)", plan.index, detail, err)
		}
		t.Log(detail)
	}
}

func TestV031DemoIdempotencyAndRestart(t *testing.T) {
	path := filepath.Join(t.TempDir(), "demo.db")
	s, err := Open(path)
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	d := DemoRun{ID: "first", Key: "request-one", Kind: "ai", Scenario: "single", Messages: []string{"Xin chào"}}
	if _, created, err := s.CreateDemo(ctx, d); err != nil || !created {
		t.Fatalf("first create: %t %v", created, err)
	}
	if replay, created, err := s.CreateDemo(ctx, d); err != nil || created || replay.ID != d.ID {
		t.Fatalf("replay: %+v %t %v", replay, created, err)
	}
	d.Messages = []string{"Modified"}
	if _, _, err := s.CreateDemo(ctx, d); !errors.Is(err, ErrDemoKey) {
		t.Fatalf("modified replay: %v", err)
	}
	d.ID, d.Key = "second", "request-two"
	if _, _, err := s.CreateDemo(ctx, d); !errors.Is(err, ErrDemoActive) {
		t.Fatalf("concurrent run: %v", err)
	}
	if err := s.Close(); err != nil {
		t.Fatal(err)
	}
	s, err = Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	prior, err := s.Demo(ctx, "first")
	if err != nil || prior.Status != "INTERRUPTED" || prior.Ended == 0 {
		t.Fatalf("restart: %+v %v", prior, err)
	}
	if _, created, err := s.CreateDemo(ctx, d); err != nil || !created {
		t.Fatalf("after restart: %t %v", created, err)
	}
}

func TestV031PlaybackNotificationCannotHideProviderFailure(t *testing.T) {
	s, err := Open(filepath.Join(t.TempDir(), "playback.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	ctx := context.Background()
	for i, state := range []struct{ stage, status, message string }{
		{"tts", "failed", "GPUStack connection failed."},
		{"playback", "completed", ""},
	} {
		event := AgentEvent{ID: fmt.Sprintf("event-%d", i), CallID: "demo-call", Caller: "9101", Turn: 1,
			Stage: state.stage, Status: state.status, At: int64(i + 1), Error: state.message, Metrics: []byte("{}")}
		if err := s.AddAgentEvent(ctx, event, AgentTurn{}); err != nil {
			t.Fatal(err)
		}
	}
	state, detail, err := s.PlaybackState(ctx, "demo-call", 1)
	if err != nil || state != "failed" || detail != "GPUStack connection failed." {
		t.Fatalf("state %q, detail %q: %v", state, detail, err)
	}
}
