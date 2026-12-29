package api

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"time"

	"ai-call-center/internal/demo"
	"ai-call-center/internal/storage"
	"ai-call-center/internal/telephony"
)

func (s *Server) labRoutes(r *http.ServeMux) {
	r.HandleFunc("GET /api/lab/status", s.labStatus)
	r.HandleFunc("GET /api/lab/runs", s.labRuns)
	r.HandleFunc("GET /api/lab/runs/{run}", s.labRun)
	r.HandleFunc("POST /api/lab/runs", s.startLab)
	r.HandleFunc("POST /api/lab/runs/{run}/cancel", s.cancelLab)
	r.HandleFunc("GET /api/providers", s.providerHealth)
	r.HandleFunc("POST /api/providers/reachability", s.providerHealth)
	r.HandleFunc("POST /api/providers/test", s.providerTest)
	r.HandleFunc("GET /api/providers/tests/{id}/audio", s.providerAudio)
}

func (s *Server) labStatus(w http.ResponseWriter, r *http.Request) {
	enabled := s.Lab != nil && s.Lab.Enabled
	jsonResponse(w, 200, map[string]any{"enabled": enabled, "scenarios": demo.Scenarios(),
		"asterisk":       telephony.Asterisk(r.Context(), s.ARIURL, s.ARIPassword),
		"ava_configured": s.AVAHealthURL != "", "contacts": telephony.Endpoints(r.Context(), s.ARIURL, s.ARIPassword),
		"sip_host": s.SIPDisplayHost, "sip_port": s.SIPDisplayPort})
}

func (s *Server) labRuns(w http.ResponseWriter, r *http.Request) {
	f, err := parsePage(r.URL.Query())
	if err != nil {
		fail(w, 400, err.Error())
		return
	}
	page, err := s.Pipeline.Store.Demos(r.Context(), f)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, page)
}

func (s *Server) labRun(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("run")
	if !demo.ValidRunID(id) {
		fail(w, 400, "invalid run ID")
		return
	}
	run, err := s.Pipeline.Store.Demo(r.Context(), id)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, run)
}
func decodeLab(w http.ResponseWriter, r *http.Request, target any) bool {
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 8192))
	d.DisallowUnknownFields()
	if err := d.Decode(target); err != nil || d.Decode(new(any)) != io.EOF {
		fail(w, 400, "invalid request JSON")
		return false
	}
	return true
}

func (s *Server) labEnabled(w http.ResponseWriter) bool {
	if s.Lab == nil || !s.Lab.Enabled {
		fail(w, 403, "Local Demo Lab is disabled")
		return false
	}
	return true
}
func (s *Server) startLab(w http.ResponseWriter, r *http.Request) {
	if !s.labEnabled(w) {
		return
	}
	var input struct {
		Kind     string   `json:"kind"`
		Scenario string   `json:"scenario"`
		Messages []string `json:"messages"`
	}
	if !decodeLab(w, r, &input) {
		return
	}
	key := r.Header.Get("Idempotency-Key")
	if !storage.ValidID(key) {
		fail(w, 400, "a valid Idempotency-Key is required")
		return
	}
	if input.Kind == "ai" && s.AVAHealthURL == "" {
		fail(w, 409, "Start the optional AVA profile before running an AI call")
		return
	}
	d, err := s.Lab.Start(r.Context(), key, input.Kind, input.Scenario, input.Messages)
	if err != nil {
		switch {
		case errors.Is(err, storage.ErrDemoActive), errors.Is(err, storage.ErrDemoKey):
			fail(w, 409, err.Error())
		default:
			fail(w, 400, err.Error())
		}
		return
	}
	w.Header().Set("Location", "/api/lab/runs/"+d.ID)
	jsonResponse(w, 202, d)
}

func (s *Server) cancelLab(w http.ResponseWriter, r *http.Request) {
	if !s.labEnabled(w) {
		return
	}
	id := r.PathValue("run")
	if !demo.ValidRunID(id) {
		fail(w, 400, "invalid run ID")
		return
	}
	if !s.Lab.Cancel(id) {
		fail(w, 409, "this run is no longer active")
		return
	}
	jsonResponse(w, 202, map[string]string{"status": "CANCELLING"})
}

type providerHealthRow struct {
	demo.Health
	Last *storage.ProviderTest `json:"last_test,omitempty"`
}

func (s *Server) providerHealth(w http.ResponseWriter, r *http.Request) {
	rows := []providerHealthRow{}
	if s.Lab == nil || s.Lab.Providers == nil {
		jsonResponse(w, 200, rows)
		return
	}
	probe := r.Method == http.MethodPost
	if probe && !s.labEnabled(w) {
		return
	}
	for _, model := range s.Lab.Providers.Models() {
		h := s.Lab.Providers.Reach(r.Context(), model, probe)
		t, err := s.Pipeline.Store.LastProviderTest(r.Context(), h.Role, h.Model)
		row := providerHealthRow{Health: h}
		if err == nil {
			row.Last = &t
			if h.Configured {
				switch {
				case t.Status == "FAILED":
					row.State = "FAILED"
				case h.State == "DEGRADED":
					row.State = "DEGRADED"
				case time.Since(time.UnixMilli(t.Started)) <= 15*time.Minute:
					row.State = "VERIFIED"
				}
			}
		} else if !errors.Is(err, sql.ErrNoRows) {
			databaseError(w, err)
			return
		}
		rows = append(rows, row)
	}
	jsonResponse(w, 200, rows)
}

func (s *Server) providerTest(w http.ResponseWriter, r *http.Request) {
	if !s.labEnabled(w) {
		return
	}
	var in struct {
		Role  string `json:"role"`
		Model string `json:"model"`
		Text  string `json:"text"`
	}
	if !decodeLab(w, r, &in) {
		return
	}
	configured := false
	for _, h := range s.Lab.Providers.Models() {
		if h.Role == in.Role && h.Model == in.Model && h.Configured {
			configured = true
			break
		}
	}
	if !configured || (in.Text != "" && !demo.ValidText(in.Text, 140)) || (in.Role == "stt" && in.Text != "") {
		fail(w, 400, "select a configured model and a valid test input")
		return
	}
	select {
	case s.providerSlot <- struct{}{}:
		defer func() { <-s.providerSlot }()
	default:
		fail(w, 429, "another provider test is running")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 55*time.Second)
	defer cancel()
	p := s.Lab.Providers
	t := storage.ProviderTest{Role: in.Role, Model: in.Model, Status: "VERIFIED", Started: time.Now().UnixMilli()}
	start := time.Now()
	var err error
	var audio []byte
	switch in.Role {
	case "stt":
		t.Output, t.HTTPStatus, t.Elapsed, err = p.VerifySTT(ctx, in.Model)
	case "llm":
		if in.Text == "" {
			in.Text = "Xin chào. Giới thiệu bạn trong một câu ngắn."
		}
		t.Output, t.HTTPStatus, err = p.Chat(ctx, in.Text)
		t.Elapsed = float64(time.Since(start).Microseconds()) / 1000
	case "tts":
		if in.Text == "" {
			in.Text = "Xin chào. Đây là bài kiểm tra giọng nói tiếng Việt."
		}
		var speech demo.Speech
		profiles, profileErr := p.VoiceProfiles(ctx, s.Pipeline.Store)
		if profileErr != nil {
			databaseError(w, profileErr)
			return
		}
		speech, err = p.SpeakConsultant(ctx, in.Text, profiles.Consultant)
		t.HTTPStatus, t.Elapsed = speech.Status, speech.RequestMS
		if err == nil {
			audio, t.MediaType = speech.WAV, "audio/wav"
			t.Output = fmt.Sprintf("WAV PCM16 · %d Hz · %d channel · %.2f s · conversion %.1f ms", speech.Rate, speech.Channels, speech.Duration, speech.ConvertMS)
		}
	}
	if err != nil {
		t.Status, t.Error = "FAILED", err.Error()
	}
	dbctx, dbCancel := context.WithTimeout(context.WithoutCancel(r.Context()), 2*time.Second)
	defer dbCancel()
	t, err = s.Pipeline.Store.SaveProviderTest(dbctx, t, audio)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, t)
}
func (s *Server) providerAudio(w http.ResponseWriter, r *http.Request) {
	id, err := strconv.ParseInt(r.PathValue("id"), 10, 64)
	if err != nil || id < 1 {
		fail(w, 400, "invalid provider test ID")
		return
	}
	audio, media, err := s.Pipeline.Store.ProviderAudio(r.Context(), id)
	if err != nil {
		databaseError(w, err)
		return
	}
	w.Header().Set("Content-Type", media)
	http.ServeContent(w, r, "provider-test.wav", time.Time{}, bytes.NewReader(audio))
}
