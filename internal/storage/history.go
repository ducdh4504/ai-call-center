package storage

import (
	"context"
	"fmt"
	"strings"

	"ai-call-center/internal/telephony"
)

type HistoryFilter struct {
	Page, Size                                 int
	Type, Status, Caller, Callee, Model, Query string
	From, Before                               int64
}

type Page[T any] struct {
	Items []T `json:"items"`
	Page  int `json:"page"`
	Size  int `json:"page_size"`
	Total int `json:"total"`
	Pages int `json:"total_pages"`
	First int `json:"first"`
	Last  int `json:"last"`
}

func pageQuery[T any](ctx context.Context, s *Store, f HistoryFilter, from, fields, order string, args []any, read func(scanner) (T, error)) (Page[T], error) {
	page := Page[T]{Items: []T{}, Size: f.Size, Page: f.Page}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return page, err
	}
	defer tx.Rollback()
	if err = tx.QueryRowContext(ctx, "SELECT count(*) "+from, args...).Scan(&page.Total); err != nil {
		return page, err
	}
	page.Pages = (page.Total + page.Size - 1) / page.Size
	page.Page = min(max(1, page.Pages), page.Page)
	offset := (page.Page - 1) * page.Size
	rows, err := tx.QueryContext(ctx, "SELECT "+fields+" "+from+" ORDER BY "+order+" LIMIT ? OFFSET ?", append(args, page.Size, offset)...)
	if err != nil {
		return page, err
	}
	defer rows.Close()
	for rows.Next() {
		item, err := read(rows)
		if err != nil {
			return page, err
		}
		page.Items = append(page.Items, item)
	}
	if err = rows.Err(); err != nil {
		return page, err
	}
	rows.Close()
	if len(page.Items) > 0 {
		page.First, page.Last = offset+1, offset+len(page.Items)
	}
	return page, tx.Commit()
}

func conditions(f HistoryFilter, alias, stamp, callee string, agent bool) (string, []any) {
	var args []any
	var parts []string
	add := func(column, op string, value any) { parts = append(parts, column+op+"?"); args = append(args, value) }
	switch f.Type {
	case "human":
		if agent {
			parts = append(parts, "0")
		} else {
			parts = append(parts, "c.source='sip'")
			add("c.caller", " GLOB ", telephony.HumanExtensionGlob)
			add("c.callee", " GLOB ", telephony.HumanExtensionGlob)
		}
	case "ai":
		add(alias+".caller", " GLOB ", telephony.HumanExtensionGlob)
		add(callee, "=", "7000")
	case "upload":
		if agent {
			parts = append(parts, "0")
		} else {
			parts = append(parts, "c.source='upload'")
		}
	case "demo":
		parts = append(parts, alias+".caller IN ('9101','9102')")
	}
	if f.Status != "" {
		add("c.status", "=", f.Status)
	}
	if f.Caller != "" {
		add(alias+".caller", "=", f.Caller)
	}
	if f.Callee != "" {
		add(callee, "=", f.Callee)
	}
	if f.Query != "" {
		// Query is an ASCII identifier or extension; instr treats it literally.
		parts = append(parts, "(instr(lower("+alias+".id),lower(?))>0 OR "+alias+".caller=? OR "+callee+"=?)")
		args = append(args, f.Query, f.Query, f.Query)
	}
	if f.Model != "" {
		model := fmt.Sprintf("EXISTS(SELECT 1 FROM transcription_jobs j WHERE j.call_id=%s.id AND j.model=?)", alias)
		args = append(args, f.Model)
		if agent {
			model = "(" + model + " OR EXISTS(SELECT 1 FROM agent_turns t WHERE t.call_id=a.id AND t.stt_model=?))"
			args = append(args, f.Model)
		}
		parts = append(parts, model)
	}
	scale := int64(1)
	if agent {
		scale = 1000
	}
	if f.From > 0 {
		add(stamp, ">=", f.From*scale)
	}
	if f.Before > 0 {
		add(stamp, "<", f.Before*scale)
	}
	if len(parts) == 0 {
		return "", args
	}
	return " WHERE " + strings.Join(parts, " AND "), args
}

func (s *Store) CallPage(ctx context.Context, f HistoryFilter) (Page[Call], error) {
	where, args := conditions(f, "c", "c.started", "c.callee", false)
	return pageQuery(ctx, s, f, "FROM calls c"+where, fields, "c.started DESC,c.id DESC", args, scan)
}

func (s *Store) AgentPage(ctx context.Context, f HistoryFilter) (Page[AgentCall], error) {
	where, args := conditions(f, "a", "a.started_ms", "'7000'", true)
	return pageQuery(ctx, s, f, "FROM agent_calls a LEFT JOIN calls c ON c.id=a.id"+where, agentFields, "a.started_ms DESC,a.id DESC", args, scanAgent)
}

func (s *Store) EventPage(ctx context.Context, id, stage string, f HistoryFilter) (Page[AgentEvent], error) {
	from := "FROM agent_events WHERE call_id=?"
	args := []any{id}
	if stage != "" {
		from += " AND stage=?"
		args = append(args, stage)
	}
	return pageQuery(ctx, s, f, from, "event_id,call_id,turn,stage,status,at_ms,elapsed_ms,code,error,metrics", "at_ms DESC,seq DESC", args, scanAgentEvent)
}
