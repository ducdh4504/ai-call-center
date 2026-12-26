package api

import (
	"encoding/json"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"path/filepath"
	"slices"
	"strconv"
	"strings"

	"ai-call-center/internal/audio"
	"ai-call-center/internal/storage"
)

func (s *Server) settings(w http.ResponseWriter, _ *http.Request) {
	limits := s.Pipeline.Defaults
	jsonResponse(w, 200, map[string]any{"models": s.Models, "default_model": limits.Model,
		"max_recording_seconds": limits.MaxSeconds, "chunk_seconds": limits.ChunkSeconds, "upload_max_bytes": s.UploadBytes})
}

func (s *Server) model(w http.ResponseWriter, name string) (storage.JobOptions, bool) {
	opts := s.Pipeline.Defaults
	if name == "" {
		return opts, true
	}
	if !slices.Contains(s.Models, name) {
		fail(w, 400, "selected model is not in the configured allowlist")
		return opts, false
	}
	opts.Model = name
	return opts, true
}

func readUpload(w http.ResponseWriter, form *multipart.Reader, target io.Writer, maxBytes int64) (string, string, bool) {
	var extension, model string
	var seenModel bool
	for {
		part, err := form.NextPart()
		if err == io.EOF && extension != "" {
			return extension, model, true
		}
		if err != nil {
			uploadError(w, err)
			return "", "", false
		}
		switch {
		case part.FormName() == "model" && part.FileName() == "" && !seenModel:
			seenModel = true
			field, err := io.ReadAll(io.LimitReader(part, 129))
			if err != nil || len(field) > 128 {
				fail(w, 400, "invalid model field")
				return "", "", false
			}
			model = string(field)
		case part.FormName() == "file" && part.FileName() != "" && extension == "":
			extension = strings.ToLower(filepath.Ext(part.FileName()))
			if audio.Format(extension) == "" {
				fail(w, 415, "supported audio formats are WAV, MP3, FLAC and Ogg")
				return "", "", false
			}
			size, err := io.Copy(target, io.LimitReader(part, maxBytes+1))
			if size > maxBytes {
				fail(w, 413, "audio upload exceeds size limit")
				return "", "", false
			}
			if err != nil || size == 0 {
				uploadError(w, err)
				return "", "", false
			}
		default:
			fail(w, 400, "expected one file field and an optional model field")
			return "", "", false
		}
	}
}

func uploadError(w http.ResponseWriter, err error) {
	var limit *http.MaxBytesError
	if errors.As(err, &limit) {
		fail(w, 413, "audio upload exceeds size limit")
		return
	}
	fail(w, 400, "audio upload is empty or unreadable")
}

func (s *Server) jobs(w http.ResponseWriter, r *http.Request) {
	c, ok := s.call(w, r)
	if !ok {
		return
	}
	jobs, err := s.Pipeline.Store.Jobs(r.Context(), c.ID)
	if err != nil {
		databaseError(w, err)
		return
	}
	jsonResponse(w, 200, jobs)
}

func (s *Server) queueJob(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if !storage.ValidID(id) {
		fail(w, 400, "invalid recording ID")
		return
	}
	var input struct {
		Model string `json:"model"`
	}
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024))
	d.DisallowUnknownFields()
	if err := d.Decode(&input); err != nil || d.Decode(new(any)) != io.EOF {
		fail(w, 400, "expected a JSON object with a model field")
		return
	}
	opts, ok := s.model(w, input.Model)
	if !ok {
		return
	}
	if opts.Model == "" {
		fail(w, 400, "select a transcription model")
		return
	}
	key := r.Header.Get("Idempotency-Key")
	if key != "" && !storage.ValidID(key) {
		fail(w, 400, "invalid idempotency key")
		return
	}
	job, err := s.Pipeline.Store.Queue(r.Context(), id, opts, key)
	s.writeJob(w, job, err)
}

func jobID(w http.ResponseWriter, r *http.Request) (int64, bool) {
	id, err := strconv.ParseInt(r.PathValue("job"), 10, 64)
	if err != nil || id < 1 {
		fail(w, 400, "invalid job ID")
		return 0, false
	}
	return id, true
}

func (s *Server) result(w http.ResponseWriter, r *http.Request) (storage.Result, bool) {
	id := r.PathValue("id")
	if !storage.ValidID(id) {
		fail(w, 400, "invalid recording ID")
		return storage.Result{}, false
	}
	job, ok := jobID(w, r)
	if !ok {
		return storage.Result{}, false
	}
	result, err := s.Pipeline.Store.Result(r.Context(), id, job)
	if err != nil {
		databaseError(w, err)
	}
	return result, err == nil
}

func (s *Server) jobResult(w http.ResponseWriter, r *http.Request) {
	if result, ok := s.result(w, r); ok {
		jsonResponse(w, 200, result)
	}
}

func (s *Server) retry(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if !storage.ValidID(id) {
		fail(w, 400, "invalid recording ID")
		return
	}
	var job int64
	if r.PathValue("job") != "" {
		var ok bool
		job, ok = jobID(w, r)
		if !ok {
			return
		}
	}
	var index *int
	if raw := r.PathValue("index"); raw != "" {
		number, err := strconv.Atoi(raw)
		if err != nil || number < 0 {
			fail(w, 400, "invalid segment index")
			return
		}
		index = &number
	}
	queued, err := s.Pipeline.Store.RetryJob(r.Context(), id, job, index, s.Pipeline.Defaults)
	s.writeJob(w, queued, err)
}

func (s *Server) writeJob(w http.ResponseWriter, j storage.Job, err error) {
	if errors.Is(err, storage.ErrActiveJob) || errors.Is(err, storage.ErrNotRetryable) || errors.Is(err, storage.ErrRequestKey) {
		fail(w, 409, err.Error())
		return
	}
	if err != nil {
		databaseError(w, err)
		return
	}
	location := "/api/calls/" + j.CallID + "/jobs/" + strconv.FormatInt(j.ID, 10)
	w.Header().Set("Location", location)
	jsonResponse(w, 202, map[string]any{"id": j.CallID, "job_id": j.ID, "model": j.Model, "status": j.Status})
}

func (s *Server) export(w http.ResponseWriter, r *http.Request) {
	format := r.PathValue("format")
	if format != "txt" && format != "json" {
		fail(w, 404, "unsupported export format")
		return
	}
	result, ok := s.result(w, r)
	if !ok {
		return
	}
	filename := result.CallID + "-job-" + strconv.FormatInt(result.ID, 10) + "." + format
	w.Header().Set("Content-Disposition", mime.FormatMediaType("attachment", map[string]string{"filename": filename}))
	if format == "json" {
		result.Error = ""
		for i := range result.Segments {
			result.Segments[i].Error = ""
		}
		jsonResponse(w, 200, result)
		return
	}
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	writeText(w, result)
}
