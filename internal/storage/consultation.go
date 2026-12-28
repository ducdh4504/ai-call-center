package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"time"
)

const schemaV5 = `
CREATE TABLE aau_tool_calls (
 id INTEGER PRIMARY KEY, call_id TEXT NOT NULL REFERENCES agent_calls(id) ON DELETE CASCADE,
 turn INTEGER NOT NULL, name TEXT NOT NULL, argument_fields TEXT NOT NULL,
 started_ms INTEGER NOT NULL, elapsed_ms REAL, status TEXT NOT NULL, code TEXT NOT NULL DEFAULT ''
);
CREATE INDEX aau_tool_calls_turn ON aau_tool_calls(call_id,turn,id);
CREATE TABLE consultation_feedback (
 call_id TEXT NOT NULL REFERENCES agent_calls(id) ON DELETE CASCADE,
 turn INTEGER NOT NULL, useful INTEGER NOT NULL CHECK(useful IN (0,1)),
 reason TEXT NOT NULL, comment TEXT NOT NULL, updated_ms INTEGER NOT NULL,
 PRIMARY KEY(call_id,turn)
);
PRAGMA user_version=5;
`

const schemaV7 = `
ALTER TABLE aau_tool_calls ADD COLUMN lookup_json TEXT NOT NULL DEFAULT '';
PRAGMA user_version=7;
`

type ToolCall struct {
	ID      int64           `json:"id"`
	Turn    int             `json:"turn"`
	Name    string          `json:"name"`
	Fields  string          `json:"argument_fields"`
	Started int64           `json:"started_ms"`
	Elapsed *float64        `json:"elapsed_ms,omitempty"`
	Status  string          `json:"status"`
	Code    string          `json:"code,omitempty"`
	Lookup  json.RawMessage `json:"lookup,omitempty"`
}

func (s *Store) ReserveToolCall(ctx context.Context, id string, turn int, name, fields string, max int, deadline time.Duration) (int64, time.Time, error) {
	now := time.Now()
	var row int64
	var first int64
	err := s.db.QueryRowContext(ctx, `INSERT INTO aau_tool_calls(call_id,turn,name,argument_fields,started_ms,status)
 SELECT ?,?,?,?,?,'processing'
 WHERE EXISTS(SELECT 1 FROM agent_calls WHERE id=? AND status='ACTIVE')
 AND EXISTS(SELECT 1 FROM agent_turns WHERE call_id=? AND turn=? AND customer<>'')
 AND (SELECT COUNT(*) FROM aau_tool_calls WHERE call_id=? AND turn=?)<?
 AND COALESCE((SELECT MIN(started_ms) FROM aau_tool_calls WHERE call_id=? AND turn=?),?)>?
 RETURNING id`, id, turn, name, fields, now.UnixMilli(), id, id, turn, id, turn, max, id, turn, now.UnixMilli(), now.Add(-deadline).UnixMilli()).Scan(&row)
	if err != nil {
		return 0, time.Time{}, err
	}
	err = s.db.QueryRowContext(ctx, "SELECT MIN(started_ms) FROM aau_tool_calls WHERE call_id=? AND turn=?", id, turn).Scan(&first)
	return row, time.UnixMilli(first).Add(deadline), err
}

func (s *Store) FinishToolCall(ctx context.Context, row int64, elapsed float64, code string, lookup []byte) error {
	status := "completed"
	if code != "" {
		status = "failed"
	}
	_, err := s.db.ExecContext(ctx, "UPDATE aau_tool_calls SET elapsed_ms=?,status=?,code=?,lookup_json=? WHERE id=?",
		elapsed, status, code, string(lookup), row)
	return err
}

func (s *Store) ToolCalls(ctx context.Context, id string) ([]ToolCall, error) {
	rows, err := s.db.QueryContext(ctx, "SELECT id,turn,name,argument_fields,started_ms,elapsed_ms,status,code,lookup_json FROM aau_tool_calls WHERE call_id=? ORDER BY turn,id LIMIT 200", id)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []ToolCall{}
	for rows.Next() {
		var t ToolCall
		var lookup string
		if err := rows.Scan(&t.ID, &t.Turn, &t.Name, &t.Fields, &t.Started, &t.Elapsed, &t.Status, &t.Code, &lookup); err != nil {
			return nil, err
		}
		if json.Valid([]byte(lookup)) {
			t.Lookup = json.RawMessage(lookup)
		}
		out = append(out, t)
	}
	return out, rows.Err()
}

type Feedback struct {
	Turn    int    `json:"turn"`
	Useful  bool   `json:"useful"`
	Reason  string `json:"reason"`
	Comment string `json:"comment"`
	Updated int64  `json:"updated_ms"`
}

func (s *Store) SaveFeedback(ctx context.Context, id string, f Feedback) (Feedback, error) {
	f.Updated = time.Now().UnixMilli()
	res, err := s.db.ExecContext(ctx, `INSERT INTO consultation_feedback(call_id,turn,useful,reason,comment,updated_ms)
 SELECT ?,?,?,?,?,? WHERE ?=0 OR EXISTS(SELECT 1 FROM agent_turns WHERE call_id=? AND turn=?)
 ON CONFLICT(call_id,turn) DO UPDATE SET useful=excluded.useful,reason=excluded.reason,comment=excluded.comment,updated_ms=excluded.updated_ms`,
		id, f.Turn, f.Useful, f.Reason, f.Comment, f.Updated, f.Turn, id, f.Turn)
	if err != nil {
		return f, err
	}
	n, err := res.RowsAffected()
	if n == 0 && err == nil {
		err = sql.ErrNoRows
	}
	return f, err
}

func (s *Store) Feedback(ctx context.Context, id string) ([]Feedback, error) {
	rows, err := s.db.QueryContext(ctx, "SELECT turn,useful,reason,comment,updated_ms FROM consultation_feedback WHERE call_id=? ORDER BY turn LIMIT 200", id)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []Feedback{}
	for rows.Next() {
		var f Feedback
		if err := rows.Scan(&f.Turn, &f.Useful, &f.Reason, &f.Comment, &f.Updated); err != nil {
			return nil, err
		}
		out = append(out, f)
	}
	return out, rows.Err()
}
