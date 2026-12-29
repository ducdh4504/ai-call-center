package api

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"ai-call-center/internal/agentskills"
)

func TestPrivateSkillSnapshotIndependentOfAAU(t *testing.T) {
	const token = "offline-agent-fixture"
	mux := http.NewServeMux()
	(&Server{AgentToken: token}).consultationRoutes(mux)
	for _, tc := range []struct {
		name, path, authorization, origin, fetchSite string
		status                                       int
	}{
		{"valid without AAU", "agent/skills", token, "", "", 200},
		{"no bearer", "agent/skills", "", "", "", 401},
		{"wrong bearer", "agent/skills", "invalid", "", "", 401},
		{"browser origin", "agent/skills", token, "https://fixture.invalid", "", 401},
		{"browser fetch", "agent/skills", token, "", "same-origin", 401},
		{"legacy tools unavailable", "aau/tools", token, "", "", 503},
	} {
		t.Run(tc.name, func(t *testing.T) {
			request := httptest.NewRequest(http.MethodGet, "/api/internal/"+tc.path, nil)
			if tc.authorization != "" {
				request.Header.Set("Authorization", "Bearer "+tc.authorization)
			}
			request.Header.Set("Origin", tc.origin)
			request.Header.Set("Sec-Fetch-Site", tc.fetchSite)
			result := httptest.NewRecorder()
			mux.ServeHTTP(result, request)
			if result.Code != tc.status {
				t.Fatalf("status %d, want %d", result.Code, tc.status)
			}
			if tc.status == http.StatusOK {
				var snapshot agentskills.Snapshot
				if err := json.Unmarshal(result.Body.Bytes(), &snapshot); err != nil {
					t.Fatal(err)
				}
				if snapshot.ABI != agentskills.ABI || len(snapshot.Revision) != 64 ||
					len(snapshot.Payload) == 0 || result.Header().Get("Cache-Control") != "no-store" {
					t.Fatal("incomplete skill snapshot")
				}
			}
		})
	}
}
