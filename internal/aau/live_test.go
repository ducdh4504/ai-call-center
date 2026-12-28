package aau

import (
	"context"
	"os"
	"testing"
	"time"
)

// This opt-in test uses only fixed public-information queries. The regular test suite is offline.
func TestLiveAAUPublicKnowledge(t *testing.T) {
	if os.Getenv("AAU_MCP_LIVE_TEST") != "1" {
		t.Skip("requires the authorized AAU MCP configuration")
	}
	cfg, err := LoadConfig()
	if err != nil || !cfg.Enabled || cfg.Key == "" {
		t.Fatal("authorized configuration is missing")
	}
	g := New(cfg)
	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	defer cancel()
	status := g.Refresh(ctx)
	if !status.Authenticated || !status.Discovered {
		t.Fatalf("discovery blocked: %s", status.Code)
	}
	t.Logf("server=%s version=%s protocol=%s approved=%d", status.Server, status.Version, status.Protocol, status.Tools)
	for _, q := range []struct {
		tool string
		args map[string]any
	}{
		{"aau_match_academy_by_goal", map[string]any{"goal_or_interest": "Học làm bánh để mở tiệm"}},
		{"aau_list_programs_by_academy", map[string]any{"academy_name": "Học viện Bánh"}},
		{"aau_get_program_roadmap_and_levels", map[string]any{"course_name_or_code": "Nghiệp Vụ Bếp Bánh"}},
		{"aau_lookup_tuition", map[string]any{"course_name": "Nghiệp Vụ Bếp Bánh"}},
		{"aau_lookup_admissions", map[string]any{"course_name": "Nghiệp Vụ Bếp Bánh", "city": "Hồ Chí Minh"}},
		{"aau_query_course_knowledge", map[string]any{"course_name": "Nghiệp Vụ Bếp Bánh", "aspect": "giáo trình"}},
		{"aau_discover_courses_by_topic", map[string]any{"topic": "làm bánh"}},
		{"aau_query_structural_knowledge", map[string]any{"topic": "credential_framework", "query": "Chứng chỉ sau khi hoàn thành chương trình"}},
		{"aau_query_consult_playbooks", map[string]any{"situation": "orientation", "query": "Người mới học làm bánh"}},
	} {
		t.Run(q.tool, func(t *testing.T) {
			start := time.Now()
			result, err := g.Call(ctx, q.tool, q.args)
			if err != nil || result.Content == nil {
				t.Fatalf("no normalized result after %d ms: %s", time.Since(start).Milliseconds(), ErrorCode(err))
			}
			t.Logf("normalized result in %d ms", time.Since(start).Milliseconds())
		})
	}
}
