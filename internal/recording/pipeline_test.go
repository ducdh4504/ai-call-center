package recording

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"sync/atomic"
	"testing"
	"time"

	"ai-call-center/internal/storage"
	"ai-call-center/internal/stt"
)

func TestSegmentPipelineRetriesOnlyFailedAudioWithOriginalModel(t *testing.T) {
	if _, err := exec.LookPath("ffmpeg"); err != nil {
		t.Skip("FFmpeg is unavailable on this test host")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	dir := t.TempDir()
	upload, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer upload.Close()
	store, err := storage.Open(filepath.Join(dir, "calls.sqlite"))
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	source := filepath.Join(dir, "fixture.wav")
	if data, err := exec.Command("ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2.25:sample_rate=8000", source).CombinedOutput(); err != nil {
		t.Fatalf("generate audio: %v (%s)", err, data)
	}

	// This HTTP test double verifies requests and retry states; it performs no inference.
	var requests atomic.Int32
	mock := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		n := requests.Add(1)
		if err := r.ParseMultipartForm(1 << 20); err != nil {
			t.Error(err)
			w.WriteHeader(400)
			return
		}
		if r.FormValue("model") != "viegem-asr" || r.FormValue("language") != "auto" {
			t.Error("unexpected model or language")
		}
		f, header, err := r.FormFile("file")
		if err != nil {
			t.Error(err)
			w.WriteHeader(400)
			return
		}
		f.Close()
		if (n == 4 && header.Size >= 32044) || (n != 4 && header.Size != 32044) {
			t.Errorf("request %d unexpected chunk size %d", n, header.Size)
		}
		if n == 2 || n == 3 {
			if n == 2 {
				w.WriteHeader(503)
			} else {
				w.WriteHeader(422)
			}
			fmt.Fprint(w, `{"error":{"message":"test double rejection"}}`)
			return
		}
		fmt.Fprintf(w, `{"text":"fixture %d"}`, n)
	}))
	defer mock.Close()
	provider, err := stt.NewGPUStack(mock.URL, "/transcribe", "test-token", time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defaults := storage.JobOptions{Model: "viegem-asr", Language: "auto", ChunkSeconds: 1, MaxSeconds: 300}
	p := Pipeline{Store: store, Uploads: upload, Normalized: dir, Provider: provider, Defaults: defaults}
	c := storage.Call{ID: "fixture", Source: "upload", Extension: ".wav"}
	if _, err = store.InsertUpload(ctx, c, defaults); err != nil {
		t.Fatal(err)
	}
	j, c, err := store.ClaimJob(ctx, defaults)
	if err != nil {
		t.Fatal(err)
	}
	p.process(ctx, j, c)
	got, err := store.Result(ctx, c.ID, j.ID)
	if err != nil || got.Status != storage.Failed || got.Progress.Completed != 2 || got.Progress.Failed != 1 ||
		got.Segments[1].Attempts != 2 || got.Segments[2].EndMS != 2250 || requests.Load() != 4 {
		t.Fatalf("partial=%+v, %v, requests=%d", got, err, requests.Load())
	}
	defaults.Model = "quan-transcribe-1.0"
	if _, err = store.RetryJob(ctx, c.ID, j.ID, nil, defaults); err != nil {
		t.Fatal(err)
	}
	j, c, err = store.ClaimJob(ctx, defaults)
	if err != nil {
		t.Fatal(err)
	}
	p.process(ctx, j, c)
	got, err = store.Result(ctx, c.ID, j.ID)
	if err != nil || got.Status != storage.Completed || got.Transcript != "fixture 1\nfixture 5\nfixture 4" ||
		got.Segments[0].Attempts != 1 || got.Segments[2].Attempts != 1 || requests.Load() != 5 {
		t.Fatalf("completed=%+v, %v, requests=%d", got, err, requests.Load())
	}
}
