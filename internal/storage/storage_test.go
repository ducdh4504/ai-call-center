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

func TestDuplicateDiscoveryClaimAndRestart(t *testing.T) {
	ctx := context.Background()
	file := filepath.Join(t.TempDir(), "calls.sqlite")
	db, err := Open(file)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { db.Close() }()
	c := Call{ID: "call-1.2", Source: "sip", Extension: ".wav", Started: 5}
	for range 2 {
		if err := db.Insert(ctx, c); err != nil {
			t.Fatal(err)
		}
	}

	var claimed atomic.Int32
	var workers sync.WaitGroup
	for range 4 {
		workers.Go(func() {
			job, err := db.Claim(ctx)
			if errors.Is(err, sql.ErrNoRows) {
				return
			}
			if err != nil || job.ID != c.ID || job.Status != Processing {
				t.Errorf("claim = %+v, %v", job, err)
				return
			}
			claimed.Add(1)
		})
	}
	workers.Wait()
	if claimed.Load() != 1 {
		t.Fatalf("claims = %d", claimed.Load())
	}
	if err := db.Close(); err != nil {
		t.Fatal(err)
	}
	db, err = Open(file)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := db.Claim(ctx); err != nil {
		t.Fatal(err)
	}
	if err := db.Finish(ctx, c.ID, Failed, "", "test failure", 1.5); err != nil {
		t.Fatal(err)
	}
	if err := db.Retry(ctx, c.ID); err != nil {
		t.Fatal(err)
	}
	if err := db.Retry(ctx, c.ID); !errors.Is(err, ErrNotRetryable) {
		t.Fatalf("second retry: %v", err)
	}
	if _, err := db.Claim(ctx); err != nil {
		t.Fatal(err)
	}
	if err := db.Finish(ctx, c.ID, Completed, "stored test result", "", 0); err != nil {
		t.Fatal(err)
	}
	if err := db.Close(); err != nil {
		t.Fatal(err)
	}
	db, err = Open(file)
	if err != nil {
		t.Fatal(err)
	}
	got, err := db.Get(ctx, c.ID)
	if err != nil || got.Status != Completed || got.Transcript != "stored test result" || got.Duration != 1.5 || got.Error != "" {
		t.Fatalf("persisted job = %+v, %v", got, err)
	}
	if _, err := db.Claim(ctx); !errors.Is(err, sql.ErrNoRows) {
		t.Fatalf("unexpected claim after completion: %v", err)
	}
}
