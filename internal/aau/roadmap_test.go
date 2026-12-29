package aau

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"strings"
	"testing"
	"time"
)

func TestGatewayProjectsLargeRoadmapWithoutDroppingLevels(t *testing.T) {
	g := fixtureGateway(t, func(w http.ResponseWriter, r *http.Request, method string, id uint64) {
		switch method {
		case "tools/list":
			fixtureRPC(w, id, `{"tools":[{"name":"aau_get_program_roadmap_and_levels","inputSchema":{"type":"object","properties":{"course_name_or_code":{"type":"string"}},"required":["course_name_or_code"]}}]}`)
		case "tools/call":
			stages := make([]map[string]any, 32)
			for i := range stages {
				stages[i] = map[string]any{"stage_order": 1, "stage_name": fmt.Sprintf("Chương trình_Học phần %d", i+1),
					"stage_code": fmt.Sprintf("MOD%d", i+1), "sessions": 10, "extended_context": strings.Repeat("d", 1200)}
			}
			stages[17]["stage_name"] = "Chương trình_Chuyên đề: thực hành, Let's Learn"
			stages[17]["certificate_name"] = "Chứng chỉ thực hành"
			stages[17]["sessions_basis"] = "crm_class"
			stages[17]["session_id"] = "private-session"
			body, _ := json.Marshal(map[string]any{"status": "ok", "course_name": "Chương trình", "course_code": "CT",
				"total_sessions": 10,
				"pricing_type":   "single_package", "is_sequential_roadmap": false, "roadmap_stages": stages,
				"kb_pathways": []string{strings.Repeat("d", 4000)}, "attribution": map[string]any{
					"verified": true, "timestamp": "2026-12-28T08:13:10.433Z", "source": "catalog fixture"}})
			text, _ := json.Marshal(string(body))
			fixtureRPC(w, id, fmt.Sprintf(`{"content":[{"type":"text","text":%s}]}`, text))
		default:
			fixtureDiscovery(w, method, id)
		}
	})
	g.Config.RoadmapTTL, g.Config.CacheEntries = time.Minute, 4
	if !g.Refresh(context.Background()).Discovered {
		t.Fatal("tool discovery failed")
	}
	args := map[string]any{"course_name_or_code": "CT"}
	for _, cache := range []string{"miss", "hit"} {
		result, err := g.Call(context.Background(), roadmapTool, args)
		if err != nil || result.Lookup.Cache != cache {
			t.Fatalf("roadmap lookup: %v", err)
		}
		record := result.Content.(map[string]any)
		stages := record["roadmap_stages"].([]any)
		if len(stages) != 32 || stages[31].(map[string]any)["stage_code"] != "MOD32" ||
			record["total_sessions"] != json.Number("10") ||
			stages[17].(map[string]any)["sessions"] != json.Number("10") ||
			stages[17].(map[string]any)["sessions_basis"] != "crm_class" ||
			stages[17].(map[string]any)["certificate_name"] != "Chứng chỉ thực hành" ||
			stages[17].(map[string]any)["session_id"] != nil ||
			record["kb_pathways"] != nil || stages[0].(map[string]any)["extended_context"] != nil ||
			record["attribution"].(map[string]any)["timestamp"] != "2026-12-28T08:13:10.433Z" {
			t.Fatal("projection lost required fields or kept irrelevant data")
		}
	}
}

func TestRoadmapProjectionRejectsInsteadOfDroppingMalformedRows(t *testing.T) {
	bad := json.RawMessage(`{"structuredContent":{"status":"ok","roadmap_stages":[{"stage_order":1,"stage_name":"Cơ bản"},null]}}`)
	if _, err := normalizeTool(roadmapTool, bad, "", 4096); ErrorCode(err) != "invalid_mcp_response" {
		t.Fatalf("malformed stage: %v", err)
	}
	body := json.RawMessage(`{"structuredContent":{"status":"ok","roadmap_stages":[` +
		strings.Repeat(`{"stage_order":1,"stage_name":"Cơ bản"},`, 96) + `{"stage_order":1,"stage_name":"Nâng cao"}]}}`)
	if _, err := normalizeTool(roadmapTool, body, "", 4096); ErrorCode(err) != "response_limit" {
		t.Fatalf("expected a hard row cap: %v", err)
	}
}
