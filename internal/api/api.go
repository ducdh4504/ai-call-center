package api

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"mime"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"ai-call-center/internal/aau"
	"ai-call-center/internal/audio"
	"ai-call-center/internal/demo"
	"ai-call-center/internal/recording"
	"ai-call-center/internal/storage"
	"ai-call-center/internal/telephony"
)

type Server struct {
	Pipeline                               recording.Pipeline
	Web, ARIURL, ARIPassword, AVAHealthURL string
	UploadBytes                            int64
	Models                                 []string
	AgentToken                             string
	Lab                                    *demo.Runner
	SIPDisplayHost, SIPDisplayPort         string
	AAU                                    *aau.Gateway
	FeedbackEnabled                        bool
	providerSlot                           chan struct{}
	uploads                                chan struct{}
}

func (s *Server) Handler() http.Handler {
	s.uploads = make(chan struct{}, 2)
	s.providerSlot = make(chan struct{}, 1)
	routes := http.NewServeMux()
	routes.HandleFunc("GET /api/health", s.health)
	routes.HandleFunc("GET /api/system/status", s.system)
	routes.HandleFunc("GET /api/calls", s.list)
	routes.HandleFunc("GET /api/history/calls", s.pageCalls)
	routes.HandleFunc("GET /api/calls/{id}", s.detail)
	routes.HandleFunc("GET /api/calls/{id}/audio", s.play)
	routes.HandleFunc("GET /api/calls/{id}/transcript", s.transcript)
	routes.HandleFunc("POST /api/calls/{id}/transcribe", s.retry)
	routes.HandleFunc("GET /api/calls/{id}/jobs", s.jobs)
	routes.HandleFunc("POST /api/calls/{id}/jobs", s.queueJob)
	routes.HandleFunc("GET /api/calls/{id}/jobs/{job}", s.jobResult)
	routes.HandleFunc("POST /api/calls/{id}/jobs/{job}/retry", s.retry)
	routes.HandleFunc("POST /api/calls/{id}/jobs/{job}/segments/{index}/retry", s.retry)
	routes.HandleFunc("GET /api/calls/{id}/jobs/{job}/export/{format}", s.export)
	routes.HandleFunc("GET /api/transcriptions/settings", s.settings)
	s.agentRoutes(routes)
	s.labRoutes(routes)
	s.consultationRoutes(routes)
	s.voiceRoutes(routes)
	routes.HandleFunc("POST /api/transcriptions/upload", s.upload)
	routes.HandleFunc("/api/", func(w http.ResponseWriter, r *http.Request) { fail(w, 404, "API route not found") })
	static := http.FileServer(http.Dir(s.Web))
	routes.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet && r.Method != http.MethodHead {
			w.Header().Set("Allow", "GET, HEAD")
			fail(w, http.StatusMethodNotAllowed, "method not allowed")
			return
		}
		static.ServeHTTP(w, r)
	})
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("X-Frame-Options", "DENY")
		host := r.Host
		if hostname, _, err := net.SplitHostPort(host); err == nil {
			host = hostname
		}
		host = strings.Trim(host, "[]")
		if !strings.EqualFold(host, "localhost") && !net.ParseIP(host).IsLoopback() {
			fail(w, http.StatusForbidden, "dashboard requires a localhost address")
			return
		}
		if strings.HasPrefix(r.URL.Path, "/api/") {
			w.Header().Set("Cache-Control", "no-store")
		}
		if r.Method == http.MethodPost && !sameOrigin(r) {
			fail(w, 403, "cross-origin write denied")
			return
		}
		routes.ServeHTTP(w, r)
	})
}

func sameOrigin(r *http.Request) bool {
	if r.Header.Get("Sec-Fetch-Site") == "cross-site" {
		return false
	}
	origin := r.Header.Get("Origin")
	if origin == "" {
		return true
	}
	parsed, err := url.Parse(origin)
	scheme := "http"
	if r.TLS != nil {
		scheme = "https"
	}
	return err == nil && parsed.Scheme == scheme && parsed.Host == r.Host
}

func jsonResponse(w http.ResponseWriter, code int, value any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(value)
}

func fail(w http.ResponseWriter, status int, message string) {
	jsonResponse(w, status, map[string]string{"error": message})
}

func databaseError(w http.ResponseWriter, err error) {
	if errors.Is(err, sql.ErrNoRows) {
		fail(w, 404, "recording not found")
		return
	}
	log.Printf("database request: %v", err)
	fail(w, 500, "database operation failed")
}

func (s *Server) health(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), time.Second)
	defer cancel()
	if s.Pipeline.Store.Ping(ctx) != nil {
		fail(w, 503, "database unavailable")
		return
	}
	jsonResponse(w, 200, map[string]string{"status": "HEALTHY"})
}

func (s *Server) system(w http.ResponseWriter, r *http.Request) {
	status := storage.NotConfigured
	if s.Pipeline.Provider != nil {
		status = "CONFIGURED"
	}
	backend := "HEALTHY"
	if s.Pipeline.Store.Ping(r.Context()) != nil {
		backend = "UNAVAILABLE"
	}
	jsonResponse(w, 200, map[string]any{
		"backend": backend, "stt": status,
		"asterisk": telephony.Asterisk(r.Context(), s.ARIURL, s.ARIPassword),
		"ava":      telephony.AVA(r.Context(), s.AVAHealthURL),
	})
}

func (s *Server) list(w http.ResponseWriter, r *http.Request) {
	offset := 0
	if raw := r.URL.Query().Get("offset"); raw != "" {
		var err error
		offset, err = strconv.Atoi(raw)
		if err != nil || offset < 0 {
			fail(w, 400, "invalid offset")
			return
		}
	}
	calls, err := s.Pipeline.Store.List(r.Context(), 50, offset)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, calls)
}

func (s *Server) call(w http.ResponseWriter, r *http.Request) (storage.Call, bool) {
	id := r.PathValue("id")
	if !storage.ValidID(id) {
		fail(w, 400, "invalid recording ID")
		return storage.Call{}, false
	}
	c, err := s.Pipeline.Store.Get(r.Context(), id)
	if err != nil {
		databaseError(w, err)
		return c, false
	}
	return c, true
}

func (s *Server) detail(w http.ResponseWriter, r *http.Request) {
	if c, ok := s.call(w, r); ok {
		jsonResponse(w, 200, c)
	}
}

func (s *Server) transcript(w http.ResponseWriter, r *http.Request) {
	if c, ok := s.call(w, r); ok {
		job, err := s.Pipeline.Store.Result(r.Context(), c.ID, 0)
		if err == nil {
			jsonResponse(w, 200, job)
			return
		}
		if !errors.Is(err, sql.ErrNoRows) {
			databaseError(w, err)
			return
		}
		result := map[string]string{"status": c.Status}
		if c.Status == storage.Completed {
			result["text"] = c.Transcript
		}
		if c.Error != "" {
			result["error"] = c.Error
		}
		jsonResponse(w, 200, result)
	}
}

func (s *Server) play(w http.ResponseWriter, r *http.Request) {
	c, ok := s.call(w, r)
	if !ok {
		return
	}
	f, err := s.Pipeline.Original(c)
	if err != nil {
		fail(w, 404, "original audio unavailable")
		return
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil {
		fail(w, 404, "original audio unavailable")
		return
	}
	types := map[string]string{".wav": "audio/wav", ".mp3": "audio/mpeg", ".flac": "audio/flac", ".ogg": "audio/ogg"}
	name := c.ID + c.Extension
	w.Header().Set("Content-Type", types[c.Extension])
	if r.URL.Query().Get("download") == "1" {
		w.Header().Set("Content-Disposition", mime.FormatMediaType("attachment", map[string]string{"filename": name}))
	}
	http.ServeContent(w, r, name, info.ModTime(), f)
}

func (s *Server) upload(w http.ResponseWriter, r *http.Request) {
	select {
	case s.uploads <- struct{}{}:
		defer func() { <-s.uploads }()
	default:
		fail(w, 429, "too many audio uploads in progress")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, s.UploadBytes+(64<<10))
	form, err := r.MultipartReader()
	if err != nil {
		fail(w, 400, "expected a multipart request with one file field")
		return
	}
	root := s.Pipeline.Uploads
	temporary, err := os.CreateTemp(root.Name(), ".upload-*")
	if err != nil {
		fail(w, 500, "could not store upload")
		return
	}
	defer os.Remove(temporary.Name())
	defer temporary.Close()
	extension, model, ok := readUpload(w, form, temporary, s.UploadBytes)
	if !ok {
		return
	}
	opts, ok := s.model(w, model)
	if !ok {
		return
	}
	if _, err = temporary.Seek(0, io.SeekStart); err != nil {
		fail(w, 500, "could not read stored upload")
		return
	}
	if err = audio.Probe(r.Context(), temporary, extension); err != nil {
		fail(w, 422, err.Error())
		return
	}
	if err = temporary.Sync(); err != nil {
		fail(w, 500, "could not store upload")
		return
	}
	if err = temporary.Close(); err != nil {
		fail(w, 500, "could not store upload")
		return
	}
	var random [16]byte
	rand.Read(random[:])
	id := "upload-" + hex.EncodeToString(random[:])
	finalPath := filepath.Join(root.Name(), id+extension)
	if err = os.Rename(temporary.Name(), finalPath); err != nil {
		fail(w, 500, "could not finalize upload")
		return
	}
	ctx, cancel := context.WithTimeout(context.WithoutCancel(r.Context()), 5*time.Second)
	defer cancel()
	c := storage.Call{ID: id, Source: "upload", Started: time.Now().Unix(), Status: storage.Pending, Extension: extension}
	job, err := s.Pipeline.Store.InsertUpload(ctx, c, opts)
	if err != nil {
		_ = os.Remove(finalPath)
		databaseError(w, err)
		return
	}
	w.Header().Set("Location", fmt.Sprintf("/api/calls/%s", id))
	jsonResponse(w, 202, struct {
		storage.Call
		JobID int64  `json:"job_id"`
		Model string `json:"model"`
	}{c, job.ID, job.Model})
}
