package api

import (
	"crypto/subtle"
	"net/http"
	"strings"

	"ai-call-center/internal/demo"
	"ai-call-center/internal/storage"
)

func (s *Server) voiceRoutes(routes *http.ServeMux) {
	routes.HandleFunc("GET /api/voice/profiles", s.voiceProfiles)
	routes.HandleFunc("POST /api/voice/profiles", s.saveVoiceProfiles)
	routes.HandleFunc("POST /api/voice/profiles/reset", s.saveVoiceProfiles)
	routes.HandleFunc("POST /api/voice/preview", s.voicePreview)
	routes.HandleFunc("GET /api/internal/voice/profile", s.internalVoiceProfile)
}

func (s *Server) voiceProviders(w http.ResponseWriter) *demo.Providers {
	if s.Lab == nil || s.Lab.Providers == nil {
		fail(w, 503, "GPUStack TTS is unavailable.")
		return nil
	}
	return s.Lab.Providers
}

func (s *Server) voiceProfiles(w http.ResponseWriter, r *http.Request) {
	p := s.voiceProviders(w)
	if p == nil {
		return
	}
	profiles, err := p.VoiceProfiles(r.Context(), s.Pipeline.Store)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, map[string]any{
		"profiles": profiles, "catalog": demo.VoiceCatalog, "provider": "GPUStack", "model": p.VoiceModel(),
	})
}

func (s *Server) saveVoiceProfiles(w http.ResponseWriter, r *http.Request) {
	if s.voiceProviders(w) == nil {
		return
	}
	var err error
	if r.URL.Path == "/api/voice/profiles/reset" {
		if !decodeLab(w, r, &struct{}{}) {
			return
		}
		err = s.Pipeline.Store.ResetVoiceProfiles(r.Context())
	} else {
		var profiles storage.VoiceProfiles
		if !decodeLab(w, r, &profiles) {
			return
		}
		if err := demo.ValidateProfiles(profiles); err != nil {
			fail(w, 400, err.Error())
			return
		}
		err = s.Pipeline.Store.SaveVoiceProfiles(r.Context(), profiles)
	}
	if err != nil {
		databaseError(w, err)
		return
	}
	s.voiceProfiles(w, r)
}

func (s *Server) internalVoiceProfile(w http.ResponseWriter, r *http.Request) {
	token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	if !ok || len(s.AgentToken) < 16 || subtle.ConstantTimeCompare([]byte(s.AgentToken), []byte(token)) != 1 ||
		r.Header.Get("Origin") != "" || r.Header.Get("Sec-Fetch-Site") != "" {
		fail(w, 401, "internal voice profile authorization required")
		return
	}
	p := s.voiceProviders(w)
	if p == nil {
		return
	}
	profiles, err := p.VoiceProfiles(r.Context(), s.Pipeline.Store)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, map[string]string{"voice": profiles.Consultant})
}

func (s *Server) voicePreview(w http.ResponseWriter, r *http.Request) {
	p := s.voiceProviders(w)
	if p == nil {
		return
	}
	var input struct {
		Voice string `json:"voice"`
		Role  string `json:"role"`
	}
	if !decodeLab(w, r, &input) {
		return
	}
	if !demo.ValidVoice(input.Voice) {
		fail(w, 400, "Select a supported GPUStack voice.")
		return
	}
	if input.Role != "" && input.Role != "consultant" && input.Role != "customer" {
		fail(w, 400, "Select a valid voice profile role.")
		return
	}
	select {
	case s.providerSlot <- struct{}{}:
		defer func() { <-s.providerSlot }()
	default:
		fail(w, 409, "A provider check is already running.")
		return
	}
	speech, err := p.Preview(r.Context(), input.Voice, input.Role == "customer")
	if err != nil {
		fail(w, 502, err.Error())
		return
	}
	w.Header().Set("Content-Type", "audio/wav")
	_, _ = w.Write(speech.WAV)
}
