package storage

import (
	"context"
	"database/sql"
	"encoding/json"
)

const schemaV3 = `
CREATE TABLE agent_calls (
	id TEXT PRIMARY KEY, caller TEXT NOT NULL,
	started_ms INTEGER NOT NULL, ended_ms INTEGER NOT NULL DEFAULT 0,
	status TEXT NOT NULL, recording_ready INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX agent_calls_started ON agent_calls(started_ms DESC, id DESC);
CREATE TABLE agent_turns (
	call_id TEXT NOT NULL REFERENCES agent_calls(id) ON DELETE CASCADE,
	turn INTEGER NOT NULL, customer TEXT NOT NULL DEFAULT '', assistant TEXT NOT NULL DEFAULT '',
	customer_at_ms INTEGER NOT NULL DEFAULT 0, assistant_at_ms INTEGER NOT NULL DEFAULT 0,
	stt_model TEXT NOT NULL DEFAULT '', llm_model TEXT NOT NULL DEFAULT '', tts_model TEXT NOT NULL DEFAULT '',
	PRIMARY KEY(call_id,turn)
);
CREATE TABLE agent_events (
	seq INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
	call_id TEXT NOT NULL REFERENCES agent_calls(id) ON DELETE CASCADE,
	turn INTEGER NOT NULL, stage TEXT NOT NULL, status TEXT NOT NULL, at_ms INTEGER NOT NULL,
	elapsed_ms REAL, code TEXT NOT NULL, error TEXT NOT NULL, metrics TEXT NOT NULL
);
CREATE INDEX agent_events_call ON agent_events(call_id,at_ms,seq);
PRAGMA user_version=3;
`

type AgentCall struct {
	ID             string  `json:"id"`
	Caller         string  `json:"caller"`
	Callee         string  `json:"callee"`
	Started        int64   `json:"started_ms"`
	Ended          int64   `json:"ended_ms,omitempty"`
	Status         string  `json:"status"`
	RecordingReady bool    `json:"recording_ready"`
	Duration       float64 `json:"duration_seconds"`
}

type AgentTurn struct {
	Index       int    `json:"turn"`
	Customer    string `json:"customer,omitempty"`
	Assistant   string `json:"assistant,omitempty"`
	CustomerAt  int64  `json:"customer_at_ms,omitempty"`
	AssistantAt int64  `json:"assistant_at_ms,omitempty"`
	STT         string `json:"stt_model,omitempty"`
	LLM         string `json:"llm_model,omitempty"`
	TTS         string `json:"tts_model,omitempty"`
}

type AgentEvent struct {
	ID      string          `json:"event_id"`
	CallID  string          `json:"call_id"`
	Caller  string          `json:"caller,omitempty"`
	Turn    int             `json:"turn"`
	Stage   string          `json:"stage"`
	Status  string          `json:"status"`
	At      int64           `json:"at_ms"`
	Elapsed *float64        `json:"elapsed_ms,omitempty"`
	Code    string          `json:"code,omitempty"`
	Error   string          `json:"error,omitempty"`
	Metrics json.RawMessage `json:"metrics"`
}

func (s *Store) insertAgentRecording(ctx context.Context, c Call) error {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if err = insertCall(ctx, tx, c); err != nil {
		return err
	}
	_, err = tx.ExecContext(ctx, `INSERT INTO agent_calls(id,caller,started_ms,ended_ms,status,recording_ready)
		VALUES(?,?,?,?,'ENDED',1) ON CONFLICT(id) DO UPDATE SET started_ms=excluded.started_ms,
		ended_ms=excluded.ended_ms, status=CASE WHEN agent_calls.status='DISCONNECTED' THEN agent_calls.status ELSE 'ENDED' END,
		recording_ready=1`, c.ID, c.Caller, c.Started*1000, c.Ended*1000)
	if err != nil {
		return err
	}
	return tx.Commit()
}

func (s *Store) AddAgentEvent(ctx context.Context, e AgentEvent, turn AgentTurn) error {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if _, err = tx.ExecContext(ctx, `INSERT INTO agent_calls(id,caller,started_ms,status) VALUES(?,?,?,'ACTIVE') ON CONFLICT(id) DO NOTHING`,
		e.CallID, e.Caller, e.At); err != nil {
		return err
	}
	result, err := tx.ExecContext(ctx, `INSERT INTO agent_events(event_id,call_id,turn,stage,status,at_ms,elapsed_ms,code,error,metrics)
		SELECT ?,?,?,?,?,?,?,?,?,? WHERE (SELECT COUNT(*) FROM agent_events WHERE call_id=?) < 5000
		ON CONFLICT(event_id) DO NOTHING`, e.ID, e.CallID, e.Turn, e.Stage, e.Status, e.At, e.Elapsed, e.Code, e.Error, string(e.Metrics), e.CallID)
	if err != nil {
		return err
	}
	n, err := result.RowsAffected()
	if err != nil {
		return err
	}
	if n == 0 {
		return tx.Commit()
	}
	if e.Stage == "session" && (e.Status == "ended" || e.Status == "disconnected") {
		state := "ENDED"
		if e.Status == "disconnected" {
			state = "DISCONNECTED"
		}
		if _, err = tx.ExecContext(ctx, "UPDATE agent_calls SET ended_ms=?,status=? WHERE id=? AND recording_ready=0", e.At, state, e.CallID); err != nil {
			return err
		}
	}
	if turn.Customer != "" || turn.Assistant != "" || turn.LLM != "" || turn.TTS != "" {
		_, err = tx.ExecContext(ctx, `INSERT INTO agent_turns(call_id,turn,customer,assistant,customer_at_ms,assistant_at_ms,stt_model,llm_model,tts_model)
			VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(call_id,turn) DO UPDATE SET
			customer=COALESCE(NULLIF(excluded.customer,''),agent_turns.customer),
			assistant=COALESCE(NULLIF(excluded.assistant,''),agent_turns.assistant),
			customer_at_ms=COALESCE(NULLIF(excluded.customer_at_ms,0),agent_turns.customer_at_ms),
			assistant_at_ms=COALESCE(NULLIF(excluded.assistant_at_ms,0),agent_turns.assistant_at_ms),
			stt_model=COALESCE(NULLIF(excluded.stt_model,''),agent_turns.stt_model),
			llm_model=COALESCE(NULLIF(excluded.llm_model,''),agent_turns.llm_model),
			tts_model=COALESCE(NULLIF(excluded.tts_model,''),agent_turns.tts_model)`,
			e.CallID, e.Turn, turn.Customer, turn.Assistant, turn.CustomerAt, turn.AssistantAt, turn.STT, turn.LLM, turn.TTS)
		if err != nil {
			return err
		}
	}
	return tx.Commit()
}

const agentFields = `a.id,a.caller,a.started_ms,a.ended_ms,a.status,a.recording_ready,
	COALESCE(c.duration,MAX(0,a.ended_ms-a.started_ms)/1000.0)`

func scanAgent(r scanner) (AgentCall, error) {
	var c AgentCall
	c.Callee = "7000"
	err := r.Scan(&c.ID, &c.Caller, &c.Started, &c.Ended, &c.Status, &c.RecordingReady, &c.Duration)
	return c, err
}

func (s *Store) AgentCalls(ctx context.Context) ([]AgentCall, error) {
	rows, err := s.db.QueryContext(ctx, "SELECT "+agentFields+" FROM agent_calls a LEFT JOIN calls c ON c.id=a.id ORDER BY a.started_ms DESC,a.id DESC LIMIT 50")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	calls := []AgentCall{}
	for rows.Next() {
		call, err := scanAgent(rows)
		if err != nil {
			return nil, err
		}
		calls = append(calls, call)
	}
	return calls, rows.Err()
}

func (s *Store) AgentCall(ctx context.Context, id string) (AgentCall, error) {
	return scanAgent(s.db.QueryRowContext(ctx, "SELECT "+agentFields+" FROM agent_calls a LEFT JOIN calls c ON c.id=a.id WHERE a.id=?", id))
}

func (s *Store) AgentTurns(ctx context.Context, id string) ([]AgentTurn, error) {
	rows, err := s.db.QueryContext(ctx, `SELECT turn,customer,assistant,customer_at_ms,assistant_at_ms,stt_model,llm_model,tts_model
		FROM agent_turns WHERE call_id=? ORDER BY turn`, id)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	turns := []AgentTurn{}
	for rows.Next() {
		var t AgentTurn
		if err = rows.Scan(&t.Index, &t.Customer, &t.Assistant, &t.CustomerAt, &t.AssistantAt, &t.STT, &t.LLM, &t.TTS); err != nil {
			return nil, err
		}
		turns = append(turns, t)
	}
	return turns, rows.Err()
}

func (s *Store) AgentEvents(ctx context.Context, id string, after int64) ([]AgentEvent, error) {
	rows, err := s.db.QueryContext(ctx, `SELECT event_id,call_id,turn,stage,status,at_ms,elapsed_ms,code,error,metrics
		FROM agent_events WHERE call_id=? AND seq>? ORDER BY at_ms,seq LIMIT 5000`, id, after)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	result := []AgentEvent{}
	for rows.Next() {
		e, err := scanAgentEvent(rows)
		if err != nil {
			return nil, err
		}
		result = append(result, e)
	}
	return result, rows.Err()
}

func scanAgentEvent(row scanner) (AgentEvent, error) {
	var e AgentEvent
	var metrics string
	var elapsed sql.NullFloat64
	err := row.Scan(&e.ID, &e.CallID, &e.Turn, &e.Stage, &e.Status, &e.At, &elapsed, &e.Code, &e.Error, &metrics)
	if elapsed.Valid {
		e.Elapsed = &elapsed.Float64
	}
	e.Metrics = json.RawMessage(metrics)
	if e.Stage == "mcp_answer" || e.Stage == "mcp_fallback" {
		// Pre-stabilization events asserted verification after receiving any content.
		// Retain the stored event, but do not expose that legacy claim as verification.
		var fields map[string]json.RawMessage
		if json.Unmarshal(e.Metrics, &fields) == nil && fields["verified"] != nil {
			delete(fields, "verified")
			e.Metrics, _ = json.Marshal(fields)
		}
	}
	return e, err
}
