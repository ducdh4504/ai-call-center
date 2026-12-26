package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"time"
)

const schemaV4 = `
CREATE INDEX calls_started ON calls(started DESC,id DESC);
CREATE INDEX jobs_model_call ON transcription_jobs(model,call_id);
CREATE TABLE demo_runs(
	id TEXT PRIMARY KEY, request_key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, scenario TEXT NOT NULL,
	messages TEXT NOT NULL, status TEXT NOT NULL, stage TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
	call_id TEXT NOT NULL DEFAULT '', current_turn INTEGER NOT NULL DEFAULT 0, evidence TEXT NOT NULL DEFAULT '{}',
	started_ms INTEGER NOT NULL, ended_ms INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX demo_one_active ON demo_runs((1)) WHERE ended_ms=0;
CREATE INDEX demo_started ON demo_runs(started_ms DESC,id DESC);
CREATE TABLE provider_tests(
	id INTEGER PRIMARY KEY, role TEXT NOT NULL, model TEXT NOT NULL, started_ms INTEGER NOT NULL,
	elapsed_ms REAL NOT NULL, http_status INTEGER NOT NULL, status TEXT NOT NULL,
	error TEXT NOT NULL, output TEXT NOT NULL, audio BLOB, media_type TEXT NOT NULL
);
CREATE INDEX provider_status_latest ON provider_tests(role,model,id DESC);
PRAGMA user_version=4;
`

type DemoRun struct {
	ID       string          `json:"id"`
	Key      string          `json:"-"`
	Kind     string          `json:"kind"`
	Scenario string          `json:"scenario"`
	Messages []string        `json:"messages"`
	Status   string          `json:"status"`
	Stage    string          `json:"stage"`
	Error    string          `json:"error,omitempty"`
	CallID   string          `json:"call_id,omitempty"`
	Turn     int             `json:"turn"`
	Evidence json.RawMessage `json:"evidence"`
	Started  int64           `json:"started_ms"`
	Ended    int64           `json:"ended_ms,omitempty"`
}

const demoFields = "id,request_key,kind,scenario,messages,status,stage,error,call_id,current_turn,evidence,started_ms,ended_ms"

func scanDemo(row scanner) (DemoRun, error) {
	var d DemoRun
	var messages, evidence string
	err := row.Scan(&d.ID, &d.Key, &d.Kind, &d.Scenario, &messages, &d.Status, &d.Stage, &d.Error, &d.CallID, &d.Turn, &evidence, &d.Started, &d.Ended)
	if err == nil {
		err = json.Unmarshal([]byte(messages), &d.Messages)
	}
	d.Evidence = json.RawMessage(evidence)
	return d, err
}

var ErrDemoActive = errors.New("another demo run is active")
var ErrDemoKey = errors.New("request key already used for different input")

func (s *Store) CreateDemo(ctx context.Context, d DemoRun) (DemoRun, bool, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return d, false, err
	}
	defer tx.Rollback()
	prior, err := scanDemo(tx.QueryRowContext(ctx, "SELECT "+demoFields+" FROM demo_runs WHERE request_key=?", d.Key))
	if err == nil {
		past, _ := json.Marshal(prior.Messages)
		now, _ := json.Marshal(d.Messages)
		if prior.Kind != d.Kind || prior.Scenario != d.Scenario || string(past) != string(now) {
			return d, false, ErrDemoKey
		}
		return prior, false, nil
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return d, false, err
	}
	var active bool
	if err = tx.QueryRowContext(ctx, "SELECT EXISTS(SELECT 1 FROM demo_runs WHERE ended_ms=0)").Scan(&active); err != nil {
		return d, false, err
	}
	if active {
		return d, false, ErrDemoActive
	}
	input, _ := json.Marshal(d.Messages)
	d.Started = time.Now().UnixMilli()
	d.Status, d.Stage, d.Evidence = "RUNNING", "preparing", json.RawMessage("{}")
	_, err = tx.ExecContext(ctx, `INSERT INTO demo_runs(id,request_key,kind,scenario,messages,status,stage,started_ms) VALUES(?,?,?,?,?,?,?,?)`,
		d.ID, d.Key, d.Kind, d.Scenario, string(input), d.Status, d.Stage, d.Started)
	if err != nil {
		return d, false, err
	}
	return d, true, tx.Commit()
}
func (s *Store) Demo(ctx context.Context, id string) (DemoRun, error) {
	return scanDemo(s.db.QueryRowContext(ctx, "SELECT "+demoFields+" FROM demo_runs WHERE id=?", id))
}

func (s *Store) DemoRTPTimings(ctx context.Context, callID string) ([]*float64, error) {
	var evidence string
	err := s.db.QueryRowContext(ctx, "SELECT evidence FROM demo_runs WHERE call_id=? LIMIT 1", callID).Scan(&evidence)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var timing struct {
		Receive []*float64 `json:"caller_tx_end_to_rtp_receive_ms"`
	}
	err = json.Unmarshal([]byte(evidence), &timing)
	return timing.Receive, err
}
func (s *Store) Demos(ctx context.Context, f HistoryFilter) (Page[DemoRun], error) {
	return pageQuery(ctx, s, f, "FROM demo_runs", demoFields, "started_ms DESC,id DESC", nil, scanDemo)
}
func (s *Store) UpdateDemo(ctx context.Context, d DemoRun) error {
	_, err := s.db.ExecContext(ctx, `UPDATE demo_runs SET status=?,stage=?,error=?,call_id=?,current_turn=?,evidence=?,ended_ms=?
		WHERE id=? AND ended_ms=0`, d.Status, d.Stage, d.Error, d.CallID, d.Turn, string(d.Evidence), d.Ended, d.ID)
	return err
}
func (s *Store) PlaybackState(ctx context.Context, id string, turn int) (string, string, error) {
	var status, detail string
	err := s.db.QueryRowContext(ctx, `SELECT status,error FROM agent_events WHERE call_id=? AND turn=? AND
		((stage='playback' AND status IN ('completed','failed','interrupted')) OR
		(stage IN ('stt','llm','tts','conversion') AND status IN ('failed','empty')) OR
		(stage='vad' AND status='rejected' AND code='duration_limit'))
		ORDER BY (status='completed'),seq DESC LIMIT 1`, id, turn).Scan(&status, &detail)
	if errors.Is(err, sql.ErrNoRows) {
		return "", "", nil
	}
	return status, detail, err
}
