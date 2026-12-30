package aau

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestStructuralPartialPreservesOnlyPublicFacultyNames(t *testing.T) {
	tool := "aau_query_structural_knowledge"
	raw := `{"structuredContent":{"status":"empty_for_topic","topic_requested":"organization_structure","accredited_faculties":[{"name":"Học viện Bếp Bánh","code":"private-field"}],"institutional_credentials":[{"name":"Unverified credential"}]}}`
	result, err := normalizeTool(tool, json.RawMessage(raw), "fixture", 8192)
	if err != nil {
		t.Fatal(err)
	}
	packed, err := json.Marshal(result.Content)
	if err != nil || !strings.Contains(string(packed), "Học viện Bếp Bánh") || !strings.Contains(string(packed), `"narrative_unavailable":true`) ||
		strings.Contains(string(packed), "private-field") || strings.Contains(string(packed), "credential") {
		t.Fatalf("unexpected normal form: %s, error %v", packed, err)
	}
	for _, rejected := range []string{
		strings.Replace(raw, "organization_structure", "credential_framework", 1),
		strings.Replace(raw, `"status":`, `"isError":true,"status":`, 1),
	} {
		if _, err := normalizeTool(tool, json.RawMessage(rejected), "fixture", 8192); err == nil {
			t.Fatal("invalid incomplete result accepted")
		}
	}
}
