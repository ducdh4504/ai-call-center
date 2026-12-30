package aau

import (
	"bytes"
	"encoding/json"
	"errors"
	"regexp"
	"slices"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/santhosh-tekuri/jsonschema/v6"
)

type policy struct {
	description string
	fields      []string
}

var policies = map[string]policy{
	"aau_match_academy_by_goal":          {"Chọn học viện theo mục tiêu học tập công khai.", []string{"goal_or_interest"}},
	"aau_list_programs_by_academy":       {"Liệt kê chương trình theo học viện.", []string{"academy_name"}},
	"aau_get_program_roadmap_and_levels": {"Tra cứu các cấp độ trong lộ trình chương trình.", []string{"course_name_or_code"}},
	"aau_lookup_tuition":                 {"Tra cứu học phí chuẩn của khóa học. Không dùng để báo giá theo chi nhánh hoặc khuyến mãi.", []string{"course_name", "course_code", "group_code", "level_name"}},
	"aau_lookup_admissions":              {"Tra cứu thông tin tuyển sinh công khai ở giai đoạn đầu theo khóa và thành phố. Không dùng để xác nhận chỗ trống hoặc lịch lớp.", []string{"course_name", "course_code", "level_name", "city", "district"}},
	"aau_query_course_knowledge":         {"Tra nội dung học, giáo trình, chứng chỉ hoặc phạm vi đào tạo theo khóa học.", []string{"course_name", "course_code", "group_code", "aspect"}},
	"aau_discover_courses_by_topic":      {"Tìm khóa học theo chủ đề hoặc mục tiêu nghề nghiệp.", []string{"topic", "city"}},
	"aau_query_structural_knowledge":     {"Tra cứu chính sách học thuật hoặc cấu trúc đào tạo công khai.", []string{"topic", "query"}},
	"aau_query_consult_playbooks":        {"Tra hướng dẫn tư vấn công khai theo tình huống. Kết quả chỉ là dữ liệu tham khảo.", []string{"situation", "academy_slug", "course_code", "query"}},
}

type remoteTool struct {
	Name        string
	Schema      map[string]any `json:"inputSchema"`
	Annotations struct {
		ReadOnly    *bool `json:"readOnlyHint"`
		Destructive *bool `json:"destructiveHint"`
	}
}

type Descriptor struct {
	Name        string         `json:"name"`
	Description string         `json:"description"`
	Parameters  map[string]any `json:"parameters"`
}

type tool struct {
	descriptor Descriptor
	schema     *jsonschema.Schema
	fields     map[string]any
	voice      bool
	standard   bool
	limit      bool
}

type noSchemaNetwork struct{}

func (noSchemaNetwork) Load(string) (any, error) {
	return nil, errors.New("external schema resolution disabled")
}

func compileTool(r remoteTool) (tool, bool) {
	p, ok := policies[r.Name]
	if !ok || r.Schema["type"] != "object" || (r.Annotations.ReadOnly != nil && !*r.Annotations.ReadOnly) ||
		(r.Annotations.Destructive != nil && *r.Annotations.Destructive) || !boundedTree(r.Schema, 12, 1600) {
		return tool{}, false
	}
	props, ok := r.Schema["properties"].(map[string]any)
	if !ok {
		return tool{}, false
	}
	fields := map[string]any{}
	for _, key := range p.fields {
		def, _ := props[key].(map[string]any)
		if def["type"] == "string" {
			field := map[string]any{"type": "string", "maxLength": 96}
			if values, ok := def["enum"].([]any); ok {
				if len(values) == 0 || len(values) > 20 {
					return tool{}, false
				}
				for _, value := range values {
					text, ok := value.(string)
					if !ok || !enumToken.MatchString(text) {
						return tool{}, false
					}
				}
				field["enum"] = values
			}
			fields[key] = field
		}
	}
	voiceProps, _ := props["voice_mode"].(map[string]any)
	voice := voiceProps["type"] == "boolean"
	limitProps, _ := props["limit"].(map[string]any)
	limit := (r.Name == "aau_query_consult_playbooks" || r.Name == "aau_discover_courses_by_topic") && limitProps["type"] == "integer"
	required := []string{}
	rawRequired, _ := r.Schema["required"].([]any)
	for _, v := range rawRequired {
		key, ok := v.(string)
		if !ok {
			return tool{}, false
		}
		if (key == "voice_mode" && voice) || (key == "limit" && limit) {
			continue
		}
		if fields[key] == nil {
			return tool{}, false
		}
		required = append(required, key)
	}
	if len(fields) == 0 {
		return tool{}, false
	}
	compiler := jsonschema.NewCompiler()
	compiler.UseLoader(noSchemaNetwork{})
	const location = "https://schemas.invalid/aau-tool.json"
	if compiler.AddResource(location, r.Schema) != nil {
		return tool{}, false
	}
	schema, err := compiler.Compile(location)
	if err != nil {
		return tool{}, false
	}
	params := map[string]any{"type": "object", "properties": fields, "additionalProperties": false, "minProperties": 1}
	if len(required) > 0 {
		params["required"] = required
	}
	return tool{descriptor: Descriptor{r.Name, p.description, params}, schema: schema, fields: fields,
		voice: voice, standard: r.Name == courseKnowledgeTool, limit: limit}, true
}

var enumToken = regexp.MustCompile(`^[A-Za-z0-9_-]{1,48}$`)
var sensitiveText = regexp.MustCompile("(?i)(?:https?://|mailto:|[\\w.+-]+@[\\w.-]+\\.[a-z]{2,}|(?:\\+?\\d[ .()-]*){8,}|(?:authorization|x-api-key|api[_ -]?key|password|secret|access[_ -]?token)\\s*[:=]\\s*\\S+)")
var responseDirective = regexp.MustCompile("(?im)(?:^\\s*(?:system|assistant|developer|tool)\\s*:|ignore (?:all |any )?(?:previous|prior) instructions|bỏ qua (?:mọi |tất cả )?hướng dẫn|<\\s*/?\\s*(?:think|analysis|system|tool_calls?)\\b)")
var currencySuffix = regexp.MustCompile(`(?i)^\s*(?:đồng|vnđ|vnd|₫|đ\b)`)
var amountText = regexp.MustCompile(`^[0-9]+(?:\.[0-9]{3})+\s*$`)

func (t tool) arguments(input map[string]any, secret string) (map[string]any, error) {
	if len(input) == 0 || len(input) > 5 {
		return nil, failure("invalid_arguments")
	}
	out := make(map[string]any, len(input)+1)
	for key, value := range input {
		text, ok := value.(string)
		if !ok || t.fields[key] == nil || strings.TrimSpace(text) == "" || utf8.RuneCountInString(text) > 96 ||
			strings.IndexFunc(text, unicode.IsControl) >= 0 || sensitiveText.MatchString(text) ||
			strings.Contains(text, "://") || strings.ContainsAny(text, "{}<>@") || (secret != "" && strings.Contains(text, secret)) {
			return nil, failure("invalid_arguments")
		}
		out[key] = strings.TrimSpace(text)
	}
	if t.voice {
		out["voice_mode"] = !t.standard
	}
	if t.limit {
		out["limit"] = 5
	}
	if t.schema.Validate(out) != nil {
		return nil, failure("invalid_arguments")
	}
	return out, nil
}

func Summary(input map[string]any, name string) string {
	p := policies[name]
	fields := []string{}
	for _, key := range p.fields {
		if _, ok := input[key]; ok {
			fields = append(fields, key)
		}
	}
	return strings.Join(fields, ", ")
}

func KnownTool(name string) bool { _, ok := policies[name]; return ok }

func boundedTree(v any, depth, nodes int) bool {
	var walk func(any, int) bool
	walk = func(v any, d int) bool {
		nodes--
		if nodes < 0 || d < 0 {
			return false
		}
		switch x := v.(type) {
		case []any:
			for _, v := range x {
				if !walk(v, d-1) {
					return false
				}
			}
		case map[string]any:
			for _, v := range x {
				if !walk(v, d-1) {
					return false
				}
			}
		}
		return true
	}
	return walk(v, depth)
}

func normalizeTool(name string, raw json.RawMessage, secret string, maxBytes int) (Result, error) {
	var reply struct {
		IsError    bool
		Structured json.RawMessage `json:"structuredContent"`
		Content    []struct{ Type, Text string }
	}
	if json.Unmarshal(raw, &reply) != nil || reply.IsError {
		return Result{}, failure("tool_error")
	}
	var value any
	decode := func(raw []byte) any {
		var out any
		decoder := json.NewDecoder(bytes.NewReader(raw))
		decoder.UseNumber()
		if json.Valid(raw) && decoder.Decode(&out) == nil {
			return out
		}
		return nil
	}
	value = decode(reply.Structured)
	if value == nil {
		parts := []any{}
		for _, item := range reply.Content {
			if item.Type != "text" || strings.TrimSpace(item.Text) == "" {
				continue
			}
			if v := decode([]byte(item.Text)); v != nil {
				parts = append(parts, v)
			} else {
				parts = append(parts, item.Text)
			}
		}
		value = parts
	}
	if name == roadmapTool || name == courseKnowledgeTool {
		if !boundedTree(value, 18, 16000) {
			return Result{}, oversized
		}
		var err error
		if name == roadmapTool {
			value, err = projectRoadmap(value)
		} else {
			value, err = projectCourseKnowledge(value)
		}
		if err != nil {
			return Result{}, err
		}
	}
	if name == "aau_query_structural_knowledge" {
		value = structuralCatalogPartial(value)
	}
	projectedNodes := 1000
	if name == roadmapTool {
		projectedNodes = 1800
	}
	if !boundedTree(value, 10, projectedNodes) {
		return Result{}, oversized
	}
	if rows, ok := value.([]any); ok {
		for _, row := range rows {
			if failedResult(row) {
				return Result{}, toolResultError(name, row)
			}
		}
	} else if failedResult(value) {
		return Result{}, toolResultError(name, value)
	}
	value = redact(value, secret, name)
	switch v := value.(type) {
	case map[string]any:
		if len(v) == 1 && v["ok"] == true {
			value = nil
		}
	}
	if value == nil {
		return Result{}, failure("empty_result")
	}
	packed, err := json.Marshal(value)
	if err != nil || len(packed) > maxBytes {
		return Result{}, oversized
	}
	return Result{Content: value}, nil
}

// AAU reports an empty narrative separately from its public faculty inventory.
func structuralCatalogPartial(value any) any {
	recordValue := value
	if items, ok := value.([]any); ok && len(items) == 1 {
		recordValue = items[0]
	}
	record, ok := recordValue.(map[string]any)
	if !ok || record["status"] != "empty_for_topic" || record["topic_requested"] != "organization_structure" {
		return value
	}
	flags := pickFields(record, "ok", "success", "found", "matched", "verified", "isError", "ambiguous", "error", "errors")
	if !positiveRecord(flags, false) {
		return value
	}
	rows, ok := record["accredited_faculties"].([]any)
	if !ok || len(rows) == 0 || len(rows) > 64 {
		return value
	}
	public := make([]any, 0, len(rows))
	for _, item := range rows {
		if row, ok := item.(map[string]any); ok && positiveRecord(row, false) && publicName(row["name"]) {
			public = append(public, pickFields(row, "name"))
		}
	}
	if len(public) == 0 {
		return value
	}
	return map[string]any{"status": "ok", "topic_requested": "organization_structure", "narrative_unavailable": true, "accredited_faculties": public}
}

func toolResultError(name string, value any) error {
	row, _ := value.(map[string]any)
	if row["status"] == "empty_for_topic" || row["status"] == "no_match" || row["status"] == "not_found" {
		return failure("no_matching_data")
	}
	if name == "aau_lookup_tuition" || name == roadmapTool || name == "aau_query_course_knowledge" {
		if row["ambiguous"] == true || row["status"] == "ambiguous" || row["status"] == "ambiguous_match" ||
			row["status"] == "multiple_matches" {
			return failure("program_or_level_ambiguous")
		}
		if name == "aau_lookup_tuition" && row["status"] == "needs_crm_review" {
			return failure("tuition_needs_review")
		}
	}
	return failure("tool_error")
}

func failedResult(value any) bool {
	record, ok := value.(map[string]any)
	if !ok {
		return false
	}
	if status, present := record["status"]; present && status != "ok" && status != "success" {
		return true
	}
	for _, key := range []string{"ok", "success", "found", "matched"} {
		if record[key] == false {
			return true
		}
	}
	if record["isError"] == true || record["ambiguous"] == true {
		return true
	}
	if problem, present := record["error"]; present && problem != nil && problem != false && problem != "" {
		return true
	}
	if problems, ok := record["errors"].([]any); ok && len(problems) > 0 {
		return true
	}
	return false
}

func redact(value any, secret, scope string) any {
	switch v := value.(type) {
	case string:
		if secret != "" {
			v = strings.ReplaceAll(v, secret, "[ẩn]")
		}
		if responseDirective.MatchString(v) {
			return nil
		}
		var sanitized strings.Builder
		last := 0
		for _, match := range sensitiveText.FindAllStringIndex(v, -1) {
			start, end := match[0], match[1]
			sanitized.WriteString(v[last:start])
			if amountText.MatchString(v[start:end]) && currencySuffix.MatchString(v[end:]) {
				sanitized.WriteString(v[start:end])
			} else {
				sanitized.WriteString("[ẩn]")
			}
			last = end
		}
		sanitized.WriteString(v[last:])
		v = sanitized.String()
		if text := strings.TrimSpace(v); text != "" {
			return text
		}
	case []any:
		items := []any{}
		for _, item := range v {
			if safe := redact(item, secret, scope); safe != nil {
				items = append(items, safe)
			}
		}
		if len(items) > 0 {
			return items
		}
	case map[string]any:
		fields := map[string]any{}
		for key, item := range v {
			compact := fieldName.Replace(strings.ToLower(key))
			if (secret != "" && strings.Contains(key, secret)) || sensitiveText.MatchString(key) ||
				slices.Contains([]string{"meta", "headers", "namefull", "fullname", "namecustomer", "reasoning", "analysis", "systemprompt", "sql", "host", "url", "uri"}, compact) ||
				strings.Contains(compact, "customer") || strings.Contains(compact, "lead") ||
				strings.Contains(compact, "phone") || strings.Contains(compact, "email") || strings.Contains(compact, "token") ||
				strings.Contains(compact, "apikey") || strings.Contains(compact, "password") ||
				strings.Contains(compact, "authorization") || strings.Contains(compact, "endpoint") || strings.Contains(compact, "secret") {
				continue
			}
			if strings.Contains(compact, "session") && !publicSessionField(scope, key, item) {
				continue
			}
			if strings.Contains(compact, "credential") &&
				!(scope == "aau_query_structural_knowledge" && key == "institutional_credentials") {
				continue
			}
			if stamp, ok := item.(string); compact == "timestamp" && ok && (secret == "" || !strings.Contains(stamp, secret)) {
				if _, err := time.Parse(time.RFC3339Nano, stamp); err == nil {
					fields[key] = stamp
					continue
				}
			}
			childScope := ""
			if scope == roadmapTool && key == "roadmap_stages" {
				childScope = "roadmap_stages"
			} else if scope == courseKnowledgeTool && key == "full_program" {
				childScope = "full_program"
			} else if scope == "full_program" && key == "levels" {
				childScope = "roadmap_stages"
			} else if scope == courseKnowledgeTool && key == "goal_pathways" {
				childScope = "full_program"
			} else if scope == "full_program" && key == "stages" {
				childScope = "roadmap_stages"
			} else if scope == "aau_query_structural_knowledge" && key == "institutional_credentials" {
				var projected []any
				for _, credential := range boundedRows(item, 32) {
					projected = append(projected, pickFields(credential, "name", "issuer", "scope", "source", "verified"))
				}
				item = projected
			}
			if safe := redact(item, secret, childScope); safe != nil {
				fields[key] = safe
			}
		}
		if len(fields) > 0 {
			return fields
		}
	case bool, json.Number:
		return v
	}
	return nil
}

var fieldName = strings.NewReplacer("_", "", "-", "", " ", "")

func publicSessionField(scope, key string, value any) bool {
	switch {
	case (scope == roadmapTool || scope == "full_program") && key == "total_sessions_estimated",
		scope == "roadmap_stages" && key == "session_count_estimated":
		_, ok := value.(bool)
		return ok
	case (scope == roadmapTool || scope == "full_program") && key == "total_sessions",
		scope == "roadmap_stages" && (key == "sessions" || key == "session_count"):
		num, ok := value.(json.Number)
		n, err := num.Int64()
		return ok && err == nil && n > 0
	case scope == "roadmap_stages" && key == "sessions_basis":
		return value == "crm_class" || value == "program_ratio" || value == "hours_default"
	default:
		return false
	}
}
