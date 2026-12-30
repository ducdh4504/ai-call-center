"""Validate bounded AAU evidence and render exact program facts."""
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
SUCCESS = {"ok", "success"}
BAD_MESSAGE = re.compile(
    r"\b(?:không (?:tìm thấy|có dữ liệu|xác minh)|chưa (?:tìm thấy|có dữ liệu|xác minh)|"
    r"no (?:match|results?)|not found|ambiguous|error|lỗi)\b", re.I
)
# The voice contract expresses canonical tuition in VND. Parse supported formats in full,
# without inferring values from installments, stage fees or fallback text.
SPOKEN_VND = re.compile(r"(?:(?P<millions>[1-9][0-9]{0,2}) triệu(?: (?P<thousands>[1-9][0-9]{0,2}) nghìn)?|(?P<only_thousands>[1-9][0-9]{0,2}) nghìn) (?:đồng|vnd)", re.I)
INTEGER_VND = re.compile(r"(?P<amount>[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:\.[0-9]{3}){1,2}) (?:đồng|vnd)", re.I)
LABEL = re.compile(r"[\w][\w .&+()/–'’-]{1,92}\Z")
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
    if not read_record(value) or record.get("status") not in SUCCESS:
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


def extract_duration(value, requested_course, aspect, code="", level=""):
    standard = standard_course(value, requested_course, aspect, code)
    if standard:
        program = standard_program(standard, requested_course, require_total=not level)
        if level:
            matches = [row for row in rows(program, "levels") if same_level(row.get("name"), level)]
            if len(matches) != 1:
                return None
            row = matches[0]
            basis = row.get("sessions_basis")
            summary = session_duration(row.get("sessions"), row.get("hours"), basis, level)
            return ProgramEvidence(requested_course, duration=summary) if summary else None
        facts = standard.get("quotable_facts")
        facts = facts if isinstance(facts, dict) else {}
        estimated = facts.get("duration_hint_estimated")
        hint = facts.get("duration_hint")
        if facts.get("curation_level") != "advisor_approved" or type(estimated) is not bool or not isinstance(hint, str):
            return None
        # The first clause is the program total. The following clauses are
        # schedule examples; retain the scope of the total without quoting them.
        match = re.fullmatch(r"([1-9][0-9]{0,3}) buổi(?: \(trọn khóa(?: [1-9][0-9]? cấp độ)?"
                             r"(, chưa tính thời gian chờ khai giảng giữa các cấp độ)?\))?",
                             hint.split(";", 1)[0].strip(), re.I)
        if not match or program and (program.get("total_sessions") != int(match[1]) or
                                     program.get("total_sessions_estimated") is not estimated):
            return None
        summary = ("khoảng " if estimated else "") + f"{match[1]} buổi"
        if program and type(program.get("total_hours")) is int and program["total_hours"] > 0:
            summary += f", tương đương {program['total_hours']} giờ"
        if match[2]:
            summary += ", chưa tính thời gian chờ giữa các cấp độ"
        return ProgramEvidence(requested_course, duration=summary)
    if level:
        return None
    record, _ = fact_identity(value, requested_course, code)
    if not record:
        return None
    content = record.get("spoken_content")
    if not isinstance(content, str):
        return None
    if not same_label(record.get("aspect"), aspect) or len(content) > 1900:
        return None
    # Accept a single explicit duration, not a curriculum paragraph, timetable, or stage-level duration.
    match = re.fullmatch(r"(?:Thời (?:gian|lượng) (?:học|đào tạo)(?: của khóa học)?(?: là)?[: ]+)?"
                         r"((?:[1-9][0-9]{0,2}|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười) "
                         r"(?:buổi|giờ|ngày|tuần|tháng|năm)(?: học)?)(?: \((trọn khóa)\))?\.?", content.strip(), re.I)
    if match:
        return ProgramEvidence(public_label(record["course_name"]), duration=match[1] + (" cho trọn khóa" if match[2] else ""))
    return None


def program_key(text):
    # Keep Vietnamese accents. Unaccented or fuzzy names are not canonical matches.
    text = unicodedata.normalize("NFC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+", text))


def public_label(value):
    if not isinstance(value, str):
        return None
    value = " ".join(unicodedata.normalize("NFC", value).replace("_", " ").split())
    if not LABEL.fullmatch(value) or UNSAFE_LABEL.search(value) or BAD_MESSAGE.search(value):
        return None
    return value


def rejected_result(record):
    if any(record.get(key) is False for key in ("ok", "success", "found", "matched", "verified")):
        return True
    if any(record.get(key) for key in ("error", "errors", "isError", "ambiguous", "candidates", "matches", "alternatives")):
        return True
    if "status" in record and record["status"] not in ("ok", "success"):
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
    canonical = public_label(record.get("course_name"))
    if tool == TUITION:
        if record.get("pricing_type") not in PRICING_TYPES:
            return None
        amount = amount_vnd(record.get("primary_fee_spoken"))
        return ProgramEvidence(canonical, tuition_vnd=amount, code=program_code(record.get("course_code")),
                               priced_level=level) if amount else None

    stages = record.get("roadmap_stages")
    sequential = record.get("is_sequential_roadmap")
    if (type(sequential) is not bool or not isinstance(stages, list) or not 1 <= len(stages) <= 96
            or sequential and record.get("pricing_type") == "elective_modules"):
        return None
    labels = []
    levels = []
    seen = {}
    codes = set()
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
                 if isinstance(raw_label, str) and public_label(raw_label.replace(":", " ").replace(",", " ")) else None)
        identifier = program_code(stage.get("stage_code") or stage.get("level_code"))
        if not label or identifier and identifier in codes:
            return None
        key = program_key(label)
        if key in seen and (sequential or not identifier or not seen[key]):
            return None
        seen[key] = identifier
        codes.add(identifier)
        labels.append(label)
        levels.append((label, identifier))
    return ProgramEvidence(canonical, stages=tuple(labels) if sequential else (),
                           code=program_code(record.get("course_code")), levels=tuple(levels))


def render_program(evidence, limit):
    return render_program_details(evidence, limit)[0]


def render_program_details(evidence, limit, omit_options=()):
    if not evidence or len({program_key(item.course) for item in evidence}) != 1:
        return "", ()
    amounts = {item.tuition_vnd for item in evidence if item.tuition_vnd is not None}
    roadmaps = {item.stages for item in evidence if item.stages}
    durations = {item.duration for item in evidence if item.duration}
    options = {item.levels for item in evidence if item.levels and not item.stages}
    codes = {item.code for item in evidence if item.code}
    if max(len(amounts), len(roadmaps), len(durations), len(codes), len(options)) > 1 or not (amounts or roadmaps or durations or options):
        return "", ()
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
    spoken = ()
    if options:
        labels = list(dict.fromkeys(label for label, _ in next(iter(options)) if label not in omit_options))
        if not labels:
            note = "Em đã nêu hết các lựa chọn trong danh mục này."
            text = f"{text} {note}" if amounts or durations else note
            return (text, ()) if len(text) <= limit else ("", ())
        if len(labels) == 1 and same_label(labels[0], course):
            note = "Danh mục ghi nhận khóa này dưới dạng một lựa chọn."
            text = f"{text} {note}" if amounts or durations else note
            return (text, tuple(labels)) if len(text) <= limit else ("", ())
        qualifier = "lựa chọn khác như " if omit_options else "lựa chọn như "
        prefix = text + (" Có các " if amounts or durations else " có các ") + qualifier
        choices = [re.sub(r"^" + re.escape(course) + r"\s+", "", label, count=1, flags=re.I)
                   for label in labels]
        while choices and len(prefix + " và ".join(choices) + ".") > limit:
            choices.pop()
        if choices:
            text = prefix + " và ".join(choices) + "."
            spoken = tuple(labels[:len(choices)])
        elif not (amounts or durations):
            return "", ()
    return (text, spoken) if len(text) <= limit else ("", ())


def same_label(left, right):
    return bool(public_label(left) and public_label(right) and program_key(left) == program_key(right))


def same_level(left, right):
    return isinstance(left, str) and isinstance(right, str) and same_label(
        left.replace(":", " ").replace(",", " "), right.replace(":", " ").replace(",", " "))


def standard_course(value, course, aspect, code):
    record = read_record(value)
    if not record or record.get("status") not in SUCCESS or not isinstance(record.get("canonical"), dict):
        return None
    canonical = record["canonical"]
    anchor = record.get("crm_anchor")
    anchor = anchor if isinstance(anchor, dict) else {}
    if not any(same_label(name, course) for name in
               (record.get("course"), canonical.get("name"), canonical.get("canonical_name_vi"), anchor.get("group_name"))):
        return None
    # A mode-specific code must be returned explicitly. A CRM group anchor
    # alone cannot substitute for a different canonical code.
    returned = program_code(canonical.get("code"))
    if code and (not returned or returned.upper() != code.upper()):
        return None
    aspects = record.get("aspects_requested")
    if not isinstance(aspects, list) or len(aspects) != 1 or not same_label(aspects[0], aspect):
        return None
    return record


def standard_program(record, course, *, require_total=True):
    program = record.get("full_program")
    code = program_code(record["canonical"].get("code"))
    if (isinstance(program, dict) and (not require_total or program.get("available") is True) and code
            and program_code(program.get("program_code")).upper() == code.upper()
            and same_label(program.get("program_name"), course)):
        return program
    return {}


def session_duration(sessions, hours, basis, level):
    if type(sessions) is not int or sessions < 1 or basis not in ("crm_class", "program_ratio", "hours_default"):
        return ""
    text = ("khoảng " if basis != "crm_class" else "") + f"{sessions} buổi cho học phần {level}"
    if type(hours) is int and hours > 0:
        text += f", tương đương {hours} giờ"
    return text


def certificate_reference(record, course, level):
    matrix = [row for row in rows(record, "level_certificates") if row.get("source") == "crm"]
    if level:
        matches = [row for row in matrix if same_level(row.get("level_name"), level)]
        if len(matches) == 1 and (name := reference_text(matches[0].get("certificate_name"))):
            return f"Chứng chỉ của học phần {level} là {name}."
        return ""
    cert = read_record(record.get("certificate"))
    if not cert or cert.get("status") not in SUCCESS or cert.get("curation_level") != "crm_verified" or cert.get("is_template") is not False:
        return ""
    leaf = cert.get("certificate_leaf")
    name = reference_text(leaf.get("text")) if isinstance(leaf, dict) else ""
    if not name:
        return ""
    if same_label(cert.get("course"), course):
        return f"Chứng chỉ của khóa này là {name}."
    levels = rows(standard_program(record, course), "levels")
    if (levels and same_level(cert.get("course"), levels[-1].get("name"))
            and any(same_level(row.get("level_name"), cert.get("course"))
                    and row.get("certificate_name") == name for row in matrix)):
        return f"Ở học phần cuối, chứng chỉ được ghi là {name}."
    return ""


def rows(record, key):
    items = record.get(key)
    return [item for item in items[:32] if isinstance(item, dict)] if isinstance(items, list) else []


def course_names(items, field):
    names = {}
    for item in items:
        label = public_label(item.get(field))
        if label and not rejected_result(item):
            names.setdefault(program_key(label), label)
    return list(names.values())


def reference_text(value):
    if isinstance(value, str) and 0 < len(value.strip()) <= 1900 and not BAD_MESSAGE.search(value):
        return " ".join(value.split())
    return ""


def curriculum_excerpts(record, course, level):
    target = level or course
    for row in rows(record, "blocks"):
        if (row.get("aspect") != "curriculum" or row.get("curation_status") != "advisor_curated"
                or row.get("source") not in ("advisor_curated", "manual_editor")):
            continue
        text = reference_text(row.get("excerpt"))
        if not text:
            continue
        title = row.get("title")
        subject = re.sub(r"^\[[^\]]+\]\s*", "", title) if isinstance(title, str) else ""
        if row.get("tier") == "TIER_2_PROGRAM" and not level:
            yield text
            continue
        if row.get("tier") != "TIER_3_DETAIL":
            continue
        if level and not same_level(subject, target):
            continue
        if not level and same_label(subject, course):
            # A program-titled curated block may introduce a long list of examples.
            # Retain the complete introductory claim and its qualifiers without reading the list.
            introduction = re.match(r"^[-·]?\s*Nội dung (?:khóa học|học)\s*:\s*([^.!?;]{1,150}?)\s+như\s*:",
                                    text, re.I)
            if introduction:
                yield introduction[1].strip() + "."
        # An L4 detail block can describe a single module. Only use it for a
        # program when its title or its own opening sentence names the program.
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            sentence = re.sub(r"^(?:Nội dung:\s*)?[-·]\s*", "", sentence, flags=re.I)
            if not sentence.endswith(".") or "..." in sentence:
                continue
            if (not level and f" {program_key(target)} " in f" {program_key(sentence)} ") or (
                    same_level(subject, target) and sentence.startswith(("Chương trình ", "Khóa học ", "Học viên "))):
                yield sentence


def scoped_course_excerpts(record, course, level, aspects):
    """Retain curated subject-attributed content without inventing a module structure."""
    for row in rows(record, "blocks"):
        aspect = row.get("aspect")
        if (not isinstance(aspect, str) or program_key(aspect) not in aspects
                or row.get("curation_status") != "advisor_curated"
                or row.get("source") not in ("advisor_curated", "manual_editor", "crm")):
            continue
        title = row.get("title")
        title = re.sub(r"^\[[^\]]+\]\s*", "", title) if isinstance(title, str) else ""
        program_scope = not level and (row.get("tier") == "TIER_2_PROGRAM" or same_label(title, course))
        if not program_scope and not (level and same_level(title, level)):
            continue
        if text := reference_text(row.get("excerpt")):
            yield text


def course_reference(value, args, course="", code="", level=""):
    course = course or args.get("course_name")
    aspect = args.get("aspect")
    standard = standard_course(value, course, aspect, code)
    if standard:
        if aspect in ("chứng chỉ", "văn bằng"):
            if text := certificate_reference(standard, course, level):
                return {"course": course, "aspect": aspect, "verified_text": text}, ""
        elif aspect in ("giáo trình", "nội dung học", "nội dung khóa học"):
            excerpts = tuple(dict.fromkeys(curriculum_excerpts(standard, course, level)))
            scoped = tuple(dict.fromkeys(scoped_course_excerpts(standard, course, level, {"curriculum"})))
            if excerpts or scoped:
                return {"course": course, "aspect": aspect, "excerpts": excerpts,
                        "scoped_excerpts": scoped}, ""
        elif aspect in ("điều kiện đầu vào", "đối tượng học viên"):
            scoped = tuple(dict.fromkeys(scoped_course_excerpts(standard, course, level,
                {"mô tả đối tượng", "mô tả chân dung đối tượng", "đối tượng học viên",
                 "target audience", "suitability", "admission requirements"})))
            goals = tuple(dict.fromkeys(
                goal for path in rows(standard, "goal_pathways") if not level
                and (goal := public_label(path.get("goal"))) and not rejected_result(path)
                and any(same_label(stage.get("name"), course)
                        or same_label(stage.get("name"), standard["canonical"].get("canonical_name_vi"))
                        for stage in rows(path, "stages"))))
            if scoped or goals:
                return {"course": course, "aspect": aspect, "scoped_excerpts": scoped,
                        "audience_pathways": goals}, ""
        return {}, "course_evidence_unrelated"
    if level:
        return {}, "program_evidence_unverified"
    record, failure = fact_identity(value, course, code)
    if failure:
        return {}, failure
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
        for row in rows(value, "sections"):
            if not rejected_result(row):
                texts.append(reference_text(row.get("content")))
        result = {"academic_reference": list(dict.fromkeys(text for text in texts if text))} if any(texts) else {}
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
