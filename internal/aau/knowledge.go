package aau

import "unicode/utf8"

const courseKnowledgeTool = "aau_query_course_knowledge"

// Project the standard response without upgrading a block's provenance to the
// enclosing record's status. AVA checks scope and aspect before using any fact.
func projectCourseKnowledge(value any) (any, error) {
	if blocks, ok := value.([]any); ok && len(blocks) == 1 {
		value = blocks[0]
	}
	record, ok := value.(map[string]any)
	if !ok {
		return nil, protocolError
	}
	if failedResult(record) {
		return nil, toolResultError(courseKnowledgeTool, record)
	}
	safe := pickFields(record, "status", "ok", "success", "verified", "message", "reason", "detail",
		"candidates", "matches", "alternatives", "programs", "courses", "results",
		"course", "course_name", "course_code", "group_code", "level_name", "aspect", "spoken_content",
		"aspects_requested", "curation_status", "pathway_status")
	for field, keys := range map[string][]string{
		"canonical":      {"name", "code", "canonical_name_vi", "academy", "levels"},
		"crm_anchor":     {"group_code", "group_name", "academy"},
		"attribution":    {"verified", "timestamp", "source"},
		"quotable_facts": {"curation_level", "duration_hint", "duration_hint_estimated"},
		"certificate":    {"status", "course", "issuer", "is_template", "curation_level"},
		"delivery_modes": {"study_modes", "has_online", "has_hybrid"},
	} {
		if row, ok := record[field].(map[string]any); ok {
			safe[field] = pickFields(row, keys...)
		}
	}
	var paths []any
	for _, path := range boundedRows(record["goal_pathways"], 6) {
		projected := pickFields(path, "goal", "total_sessions", "total_sessions_estimated")
		var stages []any
		for _, stage := range boundedRows(path["stages"], 24) {
			stages = append(stages, pickFields(stage, "step", "code", "name", "mode", "courses", "sessions",
				"sessions_basis", "crm_match"))
		}
		projected["stages"] = stages
		paths = append(paths, projected)
	}
	if boundedTree(paths, 7, 350) {
		safe["goal_pathways"] = paths
	}
	if original, ok := record["certificate"].(map[string]any); ok {
		if leaf, ok := original["certificate_leaf"].(map[string]any); ok {
			safe["certificate"].(map[string]any)["certificate_leaf"] = pickFields(leaf, "title", "text")
		}
	}
	if program, ok := record["full_program"].(map[string]any); ok {
		projected := pickFields(program, "program_code", "program_name", "available", "total_sessions",
			"total_sessions_estimated", "total_hours")
		var levels []any
		for _, row := range boundedRows(program["levels"], 32) {
			levels = append(levels, pickFields(row, "order", "code", "name", "sessions", "sessions_basis", "hours"))
		}
		projected["levels"] = levels
		safe["full_program"] = projected
	}
	var blocks []any
	for _, block := range boundedRows(record["blocks"], 16) {
		excerpt, _ := block["excerpt"].(string)
		if block["curation_status"] != "advisor_curated" || excerpt == "" || utf8.RuneCountInString(excerpt) > 1900 {
			continue
		}
		blocks = append(blocks, pickFields(block, "aspect", "title", "excerpt", "tier", "source", "curation_status"))
	}
	safe["blocks"] = blocks
	var certificates []any
	for _, row := range boundedRows(record["level_certificates"], 32) {
		certificates = append(certificates, pickFields(row,
			"level_code", "level_order", "level_name", "certificate_name", "authority", "source"))
	}
	safe["level_certificates"] = certificates
	return safe, nil
}

func boundedRows(value any, limit int) []map[string]any {
	rows, ok := value.([]any)
	if !ok || len(rows) > limit {
		return nil
	}
	result := make([]map[string]any, 0, len(rows))
	for _, item := range rows {
		row, ok := item.(map[string]any)
		if !ok {
			return nil
		}
		result = append(result, row)
	}
	return result
}
