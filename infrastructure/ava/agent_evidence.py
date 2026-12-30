"""Project Gateway responses into facts, candidates and bounded public text."""
from dataclasses import asdict, dataclass, field, replace
import re

from src import grounding as g
from src.agent_context import Program, Provenance, caller_value, contains_topic, now_ms

UNSAFE = re.compile(r"[{}\[\]`<>@]|\b(?:https?://|tool_call|jsonrpc|aau_[a-z_]+|chi nhánh|campus|"
                    r"khuyến mãi|giảm giá|ưu đãi|chỗ trống|sĩ số|cam kết|bảo đảm|đảm bảo|chắc chắn có việc|được nhận việc)\b", re.I)
EXCERPT_LIMIT = re.compile(r"\b(?:học phí|chi phí|trả góp|mức phí|triệu đồng|nghìn đồng|khai giảng|lịch học|"
                           r"lịch lớp|học vào|buổi/tuần|\d{1,2}h\d{0,2})\b|[₫$€]|\d{8,}|\[ẩn\]", re.I)
UNCURATED_LIMIT = re.compile(r"\d|\b(?:chứng chỉ|văn bằng|tuyển sinh|lộ trình|cấp độ|chặng|"
                             r"(?:một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười) (?:buổi|giờ|tiết|ngày|tuần|tháng))\b", re.I)
EDITORIAL_COURSE_LABEL = re.compile(r"(?<![\[\w])\[(kh(?:óa|oá) học)\](?=\s+\w)", re.I)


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
    data: dict = field(default_factory=dict)
    level: str = ""
    ranked: tuple[Program, ...] = ()
    directory: tuple[str, ...] = ()
    review_programs: tuple[Program, ...] = ()
    academy_lead: str = ""
    review_academy: str = ""

    @property
    def usable(self):
        return bool((not self.failure or self.failure == "excerpt_selection_required") and
                    (self.structured or self.text or self.programs or self.data or self.passages))

    def summary(self):
        return {"fact": self.fact, "failure": self.failure, "verified": self.usable,
                "identity": self.identity.name if self.identity else "",
                "candidate": self.candidate.name if self.candidate else "",
                "options": [option.name for option in self.programs], "academy": self.academy,
                "passages": self.passages, "guidance": self.guidance, "details": self.data,
                "structured": {key: value for key, value in asdict(self.structured).items()
                               if value and key != "code"} if self.structured else None,
                "verified_excerpt": self.text if not self.data else "", "level": self.level}


def safe(text, contains_key):
    return bool(text and len(text.encode("utf-8")) <= 6000 and not UNSAFE.search(text) and not contains_key(text))


def source_from(name, wire):
    lookup = wire.get("lookup") or {}
    if not isinstance(lookup, dict):
        return None
    now = now_ms()
    retrieved = lookup.get("retrieved_at_ms", now)
    expiry = lookup.get("fresh_until_ms", now + (30_000 if name == g.TUITION else 120_000))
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
                             reference.get("group_codes", {}).get(name, "")) for name in names
                     if safe(name, contains_key) and not any(g.same_label(name, label) for label in ambiguous))
    academy = reference.get("academy", "")
    if not safe(academy, contains_key):
        academy = ""
    if operation.tool == g.ACADEMY_MATCH:
        topic = args_topic(operation)
        lead = academy if not state.discovery.excludes(academy) else ""
        return Result(operation.fact, source, "academy_match_needs_course_evidence", academy_lead=lead,
                      ranked=programs, data={"discovery_topic": topic})
    scope = ({"searched_topic": operation.args["topic"],
              "scope": "ranked search candidates; catalog inclusion does not verify subject or career fit"}
             if operation.tool == g.DISCOVERY else {"scope": "academy catalog examples; ranking not established"})
    result = Result(operation.fact, source, programs=programs, academy=academy, data=scope)
    if operation.fact == "discovery":
        explicit_academy = bool(state.academy and state.academy_source
                                and state.academy_source.operation == g.STRUCTURAL_KNOWLEDGE
                                and g.same_label(academy, state.academy))
        topic = state.field or args_topic(operation) or state.goal or academy
        academy_topic = g.program_key(academy).removeprefix("học viện ")
        catalog_scope = operation.tool == g.ACADEMY_PROGRAMS and (
            explicit_academy or academy_topic == g.program_key(topic).removeprefix("học viện "))
        independent_interest = any(g.same_label(topic, interest) and not caller_value(interest, state.goal)
                                   for interest in state.discovery.interests)
        business_goal = state.goal_kind == "business" and not (explicit_academy or independent_interest)
        eligible = tuple(item for item in programs if not state.discovery.excludes(item.name)
                         and not business_goal and (catalog_scope or contains_topic(item.name, topic)))
        # Preserve the positively supported candidates for an exclusion review.
        verify_topic = operation.tool == g.ACADEMY_PROGRAMS and not catalog_scope and not business_goal
        review = (tuple(item for item in programs if not state.discovery.excludes(item.name)) if verify_topic
                  else eligible if state.discovery.exclusions else ())
        return replace(result, programs=() if review else eligible, ranked=programs, review_academy=academy,
                       review_programs=review, academy=academy if eligible and not review else "",
                       data={"discovery_topic": topic, "support": "academy membership" if catalog_scope else "program title"},
                       failure="discovery_constraint_unverified" if review else "" if eligible else
                       "discovery_relevance_unverified" if programs else "no_matching_data")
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
    return Result(operation.fact, source, identity=identity, text=text if safe(text, contains_key) else "",
                  data={"listed_in_city": city, "scope": "city catalog only; no campus or availability verified"}
                  if operation.fact == "location" else {"catalog_program": identity.name})


def args_topic(operation):
    return operation.args.get("topic") or operation.args.get("goal_or_interest", "")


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
        if tool == g.ROADMAP and len(structured.levels) == 1 and g.same_label(structured.levels[0][0], course):
            count, estimated = record.get("total_sessions"), record.get("total_sessions_estimated")
            stage = record["roadmap_stages"][0]
            if (type(count) is int and 0 < count <= 9999 and type(estimated) is bool
                    and stage.get("sessions") == count):
                qualifier = "khoảng " if estimated else ""
                text = f"Khóa {identity.name} học theo một học phần, gồm {qualifier}{count} buổi."
                return Result(fact, source, identity=identity, text=text,
                              data={"stages": [identity.name], "sessions": count, "estimated": estimated},
                              failure="curriculum_unverified" if fact == "curriculum" else "")
            return Result(fact, source, "roadmap_details_unverified", identity=identity)
        return Result(fact, source, identity=identity, structured=structured, level=level,
                      failure="curriculum_unverified" if fact == "curriculum" else "")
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
                return Result(fact, source, identity=identity, structured=duration, level=state.level)
        else:
            ref, failure = g.course_reference(value, args, course, code, state.level)
            curated = bool(ref.get("verified_text") or ref.get("excerpts"))
            excerpts = ((ref["verified_text"],) if ref.get("verified_text") else ref.get("excerpts")
                        or re.split(r"(?<=[.!?])\s+", ref.get("excerpt", ""))[:4])
            scoped = ref.get("scoped_excerpts", ())
            if fact == "curriculum" and standard:
                # Keep the editor's words. Remove delimiters only for the observed plain course label.
                excerpts = tuple(EDITORIAL_COURSE_LABEL.sub(r"\1", item) for item in excerpts)
                scoped = tuple(EDITORIAL_COURSE_LABEL.sub(r"\1", item) for item in scoped)
            allowed = tuple(item for item in excerpts if safe(item, contains_key) and not EXCERPT_LIMIT.search(item)
                            and (curated or not UNCURATED_LIMIT.search(item)))
            rich = tuple(item for item in scoped
                         if safe_evidence(item, contains_key) and not EXCERPT_LIMIT.search(item))
            audience = tuple(item for item in ref.get("audience_pathways", ()) if safe(item, contains_key))
            if fact == "suitability" and (rich or audience):
                return Result(fact, source, identity=identity, level=state.level,
                              data={"audience_excerpts": rich, "audience_pathways": audience,
                                    "scope": "intended audience or pathway; no admission requirements inferred"})
            if curated and len(allowed) == 1:
                return Result(fact, source, identity=identity, text=allowed[0],
                              data={"scoped_excerpts": rich} if rich else {}, level=state.level)
            if rich:
                return Result(fact, source, identity=identity, passages=allowed,
                              data={"scoped_excerpts": rich}, level=state.level)
            if allowed and (curated or len(allowed) > 1):
                return Result(fact, source, "excerpt_selection_required", identity, passages=allowed)
            if fact == "overview" and standard and identity:
                text = f"Dạ, em đã xác minh khóa {identity.name}."
                if safe(text, contains_key):
                    return Result(fact, source, identity=identity, text=text)
            if failure == "program_or_level_ambiguous":
                return Result(fact, source, failure)
            if fact == "curriculum" and (scoped or curated) and not (allowed or rich):
                return Result(fact, source, "curriculum_content_blocked", identity=identity, level=state.level)
        candidate = close_candidate(value, course, aspect, source) if not (state.level or prior or identity) else None
        return Result(fact, source, "duration_unverified" if fact == "duration" else "course_evidence_unrelated",
                      identity=identity if standard else None, candidate=candidate)
    ref = g.consultation_reference(tool, value, args)
    if tool == g.STRUCTURAL_KNOWLEDGE:
        record = g.read_record(value) or {}
        attribution = record.get("attribution")
        attributed = isinstance(attribution, dict) and attribution.get("verified") is True
        passages = tuple(text for text in ref.get("academic_reference", ()) if attributed
                         and safe_evidence(text, contains_key) and not EXCERPT_LIMIT.search(text))
        faculties = [name for name in ref.get("faculties", ()) if safe(name, contains_key)]
        if fact == "discovery" and state.discovery.exclusions:
            return Result(fact, source, "directory_scope_unverified", directory=tuple(faculties))
        credentials = [name for name in ref.get("credentials", ()) if attributed and safe(name, contains_key)]
        if faculties or credentials or passages:
            data = {"topic": args.get("topic", ""), "faculties": faculties, "credential_labels": credentials,
                    "narrative_verified": bool(passages), "scope": "directory names do not establish current enrollment or award policies"}
            fallback = faculties or credentials
            text = f"Dạ, danh mục của Á Âu ghi nhận {', '.join(fallback)}." if fallback else ""
            return Result(fact, source, "" if fallback else "excerpt_selection_required", text=text,
                          passages=passages, data=data)
    if tool == g.PLAYBOOKS:
        guidance = tuple(text for text in ref.get("consultation_guidance", ()) if safe(text, contains_key)
                         and not EXCERPT_LIMIT.search(text) and not UNCURATED_LIMIT.search(text))
        if guidance:
            return Result(fact, source, "guidance_for_clarification", guidance=guidance)
    return Result(fact, source, "reference_needs_clarification" if ref else "no_matching_data")


def safe_evidence(text, contains_key):
    return bool(text and len(text.encode("utf-8")) <= 4096 and not UNSAFE.search(text) and not contains_key(text))
