"""Parse affirmative AAU voice results and render program facts without an LLM."""
from dataclasses import dataclass
import re
import unicodedata

TUITION = "aau_lookup_tuition"
ROADMAP = "aau_get_program_roadmap_and_levels"
ADMISSIONS = "aau_lookup_admissions"
PROGRAM_FACT_TOOLS = {TUITION, ROADMAP, ADMISSIONS}
DISCOVERY = "aau_discover_courses_by_topic"
ACADEMY_MATCH = "aau_match_academy_by_goal"
ACADEMY_PROGRAMS = "aau_list_programs_by_academy"
COURSE_KNOWLEDGE = "aau_query_course_knowledge"
STRUCTURAL_KNOWLEDGE = "aau_query_structural_knowledge"
PLAYBOOKS = "aau_query_consult_playbooks"

PRICING_TYPES = {"single_package", "sequential_roadmap"}
BAD_MESSAGE = re.compile(
    r"\b(?:không (?:tìm thấy|có dữ liệu|xác minh)|chưa (?:tìm thấy|có dữ liệu|xác minh)|"
    r"no (?:match|results?)|not found|ambiguous|error|lỗi)\b", re.I
)
# The voice contract expresses canonical tuition in VND. Parse supported formats in full,
# without inferring values from installments, stage fees or fallback text.
SPOKEN_VND = re.compile(r"(?:(?P<millions>[1-9][0-9]{0,2}) triệu(?: (?P<thousands>[1-9][0-9]{0,2}) nghìn)?|(?P<only_thousands>[1-9][0-9]{0,2}) nghìn) (?:đồng|vnd)", re.I)
INTEGER_VND = re.compile(r"(?P<amount>[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:\.[0-9]{3}){1,2}) (?:đồng|vnd)", re.I)
LABEL = re.compile(r"[\w][\w .&+()/–-]{1,92}\Z")
UNSAFE_LABEL = re.compile(r"khuyến mãi|giảm giá|chỗ trống|sĩ số|chi nhánh|https?://|ignore|bỏ qua|học phí", re.I)


@dataclass(frozen=True)
class ProgramEvidence:
    course: str
    tuition_vnd: int | None = None
    stages: tuple[str, ...] = ()
    code: str = ""
    duration: str = ""
    levels: tuple[tuple[str, str], ...] = ()
    priced_level: str = ""


def program_code(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{1,19}", value) else ""


def fact_identity(value, course, code="", level=""):
    record = value[0] if isinstance(value, list) and len(value) == 1 else value
    if not isinstance(record, dict):
        return None, "program_evidence_unverified"
    if (record.get("status") in ("ambiguous", "ambiguous_match", "multiple_matches")
            or any(record.get(key) for key in ("ambiguous", "candidates", "matches", "alternatives", "programs", "courses", "results"))):
        return None, "program_or_level_ambiguous"
    if not read_record(value) or record.get("status") != "ok":
        return None, "program_evidence_unverified"
    returned_codes = {program_code(record.get(key)).upper() for key in ("course_code", "group_code")} - {""}
    if not same_label(record.get("course_name"), course) or (code and returned_codes and code.upper() not in returned_codes):
        return None, "program_identity_mismatch"
    if level:
        returned_level = record.get("level_name")
        if not isinstance(returned_level, str) or not same_label(returned_level.replace(":", " "), level.replace(":", " ")):
            return None, "program_or_level_ambiguous"
    if not level and record.get("level_name"):
        return None, "program_or_level_ambiguous"
    source = record.get("attribution")
    if not isinstance(source, dict) or source.get("verified") is not True:
        return None, "program_evidence_unverified"
    return record, ""


def program_failure(tool, value, course, code="", level=""):
    record, failure = fact_identity(value, course, code, level)
    if failure:
        return failure
    if tool == TUITION:
        if record.get("pricing_type") == "needs_crm_review":
            return "tuition_needs_review"
        if not amount_vnd(record.get("primary_fee_spoken")):
            return "tuition_missing"
    return "program_evidence_unverified"


def extract_duration(value, requested_course, aspect, code=""):
    record, _ = fact_identity(value, requested_course, code)
    if not record:
        return None
    source = record.get("attribution")
    content = record.get("spoken_content")
    if not isinstance(source, dict) or source.get("verified") is not True or not isinstance(content, str):
        return None
    if not same_label(record.get("aspect"), aspect) or len(content) > 175:
        return None
    # Accept a single explicit duration, not a curriculum paragraph, timetable, or stage-level duration.
    match = re.fullmatch(r"(?:Thời (?:gian|lượng) (?:học|đào tạo)(?: của khóa học)?(?: là)?[: ]+)?"
                         r"((?:[1-9][0-9]{0,2}|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười) "
                         r"(?:buổi|giờ|ngày|tuần|tháng|năm)(?: học)?)\.?", content.strip(), re.I)
    if match:
        return ProgramEvidence(public_label(record["course_name"]), duration=match[1])
    return None


def program_key(text):
    # Keep Vietnamese accents. Unaccented or fuzzy names are not canonical matches.
    text = unicodedata.normalize("NFC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+", text))


def public_label(value):
    if not isinstance(value, str):
        return None
    value = " ".join(value.replace("_", " ").split())
    if not LABEL.fullmatch(value) or UNSAFE_LABEL.search(value) or BAD_MESSAGE.search(value):
        return None
    return value


def rejected_result(record):
    if any(record.get(key) is False for key in ("ok", "success", "found", "matched", "verified")):
        return True
    if any(record.get(key) for key in ("error", "errors", "isError", "ambiguous", "candidates", "matches", "alternatives")):
        return True
    if "status" in record and record["status"] != "ok":
        return True
    return any(isinstance(record.get(key), str) and BAD_MESSAGE.search(record[key])
               for key in ("message", "reason", "detail"))


def read_record(value):
    # The Go gateway returns structuredContent directly or an array of decoded MCP text blocks.
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    return value if isinstance(value, dict) and not rejected_result(value) else None


def amount_vnd(value):
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    match = SPOKEN_VND.fullmatch(value)
    if match:
        return 1_000_000 * int(match["millions"] or 0) + 1_000 * int(match["thousands"] or match["only_thousands"] or 0)
    match = INTEGER_VND.fullmatch(value)
    return int(match["amount"].replace(".", "")) if match else None


def extract_program(tool, value, requested_course, code="", level=""):
    record, _ = fact_identity(value, requested_course, code, level)
    if not record or tool not in {TUITION, ROADMAP}:
        return None
    if any(record.get(key) for key in ("message", "reason", "detail", "programs", "courses", "results")):
        return None
    provenance = record.get("attribution")
    if not isinstance(provenance, dict) or provenance.get("verified") is not True:
        return None
    canonical = public_label(record.get("course_name"))
    requested = public_label(requested_course)
    if not canonical or not requested or program_key(canonical) != program_key(requested):
        return None
    if record.get("pricing_type") not in PRICING_TYPES:
        return None
    if tool == TUITION:
        amount = amount_vnd(record.get("primary_fee_spoken"))
        return ProgramEvidence(canonical, tuition_vnd=amount, code=program_code(record.get("course_code")),
                               priced_level=level) if amount else None

    stages = record.get("roadmap_stages")
    sequential = record.get("is_sequential_roadmap")
    if type(sequential) is not bool or not isinstance(stages, list) or not 1 <= len(stages) <= 96:
        return None
    labels = []
    levels = []
    seen = set()
    last_order = 0
    for stage in stages:
        if not isinstance(stage, dict) or rejected_result(stage) or type(stage.get("stage_order")) is not int:
            return None
        order = stage["stage_order"]
        if order < 1 or (sequential and order <= last_order):
            return None
        # AAU stage_order is a curriculum position and can legitimately have gaps.
        last_order = order
        raw_label = stage.get("stage_name")
        label = (" ".join(raw_label.replace("_", " ").split())
                 if isinstance(raw_label, str) and public_label(raw_label.replace(":", " ")) else None)
        if not label or program_key(label) in seen:
            return None
        seen.add(program_key(label))
        labels.append(label)
        levels.append((label, program_code(stage.get("stage_code") or stage.get("level_code"))))
    return ProgramEvidence(canonical, stages=tuple(labels) if sequential else (),
                           code=program_code(record.get("course_code")), levels=tuple(levels))


def render_program(evidence, limit):
    if not evidence or len({program_key(item.course) for item in evidence}) != 1:
        return ""
    amounts = {item.tuition_vnd for item in evidence if item.tuition_vnd is not None}
    roadmaps = {item.stages for item in evidence if item.stages}
    durations = {item.duration for item in evidence if item.duration}
    options = {item.levels for item in evidence if item.levels and not item.stages}
    codes = {item.code for item in evidence if item.code}
    if max(len(amounts), len(roadmaps), len(durations), len(codes), len(options)) > 1 or not (amounts or roadmaps or durations or options):
        return ""
    course = evidence[0].course
    text = course if program_key(course).startswith(("khóa ", "chương trình ")) else f"Khóa {course}"
    if amounts:
        amount = next(iter(amounts))
        spoken = f"{amount // 1_000_000} triệu đồng" if amount % 1_000_000 == 0 else f"{amount:,}".replace(",", ".") + " đồng"
        priced_level = next((item.priced_level for item in evidence if item.priced_level), "")
        if priced_level:
            text += f", học phí của học phần {priced_level} là {spoken}."
        else:
            text += f" có học phí chuẩn là {spoken}."
    if durations:
        prefix = " Thời lượng học là " if amounts else " có thời lượng học là "
        text += prefix + next(iter(durations)) + "."
    if roadmaps:
        names = next(iter(roadmaps))
        prefix = text + " Lộ trình" if amounts or durations else text + " có lộ trình"
        listed = ", ".join(names[:-1]) + " và " + names[-1] if len(names) > 1 else names[0]
        expanded = prefix + " gồm " + listed + "."
        shortened = prefix + " bắt đầu từ " + names[0] + "."
        text = expanded if len(expanded) <= limit else shortened
    if options:
        labels = next(iter(options))
        prefix = text + " Có các lựa chọn như " if amounts or durations else text + " có các lựa chọn như "
        choices = [re.sub(r"^" + re.escape(course) + r"\s+", "", label, count=1, flags=re.I)
                   for label, _ in labels[:2]]
        expanded = prefix + " và ".join(choices) + "."
        text = expanded if len(expanded) <= limit else prefix + choices[0] + "."
    return text if len(text) <= limit else ""


def same_label(left, right):
    return bool(public_label(left) and public_label(right) and program_key(left) == program_key(right))


def rows(record, key):
    items = record.get(key)
    return [item for item in items[:32] if isinstance(item, dict)] if isinstance(items, list) else []


def course_names(items, field):
    names = {}
    for item in items:
        label = public_label(item.get(field))
        if label and not rejected_result(item):
            names.setdefault(program_key(label), label)
    return list(names.values())[:5]


def reference_text(value):
    if isinstance(value, str) and 0 < len(value.strip()) <= 900 and not BAD_MESSAGE.search(value):
        return " ".join(value.split())
    return ""


def course_reference(value, args, course="", code=""):
    course = course or args.get("course_name")
    record, failure = fact_identity(value, course, code)
    if failure:
        return {}, failure
    aspect = args.get("aspect")
    if not same_label(record.get("aspect"), aspect):
        return {}, "course_evidence_unrelated"
    content = reference_text(record.get("spoken_content"))
    source = reference_text(record["attribution"].get("source"))
    if not source:
        return {}, "program_evidence_unverified"
    if not content:
        return {}, "course_evidence_unrelated"
    # Attribution describes the RAG pipeline, not the relevance of its excerpt.
    # The caller must separately check the excerpt against the program and aspect.
    return {"course": public_label(record["course_name"]), "aspect": aspect, "excerpt": content}, ""


def discovery_reference(record, args):
    if not same_label(record.get("topic"), args.get("topic")):
        return {}
    courses = course_names(rows(record, "candidates"), "course")
    if not courses:
        return {}
    result = {"courses": courses}
    add_codes(result, rows(record, "candidates"), "course", "course_code")
    add_codes(result, rows(record, "candidates"), "course", "group_code", "group_codes")
    city = public_label(record.get("city"))
    if city and same_label(city, args.get("city")):
        candidates = rows(record, "candidates")
        local = [name for name in courses if any(
            row.get("declared_in_city") is True and not rejected_result(row)
            and same_label(row.get("course"), name)
            and any(same_label(candidate.get("course"), name)
                    and candidate.get("group_code") == row.get("group_code") for candidate in candidates)
            for row in rows(record, "regional_feasibility")
        )]
        if local:
            result["city"], result["listed_in_city"] = city, local
    return result


def add_codes(result, items, label, code_field, output_field="course_codes"):
    for name in result["courses"]:
        codes = {}
        for item in items:
            if same_label(item.get(label), name) and not rejected_result(item):
                if code := program_code(item.get(code_field)):
                    codes.setdefault(code.upper(), code)
        if len(codes) == 1:
            result.setdefault(output_field, {})[name] = next(iter(codes.values()))
        elif len(codes) > 1 and name not in result.get("ambiguous_courses", ()):
            result.setdefault("ambiguous_courses", []).append(name)


def consultation_reference(tool, value, args):
    """Project the public fields specific to each reference tool's contract."""
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    if not isinstance(value, dict) or value.get("status") not in ("ok", "success"):
        return {}
    # A candidate list is the expected discovery payload. Exact lookup ambiguity
    # remains a rejection, as do explicit error and ambiguity markers here.
    status = {key: field for key, field in value.items() if tool != DISCOVERY or key != "candidates"}
    if rejected_result({**status, "status": "ok"}):
        return {}
    if tool == DISCOVERY:
        return discovery_reference(value, args)
    if tool == ACADEMY_MATCH:
        academy = value.get("matched_academy")
        name = public_label(academy.get("name")) if isinstance(academy, dict) and academy.get("is_active") is True else None
        if name:
            items = rows(value, "featured_programs")
            result = {"academy": name, "courses": course_names(items, "name")}
            add_codes(result, items, "name", "code")
            return result
    if tool == ACADEMY_PROGRAMS and same_label(value.get("academy"), args.get("academy_name")):
        courses = course_names(rows(value, "programs"), "course_name")
        if courses:
            result = {"academy": value["academy"], "courses": courses}
            add_codes(result, rows(value, "programs"), "course_name", "course_code")
            add_codes(result, rows(value, "programs"), "course_name", "group_code", "group_codes")
            return result
    if tool == COURSE_KNOWLEDGE:
        return course_reference(value, args)[0]
    if tool == STRUCTURAL_KNOWLEDGE:
        if args.get("topic") and value.get("topic_requested", args["topic"]) != args["topic"]:
            return {}
        texts = [reference_text(value.get(field)) for field in ("spoken_content", "spoken_summary", "answer", "summary")]
        for row in rows(value, "sections")[:3]:
            if not rejected_result(row):
                texts.append(reference_text(row.get("content")))
        result = {"academic_reference": [text for text in texts if text][:3]} if any(texts) else {}
        credentials = course_names(rows(value, "institutional_credentials"), "name")
        if credentials:
            result["credentials"] = credentials
        if args.get("topic") in ("organization_structure", "all"):
            faculties = course_names(rows(value, "accredited_faculties"), "name")
            if faculties:
                result["faculties"] = faculties
        return result
    if tool == PLAYBOOKS:
        guidance = [reference_text(row.get("content")) for row in rows(value, "playbooks")[:3]
                    if not rejected_result(row)]
        if any(guidance):
            return {"consultation_guidance": [text for text in guidance if text]}
    # Admissions class recommendations have neither a verified exact program
    # identity nor a contract for spoken schedules, seats or location claims.
    return {}
