package api

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"ai-call-center/internal/recording"
	"ai-call-center/internal/storage"
)

func TestJobsValidateModelAndExportPersistedResults(t *testing.T) {
	ctx := context.Background()
	db, err := storage.Open(filepath.Join(t.TempDir(), "calls.sqlite"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	defaults := storage.JobOptions{Model: "viegem-asr", ChunkSeconds: 25, MaxSeconds: 300}
	api := (&Server{Pipeline: recording.Pipeline{Store: db, Defaults: defaults}, Models: []string{"viegem-asr", "quan-transcribe-1.0"}}).Handler()
	if err = db.Insert(ctx, storage.Call{ID: "test-call", Source: "sip", Extension: ".wav"}); err != nil {
		t.Fatal(err)
	}
	request := func(method, route, body string) *httptest.ResponseRecorder {
		r := httptest.NewRequest(method, "http://localhost/api/calls/test-call"+route, strings.NewReader(body))
		res := httptest.NewRecorder()
		api.ServeHTTP(res, r)
		return res
	}
	for _, model := range []string{"forbidden", "viegem-asr", "quan-transcribe-1.0"} {
		reply := request(http.MethodPost, "/jobs", `{"model":"`+model+`"}`)
		if model == "forbidden" {
			if reply.Code != 400 {
				t.Fatalf("invalid model status: %d", reply.Code)
			}
			continue
		}
		if reply.Code != 202 {
			t.Fatalf("queue %s: %d %s", model, reply.Code, reply.Body.String())
		}
		j, _, err := db.ClaimJob(ctx, defaults)
		if err != nil || j.Model != model {
			t.Fatalf("selected model=%+v, %v", j, err)
		}
		if err = db.FinishJob(ctx, j, storage.Failed, "fixture"); err != nil {
			t.Fatal(err)
		}
	}

	if _, err = db.Queue(ctx, "test-call", defaults, ""); err != nil {
		t.Fatal(err)
	}
	j, _, err := db.ClaimJob(ctx, defaults)
	if err != nil {
		t.Fatal(err)
	}
	j.Total, j.Duration = 2, 27
	pieces := []storage.Segment{
		{Index: 0, StartSample: 0, EndSample: 400000, StartMS: 0, EndMS: 25000, AudioRef: "private/path.wav"},
		{Index: 1, StartSample: 400000, EndSample: 432000, StartMS: 25000, EndMS: 27000},
	}
	if err = db.Plan(ctx, j, pieces, 27); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		p, err := db.NextSegment(ctx, j.ID)
		if err != nil {
			t.Fatal(err)
		}
		if err = db.BeginSegment(ctx, p.ID); err != nil {
			t.Fatal(err)
		}
		if i == 0 {
			err = db.SaveSegment(ctx, p.ID, storage.Completed, "fixture text", nil, "", 0)
		} else {
			err = db.SaveSegment(ctx, p.ID, storage.Failed, "", nil, "private/path.wav", 0)
		}
		if err != nil {
			t.Fatal(err)
		}
	}
	if err = db.FinishJob(ctx, j, "", ""); err != nil {
		t.Fatal(err)
	}
	latest := request(http.MethodGet, "/transcript", "")
	var result storage.Result
	if err = json.Unmarshal(latest.Body.Bytes(), &result); err != nil {
		t.Fatal(err)
	}
	if result.Progress.Failed != 1 || result.Progress.Percent != 50 || !result.Incomplete || result.Transcript != "fixture text" {
		t.Fatalf("unexpected partial progress: %+v", result)
	}
	for _, format := range []string{"txt", "json"} {
		route := "/jobs/" + strconv.FormatInt(j.ID, 10) + "/export/" + format
		reply := request(http.MethodGet, route, "")
		if reply.Code != 200 || !strings.HasSuffix(reply.Header().Get("Content-Disposition"), "."+format) {
			t.Fatalf("export %s: %d %s", format, reply.Code, reply.Header())
		}
		body := reply.Body.String()
		if strings.Contains(body, "private/path.wav") || !strings.Contains(body, "fixture text") {
			t.Fatalf("export body: %s", body)
		}
		if format == "txt" && (!strings.Contains(body, "INCOMPLETE TRANSCRIPT") || !strings.Contains(body, "00:00:25.000")) {
			t.Fatalf("TXT missing status or timestamps: %s", body)
		}
		if format == "json" {
			var exported storage.Result
			if err = json.Unmarshal(reply.Body.Bytes(), &exported); err != nil || exported.ID != j.ID || exported.Duration != 27 ||
				exported.Model != defaults.Model || !exported.Incomplete || exported.Segments[1].StartMS != 25000 {
				t.Fatalf("JSON export=%+v, %v", exported, err)
			}
		}
	}
}
