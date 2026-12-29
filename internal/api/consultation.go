package api

import (
	"context"
	"crypto/subtle"
	"database/sql"
	"encoding/json"
	"errors"
	"net/http"
	"slices"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"ai-call-center/internal/aau"
	"ai-call-center/internal/agentskills"
	"ai-call-center/internal/storage"
)

func (s *Server) consultationRoutes(r *http.ServeMux) {
	r.HandleFunc("GET /api/aau/status", s.aauStatus)
	r.HandleFunc("POST /api/aau/refresh", s.aauStatus)
	r.HandleFunc("POST /api/aau/verify", s.aauVerify)
	r.HandleFunc("GET /api/internal/aau/tools", s.aauTools)
	r.HandleFunc("POST /api/internal/aau/call", s.aauCall)
	r.HandleFunc("GET /api/internal/agent/skills", s.agentSkills)
	r.HandleFunc("GET /api/agent/calls/{id}/consultation", s.consultation)
	r.HandleFunc("POST /api/agent/calls/{id}/feedback", s.saveFeedback)
}

func (s *Server) aauStatus(w http.ResponseWriter, r *http.Request) {
	status := aau.Status{}
	tools := []aau.Descriptor{}
	if s.AAU != nil {
		status = s.AAU.Status()
		if r.Method == http.MethodPost {
			status = s.AAU.Refresh(r.Context())
		}
		tools = s.AAU.Tools()
	}
	last, err := s.Pipeline.Store.LastProviderVerification(r.Context(), "mcp", "aau")
	if err != nil {
		databaseError(w, err)
		return
	}
	status.Verified = max(last, status.Verified)
	jsonResponse(w, 200, map[string]any{"status": status, "tools": tools, "feedback_enabled": s.FeedbackEnabled})
}

func (s *Server) aauVerify(w http.ResponseWriter, r *http.Request) {
	if s.AAU == nil || !s.AAU.Status().Configured {
		fail(w, 409, "AAU MCP is disabled or not configured")
		return
	}
	// Fixed lookup; browser input never supplies tool names or upstream arguments.
	var input struct{}
	if !decodeLab(w, r, &input) {
		return
	}
	start := time.Now()
	verifyErr := s.AAU.Verify(r.Context())
	outcome := storage.ProviderTest{Role: "mcp", Model: "aau", Started: start.UnixMilli(),
		Elapsed: float64(time.Since(start).Microseconds()) / 1000, Status: "VERIFIED"}
	if verifyErr != nil {
		outcome.Status, outcome.Error = "FAILED", aau.ErrorCode(verifyErr)
	}
	cleanup, cancel := context.WithTimeout(context.WithoutCancel(r.Context()), 2*time.Second)
	defer cancel()
	if _, err := s.Pipeline.Store.SaveProviderTest(cleanup, outcome, nil); err != nil {
		databaseError(w, err)
		return
	}
	if verifyErr != nil {
		fail(w, 502, outcome.Error)
		return
	}
	jsonResponse(w, 200, map[string]any{"status": s.AAU.Status(), "tools": s.AAU.Tools(), "feedback_enabled": s.FeedbackEnabled})
}

func (s *Server) privateAgent(w http.ResponseWriter, r *http.Request) bool {
	token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	if !ok || len(s.AgentToken) < 16 || subtle.ConstantTimeCompare([]byte(s.AgentToken), []byte(token)) != 1 ||
		r.Header.Get("Origin") != "" || r.Header.Get("Sec-Fetch-Site") != "" {
		fail(w, 401, "internal AAU authorization required")
		return false
	}
	return true
}

func (s *Server) privateAAU(w http.ResponseWriter, r *http.Request) bool {
	if !s.privateAgent(w, r) {
		return false
	}
	if s.AAU == nil || !s.AAU.Status().Configured {
		fail(w, 503, "aau_not_configured")
		return false
	}
	return true
}

func (s *Server) agentSkills(w http.ResponseWriter, r *http.Request) {
	if !s.privateAgent(w, r) {
		return
	}
	snapshot, err := agentskills.Default()
	if err != nil {
		fail(w, http.StatusGone, "skill_snapshot_invalid")
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	jsonResponse(w, http.StatusOK, snapshot)
}

func (s *Server) aauTools(w http.ResponseWriter, r *http.Request) {
	if !s.privateAAU(w, r) {
		return
	}
	jsonResponse(w, 200, map[string]any{"tools": s.AAU.Tools(), "max_calls": s.AAU.Config.MaxCalls})
}

func (s *Server) aauCall(w http.ResponseWriter, r *http.Request) {
	if !s.privateAAU(w, r) {
		return
	}
	var in struct {
		Call string         `json:"call_id"`
		Turn int            `json:"turn"`
		Name string         `json:"name"`
		Args map[string]any `json:"arguments"`
	}
	if !decodeLab(w, r, &in) {
		return
	}
	if !storage.ValidID(in.Call) || in.Turn < 1 || in.Turn > 10000 || !aau.KnownTool(in.Name) {
		fail(w, 400, "invalid_tool_request")
		return
	}
	db := s.Pipeline.Store
	row, deadline, err := db.ReserveToolCall(r.Context(), in.Call, in.Turn, in.Name, aau.Summary(in.Args, in.Name), s.AAU.Config.MaxCalls, s.AAU.Config.Turn)
	if errors.Is(err, sql.ErrNoRows) {
		fail(w, 409, "turn_inactive_or_budget_exhausted")
		return
	}
	if err != nil {
		databaseError(w, err)
		return
	}
	ctx, cancel := context.WithDeadline(r.Context(), deadline)
	defer cancel()
	start := time.Now()
	out, err := s.AAU.Call(ctx, in.Name, in.Args)
	elapsed := float64(time.Since(start).Microseconds()) / 1000
	code := aau.ErrorCode(err)
	done, stop := context.WithTimeout(context.WithoutCancel(ctx), 2*time.Second)
	defer stop()
	var lookup []byte
	if out.Lookup != nil {
		lookup, _ = json.Marshal(out.Lookup)
	}
	if writeErr := db.FinishToolCall(done, row, elapsed, code, lookup); writeErr != nil {
		databaseError(w, writeErr)
		return
	}
	if err != nil {
		fail(w, 502, code)
		return
	}
	jsonResponse(w, 200, out)
}

func (s *Server) consultation(w http.ResponseWriter, r *http.Request) {
	call, ok := s.agentCall(w, r)
	if !ok {
		return
	}
	tools, err := s.Pipeline.Store.ToolCalls(r.Context(), call.ID)
	if err != nil {
		databaseError(w, err)
		return
	}
	feedback := []storage.Feedback{}
	if s.FeedbackEnabled {
		feedback, err = s.Pipeline.Store.Feedback(r.Context(), call.ID)
		if err != nil {
			databaseError(w, err)
			return
		}
	}
	jsonResponse(w, 200, map[string]any{"tool_calls": tools, "feedback_enabled": s.FeedbackEnabled, "feedback": feedback})
}

func (s *Server) saveFeedback(w http.ResponseWriter, r *http.Request) {
	if !s.FeedbackEnabled {
		fail(w, 403, "local feedback is disabled")
		return
	}
	call, ok := s.agentCall(w, r)
	if !ok {
		return
	}
	var in struct {
		Turn    int    `json:"turn"`
		Useful  *bool  `json:"useful"`
		Reason  string `json:"reason"`
		Comment string `json:"comment"`
	}
	if !decodeLab(w, r, &in) {
		return
	}
	if in.Turn < 0 || in.Turn > 10000 || in.Useful == nil ||
		!slices.Contains([]string{"", "incorrect_information", "incomplete_response", "wrong_tool", "excessive_latency"}, in.Reason) ||
		utf8.RuneCountInString(in.Comment) > 500 || strings.IndexFunc(in.Comment, unicode.IsControl) >= 0 ||
		(s.AgentToken != "" && strings.Contains(in.Comment, s.AgentToken)) ||
		(s.AAU != nil && s.AAU.Config.Key != "" && strings.Contains(in.Comment, s.AAU.Config.Key)) {
		fail(w, 400, "invalid feedback")
		return
	}
	saved, err := s.Pipeline.Store.SaveFeedback(r.Context(), call.ID, storage.Feedback{Turn: in.Turn, Useful: *in.Useful, Reason: in.Reason, Comment: strings.TrimSpace(in.Comment)})
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, saved)
}
