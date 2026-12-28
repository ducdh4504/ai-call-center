package storage

import (
	"context"
	"path/filepath"
	"testing"
)

func TestHistoryClassifiesExpandedSIPExtensions(t *testing.T) {
	s, err := Open(filepath.Join(t.TempDir(), "history.sqlite"))
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	ctx := context.Background()
	for _, call := range []Call{
		{ID: "human", Caller: "1008", Callee: "1003"},
		{ID: "agent", Caller: "1008", Callee: "7000"},
		{ID: "demo-agent", Caller: "9101", Callee: "7000"},
		{ID: "demo-human", Caller: "9101", Callee: "9102"},
	} {
		call.Source, call.Extension = "sip", ".wav"
		if err := s.Insert(ctx, call); err != nil {
			t.Fatal(err)
		}
	}

	human, err := s.CallPage(ctx, HistoryFilter{Page: 1, Size: 10, Type: "human", Caller: "1008", Callee: "1003", Query: "1003"})
	if err != nil || human.Total != 1 || human.Items[0].ID != "human" {
		t.Fatalf("human history: %+v, %v", human, err)
	}
	agent, err := s.AgentPage(ctx, HistoryFilter{Page: 1, Size: 10, Type: "ai"})
	if err != nil || agent.Total != 1 || agent.Items[0].ID != "agent" {
		t.Fatalf("human-to-agent history: %+v, %v", agent, err)
	}
	demos, err := s.CallPage(ctx, HistoryFilter{Page: 1, Size: 10, Type: "demo"})
	if err != nil || demos.Total != 2 {
		t.Fatalf("demo history: %+v, %v", demos, err)
	}
}
