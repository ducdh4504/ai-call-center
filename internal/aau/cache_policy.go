package aau

import (
	"encoding/json"
	"regexp"
	"strconv"
	"strings"
	"unicode"
)

var cacheLabel = regexp.MustCompile(`^[\p{L}\p{N}][\p{L}\p{N} .&+()/–-]{1,92}$`)
var unsafeCacheText = regexp.MustCompile(`(?i)không (?:tìm thấy|có dữ liệu|xác minh)|chưa (?:tìm thấy|có dữ liệu|xác minh)|no (?:match|results?)|not found|ambiguous|\berror\b|lỗi|ignore|bỏ qua|\[ẩn\]`)
var unsafeProgramLabel = regexp.MustCompile(`(?i)khuyến mãi|giảm giá|chỗ trống|sĩ số|chi nhánh|học phí`)
var cacheTuition = regexp.MustCompile(`(?i)^(?:[1-9][0-9]{0,2} triệu(?: [1-9][0-9]{0,2} nghìn)?|[1-9][0-9]{0,2} nghìn|[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:\.[0-9]{3}){1,2}) (?:đồng|vnd)$`)

func verifiedRecord(r map[string]any) bool {
	source, _ := r["attribution"].(map[string]any)
	return source["verified"] == true
}

func usableText(v any) bool {
	s, ok := v.(string)
	return ok && strings.TrimSpace(s) != "" && !unsafeCacheText.MatchString(s)
}

func publicName(v any) bool {
	s, ok := v.(string)
	return ok && cacheLabel.MatchString(s) && usableText(s) && !unsafeProgramLabel.MatchString(s)
}

func matchingName(a, b any) bool {
	return publicName(a) && publicName(b) && strings.EqualFold(a.(string), b.(string))
}

func positiveRecord(r map[string]any, permitCandidates bool) bool {
	if failedResult(r) {
		return false
	}
	if r["verified"] == false {
		return false
	}
	for _, key := range []string{"error", "errors", "isError", "ambiguous", "matches", "alternatives", "candidates"} {
		if key == "candidates" && permitCandidates {
			continue
		}
		if v := r[key]; v != nil && v != false && v != "" {
			return false
		}
	}
	for _, key := range []string{"message", "reason", "detail"} {
		if text, ok := r[key].(string); ok && !usableText(text) {
			return false
		}
	}
	return true
}

func hasReferenceRows(r map[string]any, field, value string, predicate func(any) bool) bool {
	items, _ := r[field].([]any)
	if len(items) == 0 {
		return false
	}
	for _, item := range items {
		row, ok := item.(map[string]any)
		if !ok || !positiveRecord(row, false) || !predicate(row[value]) {
			return false
		}
	}
	return true
}

func cacheableResult(name string, args map[string]any, value any) bool {
	if blocks, ok := value.([]any); ok && len(blocks) == 1 {
		value = blocks[0]
	}
	record, ok := value.(map[string]any)
	if !ok || (record["status"] != "ok" && record["status"] != "success") ||
		!positiveRecord(record, name == "aau_discover_courses_by_topic") {
		return false
	}
	switch name {
	case "aau_discover_courses_by_topic":
		return matchingName(record["topic"], args["topic"]) &&
			(args["city"] == nil || matchingName(record["city"], args["city"])) &&
			hasReferenceRows(record, "candidates", "course", publicName)
	case "aau_list_programs_by_academy":
		return matchingName(record["academy"], args["academy_name"]) &&
			hasReferenceRows(record, "programs", "course_name", publicName)
	case "aau_match_academy_by_goal":
		academy, _ := record["matched_academy"].(map[string]any)
		return academy["is_active"] == true && publicName(academy["name"])
	case courseKnowledgeTool:
		// Standard results can contain both curated and pending blocks. AVA
		// checks each fact; cache only exact requests with suitable evidence.
		canonical, _ := record["canonical"].(map[string]any)
		anchor, _ := record["crm_anchor"].(map[string]any)
		if !(matchingName(record["course"], args["course_name"]) ||
			args["group_code"] != nil && args["group_code"] == anchor["group_code"] ||
			args["course_code"] != nil && args["course_code"] == record["course_code"]) {
			return false
		}
		aspects, _ := record["aspects_requested"].([]any)
		if len(aspects) != 1 || !matchingName(aspects[0], args["aspect"]) || !publicName(canonical["name"]) {
			return false
		}
		return standardKnowledgeCacheable(record, args["aspect"])
	case "aau_query_structural_knowledge":
		if args["topic"] != nil && record["topic_requested"] != nil && args["topic"] != record["topic_requested"] {
			return false
		}
		for _, field := range []string{"spoken_content", "spoken_summary", "answer", "summary"} {
			if usableText(record[field]) {
				return true
			}
		}
		return hasReferenceRows(record, "sections", "content", usableText) ||
			hasReferenceRows(record, "institutional_credentials", "name", publicName) ||
			((args["topic"] == "organization_structure" || args["topic"] == "all") &&
				hasReferenceRows(record, "accredited_faculties", "name", publicName))
	case "aau_query_consult_playbooks":
		return hasReferenceRows(record, "playbooks", "content", usableText)
	case "aau_lookup_tuition", "aau_get_program_roadmap_and_levels":
		return cacheableProgram(name, args, record)
	default:
		return false
	}
}

// Only cache the exact name-based, affirmative subset AVA can speak. AVA still
// applies its own full grounding checks on every result, including cache hits.
func cacheableProgram(name string, args, record map[string]any) bool {
	if !verifiedRecord(record) {
		return false
	}
	for _, key := range []string{"programs", "courses", "results"} {
		if record[key] != nil {
			return false
		}
	}
	if name == "aau_lookup_tuition" {
		if record["pricing_type"] != "single_package" && record["pricing_type"] != "sequential_roadmap" {
			return false
		}
		amount, _ := record["primary_fee_spoken"].(string)
		if args["level_name"] != nil || record["level_name"] != nil {
			return false
		}
		matched := matchingName(record["course_name"], args["course_name"])
		for _, field := range []string{"course_code", "group_code"} {
			matched = matched || args[field] != nil && args[field] == record[field] && publicName(record["course_name"])
		}
		return matched &&
			cacheTuition.MatchString(strings.Join(strings.Fields(amount), " "))
	}
	stages, _ := record["roadmap_stages"].([]any)
	target := args["course_name_or_code"]
	matched := matchingName(record["course_name"], target) ||
		(target != nil && (target == record["course_code"] || target == record["group_code"]) && publicName(record["course_name"]))
	sequential, modeKnown := record["is_sequential_roadmap"].(bool)
	if !matched || !modeKnown || len(stages) == 0 || len(stages) > 96 ||
		sequential && record["pricing_type"] == "elective_modules" {
		return false
	}
	seen := make(map[string]string, len(stages))
	codes := make(map[string]bool, len(stages))
	last := 0
	for _, stage := range stages {
		row, _ := stage.(map[string]any)
		number, _ := row["stage_order"].(json.Number)
		order, err := strconv.Atoi(string(number))
		name, _ := row["stage_name"].(string)
		if err != nil || order < 1 || sequential && order <= last || !validLevelName(name) || !positiveRecord(row, false) {
			return false
		}
		label := strings.Join(strings.FieldsFunc(strings.ToLower(name),
			func(r rune) bool { return !unicode.IsLetter(r) && !unicode.IsNumber(r) }), " ")
		code, _ := row["stage_code"].(string)
		if code == "" {
			code, _ = row["level_code"].(string)
		}
		previous, repeated := seen[label]
		if (code != "" && codes[code]) || (repeated && (sequential || code == "" || previous == "")) {
			return false
		}
		seen[label], codes[code], last = code, true, order
	}
	return true
}

func standardKnowledgeCacheable(record map[string]any, aspect any) bool {
	// Match the scopes that AVA recognizes. Other standard responses can
	// include useful metadata, but remain misses until validated.
	switch aspect {
	case "thời gian học":
		facts, _ := record["quotable_facts"].(map[string]any)
		_, estimateKnown := facts["duration_hint_estimated"].(bool)
		return facts["curation_level"] == "advisor_approved" && estimateKnown && usableText(facts["duration_hint"])
	case "chứng chỉ", "văn bằng":
		return hasReferenceRows(record, "level_certificates", "certificate_name", usableText)
	default:
		return false
	}
}
