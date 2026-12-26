package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"strings"
)

type JobOptions struct {
	Model, Language          string
	MaxSeconds, ChunkSeconds int
}

type Job struct {
	ID           int64   `json:"job_id"`
	CallID       string  `json:"recording_id"`
	Model        string  `json:"model"`
	Language     string  `json:"language,omitempty"`
	Status       string  `json:"status"`
	Error        string  `json:"error,omitempty"`
	Transcript   string  `json:"text"`
	Duration     float64 `json:"duration_seconds"`
	Total        int     `json:"-"`
	Legacy       bool    `json:"legacy"`
	Created      int64   `json:"created_at"`
	Updated      int64   `json:"updated_at"`
	MaxSeconds   int     `json:"-"`
	ChunkSeconds int     `json:"-"`
}

type Segment struct {
	CallID          string          `json:"recording_id"`
	Model           string          `json:"model"`
	ID              int64           `json:"segment_id"`
	JobID           int64           `json:"job_id"`
	Index           int             `json:"index"`
	StartSample     int64           `json:"start_sample"`
	EndSample       int64           `json:"end_sample"`
	StartMS         int64           `json:"start_ms"`
	EndMS           int64           `json:"end_ms"`
	AudioRef        string          `json:"-"`
	Status          string          `json:"status"`
	Text            string          `json:"text"`
	ModelTimestamps json.RawMessage `json:"model_timestamps,omitempty"`
	Error           string          `json:"error,omitempty"`
	Attempts        int             `json:"attempts"`
	Created         int64           `json:"created_at"`
	Updated         int64           `json:"updated_at"`
	CycleAttempts   int             `json:"-"`
	RetryAt         int64           `json:"-"`
}

type Progress struct {
	Total      int `json:"total"`
	Completed  int `json:"completed"`
	Failed     int `json:"failed"`
	Pending    int `json:"pending"`
	Processing int `json:"processing"`
	Percent    int `json:"percent"`
}

type Result struct {
	Job
	Progress   Progress  `json:"progress"`
	Segments   []Segment `json:"segments"`
	Incomplete bool      `json:"incomplete"`
}

const jobFields = "id,call_id,model,language,recording_limit,chunk_seconds,status,error,transcript,duration,total_segments,legacy,created_at,updated_at"
const segmentFields = "id,job_id,segment_index,start_sample,end_sample,start_ms,end_ms,audio_ref,status,transcript,model_timestamps,error,attempts,cycle_attempts,retry_at,created_at,updated_at"

func scanJob(row scanner) (Job, error) {
	var j Job
	err := row.Scan(&j.ID, &j.CallID, &j.Model, &j.Language, &j.MaxSeconds, &j.ChunkSeconds, &j.Status, &j.Error, &j.Transcript, &j.Duration, &j.Total, &j.Legacy, &j.Created, &j.Updated)
	return j, err
}

func scanSegment(row scanner) (Segment, error) {
	var p Segment
	var timestamps string
	err := row.Scan(&p.ID, &p.JobID, &p.Index, &p.StartSample, &p.EndSample, &p.StartMS, &p.EndMS, &p.AudioRef, &p.Status, &p.Text, &timestamps, &p.Error, &p.Attempts, &p.CycleAttempts, &p.RetryAt, &p.Created, &p.Updated)
	if timestamps != "" {
		p.ModelTimestamps = json.RawMessage(timestamps)
	}
	return p, err
}

func findJob(ctx context.Context, tx *sql.Tx, callID string, id int64) (Job, error) {
	if id == 0 {
		return scanJob(tx.QueryRowContext(ctx, "SELECT "+jobFields+" FROM transcription_jobs WHERE call_id=? ORDER BY id DESC LIMIT 1", callID))
	}
	return scanJob(tx.QueryRowContext(ctx, "SELECT "+jobFields+" FROM transcription_jobs WHERE call_id=? AND id=?", callID, id))
}

func (s *Store) Jobs(ctx context.Context, callID string) ([]Job, error) {
	rows, err := s.db.QueryContext(ctx, "SELECT id,call_id,model,language,recording_limit,chunk_seconds,status,error,'',duration,total_segments,legacy,created_at,updated_at FROM transcription_jobs WHERE call_id=? ORDER BY id DESC", callID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	list := []Job{}
	for rows.Next() {
		j, err := scanJob(rows)
		if err != nil {
			return nil, err
		}
		list = append(list, j)
	}
	return list, rows.Err()
}

func segments(ctx context.Context, tx *sql.Tx, id int64) ([]Segment, error) {
	rows, err := tx.QueryContext(ctx, "SELECT "+segmentFields+" FROM transcription_segments WHERE job_id=? ORDER BY segment_index", id)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	list := []Segment{}
	for rows.Next() {
		p, err := scanSegment(rows)
		if err != nil {
			return nil, err
		}
		list = append(list, p)
	}
	return list, rows.Err()
}

func summarize(j Job, pieces []Segment) Result {
	r := Result{Job: j, Segments: pieces, Incomplete: j.Status != Completed}
	r.Progress.Total = j.Total
	if j.Legacy {
		return r
	}
	var ordered []string
	for i := range pieces {
		piece := &pieces[i]
		piece.CallID, piece.Model = j.CallID, j.Model
		switch piece.Status {
		case Completed:
			r.Progress.Completed++
			if t := strings.TrimSpace(piece.Text); t != "" {
				ordered = append(ordered, t)
			}
		case Failed:
			r.Progress.Failed++
		case Pending:
			r.Progress.Pending++
		case Processing:
			r.Progress.Processing++
		}
	}
	if j.Total > 0 {
		r.Progress.Percent = 100 * r.Progress.Completed / j.Total
		r.Progress.Pending += max(0, j.Total-len(pieces))
	}
	r.Transcript = strings.Join(ordered, "\n")
	return r
}

func (s *Store) Result(ctx context.Context, callID string, id int64) (Result, error) {
	tx, err := s.db.BeginTx(ctx, &sql.TxOptions{ReadOnly: true})
	if err != nil {
		return Result{}, err
	}
	defer tx.Rollback()
	j, err := findJob(ctx, tx, callID, id)
	if err != nil {
		return Result{}, err
	}
	pieces, err := segments(ctx, tx, j.ID)
	if err != nil {
		return Result{}, err
	}
	return summarize(j, pieces), tx.Commit()
}
