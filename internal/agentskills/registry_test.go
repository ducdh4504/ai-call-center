package agentskills

import (
	"crypto/sha256"
	"encoding/hex"
	"strings"
	"testing"
)

func TestEmbeddedCatalogVersionAndValidation(t *testing.T) {
	first, err := Default()
	if err != nil {
		t.Fatal(err)
	}
	digest := sha256.Sum256(first.Payload)
	if first.ABI != ABI || first.Revision != hex.EncodeToString(digest[:]) {
		t.Fatal("snapshot ABI or content revision mismatch")
	}
	first.Payload[0] = 'x'
	second, err := Default()
	if err != nil || second.Payload[0] != '[' || second.Revision != first.Revision {
		t.Fatal("caller mutated the shared snapshot")
	}
	for _, corrupt := range []string{
		strings.Replace(string(catalog), "voice-response-policy", "identity-and-scope", 1),
		strings.Replace(string(catalog), `"activate":["discovery"]`, `"activate":["invalid"]`, 1),
		strings.Replace(string(catalog), `"body":`, `"unknown":`, 1),
		strings.Replace(string(catalog), `"body":`, `"body":"duplicate","body":`, 1),
		strings.Replace(string(catalog), `"operations":["aau_lookup_tuition"]`,
			`"operations":["aau_lookup_admissions"]`, 1),
		strings.Replace(string(catalog), "Em là", strings.Repeat("x", 384), 1),
		string(catalog) + "null",
	} {
		if _, err := parse([]byte(corrupt)); err == nil {
			t.Fatal("invalid embedded catalog accepted")
		}
	}
}
