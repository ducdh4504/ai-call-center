package storage

import (
	"context"
	"database/sql"
	"errors"
	"path/filepath"
	"sync"
	"sync/atomic"
	"testing"
)

var fixtureOptions = JobOptions{Model: "viegem-asr", Language: "auto", ChunkSeconds: 25, MaxSeconds: 300}

func TestClaimDeduplicatesDiscoveryAndRequests(t *testing.T) {
	ctx := context.Background()
	db, err := Open(filepath.Join(t.TempDir(), "calls.sqlite"))
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	c := Call{ID: "call-1.2", Source: "sip", Extension: ".wav", Started: 5}
	for range 2 {
		if err = db.Insert(ctx, c); err != nil {
			t.Fatal(err)
		}
	}
	var claimed atomic.Int32
	var workers sync.WaitGroup
	for range 4 {
		workers.Go(func() {
			j, _, err := db.ClaimJob(ctx, fixtureOptions)
			if errors.Is(err, sql.ErrNoRows) {
				return
			}
			if err != nil || j.CallID != c.ID || j.Status != Processing {
				t.Errorf("claim=%+v, %v", j, err)
				return
			}
			claimed.Add(1)
		})
	}
	workers.Wait()
	if claimed.Load() != 1 {
		t.Fatalf("claims=%d", claimed.Load())
	}
	jobs, err := db.Jobs(ctx, c.ID)
	if err != nil || len(jobs) != 1 {
		t.Fatalf("jobs=%+v, %v", jobs, err)
	}
	if _, err = db.Queue(ctx, c.ID, fixtureOptions, "test-key"); !errors.Is(err, ErrActiveJob) {
		t.Fatal(err)
	}
	if err = db.FinishJob(ctx, jobs[0], Failed, "fixture preparation failed"); err != nil {
		t.Fatal(err)
	}
	first, err := db.Queue(ctx, c.ID, fixtureOptions, "test-key")
	if err != nil {
		t.Fatal(err)
	}
	second, err := db.Queue(ctx, c.ID, fixtureOptions, "test-key")
	if err != nil || first.ID != second.ID {
		t.Fatalf("duplicate=%+v, %v", second, err)
	}
}

func TestJobRetryAggregationAndInterruptedRecovery(t *testing.T) {
	ctx := context.Background()
	path := filepath.Join(t.TempDir(), "calls.sqlite")
	db, err := Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { db.Close() }()
	c := Call{ID: "fixture", Source: "upload", Extension: ".wav", Started: 1}
	if _, err = db.InsertUpload(ctx, c, fixtureOptions); err != nil {
		t.Fatal(err)
	}
	j, _, err := db.ClaimJob(ctx, fixtureOptions)
	if err != nil {
		t.Fatal(err)
	}
	j.Total, j.Duration = 3, 65
	pieces := []Segment{
		{Index: 0, StartSample: 0, EndSample: 400000, StartMS: 0, EndMS: 25000},
		{Index: 1, StartSample: 400000, EndSample: 800000, StartMS: 25000, EndMS: 50000},
		{Index: 2, StartSample: 800000, EndSample: 1040000, StartMS: 50000, EndMS: 65000},
	}
	if err = db.Plan(ctx, j, pieces, j.Duration); err != nil {
		t.Fatal(err)
	}
	result, err := db.Result(ctx, c.ID, j.ID)
	if err != nil {
		t.Fatal(err)
	}
	pieces = result.Segments
	// Deliberately finish pieces in a different order from the recording.
	for _, i := range []int{2, 0, 1} {
		if err = db.BeginSegment(ctx, pieces[i].ID); err != nil {
			t.Fatal(err)
		}
		if i == 1 {
			continue
		}
		if err = db.SaveSegment(ctx, pieces[i].ID, Completed, []string{"first", "", "last"}[i], nil, "", 0); err != nil {
			t.Fatal(err)
		}
	}
	state, err := db.Result(ctx, c.ID, j.ID)
	if err != nil || state.Transcript != "first\nlast" || state.Progress != (Progress{Total: 3, Completed: 2, Processing: 1, Percent: 66}) || !state.Incomplete {
		t.Fatalf("partial state=%+v, %v", state, err)
	}
	if err = db.Close(); err != nil {
		t.Fatal(err)
	}
	db, err = Open(path)
	if err != nil {
		t.Fatal(err)
	}
	j, _, err = db.ClaimJob(ctx, JobOptions{Model: "quan-transcribe-1.0"})
	if err != nil || j.Model != fixtureOptions.Model {
		t.Fatalf("recover=%+v, %v", j, err)
	}
	next, err := db.NextSegment(ctx, j.ID)
	if err != nil || next.Index != 1 || next.Attempts != 1 {
		t.Fatalf("resumed segment=%+v, %v", next, err)
	}
	if err = db.SaveSegment(ctx, next.ID, Failed, "", nil, "fixture error", 0); err != nil {
		t.Fatal(err)
	}
	if err = db.FinishJob(ctx, j, "", ""); err != nil {
		t.Fatal(err)
	}
	retried, err := db.RetryJob(ctx, c.ID, j.ID, &next.Index, JobOptions{Model: "quan-transcribe-1.0"})
	if err != nil || retried.Model != fixtureOptions.Model {
		t.Fatalf("retry=%+v, %v", retried, err)
	}
	if _, err = db.RetryJob(ctx, c.ID, j.ID, nil, fixtureOptions); !errors.Is(err, ErrNotRetryable) {
		t.Fatal(err)
	}
	j, _, err = db.ClaimJob(ctx, fixtureOptions)
	if err != nil {
		t.Fatal(err)
	}
	next, err = db.NextSegment(ctx, j.ID)
	if err != nil || next.Index != 1 || next.CycleAttempts != 0 {
		t.Fatalf("manual retry=%+v, %v", next, err)
	}
	if err = db.BeginSegment(ctx, next.ID); err != nil {
		t.Fatal(err)
	}
	if err = db.SaveSegment(ctx, next.ID, Completed, "middle", nil, "", 0); err != nil {
		t.Fatal(err)
	}
	if _, err = db.NextSegment(ctx, j.ID); !errors.Is(err, sql.ErrNoRows) {
		t.Fatal(err)
	}
	if err = db.FinishJob(ctx, j, "", ""); err != nil {
		t.Fatal(err)
	}
	state, err = db.Result(ctx, c.ID, j.ID)
	if err != nil || state.Status != Completed || state.Incomplete || state.Transcript != "first\nmiddle\nlast" ||
		state.Progress.Percent != 100 || state.Segments[0].Attempts != 1 || state.Segments[2].Attempts != 1 {
		t.Fatalf("final=%+v, %v", state, err)
	}
	other := fixtureOptions
	other.Model = "quan-transcribe-1.0"
	newJob, err := db.Queue(ctx, c.ID, other, "")
	if err != nil || newJob.ID == j.ID {
		t.Fatalf("new job=%+v, %v", newJob, err)
	}
	old, err := db.Result(ctx, c.ID, j.ID)
	if err != nil || old.Transcript != state.Transcript || old.Model != fixtureOptions.Model {
		t.Fatalf("old result=%+v, %v", old, err)
	}
}

func TestMigratesLegacyTranscriptWithoutInventingSegmentsOrModel(t *testing.T) {
	path := filepath.Join(t.TempDir(), "legacy.sqlite")
	raw, err := sql.Open("sqlite", path)
	if err != nil {
		t.Fatal(err)
	}
	_, err = raw.Exec(`CREATE TABLE calls (
		id TEXT PRIMARY KEY, source TEXT NOT NULL, caller TEXT NOT NULL, callee TEXT NOT NULL,
		started INTEGER NOT NULL, answered INTEGER NOT NULL, ended INTEGER NOT NULL,
		duration REAL NOT NULL DEFAULT 0, status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
		transcript TEXT NOT NULL DEFAULT '', extension TEXT NOT NULL);
		INSERT INTO calls VALUES ('legacy','sip','1001','1002',10,11,25,14,'COMPLETED','','original words','.wav');`)
	raw.Close()
	if err != nil {
		t.Fatal(err)
	}
	for range 2 {
		db, err := Open(path)
		if err != nil {
			t.Fatal(err)
		}
		result, err := db.Result(context.Background(), "legacy", 0)
		jobs, jobsErr := db.Jobs(context.Background(), "legacy")
		call, callErr := db.Get(context.Background(), "legacy")
		db.Close()
		if err != nil || jobsErr != nil || callErr != nil || !result.Legacy || result.Incomplete || result.Model != "" ||
			len(result.Segments) != 0 || result.Transcript != "original words" || call.Caller != "1001" || len(jobs) != 1 {
			t.Fatalf("legacy result = %+v, call = %+v, jobs = %d, errors = %v %v %v", result, call, len(jobs), err, jobsErr, callErr)
		}
	}
}
