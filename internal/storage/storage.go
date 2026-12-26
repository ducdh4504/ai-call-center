package storage

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"regexp"

	_ "modernc.org/sqlite"
)

const (
	Pending       = "PENDING"
	Processing    = "PROCESSING"
	Completed     = "COMPLETED"
	Failed        = "FAILED"
	NotConfigured = "NOT_CONFIGURED"
)

var idPattern = regexp.MustCompile("^[a-zA-Z0-9][a-zA-Z0-9.-]{0,79}$")

func ValidID(id string) bool { return idPattern.MatchString(id) }

type Call struct {
	ID         string  `json:"id"`
	Source     string  `json:"source"`
	Caller     string  `json:"caller,omitempty"`
	Callee     string  `json:"callee,omitempty"`
	Started    int64   `json:"started"`
	Answered   int64   `json:"answered,omitempty"`
	Ended      int64   `json:"ended,omitempty"`
	Duration   float64 `json:"duration_seconds"`
	Status     string  `json:"status"`
	Error      string  `json:"error,omitempty"`
	Transcript string  `json:"-"`
	Extension  string  `json:"-"`
}

type Store struct{ db *sql.DB }

const fields = "id,source,caller,callee,started,answered,ended,duration,status,error,transcript,extension"

func Open(path string) (*Store, error) {
	db, err := sql.Open("sqlite", path)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	_, err = db.Exec(`
        PRAGMA busy_timeout = 5000;
        PRAGMA journal_mode = WAL;
        CREATE TABLE IF NOT EXISTS calls (
            id TEXT PRIMARY KEY, source TEXT NOT NULL, caller TEXT NOT NULL, callee TEXT NOT NULL,
            started INTEGER NOT NULL, answered INTEGER NOT NULL, ended INTEGER NOT NULL,
            duration REAL NOT NULL DEFAULT 0, status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
            transcript TEXT NOT NULL DEFAULT '', extension TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS calls_status_started ON calls(status, started, id);
        UPDATE calls SET status = 'PENDING' WHERE status = 'PROCESSING';
    `)
	if err != nil {
		db.Close()
		return nil, err
	}
	return &Store{db}, nil
}

func (s *Store) Close() error                   { return s.db.Close() }
func (s *Store) Ping(ctx context.Context) error { return s.db.PingContext(ctx) }

func (s *Store) Insert(ctx context.Context, c Call) error {
	_, err := s.db.ExecContext(ctx, `INSERT INTO calls
        (id,source,caller,callee,started,answered,ended,duration,status,extension)
        VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING`,
		c.ID, c.Source, c.Caller, c.Callee, c.Started, c.Answered, c.Ended, c.Duration, Pending, c.Extension)
	return err
}

type scanner interface{ Scan(...any) error }

func scan(r scanner) (Call, error) {
	var c Call
	err := r.Scan(&c.ID, &c.Source, &c.Caller, &c.Callee, &c.Started, &c.Answered, &c.Ended,
		&c.Duration, &c.Status, &c.Error, &c.Transcript, &c.Extension)
	return c, err
}

func (s *Store) Get(ctx context.Context, id string) (Call, error) {
	return scan(s.db.QueryRowContext(ctx, "SELECT "+fields+" FROM calls WHERE id=?", id))
}

func (s *Store) List(ctx context.Context, limit, offset int) ([]Call, error) {
	rows, err := s.db.QueryContext(ctx, "SELECT "+fields+" FROM calls ORDER BY started DESC,id DESC LIMIT ? OFFSET ?", limit, offset)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	calls := []Call{}
	for rows.Next() {
		c, err := scan(rows)
		if err != nil {
			return nil, err
		}
		calls = append(calls, c)
	}
	return calls, rows.Err()
}

func (s *Store) Claim(ctx context.Context) (Call, error) {
	return scan(s.db.QueryRowContext(ctx, `UPDATE calls SET status='PROCESSING',error=''
        WHERE id=(SELECT id FROM calls WHERE status='PENDING' ORDER BY started,id LIMIT 1)
        RETURNING `+fields))
}

func (s *Store) Finish(ctx context.Context, id, status, result, detail string, duration float64) error {
	_, err := s.db.ExecContext(ctx, `UPDATE calls SET status=?,transcript=?,error=?,
        duration=CASE WHEN ?>0 THEN ? ELSE duration END WHERE id=? AND status='PROCESSING'`,
		status, result, detail, duration, duration, id)
	return err
}

var ErrNotRetryable = errors.New("only failed or unconfigured jobs can be retried")

func (s *Store) Retry(ctx context.Context, id string) error {
	result, err := s.db.ExecContext(ctx, `UPDATE calls SET status='PENDING',error=''
        WHERE id=? AND status IN ('FAILED','NOT_CONFIGURED')`, id)
	if err != nil {
		return err
	}
	count, err := result.RowsAffected()
	if err != nil {
		return fmt.Errorf("reading retry result: %w", err)
	}
	if count == 1 {
		return nil
	}
	if _, err = s.Get(ctx, id); err != nil {
		return err
	}
	return ErrNotRetryable
}
