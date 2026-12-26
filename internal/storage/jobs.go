package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"time"
)

var (
	ErrActiveJob  = errors.New("a transcription job is already queued or processing for this recording")
	ErrRequestKey = errors.New("idempotency key was already used with a different model")
)

func activeJob(ctx context.Context, tx *sql.Tx, callID string) error {
	var active bool
	err := tx.QueryRowContext(ctx, "SELECT EXISTS(SELECT 1 FROM transcription_jobs WHERE call_id=? AND status IN ('PENDING','PROCESSING'))", callID).Scan(&active)
	if err == nil && active {
		return ErrActiveJob
	}
	return err
}

func queue(ctx context.Context, tx *sql.Tx, callID string, opts JobOptions, key string) (Job, error) {
	if key != "" {
		j, err := scanJob(tx.QueryRowContext(ctx, "SELECT "+jobFields+" FROM transcription_jobs WHERE call_id=? AND request_key=?", callID, key))
		if err == nil {
			if j.Model != opts.Model {
				return Job{}, ErrRequestKey
			}
			return j, nil
		}
		if !errors.Is(err, sql.ErrNoRows) {
			return Job{}, err
		}
	}
	if err := activeJob(ctx, tx, callID); err != nil {
		return Job{}, err
	}
	now := time.Now().Unix()
	j, err := scanJob(tx.QueryRowContext(ctx, `INSERT INTO transcription_jobs(call_id,model,language,recording_limit,chunk_seconds,status,created_at,updated_at,request_key)
		VALUES(?,?,?,?,?,'PENDING',?,?,NULLIF(?,'')) RETURNING `+jobFields, callID, opts.Model, opts.Language, opts.MaxSeconds, opts.ChunkSeconds, now, now, key))
	if err != nil {
		return Job{}, err
	}
	return j, project(ctx, tx, j)
}

// Keep v0.1 call records as the projection of the newest job.
func project(ctx context.Context, tx *sql.Tx, j Job) error {
	_, err := tx.ExecContext(ctx, `UPDATE calls SET status=?,error=?,transcript=?,
		duration=CASE WHEN ?>0 THEN ? ELSE duration END WHERE id=?
		AND ?=(SELECT max(id) FROM transcription_jobs WHERE call_id=?)`,
		j.Status, j.Error, j.Transcript, j.Duration, j.Duration, j.CallID, j.ID, j.CallID)
	return err
}

func (s *Store) Queue(ctx context.Context, callID string, opts JobOptions, key string) (Job, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return Job{}, err
	}
	defer tx.Rollback()
	var id string
	if err = tx.QueryRowContext(ctx, "SELECT id FROM calls WHERE id=?", callID).Scan(&id); err != nil {
		return Job{}, err
	}
	j, err := queue(ctx, tx, callID, opts, key)
	if err != nil {
		return Job{}, err
	}
	return j, tx.Commit()
}

func (s *Store) InsertUpload(ctx context.Context, c Call, opts JobOptions) (Job, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return Job{}, err
	}
	defer tx.Rollback()
	if err = insertCall(ctx, tx, c); err != nil {
		return Job{}, err
	}
	j, err := queue(ctx, tx, c.ID, opts, "")
	if err != nil {
		return Job{}, err
	}
	return j, tx.Commit()
}

func (s *Store) ClaimJob(ctx context.Context, defaults JobOptions) (Job, Call, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return Job{}, Call{}, err
	}
	defer tx.Rollback()
	j, err := scanJob(tx.QueryRowContext(ctx, "SELECT "+jobFields+" FROM transcription_jobs WHERE status='PENDING' ORDER BY id LIMIT 1"))
	if errors.Is(err, sql.ErrNoRows) {
		var callID string
		err = tx.QueryRowContext(ctx, `SELECT id FROM calls WHERE status='PENDING' AND NOT EXISTS
			(SELECT 1 FROM transcription_jobs WHERE call_id=calls.id) ORDER BY started,id LIMIT 1`).Scan(&callID)
		if err != nil {
			return Job{}, Call{}, err
		}
		j, err = queue(ctx, tx, callID, defaults, "")
	}
	if err != nil {
		return Job{}, Call{}, err
	}
	j.Status = Processing
	if _, err = tx.ExecContext(ctx, "UPDATE transcription_jobs SET status=?,updated_at=? WHERE id=?", j.Status, time.Now().Unix(), j.ID); err != nil {
		return Job{}, Call{}, err
	}
	if err = project(ctx, tx, j); err != nil {
		return Job{}, Call{}, err
	}
	c, err := scan(tx.QueryRowContext(ctx, "SELECT "+fields+" FROM calls WHERE id=?", j.CallID))
	if err != nil {
		return Job{}, Call{}, err
	}
	return j, c, tx.Commit()
}

func (s *Store) Plan(ctx context.Context, j Job, pieces []Segment, duration float64) error {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	var planned int
	if err = tx.QueryRowContext(ctx, "SELECT total_segments FROM transcription_jobs WHERE id=?", j.ID).Scan(&planned); err != nil {
		return err
	}
	if planned != 0 {
		return nil
	}
	now := time.Now().Unix()
	for _, p := range pieces {
		if _, err = tx.ExecContext(ctx, `INSERT INTO transcription_segments(job_id,segment_index,start_sample,end_sample,start_ms,end_ms,
			audio_ref,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'PENDING',?,?)`,
			j.ID, p.Index, p.StartSample, p.EndSample, p.StartMS, p.EndMS, p.AudioRef, now, now); err != nil {
			return err
		}
	}
	j.Total, j.Duration = len(pieces), duration
	if _, err = tx.ExecContext(ctx, "UPDATE transcription_jobs SET total_segments=?,duration=?,updated_at=? WHERE id=?", j.Total, duration, now, j.ID); err != nil {
		return err
	}
	if err = project(ctx, tx, j); err != nil {
		return err
	}
	return tx.Commit()
}

func (s *Store) NextSegment(ctx context.Context, id int64) (Segment, error) {
	return scanSegment(s.db.QueryRowContext(ctx, "SELECT "+segmentFields+" FROM transcription_segments WHERE job_id=? AND status='PENDING' ORDER BY segment_index LIMIT 1", id))
}

func (s *Store) BeginSegment(ctx context.Context, id int64) error {
	_, err := s.db.ExecContext(ctx, `UPDATE transcription_segments SET status='PROCESSING',attempts=attempts+1,
		cycle_attempts=cycle_attempts+1,updated_at=? WHERE id=? AND status='PENDING'`, time.Now().Unix(), id)
	return err
}

func (s *Store) SaveSegment(ctx context.Context, id int64, status, text string, timestamps json.RawMessage, detail string, retryAt int64) error {
	_, err := s.db.ExecContext(ctx, `UPDATE transcription_segments SET status=?,transcript=?,model_timestamps=?,
		error=?,retry_at=?,updated_at=? WHERE id=? AND status IN ('PROCESSING','PENDING')`,
		status, text, string(timestamps), detail, retryAt, time.Now().Unix(), id)
	return err
}

func (s *Store) FailPending(ctx context.Context, jobID int64, detail string) error {
	_, err := s.db.ExecContext(ctx, "UPDATE transcription_segments SET status='FAILED',error=?,updated_at=? WHERE job_id=? AND status='PENDING'",
		detail, time.Now().Unix(), jobID)
	return err
}

func (s *Store) FinishJob(ctx context.Context, j Job, status, detail string) error {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	pieces, err := segments(ctx, tx, j.ID)
	if err != nil {
		return err
	}
	r := summarize(j, pieces)
	if status == "" {
		if j.Total > 0 && r.Progress.Completed == j.Total {
			status = Completed
		} else {
			status = Failed
			detail = "One or more required segments are incomplete."
			for _, p := range pieces {
				if p.Status == Failed && p.Error != "" {
					detail = fmt.Sprintf("Segment %d: %s", p.Index+1, p.Error)
					break
				}
			}
		}
	}
	j.Status, j.Error, j.Transcript = status, detail, r.Transcript
	if _, err = tx.ExecContext(ctx, "UPDATE transcription_jobs SET status=?,error=?,transcript=?,updated_at=? WHERE id=? AND status='PROCESSING'",
		j.Status, j.Error, j.Transcript, time.Now().Unix(), j.ID); err != nil {
		return err
	}
	if err = project(ctx, tx, j); err != nil {
		return err
	}
	return tx.Commit()
}

func (s *Store) RetryJob(ctx context.Context, callID string, id int64, index *int, defaults JobOptions) (Job, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return Job{}, err
	}
	defer tx.Rollback()
	j, err := findJob(ctx, tx, callID, id)
	if err != nil {
		return Job{}, err
	}
	if j.Status != Failed && j.Status != NotConfigured {
		return Job{}, ErrNotRetryable
	}
	if j.Legacy {
		if index != nil {
			return Job{}, ErrNotRetryable
		}
		j, err = queue(ctx, tx, callID, defaults, "")
		if err != nil {
			return Job{}, err
		}
		return j, tx.Commit()
	}
	if err = activeJob(ctx, tx, callID); err != nil {
		return Job{}, err
	}
	now := time.Now().Unix()
	if j.Total > 0 || index != nil {
		query := `UPDATE transcription_segments SET status='PENDING',error='',cycle_attempts=0,retry_at=0,updated_at=?
			WHERE job_id=? AND status='FAILED'`
		args := []any{now, j.ID}
		if index != nil {
			query += " AND segment_index=?"
			args = append(args, *index)
		}
		result, err := tx.ExecContext(ctx, query, args...)
		if err != nil {
			return Job{}, err
		}
		count, err := result.RowsAffected()
		if err != nil {
			return Job{}, err
		}
		if count == 0 && (index != nil || j.Status != NotConfigured) {
			return Job{}, ErrNotRetryable
		}
	}
	if j.Model == "" {
		j.Model = defaults.Model
	}
	j.Status, j.Error = Pending, ""
	if _, err = tx.ExecContext(ctx, "UPDATE transcription_jobs SET status=?,error='',model=?,updated_at=? WHERE id=?", j.Status, j.Model, now, j.ID); err != nil {
		return Job{}, err
	}
	if err = project(ctx, tx, j); err != nil {
		return Job{}, err
	}
	return j, tx.Commit()
}
