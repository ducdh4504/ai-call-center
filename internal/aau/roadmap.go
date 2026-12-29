package aau

import (
	"encoding/json"
	"strings"
)

const roadmapTool = "aau_get_program_roadmap_and_levels"
const knowledgeWireLimit = 512 << 10

var levelSeparators = strings.NewReplacer("_", " ", ":", " ", ",", " ", "'", "", "’", "")

func validLevelName(name string) bool { return publicName(levelSeparators.Replace(name)) }

// Keep the entire bounded list of levels. A rejected, missing or malformed row
// must never disappear and make a partial roadmap look complete.
func projectRoadmap(value any) (any, error) {
	if blocks, ok := value.([]any); ok && len(blocks) == 1 {
		value = blocks[0]
	}
	record, ok := value.(map[string]any)
	if !ok {
		return nil, protocolError
	}
	if failedResult(record) {
		return nil, toolResultError(roadmapTool, record)
	}
	safe := pickFields(record, "status", "course_name", "course_code", "group_code", "academy",
		"attribution", "pricing_type", "is_sequential_roadmap", "total_sessions", "total_sessions_estimated",
		"total_tuition_spoken", "final_diploma_spoken", "pedagogical_rule_spoken", "message", "reason", "detail",
		"study_mode", "mode",
		"ok", "success", "verified", "found", "matched", "isError", "ambiguous", "errors", "error",
		"candidates", "matches", "alternatives", "programs", "courses", "results")
	if raw, exists := record["roadmap_stages"]; exists {
		stages, ok := raw.([]any)
		if !ok {
			return nil, protocolError
		}
		if len(stages) > 96 {
			return nil, oversized
		}
		projected := make([]any, 0, len(stages))
		for _, stage := range stages {
			row, ok := stage.(map[string]any)
			if !ok || failedResult(row) || row["verified"] == false {
				return nil, protocolError
			}
			label, hasLabel := row["stage_name"].(string)
			order, hasOrder := row["stage_order"].(json.Number)
			if !hasLabel || !validLevelName(label) || !hasOrder || order == "" {
				return nil, protocolError
			}
			projected = append(projected, pickFields(row, "stage_name", "stage_order", "stage_code", "level_code",
				"level_name", "course_code", "group_code", "sessions", "duration", "session_count",
				"sessions_basis", "session_count_estimated", "is_full_course", "hours", "fee_spoken", "attribution",
				"certificate_name", "certificate_issuer", "is_gdnn", "prerequisite_spoken",
				"status", "verified", "ok", "success", "found", "matched"))
		}
		if len(projected) > 0 {
			safe["roadmap_stages"] = projected
		}
	}
	pathways := projectPathwayLeaves(record["kb_pathways"])
	if boundedTree(pathways, 8, 450) {
		safe["kb_pathways"] = pathways
	}
	return safe, nil
}

func projectPathwayLeaves(value any) []any {
	var leaves []any
	for _, leaf := range boundedRows(value, 4) {
		var paths []any
		for _, path := range boundedRows(leaf["pathways"], 6) {
			stages := boundedRows(path["stages"], 96)
			if len(stages) == 0 {
				continue
			}
			var projected []any
			for _, stage := range stages {
				projected = append(projected, pickFields(stage, "name", "mode", "courses", "stage_order"))
			}
			paths = append(paths, map[string]any{"audience": path["audience"], "stages": projected})
		}
		if len(paths) > 0 {
			leaves = append(leaves, map[string]any{"title": leaf["title"], "pathways": paths})
		}
	}
	return leaves
}

func pickFields(record map[string]any, fields ...string) map[string]any {
	selected := make(map[string]any, len(fields))
	for _, field := range fields {
		if value, ok := record[field]; ok {
			selected[field] = value
		}
	}
	return selected
}
