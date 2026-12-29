// Package agentskills owns the release-managed voice consultation catalog.
package agentskills

import (
	"bytes"
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"regexp"
	"slices"
	"strings"
	"sync"
	"unicode"
	"unicode/utf8"
)

const ABI = 2

//go:embed catalog.json
var catalog []byte

type entry struct {
	Kind       string   `json:"kind"`
	ID         string   `json:"id"`
	Activate   []string `json:"activate"`
	Body       string   `json:"body"`
	Operations []string `json:"operations"`
}

type Snapshot struct {
	ABI      int    `json:"abi"`
	Revision string `json:"revision"`
	Payload  []byte `json:"payload"`
}

var load = sync.OnceValues(func() (Snapshot, error) {
	return parse(catalog)
})

func Default() (Snapshot, error) {
	snapshot, err := load()
	snapshot.Payload = bytes.Clone(snapshot.Payload)
	return snapshot, err
}

var identifier = regexp.MustCompile(`^[a-z][a-z0-9-]{1,63}$`)
var entryActivations = map[string][]string{
	"academic-policy":              {"academic"},
	"admissions-location-policy":   {"location"},
	"admissions-location-advisor":  {"location"},
	"career-and-course-discovery":  {"discovery"},
	"clarification-and-recovery":   {"recovery"},
	"consultation-guidance-policy": {"guidance"},
	"consultation-playbook":        {"guidance"},
	"course-discovery-policy":      {"discovery"},
	"program-knowledge-advisor":    {"identity", "academic"},
	"program-roadmap-advisor":      {"roadmap"},
	"roadmap-policy":               {"roadmap"},
	"tuition-advisor":              {"tuition"},
	"tuition-policy":               {"tuition"},
	"identity-and-scope":           {"always"},
	"security-grounding":           {"always"},
	"voice-response-policy":        {"always"},
	"subject-context-policy":       {"always"},
	"tool-execution-policy":        {"always"},
	"conversation-recovery":        {"always"},
}
var skillOperations = map[string][]string{
	"career-and-course-discovery": {"aau_match_academy_by_goal", "aau_list_programs_by_academy", "aau_discover_courses_by_topic"},
	"program-knowledge-advisor":   {"aau_query_course_knowledge", "aau_query_structural_knowledge"},
	"program-roadmap-advisor":     {"aau_get_program_roadmap_and_levels"},
	"tuition-advisor":             {"aau_lookup_tuition"},
	"admissions-location-advisor": {"aau_discover_courses_by_topic"},
	"consultation-playbook":       {"aau_query_consult_playbooks"},
	"clarification-and-recovery":  {},
}

func decodeEntry(raw json.RawMessage) (entry, error) {
	var result entry
	fields := map[string]any{
		"kind": &result.Kind, "id": &result.ID, "activate": &result.Activate, "body": &result.Body,
		"operations": &result.Operations,
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	if token, err := decoder.Token(); err != nil || token != json.Delim('{') {
		return entry{}, errors.New("skill catalog entry must be an object")
	}
	for decoder.More() {
		token, err := decoder.Token()
		key, _ := token.(string)
		target, ok := fields[key]
		if err != nil || !ok {
			return entry{}, errors.New("unknown or duplicate skill catalog entry field")
		}
		if err := decoder.Decode(target); err != nil {
			return entry{}, err
		}
		delete(fields, key)
	}
	if len(fields) != 0 {
		return entry{}, errors.New("missing skill catalog entry field")
	}
	return result, nil
}

func parse(raw []byte) (Snapshot, error) {
	if len(raw) > 12<<10 || !utf8.Valid(raw) {
		return Snapshot{}, errors.New("skill catalog exceeds content bounds")
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	var records []json.RawMessage
	if err := decoder.Decode(&records); err != nil {
		return Snapshot{}, err
	}
	if err := decoder.Decode(new(any)); err != io.EOF {
		return Snapshot{}, errors.New("unexpected trailing skill catalog content")
	}
	counts := map[string]int{"always": 6, "contextual": 6, "skill": 7}
	entries := make([]entry, 0, len(records))
	seen := make(map[string]bool, len(records))
	for _, raw := range records {
		item, err := decodeEntry(raw)
		if err != nil {
			return Snapshot{}, err
		}
		if counts[item.Kind] <= 0 || seen[item.ID] || !identifier.MatchString(item.ID) ||
			item.Body != strings.TrimSpace(item.Body) || len(item.Body) == 0 || len(item.Body) > 384 ||
			strings.IndexFunc(item.Body, unicode.IsControl) >= 0 ||
			!slices.Equal(item.Activate, entryActivations[item.ID]) || len(item.Activate) == 0 ||
			(item.Kind == "always") != (item.Activate[0] == "always") {
			return Snapshot{}, errors.New("invalid skill catalog entry")
		}
		permitted, skill := skillOperations[item.ID]
		if item.Operations == nil || skill != (item.Kind == "skill") {
			return Snapshot{}, errors.New("invalid skill operation contract")
		}
		for i, operation := range item.Operations {
			if !slices.Contains(permitted, operation) || slices.Contains(item.Operations[:i], operation) {
				return Snapshot{}, errors.New("invalid or duplicate skill operation")
			}
		}
		counts[item.Kind]--
		seen[item.ID] = true
		entries = append(entries, item)
	}
	if len(entries) != 19 {
		return Snapshot{}, errors.New("incomplete skill catalog")
	}
	slices.SortFunc(entries, func(a, b entry) int { return strings.Compare(a.ID, b.ID) })
	payload, err := json.Marshal(entries)
	if err != nil {
		return Snapshot{}, err
	}
	digest := sha256.Sum256(payload)
	return Snapshot{ABI: ABI, Revision: hex.EncodeToString(digest[:]), Payload: payload}, nil
}
