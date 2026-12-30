"""Project Gateway responses into facts, candidates and bounded public text."""
from dataclasses import dataclass, replace
import re

from src import grounding as g
from src.agent_context import Program, Provenance, now_ms

MAX_SPOKEN = 175
UNSAFE = re.compile(r"[{}\[\]`<>@]|\b(?:https?://|tool_call|jsonrpc|aau_[a-z_]+|chi nhánh|campus|"
                    r"khuyến mãi|giảm giá|ưu đãi|chỗ trống|sĩ số|cam kết|bảo đảm|đảm bảo|chắc chắn có việc|được nhận việc)\b", re.I)
EXCERPT_LIMIT = re.compile(r"\b(?:học phí|chi phí|trả góp|mức phí|triệu đồng|nghìn đồng|khai giảng|lịch học|"
                           r"lịch lớp|học vào|buổi/tuần|\d{1,2}h\d{0,2})\b|[₫$€]|\d{8,}|\[ẩn\]", re.I)
UNCURATED_LIMIT = re.compile(r"\d|\b(?:chứng chỉ|văn bằng|tuyển sinh|lộ trình|cấp độ|chặng|"
                             r"(?:một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười) (?:buổi|giờ|tiết|ngày|tuần|tháng))\b", re.I)


@dataclass(frozen=True)
class Result:
    fact: str
    source: Provenance | None = None
    failure: str = ""
    identity: Program | None = None
    candidate: Program | None = None
    programs: tuple[Program, ...] = ()
    academy: str = ""
    structured: g.ProgramEvidence | None = None
    text: str = ""
    passages: tuple[str, ...] = ()
    guidance: tuple[str, ...] = ()

    def summary(self):
        return {"fact": self.fact, "failure": self.failure, "verified": bool(self.structured or self.text),
                "identity": self.identity.name if self.identity else "",
                "candidate": self.candidate.name if self.candidate else "",
                "options": [option.name for option in self.programs], "academy": self.academy,
                "passages": self.passages, "guidance": self.guidance}


def safe(text, contains_key):
    return bool(text and len(text) <= MAX_SPOKEN and not UNSAFE.search(text) and not contains_key(text))


def source_from(name, wire):
    lookup = wire.get("lookup") or {}
    if not isinstance(lookup, dict):
        return None
    now = now_ms()
    retrieved = lookup.get("retrieved_at_ms", now)
    expiry = lookup.get("fresh_until_ms", now + 120_000)
    if type(expiry) is not int or type(retrieved) is not int or expiry <= max(now, retrieved):
        return None
    return Provenance(name, retrieved, min(expiry, now + 300_000))


def identity_from_standard(record, source):
    canonical = record["canonical"]
    name = g.public_label(canonical.get("canonical_name_vi"))
    code = g.program_code(canonical.get("code"))
    anchor = record.get("crm_anchor")
    anchor = anchor if isinstance(anchor, dict) else {}
    group = g.program_code(anchor.get("group_code"))
    if group and code.upper() == group.upper() and g.same_label(anchor.get("group_name"), name):
        return Program(name, source, group_code=group)
    return Program(name, source, course_code=code)


def close_candidate(value, requested, aspect, source):
    record = g.read_record(value) or {}
    canonical = record.get("canonical")
    name = g.public_label(canonical.get("canonical_name_vi")) if isinstance(canonical, dict) else ""
    code = g.program_code(canonical.get("code")) if name else ""
    standard = g.standard_course(value, name, aspect, code) if name and code else None
    if not standard or g.same_label(name, requested):
        return None
    identity = identity_from_standard(standard, source)
    full = record.get("full_program")
    if identity.group_code or (isinstance(full, dict) and full.get("available") is True and
            g.same_label(full.get("program_name"), name) and g.program_code(full.get("program_code")).upper() == code.upper()):
        return identity
    return None


def compatible(first, second):
    return (g.same_label(first.name, second.name)
            and not any(left and right and left.upper() != right.upper() for left, right in (
                (first.course_code, second.course_code), (first.group_code, second.group_code))))


def merge_identity(first, second):
    if first and first.source.fresh():
        inherited = any(old and not new for old, new in ((first.course_code, second.course_code),
                        (first.group_code, second.group_code), (first.levels, second.levels)))
        source = replace(second.source, fresh_until=min(first.source.fresh_until, second.source.fresh_until)) if inherited else second.source
        return Program(second.name, source, second.course_code or first.course_code,
                       second.group_code or first.group_code, second.levels or first.levels)
    return second


def catalog_result(operation, reference, state, source, contains_key):
    names = reference.get("courses", ())
    ambiguous = reference.get("ambiguous_courses", ())
    programs = tuple(Program(name, source, reference.get("course_codes", {}).get(name, ""),
                             reference.get("group_codes", {}).get(name, "")) for name in names[:5]
                     if safe(name, contains_key) and not any(g.same_label(name, label) for label in ambiguous))
    academy = reference.get("academy", "")
    if not safe(academy, contains_key):
        academy = ""
    if operation.tool == g.ACADEMY_MATCH:
        # Featured courses of a broad academy do not verify fit to the caller's specific field.
        return Result(operation.fact, source, "academy_match_needs_course_evidence", academy=academy)
    result = Result(operation.fact, source, programs=programs, academy=academy)
    if operation.fact == "discovery":
        return result if programs or academy else Result(operation.fact, source, "no_matching_data")
    subject = state.requested
    identity = next((program for program in programs if g.same_label(program.name, subject)), None)
    if not identity or state.verified and state.verified.source.fresh() and not compatible(state.verified, identity):
        return Result(operation.fact, source, "program_identity_mismatch")
    if operation.fact == "location":
        city = reference.get("city", "")
        if not (g.same_label(city, state.city) and any(g.same_label(identity.name, label)
                                                      for label in reference.get("listed_in_city", ()))):
            return Result(operation.fact, source, "location_unverified", identity=identity)
        text = f"Dạ, danh mục có khóa {identity.name} tại {city}."
    else:
        text = f"Dạ, em đã tìm thấy khóa {identity.name} trong danh mục."
    return Result(operation.fact, source, identity=identity, text=text if safe(text, contains_key) else "")


def interpret(operation, wire, state, contains_key):
    fact, tool, args = operation.fact, operation.tool, operation.args
    if wire.get("failure"):
        return Result(fact, failure=wire["failure"])
    source = source_from(tool, wire)
    if not source:
        return Result(fact, failure="program_reference_expired")
    value = wire.get("content")
    course = state.requested
    prior = state.verified if state.verified and state.verified.source.fresh() else None
    code = (prior.course_code or prior.group_code) if prior else ""
    if tool in {g.DISCOVERY, g.ACADEMY_MATCH, g.ACADEMY_PROGRAMS}:
        return catalog_result(operation, g.consultation_reference(tool, value, args), state, source, contains_key)
    if tool in {g.ROADMAP, g.TUITION}:
        level = state.level if tool == g.TUITION else ""
        structured = g.extract_program(tool, value, course, code, level)
        if not structured:
            return Result(fact, source, g.program_failure(tool, value, course, code, level))
        record, _ = g.fact_identity(value, course, code, level)
        identity = Program(structured.course, source, structured.code, g.program_code(record.get("group_code")),
                           tuple(name for name, _ in structured.levels))
        return Result(fact, source, identity=identity, structured=structured)
    if tool == g.COURSE_KNOWLEDGE:
        aspect = args["aspect"]
        standard = g.standard_course(value, course, aspect, code)
        record, _ = g.fact_identity(value, course, code)
        identity = (identity_from_standard(standard, source) if standard else
                    Program(course, source, g.program_code(record.get("course_code")),
                            g.program_code(record.get("group_code"))) if record else None)
        if fact == "duration":
            duration = g.extract_duration(value, course, aspect, code, state.level)
            if duration:
                return Result(fact, source, identity=identity, structured=duration)
        else:
            ref, failure = g.course_reference(value, args, course, code, state.level)
            curated = bool(ref.get("verified_text") or ref.get("excerpts"))
            excerpts = ((ref["verified_text"],) if ref.get("verified_text") else ref.get("excerpts")
                        or re.split(r"(?<=[.!?])\s+", ref.get("excerpt", ""))[:4])
            allowed = tuple(item for item in excerpts if safe(item, contains_key) and not EXCERPT_LIMIT.search(item)
                            and (curated or not UNCURATED_LIMIT.search(item)))
            if curated and len(allowed) == 1:
                return Result(fact, source, identity=identity, text=allowed[0])
            if allowed and (curated or len(allowed) > 1):
                return Result(fact, source, "excerpt_selection_required", identity, passages=allowed)
            if fact == "overview" and standard and identity:
                text = f"Dạ, em đã xác minh khóa {identity.name}."
                if safe(text, contains_key):
                    return Result(fact, source, identity=identity, text=text)
            if failure == "program_or_level_ambiguous":
                return Result(fact, source, failure)
        candidate = close_candidate(value, course, aspect, source) if not (state.level or prior or identity) else None
        return Result(fact, source, "duration_unverified" if fact == "duration" else "course_evidence_unrelated",
                      identity=identity if standard else None, candidate=candidate)
    ref = g.consultation_reference(tool, value, args)
    if tool == g.STRUCTURAL_KNOWLEDGE and operation.fact == "discovery" and ref.get("faculties"):
        labels = [name for name in ref["faculties"] if safe(name, contains_key)][:2]
        if labels:
            text = f"Dạ, danh mục có các lĩnh vực như {' và '.join(labels)}."
            if safe(text, contains_key):
                return Result(fact, source, text=text)
    if tool == g.STRUCTURAL_KNOWLEDGE and fact == "structural" and ref.get("credentials"):
        labels = [name for name in ref["credentials"] if safe(name, contains_key)][:2]
        if labels:
            text = f"Danh mục học viện ghi nhận {' và '.join(labels)}."
            if safe(text, contains_key):
                return Result(fact, source, text=text)
    if tool == g.PLAYBOOKS:
        guidance = tuple(text for text in ref.get("consultation_guidance", ()) if safe(text, contains_key)
                         and not EXCERPT_LIMIT.search(text) and not UNCURATED_LIMIT.search(text))
        if guidance:
            return Result(fact, source, "guidance_for_clarification", guidance=guidance)
    return Result(fact, source, "reference_needs_clarification" if ref else "no_matching_data")
