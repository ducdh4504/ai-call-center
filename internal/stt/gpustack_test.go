package stt

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestGPUStackHTTPContract(t *testing.T) {
	file := filepath.Join(t.TempDir(), "audio.wav")
	if err := os.WriteFile(file, []byte("multipart test bytes"), 0600); err != nil {
		t.Fatal(err)
	}
	const key = "unit-test-token"
	// This HTTP test double verifies the wire contract. It performs no inference.
	testDouble := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "POST" || r.URL.Path != "/proxy/v1/audio/transcriptions" ||
			r.Header.Get("Authorization") != "Bearer "+key {
			t.Error("unexpected request")
		}
		if err := r.ParseMultipartForm(1024); err != nil {
			t.Error(err)
			w.WriteHeader(400)
			return
		}
		if r.FormValue("model") != "test-model" || r.FormValue("language") != "auto" {
			t.Error("missing model")
		}
		upload, header, err := r.FormFile("file")
		if err != nil {
			t.Error(err)
			w.WriteHeader(400)
			return
		}
		defer upload.Close()
		data, _ := io.ReadAll(upload)
		if header.Filename != "audio.wav" || header.Header.Get("Content-Type") != "audio/wav" ||
			string(data) != "multipart test bytes" {
			t.Error("wrong multipart audio")
		}
		fmt.Fprint(w, `{"text":"HTTP test fixture","segments":[{"start":0,"end":0.9,"text":"HTTP test fixture"}]}`)
	}))
	defer testDouble.Close()
	p, err := NewGPUStack(testDouble.URL+"/proxy", "/v1/audio/transcriptions", key, time.Second)
	if err != nil {
		t.Fatal(err)
	}
	result, err := p.Transcribe(context.Background(), file, "test-model", "auto", 1)
	if err != nil || result.Text != "HTTP test fixture" || len(result.Timestamps) == 0 {
		t.Fatalf("result=%+v error=%v", result, err)
	}
}

func TestGPUStackRedactsHTTPErrorAndTimesOut(t *testing.T) {
	const key = "unit-test-token"
	file := filepath.Join(t.TempDir(), "audio.wav")
	if err := os.WriteFile(file, []byte("test"), 0600); err != nil {
		t.Fatal(err)
	}
	testDouble := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/slow" {
			time.Sleep(150 * time.Millisecond)
			return
		}
		w.WriteHeader(401)
		fmt.Fprintf(w, `{"error":{"message":"Rejected %s"}}`, key)
	}))
	defer testDouble.Close()
	p, err := NewGPUStack(testDouble.URL, "/auth", key, time.Second)
	if err != nil {
		t.Fatal(err)
	}
	_, err = p.Transcribe(context.Background(), file, "fixture", "", 1)
	if err == nil || !strings.Contains(err.Error(), "401") || !strings.Contains(err.Error(), "[redacted]") ||
		strings.Contains(err.Error(), key) {
		t.Fatalf("unexpected error: %v", err)
	}
	var failure *RequestError
	if !errors.As(err, &failure) || failure.Temporary {
		t.Fatalf("auth failure retry classification: %v", err)
	}
	p, err = NewGPUStack(testDouble.URL, "/slow", key, 25*time.Millisecond)
	if err != nil {
		t.Fatal(err)
	}
	_, err = p.Transcribe(context.Background(), file, "fixture", "", 1)
	if err == nil || !strings.Contains(err.Error(), "deadline") {
		t.Fatalf("expected timeout: %v", err)
	}
	if !errors.As(err, &failure) || !failure.Temporary {
		t.Fatalf("timeout retry classification: %v", err)
	}
}
