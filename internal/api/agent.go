package api

import (
	"crypto/subtle"
	"encoding/json"
	"fmt"
	"io"
	"mime"
	"net/http"
	"regexp"
	"slices"
	"strings"
	"time"

	"ai-call-center/internal/storage"
	"ai-call-center/internal/telephony"
)

func (s *Server) agentRoutes(routes *http.ServeMux) {
	routes.HandleFunc("GET /api/agent/status", func(w http.ResponseWriter, r *http.Request) {
		jsonResponse(w, 200, telephony.AVA(r.Context(), s.AVAHealthURL))
	})
	routes.HandleFunc("GET /api/agent/calls", s.agentCalls)
	routes.HandleFunc("GET /api/history/conversations", s.pageAgent)
	routes.HandleFunc("GET /api/agent/calls/{id}/events", s.pageEvents)
	routes.HandleFunc("GET /api/agent/calls/{id}", s.agentDetails)
	routes.HandleFunc("GET /api/agent/calls/{id}/turns", s.agentTurns)
	routes.HandleFunc("GET /api/agent/calls/{id}/diagnostics", s.agentDiagnostics)
	routes.HandleFunc("GET /api/agent/calls/{id}/export/{format}", s.agentExport)
	routes.HandleFunc("POST /api/agent/events", s.agentIngest)
}

func (s *Server) agentCalls(w http.ResponseWriter, r *http.Request) {
	items, err := s.Pipeline.Store.AgentCalls(r.Context())
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, items)
}

func (s *Server) agentCall(w http.ResponseWriter, r *http.Request) (storage.AgentCall, bool) {
	id := r.PathValue("id")
	if !storage.ValidID(id) {
		fail(w, 400, "invalid call ID")
		return storage.AgentCall{}, false
	}
	call, err := s.Pipeline.Store.AgentCall(r.Context(), id)
	if err != nil {
		databaseError(w, err)
		return call, false
	}
	return call, true
}

func (s *Server) agentDetails(w http.ResponseWriter, r *http.Request) {
	if call, ok := s.agentCall(w, r); ok {
		jsonResponse(w, 200, call)
	}
}

func (s *Server) agentTurns(w http.ResponseWriter, r *http.Request) {
	call, ok := s.agentCall(w, r)
	if !ok {
		return
	}
	items, err := s.Pipeline.Store.AgentTurns(r.Context(), call.ID)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, items)
}

func (s *Server) agentDiagnostics(w http.ResponseWriter, r *http.Request) {
	call, ok := s.agentCall(w, r)
	if !ok {
		return
	}
	items, err := s.Pipeline.Store.AgentEvents(r.Context(), call.ID, 0)
	if err != nil {
		databaseError(w, err)
		return
	}
	type turnSummary struct {
		Turn       int                `json:"turn"`
		StagesMS   map[string]float64 `json:"stages_ms"`
		ResponseMS *float64           `json:"speech_end_to_audio_socket_ms,omitempty"`
		RTPMS      *float64           `json:"caller_tx_end_to_rtp_receive_ms,omitempty"`
		Failure    string             `json:"failure_stage,omitempty"`
		Error      string             `json:"error,omitempty"`
		Verified   *bool              `json:"verified_knowledge,omitempty"`
		Grounding  string             `json:"mcp_grounding,omitempty"`
		Fallback   string             `json:"mcp_fallback,omitempty"`
		Playback   string             `json:"playback_status,omitempty"`
		Voice      string             `json:"requested_voice,omitempty"`
		BargeIn    bool               `json:"interrupted,omitempty"`
	}
	indices := map[int]int{}
	summary := []turnSummary{}
	var bargeEnabled *bool
	interruptions := 0
	for _, event := range items {
		i, found := indices[event.Turn]
		if !found {
			i = len(summary)
			indices[event.Turn] = i
			summary = append(summary, turnSummary{Turn: event.Turn, StagesMS: make(map[string]float64)})
		}
		entry := &summary[i]
		if event.Stage == "session" && event.Status == "started" {
			var metrics struct {
				Enabled *bool `json:"barge_in_enabled"`
			}
			_ = json.Unmarshal(event.Metrics, &metrics)
			bargeEnabled = metrics.Enabled
		}
		if event.Stage == "barge_in" && event.Code == "speech_detected" {
			interruptions++
			entry.BargeIn = true
		}
		if event.Stage == "playback" && event.Status != "saved" {
			entry.Playback = event.Status
		}
		if event.Stage == "tts" {
			var metrics struct {
				Voice string `json:"requested_voice"`
			}
			_ = json.Unmarshal(event.Metrics, &metrics)
			entry.Voice = metrics.Voice
		}
		if event.Elapsed != nil {
			if event.Stage == "playback" && event.Status == "started" {
				entry.ResponseMS = event.Elapsed
			} else {
				key := event.Stage
				if event.Stage == "vad" {
					key = "vad_" + event.Status
				}
				if key == "mcp_selection" {
					entry.StagesMS[key] += *event.Elapsed
				} else {
					entry.StagesMS[key] = *event.Elapsed
				}
			}
		}
		if event.Stage == "mcp_fallback" || event.Stage == "mcp_answer" {
			var metrics struct{ Grounding string }
			_ = json.Unmarshal(event.Metrics, &metrics)
			entry.Grounding = metrics.Grounding
			validated := event.Stage == "mcp_answer" && slices.Contains([]string{"structured_program_fields", "verified"}, metrics.Grounding)
			entry.Verified = &validated
			entry.Fallback = event.Code
		}
		if (event.Status == "failed" || event.Status == "empty" || event.Status == "rejected" || event.Status == "disconnected") &&
			!(event.Stage == "vad" && event.Code == "no_speech") {
			entry.Failure, entry.Error = event.Stage, event.Error
			if entry.Error == "" {
				entry.Error = event.Code
			}
		}
	}
	if call.Caller == "9101" {
		receive, err := s.Pipeline.Store.DemoRTPTimings(r.Context(), call.ID)
		if err != nil {
			databaseError(w, err)
			return
		}
		for i := range summary {
			turn := summary[i].Turn
			if turn > 0 && turn <= len(receive) {
				summary[i].RTPMS = receive[turn-1]
			}
		}
	}
	if r.URL.Query().Get("summary") == "1" {
		items = nil
	}
	jsonResponse(w, 200, map[string]any{"timeline": items, "turns": summary,
		"handset_audible_timestamp": "UNAVAILABLE", "barge_in_enabled": bargeEnabled, "interruption_count": interruptions})
}

func (s *Server) agentExport(w http.ResponseWriter, r *http.Request) {
	format := r.PathValue("format")
	if format != "txt" && format != "json" {
		fail(w, 404, "unsupported export format")
		return
	}
	call, ok := s.agentCall(w, r)
	if !ok {
		return
	}
	turns, err := s.Pipeline.Store.AgentTurns(r.Context(), call.ID)
	if err != nil {
		databaseError(w, err)
		return
	}
	tools, err := s.Pipeline.Store.ToolCalls(r.Context(), call.ID)
	if err != nil {
		databaseError(w, err)
		return
	}
	w.Header().Set("Content-Disposition", mime.FormatMediaType("attachment", map[string]string{"filename": call.ID + "-conversation." + format}))
	if format == "json" {
		jsonResponse(w, 200, map[string]any{"call": call, "turns": turns, "tool_calls": tools})
		return
	}
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	fmt.Fprintf(w, "Conversation %s\n%s to %s · %s\n\n", call.ID, call.Caller, call.Callee, call.Status)
	for _, turn := range turns {
		fmt.Fprintf(w, "Turn %d\n", turn.Index)
		if turn.Customer != "" {
			fmt.Fprintf(w, "Caller (%s): %s\n", turn.STT, turn.Customer)
		}
		if turn.Assistant != "" {
			fmt.Fprintf(w, "AI Voice Agent (%s / %s): %s\n", turn.LLM, turn.TTS, turn.Assistant)
		}
		fmt.Fprintln(w)
	}
	if len(tools) > 0 {
		fmt.Fprintln(w, "AAU tool calls")
		for _, tool := range tools {
			fmt.Fprintf(w, "Turn %d · %s · %s", tool.Turn, tool.Name, tool.Status)
			if tool.Code != "" {
				fmt.Fprintf(w, " · %s", tool.Code)
			}
			fmt.Fprintln(w)
		}
	}
}

var eventCode = regexp.MustCompile("^[a-zA-Z0-9_-]{0,64}$")
var stages = []string{"session", "media", "vad", "normalization", "stt", "llm", "llm_inference", "tts", "conversion", "playback", "barge_in", "artifact", "ari", "mcp_selection", "mcp_context", "response_generation", "mcp_answer", "mcp_fallback"}
var eventStatuses = []string{"started", "received", "observed", "ended", "disconnected", "interrupted", "completed", "failed", "empty", "rejected", "limited", "saved"}

func (s *Server) agentIngest(w http.ResponseWriter, r *http.Request) {
	provided, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	if !ok || len(s.AgentToken) < 16 || subtle.ConstantTimeCompare([]byte(s.AgentToken), []byte(provided)) != 1 {
		fail(w, http.StatusUnauthorized, "diagnostic ingestion is restricted")
		return
	}
	var event storage.AgentEvent
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 24<<10))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&event) != nil || decoder.Decode(new(any)) != io.EOF || !validAgentEvent(event) {
		fail(w, 400, "invalid diagnostic event")
		return
	}
	var metrics map[string]json.RawMessage
	if json.Unmarshal(event.Metrics, &metrics) != nil || metrics == nil {
		fail(w, 400, "invalid diagnostic metrics")
		return
	}
	var model, customer, assistant string
	_ = json.Unmarshal(metrics["model"], &model)
	_ = json.Unmarshal(metrics["customer"], &customer)
	_ = json.Unmarshal(metrics["assistant"], &assistant)
	delete(metrics, "customer")
	delete(metrics, "assistant")
	turn := storage.AgentTurn{}
	if event.Stage == "stt" && event.Status == "completed" {
		turn.Customer, turn.CustomerAt, turn.STT = customer, event.At, model
	}
	if event.Stage == "llm" && event.Status == "completed" {
		turn.Assistant, turn.AssistantAt, turn.LLM = assistant, event.At, model
	}
	if event.Stage == "tts" && event.Status == "completed" {
		turn.TTS = model
	}
	if event.Stage == "conversion" && event.Status == "completed" && event.Turn == 0 {
		turn.Assistant, turn.AssistantAt = assistant, event.At
	}
	if event.Stage == "playback" && event.Status == "saved" && event.Code == "delivered_response" {
		turn.Assistant, turn.AssistantAt = assistant, event.At
	}

	safe := make(map[string]json.RawMessage)
	for _, key := range []string{"model", "http_status", "text_available", "context_messages", "transport", "codec", "sample_rate", "channels", "bytes", "duration_ms", "peak_frame_rms",
		"silence_timeout_ms", "reason", "voiced_ms", "limit_ms", "source", "target", "input_duration_ms", "output_duration_ms", "samples",
		"media_type", "format", "source_rate", "source_channels", "source_bits", "source_duration_ms", "sent_samples", "clock", "artifact", "selected_tools",
		"configured_voice", "requested_voice", "provider", "speech_rate", "barge_in_enabled", "interruption_count",
		"inference_mode", "reasoning_returned", "inference_purpose", "generator", "chunk", "chunks",
		"speech_detected_at_ms", "playback_stopped_at_ms", "interrupted_turn"} {
		if raw := metrics[key]; len(raw) > 0 && len(raw) < 256 && raw[0] != '{' && raw[0] != '[' {
			safe[key] = raw
		}
	}
	var grounding string
	if json.Unmarshal(metrics["grounding"], &grounding) == nil &&
		((event.Stage == "mcp_answer" && slices.Contains([]string{"structured_program_fields", "reference_only", "verified", "partial"}, grounding)) ||
			(event.Stage == "mcp_fallback" && grounding == "none")) {
		safe["grounding"] = metrics["grounding"]
	}
	if event.Stage == "mcp_context" || event.Stage == "mcp_answer" || event.Stage == "mcp_fallback" || event.Stage == "playback" {
		copyConsultationMetrics(event.Stage, metrics, safe)
	}
	if len(model) > 128 || len(customer) > 8000 || len(assistant) > 6000 ||
		strings.Contains(customer, s.AgentToken) || strings.Contains(assistant, s.AgentToken) || strings.Contains(event.Error, s.AgentToken) {
		fail(w, 400, "invalid diagnostic text")
		return
	}
	event.Metrics, _ = json.Marshal(safe)
	if strings.Contains(string(event.Metrics), s.AgentToken) {
		fail(w, 400, "invalid diagnostic metrics")
		return
	}
	if err := s.Pipeline.Store.AddAgentEvent(r.Context(), event, turn); err != nil {
		databaseError(w, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

var diagnosticID = regexp.MustCompile(`^[a-zA-Z0-9_-]{1,64}$`)
var snapshotRevision = regexp.MustCompile(`^[a-f0-9]{64}$`)

func copyConsultationMetrics(stage string, metrics, safe map[string]json.RawMessage) {
	if stage == "playback" {
		var drained bool
		if raw := metrics["drained"]; len(raw) != 0 && json.Unmarshal(raw, &drained) == nil && string(raw) != "null" {
			safe["drained"] = raw
		}
		return
	}
	var revision string
	if raw := metrics["skill_revision"]; json.Unmarshal(raw, &revision) == nil && snapshotRevision.MatchString(revision) {
		safe["skill_revision"] = raw
	}
	for key, max := range map[string]float64{
		"inference_count": 20, "inference_elapsed_ms": 180000, "business_calls": 24,
		"tool_elapsed_ms": 40000, "remaining_calls": 24, "offered_count": 32,
		"budget": 24, "subjects": 4, "prompt_tokens": 64000, "completion_tokens": 1600, "total_tokens": 65600,
	} {
		var value float64
		if raw := metrics[key]; len(raw) != 0 && raw[0] >= '0' && raw[0] <= '9' && json.Unmarshal(raw, &value) == nil && value <= max {
			safe[key] = raw
		}
	}
	if stage != "mcp_context" {
		return
	}
	for _, key := range []string{"entry", "kind", "subject", "pending_slot", "identity_provenance", "program_code", "tool", "fact", "result", "reason", "skill_id", "purpose"} {
		var value string
		if raw := metrics[key]; json.Unmarshal(raw, &value) == nil && diagnosticID.MatchString(value) {
			safe[key] = raw
		}
	}
	for _, key := range []string{"selected_skill_ids", "skill_ids", "facts", "unresolved", "argument_fields"} {
		var values []string
		if raw := metrics[key]; json.Unmarshal(raw, &values) == nil && len(values) > 0 && len(values) <= 7 &&
			!slices.ContainsFunc(values, func(value string) bool { return !diagnosticID.MatchString(value) }) {
			safe[key] = raw
		}
	}
	for _, key := range []string{"selected_by_model", "recovery", "has_verified_program"} {
		if raw := metrics[key]; string(raw) == "true" || string(raw) == "false" {
			safe[key] = raw
		}
	}
}

func validAgentEvent(e storage.AgentEvent) bool {
	return storage.ValidID(e.ID) && storage.ValidID(e.CallID) && telephony.IsAgentCaller(e.Caller) &&
		e.Turn >= 0 && e.Turn <= 10000 && slices.Contains(stages, e.Stage) && slices.Contains(eventStatuses, e.Status) &&
		e.At > 0 && e.At <= time.Now().Add(time.Minute).UnixMilli() && eventCode.MatchString(e.Code) && len(e.Error) <= 300 &&
		(e.Elapsed == nil || (*e.Elapsed >= 0 && *e.Elapsed <= 600000))
}
