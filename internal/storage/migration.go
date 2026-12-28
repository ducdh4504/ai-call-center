package storage

import (
	"database/sql"
	"fmt"
)

func migrate(db *sql.DB) error {
	if _, err := db.Exec("PRAGMA foreign_keys=ON"); err != nil {
		return err
	}
	tx, err := db.Begin()
	if err != nil {
		return err
	}
	defer tx.Rollback()
	var version int
	if err = tx.QueryRow("PRAGMA user_version").Scan(&version); err != nil {
		return err
	}
	if version > 7 {
		return fmt.Errorf("unsupported SQLite schema version %d", version)
	}
	if version < 2 {
		if _, err = tx.Exec(schemaV2); err != nil {
			return err
		}
	}
	if version < 3 {
		if _, err = tx.Exec(schemaV3); err != nil {
			return err
		}
	}
	if version < 4 {
		if _, err = tx.Exec(schemaV4); err != nil {
			return err
		}
	}
	if version < 5 {
		if _, err = tx.Exec(schemaV5); err != nil {
			return err
		}
	}
	if version < 6 {
		if _, err = tx.Exec(schemaV6); err != nil {
			return err
		}
	}
	if version < 7 {
		if _, err = tx.Exec(schemaV7); err != nil {
			return err
		}
	}
	if _, err = tx.Exec(`
		UPDATE aau_tool_calls SET status='failed',code='interrupted' WHERE status='processing';
		UPDATE transcription_segments SET status='PENDING' WHERE status='PROCESSING';
		UPDATE transcription_jobs SET status='PENDING' WHERE status='PROCESSING';
		UPDATE calls SET status='PENDING' WHERE status='PROCESSING';
		UPDATE demo_runs SET status='INTERRUPTED',error='Application restarted during the demo.',ended_ms=unixepoch()*1000 WHERE ended_ms=0;
	`); err != nil {
		return err
	}
	return tx.Commit()
}

const schemaV2 = `
CREATE TABLE transcription_jobs (
	id INTEGER PRIMARY KEY,
	call_id TEXT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
	model TEXT NOT NULL, language TEXT NOT NULL,
	recording_limit INTEGER NOT NULL, chunk_seconds INTEGER NOT NULL,
	status TEXT NOT NULL CHECK(status IN ('PENDING','PROCESSING','COMPLETED','FAILED','NOT_CONFIGURED')),
	error TEXT NOT NULL DEFAULT '', transcript TEXT NOT NULL DEFAULT '',
	duration REAL NOT NULL DEFAULT 0, total_segments INTEGER NOT NULL DEFAULT 0,
	legacy INTEGER NOT NULL DEFAULT 0, request_key TEXT,
	created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
	UNIQUE(call_id,request_key)
);
CREATE INDEX jobs_call ON transcription_jobs(call_id,id DESC);
CREATE INDEX jobs_status ON transcription_jobs(status,id);
CREATE UNIQUE INDEX jobs_one_active ON transcription_jobs(call_id) WHERE status IN ('PENDING','PROCESSING');
CREATE TABLE transcription_segments (
	id INTEGER PRIMARY KEY,
	job_id INTEGER NOT NULL REFERENCES transcription_jobs(id) ON DELETE CASCADE,
	segment_index INTEGER NOT NULL,
	start_sample INTEGER NOT NULL, end_sample INTEGER NOT NULL CHECK(end_sample>start_sample),
	start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, audio_ref TEXT NOT NULL,
	status TEXT NOT NULL CHECK(status IN ('PENDING','PROCESSING','COMPLETED','FAILED')),
	transcript TEXT NOT NULL DEFAULT '', model_timestamps TEXT NOT NULL DEFAULT '',
	error TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
	cycle_attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER NOT NULL DEFAULT 0,
	created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
	UNIQUE(job_id,segment_index)
);
INSERT INTO transcription_jobs(call_id,model,language,recording_limit,chunk_seconds,status,error,transcript,duration,legacy,created_at,updated_at)
	SELECT id,'','',0,0,status,error,transcript,duration,1,started,started
	FROM calls WHERE status IN ('COMPLETED','FAILED','NOT_CONFIGURED');
PRAGMA user_version=2;
`
