package aau

import (
	"encoding/json"
	"strings"
)

const roadmapTool = "aau_get_program_roadmap_and_levels"
const roadmapWireLimit = 512 << 10

var levelSeparators = strings.NewReplacer("_", " ", ":", " ")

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
				"sessions_basis", "session_count_estimated", "is_full_course", "fee_spoken", "attribution"))
		}
		if len(projected) > 0 {
			safe["roadmap_stages"] = projected
		}
	}
	return safe, nil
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
