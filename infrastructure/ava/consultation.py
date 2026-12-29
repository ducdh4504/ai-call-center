"""Bounded AAU consultation orchestration for the existing AVA LLM adapter."""
import asyncio
from dataclasses import dataclass, replace
from enum import Enum, auto
import json
import os
import re
import time
import unicodedata
import aiohttp

from src import voice_events as events
from src.skill_snapshot import cache as skill_cache
from src.grounding import (ACADEMY_MATCH, ACADEMY_PROGRAMS, ADMISSIONS, COURSE_KNOWLEDGE, DISCOVERY, PLAYBOOKS,
                           ROADMAP, STRUCTURAL_KNOWLEDGE, TUITION, consultation_reference, course_reference, extract_duration, extract_program,
                           program_code, program_failure, program_key, public_label, render_program_details,
                           read_record, same_label, same_level, standard_course)

GATEWAY = "http://app:8080/api/internal/aau/"
SAFE_FALLBACK = "Dạ, em chưa xác minh được thông tin này. Anh chị muốn em xem giúp phần nào trước ạ?"
BIZ_FALLBACK = "Dạ, phần này em chưa có thông tin xác nhận. Em có thể giúp anh chị xem chương trình hoặc học phí chuẩn ạ."
GREETING = "Em chào anh chị. Em là trợ lý tư vấn Hướng Nghiệp Á Âu. Anh chị đang muốn tìm hiểu khóa học nào ạ?"
CLARIFY = "Anh chị đang quan tâm khóa nào, hoặc muốn học để làm gì ạ?"
GREETINGS = {"xin chào", "chào", "chào bạn", "a lô", "alo", "hello", "cảm ơn", "cám ơn"}
PRIVATE_FACT = re.compile(r"khuyến (?:mãi|mại)|giảm giá|ưu đãi|còn (?:bao nhiêu |mấy )?chỗ|bao nhiêu chỗ|chỗ trống|còn suất|suất trống|sĩ số|lịch lớp cụ thể|hồ sơ khách hàng", re.I)
BRANCH = re.compile(r"\b(?:chi nhánh|cơ sở|campus)\b", re.I)
TUITION_INTENT = re.compile(r"\b(?:học phí|tổng phí|giá khóa học|mức phí|chi phí|bao nhiêu tiền|trả góp)\b", re.I)
DURATION_INTENT = re.compile(r"\b(?:thời (?:gian (?:học|đào tạo)|lượng(?: học)?)|(?:(?:học(?: mất| trong)?|mất|kéo dài) )?bao lâu|(?:bao nhiêu|mấy) buổi(?: học)?)\b", re.I)
OTHER_LEVELS = re.compile(r"\b(?:các )?(?:cấp độ|học phần|lựa chọn|chuyên đề) (?:nào )?(?:khác|còn lại)\b", re.I)
ROADMAP_INTENT = re.compile(r"\b(?:lộ trình|mấy chặng|bao nhiêu chặng|các chặng|(?:các )?cấp độ nào|bao nhiêu cấp độ)\b|" + OTHER_LEVELS.pattern, re.I)
ADMISSIONS_INTENT = re.compile(r"\b(?:tuyển sinh|khai giảng|lịch lớp|lịch học|ngày mở lớp|ngày bắt đầu)\b", re.I)
ENTRY_INTENT = re.compile(r"\b(?:điều kiện tuyển sinh|điều kiện nhập học|đăng ký học|hồ sơ nhập học)\b", re.I)
WHERE_QUESTION = r"(?:ở đâu|ở chỗ nào|tại đâu|ở những đâu)"
LOCATION_INTENT = re.compile(rf"\b(?:{WHERE_QUESTION}|địa chỉ|cơ sở nào|chi nhánh nào|có ở)\b", re.I)
DETAIL_INTENT = re.compile(r"\b(?:giáo trình|nội dung|học những gì|học gì|chứng chỉ|văn bằng|chính sách|quy định)\b", re.I)
OPTIONS_INTENT = re.compile(r"\b(?:(?:có những|có|các|gồm những) khóa(?: học)? nào|gợi ý khóa học)\b", re.I)
DISCOVERY_SUBJECT = re.compile(r"\bkhóa(?: học)? nào (?:về|cho|để(?: trở thành| làm| học)?)\s+([^.,?!;]+)", re.I)
PREFERENCE_SHIFT = re.compile(r"\b(?:chuyển sang|đổi sang|thế còn|còn về|ý (?:em|tôi|mình) là|thay vì)\b", re.I)
CITY_PREFERENCE = re.compile(r"\b(?:(?:tôi|em|mình|anh|chị) (?:đang )?ở|(?:muốn )?học (?:ở|tại)) "
                             r"(?!đâu\b|chỗ nào\b|những đâu\b)([^.,?!;]{2,64}?)(?=\s+(?:thì|có thể|được không|muốn|nên|có khóa|học ở|và|ạ|nhé)\b|[.,?!;]|$)", re.I)
TOPIC_PREFERENCE = re.compile(r"\b(?:(?:muốn|tính|định|thích) học|(?:thích|quan tâm đến) lĩnh vực|tư vấn học|tìm hiểu về|quan tâm đến|chuyển sang|đổi sang|thích|mê)\s+"
                              r"([^.,?!;]{2,70}?)(?=\s+(?:để|thì|ở|tại|nhé|ạ)\b|[.,?!;]|$)", re.I)
DECLINES_PROGRAM = re.compile(r"\b(?:không muốn|không chọn|không học|không phải|đừng chọn|so sánh|khác nhau)\b", re.I)
COMPARISON = re.compile(r"\b(?:so sánh|khác nhau)\b", re.I)
PROGRAM_SELECTION = re.compile(r"\b(?:chọn|đổi sang|chuyển sang|tìm hiểu)\s+(?:khóa|chương trình)\b", re.I)
WORK_GOAL = re.compile(r"\b(?:đi làm|tìm việc|xin việc|kiếm việc|có việc làm|kiếm sống)\b", re.I)
FIELD_NOUN = r"(?:nghề|ngành|lĩnh vực|công việc)"
UNSPECIFIED_FIELD = re.compile(rf"\b(?:một (?:cái )?{FIELD_NOUN}|{FIELD_NOUN} (?:nào|gì|khác))\b", re.I)
LEARNING_GOAL = re.compile(r"\b(?:từ cơ bản|người mới|chưa có kinh nghiệm|nâng cao|đổi nghề|theo sở thích|kinh doanh|mở tiệm|mở quán)\b", re.I)
BUDGET = re.compile(r"\b(?:ngân sách|túi tiền|kinh phí|tiết kiệm|trả góp|học phí thấp)\b", re.I)
PREFERENCES = (
    ("format", re.compile(r"\b(?:học online|học trực tuyến|học trực tiếp|học tại lớp)\b", re.I)),
    ("availability", re.compile(r"\b(?:chỉ rảnh|rảnh vào|muốn học) (?:buổi tối|buổi sáng|cuối tuần|ngày thường)\b", re.I)),
)
YES = {"có", "có ạ", "vâng", "vâng ạ", "dạ", "dạ có", "dạ vâng", "đúng", "đúng rồi", "được", "được ạ", "đồng ý"}
NO = {"không", "không ạ", "dạ không", "chưa", "chưa ạ", "thôi"}
GENERIC_WORDS = set("dạ em anh chị tôi mình muốn cần học để đi làm tìm việc xin kiếm có nên gì ngành lĩnh vực nghề nào rõ bắt đầu đâu"
                    " thì cho hỏi tư vấn giúp với ạ nhé được bây giờ ra sau xong tốt dễ và nhanh không chưa biết chọn khóa chương trình quán tiệm nước".split())
UNVERIFIED_FACT = re.compile(
    r"\d|[₫$€]|\b(?:học phí|tổng phí|chi phí|mức phí|bao nhiêu tiền|triệu|nghìn|ngàn|vnd|vnđ|"
    r"trả góp|phần trăm|khai giảng|tuyển sinh|lịch học|lịch lớp|học vào|lộ trình|cấp độ|chặng|"
    r"(?:một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|chục|trăm)\s+(?:đồng|buổi|giờ|tiết|ngày|tuần|tháng|năm|suất|chỗ))\b", re.I,
)
CALL_ID = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
TOOL_NAME = re.compile(r"aau_[a-z_]{1,64}\Z")
UNSAFE_SPEECH = re.compile(r"[{}\[\]\x60<>@]|\b(?:https?://|tool_call|jsonrpc|aau_[a-z_]+)", re.I)
UNSUPPORTED_PROMISE = re.compile(r"\b(?:cam kết|bảo đảm|đảm bảo|chắc chắn có việc|được nhận việc)\b", re.I)
OUT_OF_SCOPE_EXCERPT = re.compile(
    r"\b(?:học phí|chi phí|trả góp|mức phí|triệu đồng|nghìn đồng|khai giảng|lịch học|lịch lớp|học vào|"
    r"buổi/tuần|\d{1,2}h\d{0,2})\b|[₫$€]|\d{8,}|\[ẩn\]", re.I
)
MAX_SPOKEN_CHARS = 175
FOLLOWUP_WORDS = set("xin cho hỏi tư vấn giúp em tôi mình bạn chị anh ạ nhé với và lẫn của khóa chương trình học đó này trên vừa rồi"
                     " thế như nào bao nhiêu là ra sao có thể được không thì còn mức thông tin thêm về muốn biết mỗi gồm chia gì trọn toàn bộ xem trong và mất tổng cộng"
                     " những các nội dung cấp nhận mấy đấy ấy đây".split())
FOLLOWUP_FORM = re.compile(r"\b(?:sau khi (?:hoàn thành|học xong)|(?:những |các )?(?:học phần|cấp độ|chặng) nào)\b")
FULL_PROGRAM = re.compile(r"\b(?:trọn khóa|toàn bộ (?:khóa|chương trình)|cả (?:khóa|chương trình))\b")
INSTITUTION = re.compile(r"\b(?:của|tại) (?:trường|học viện|đơn vị đào tạo)(?: này| mình)?\b")
EXPLICIT_LOOKUPS = (
    (TUITION_INTENT, "aau_lookup_tuition"),
    (ROADMAP_INTENT, "aau_get_program_roadmap_and_levels"),
    (DURATION_INTENT, COURSE_KNOWLEDGE),
)
BUSINESS_TOOLS = frozenset((ACADEMY_MATCH, ACADEMY_PROGRAMS, ADMISSIONS, COURSE_KNOWLEDGE, DISCOVERY,
                            PLAYBOOKS, ROADMAP, STRUCTURAL_KNOWLEDGE, TUITION))
CATALOG_OPENING = re.compile(r"^(?:(?:bên mình|trường|học viện|ở đây)\s+)?(?:hiện\s+)?"
                             r"(?:(?:có|đang)\s+)?(?:dạy|đào tạo)\s+(?:những\s+)?(?:gì|nghề nào)(?: vậy| ạ)?$", re.I)
COURSE_MENTION = re.compile(
    r"\b(?:khóa(?: học)?|chương trình)\s+([^?!.,;]{2,86}?)"
    r"(?:\s+(?:có học phí|học phí|có lộ trình|lộ trình|là bao nhiêu|bao nhiêu|thế nào|ra sao|gồm những gì|"
    r"(?:thì )?học (?:những gì|gì)|(?:có )?(?:chứng chỉ|văn bằng) (?:gì|nào)|được không|ạ)\b|[?!.,;]|$)", re.I,
)
NON_PROGRAM_PREFIX = re.compile(r"^(?:nào|gì|này|đó|ấy|kia|trên|vừa rồi|khác)\b", re.I)
ALTERNATE_PROGRAM = re.compile(r"\b(?:khóa(?: học)?|chương trình) khác\b", re.I)
COURSE_CORRECTION = re.compile(r"\b(?:ý (?:em|tôi|mình) là|muốn hỏi về|chuyển sang|đổi sang)\s+"
                               r"(?:khóa(?: học)?|chương trình)\s+([^.,?!;]{3,86})[.?!]?\s*$", re.I)
@dataclass(frozen=True)
class DiscoverySnapshot:
    topic: str
    city: str
    courses: tuple[str, ...]
    listed: tuple[str, ...]
    fresh_until: int

    def reference(self, topic, city):
        if (self.fresh_until <= time.time_ns() // 1_000_000 or not same_label(self.topic, topic)
                or (self.city or city) and not same_label(self.city, city)):
            return {}
        return {"courses": self.courses, "city": self.city, "listed_in_city": self.listed}


@dataclass(frozen=True)
class IdentityCandidate:
    name: str
    course_code: str
    group_code: str
    rejected_label: str
    expires_ms: int
    requested_aspect: str = ""

    def fresh(self):
        return self.expires_ms > time.time_ns() // 1_000_000


@dataclass(frozen=True)
class ConsultationContext:
    topic: str = ""
    goal: str = ""
    career_goal: str = ""
    budget: str = ""
    preferences: tuple[tuple[str, str], ...] = ()
    city: str = ""
    academy: str = ""
    courses: tuple[str, ...] = ()
    program: str = ""
    program_code: str = ""
    group_code: str = ""
    level: str = ""
    levels: tuple[tuple[str, str], ...] = ()
    spoken_levels: tuple[str, ...] = ()
    requested_program: str = ""
    candidate_codes: tuple[tuple[str, str], ...] = ()
    candidate_groups: tuple[tuple[str, str], ...] = ()
    ambiguous_courses: tuple[str, ...] = ()
    fact_intent: tuple[str, ...] = ()
    discovery: DiscoverySnapshot | None = None
    discovery_topic: str = ""
    unresolved_tuition: tuple[str, str] = ()
    question: str = ""
    offer: str = ""
    offered_options: tuple[str, ...] = ()
    identity_offer: IdentityCandidate | None = None
    location_subject: str = ""
    resume_aspect: str = ""


@dataclass(frozen=True)
class TurnScope:
    state: ConsultationContext
    status: str
    facts: frozenset[str]
    aspect: str
    location: bool
    options: bool
    entry: bool
    course: str = ""
    topic: str = ""
    subject: str = ""
    remembered: bool = False
    describe: bool = False
    input_key: str = ""
    confirmation: str = ""
    other_levels: bool = False
    policy_limit: str = ""
    additional_aspects: tuple[str, ...] = ()

    def activations(self, authorized):
        tags = set()
        if not self.location and (self.status != "institution" or self.topic) and authorized.intersection(
                (DISCOVERY, ACADEMY_MATCH, ACADEMY_PROGRAMS)):
            tags.add("discovery")
        if self.course or self.subject or self.status == "unresolved":
            tags.add("identity")
        if (TUITION in self.facts or self.course and not (self.facts or self.aspect or self.location)) and TUITION in authorized:
            tags.add("tuition")
        if (self.aspect or COURSE_KNOWLEDGE in self.facts or self.status == "institution") and authorized.intersection(
                (COURSE_KNOWLEDGE, STRUCTURAL_KNOWLEDGE)):
            tags.add("academic")
        if (ROADMAP in self.facts or self.describe or self.aspect in {"", "giáo trình"}) and ROADMAP in authorized:
            tags.add("roadmap")
        if (self.location or self.entry) and authorized.intersection((DISCOVERY, ADMISSIONS)):
            tags.add("location")
        if self.status in {"institution", "unresolved"} and not self.subject and PLAYBOOKS in authorized:
            tags.add("guidance")
        if self.status == "unresolved" and not self.subject and STRUCTURAL_KNOWLEDGE in authorized:
            tags.add("academic")
        if self.status in {"generic", "ambiguous", "comparison", "unscoped", "city_unclear", "identity_pending"}:
            tags.add("recovery")
        return frozenset(tags)


@dataclass(frozen=True)
class DetailOutcome:
    text: str = ""
    failure: str = ""
    identity: tuple = ()
    candidate: IdentityCandidate | None = None


class EvidenceFamily(Enum):
    PROGRAM_FACT = auto()
    COURSE_DETAIL = auto()
    DISCOVERY = auto()
    PUBLIC_REFERENCE = auto()


EVIDENCE_FAMILY = {
    TUITION: EvidenceFamily.PROGRAM_FACT, ROADMAP: EvidenceFamily.PROGRAM_FACT,
    COURSE_KNOWLEDGE: EvidenceFamily.COURSE_DETAIL, DISCOVERY: EvidenceFamily.DISCOVERY,
    ACADEMY_MATCH: EvidenceFamily.PUBLIC_REFERENCE, ACADEMY_PROGRAMS: EvidenceFamily.PUBLIC_REFERENCE,
    PLAYBOOKS: EvidenceFamily.PUBLIC_REFERENCE, STRUCTURAL_KNOWLEDGE: EvidenceFamily.PUBLIC_REFERENCE,
}


@dataclass(frozen=True)
class OperationPlan:
    available: frozenset[str]
    budget: int

    def native_tools(self, scope):
        allowed = self.available & EVIDENCE_FAMILY.keys()
        if not scope.course:
            allowed -= {TUITION, ROADMAP}
        if not scope.topic:
            allowed -= {ACADEMY_MATCH}
        if scope.status == "institution":
            return allowed & {STRUCTURAL_KNOWLEDGE, PLAYBOOKS}
        if scope.subject and not scope.course:
            return allowed & {COURSE_KNOWLEDGE, DISCOVERY}
        return allowed

    def permits(self, snapshot, scope, name, args):
        family = EVIDENCE_FAMILY.get(name)
        if not family or name not in (self.available & snapshot.operations(scope.activations(self.available))):
            return False
        if family in (EvidenceFamily.PROGRAM_FACT, EvidenceFamily.COURSE_DETAIL):
            if not scope.course:
                return False
            expected = exact_arguments(name, scope.course, scope.state)
            if name == COURSE_KNOWLEDGE:
                expected["aspect"] = args.get("aspect")
            return args == expected
        if name == DISCOVERY and args.get("city"):
            return same_label(args["city"], scope.state.city)
        return True


class SnapshotRevoked(Exception):
    """Local registry trust changed during a consultation turn."""


def specific_subject(text):
    """Lexical filter for empty wording. This does not establish a domain."""
    domain = UNSPECIFIED_FIELD.sub(" ", LEARNING_GOAL.sub(" ", WORK_GOAL.sub(" ", text)))
    words = set(program_key(domain).split())
    return bool(words - GENERIC_WORDS)


def field_candidate(text):
    label = public_label(text)
    if not label or not specific_subject(label):
        return ""
    # Indefinite nouns and relative clauses describe a preference, not a named field.
    key = program_key(label)
    if UNSPECIFIED_FIELD.match(key) or re.match(rf"^{FIELD_NOUN} (?:có|để|mà)\b|^để\b", key):
        return ""
    return label


def select_program(context, name):
    same = same_label(name, context.program)
    if not same and any(same_label(name, option) for option in context.ambiguous_courses):
        return clear_program(context, name)
    code = next((code for course, code in context.candidate_codes if same_label(course, name)), "")
    group = next((code for course, code in context.candidate_groups if same_label(course, name)), "")
    if same:
        code = context.program_code or code
        group = context.group_code or group
    return replace(context, program=name, program_code=code, group_code=group, requested_program=name,
                   level=context.level if same else "", levels=context.levels if same else (),
                   spoken_levels=context.spoken_levels if same else ())


def clear_program(context, requested=""):
    return replace(context, program="", program_code="", group_code="", level="", levels=(), spoken_levels=(),
                   requested_program=requested)


def mentioned(label, text):
    return bool(label) and f" {program_key(label)} " in f" {program_key(text)} "


def unaccented(text):
    text = program_key(text).replace("đ", "d")
    return "".join(char for char in unicodedata.normalize("NFD", text) if not unicodedata.combining(char))


def intent_matches(text, pattern, *, strip=False):
    key = program_key(text)
    if match := pattern.search(key):
        return pattern.sub(" ", key) if strip else match[0]
    folded = unicodedata.normalize("NFD", pattern.pattern.replace("đ", "d"))
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    plain = unaccented(key)
    if match := re.search(folded, plain, pattern.flags):
        return re.sub(folded, " ", plain, flags=pattern.flags) if strip else match[0]
    return key if strip else ""


def named_program(context, text):
    correction = COURSE_CORRECTION.search(text)
    match = correction or COURSE_MENTION.search(text)
    name = match[1] if match else ""
    # A trailing where-question belongs to intent. Keep a trailing "học" when
    # it is part of a known title, such as "Tin học".
    stem = re.sub(rf"\s+(?:có )?{WHERE_QUESTION}\s*$", "", name, flags=re.I)
    if stem != name and stem.casefold().endswith(" học"):
        known = (context.program, context.requested_program, *context.courses)
        if not any(same_label(stem, label) for label in known) and any(
                same_label(stem[:-4], label) for label in known):
            stem = stem[:-4]
    return correction, public_label(stem)


def caller_profile(context, text):
    if match := WORK_GOAL.search(text):
        context = replace(context, career_goal=match[0].lower())
    if match := LEARNING_GOAL.search(text):
        context = replace(context, goal=match[0].lower())
    if match := BUDGET.search(text):
        context = replace(context, budget=match[0].lower())
    prefs = dict(context.preferences)
    for key, pattern in PREFERENCES:
        if match := pattern.search(text):
            prefs[key] = match[0].lower()
    return replace(context, preferences=tuple(prefs.items()))


def program_reference(context, text, named, key):
    names = {name for name in (*context.courses, context.program) if mentioned(name, text)}
    if not names:
        folded = f" {unaccented(text)} "
        names = {name for name in (*context.courses, context.program) if name and " " in name
                 and f" {unaccented(name)} " in folded}
    choice = re.fullmatch(r"(?:(?:em|tôi|mình) )?(?:chọn |khóa |khóa số |phương án )?(?:thứ )?(nhất|một|hai|1|2)(?: ạ)?",
                          key)
    if choice and context.question == "program":
        index = 1 if choice[1] in ("hai", "2") else 0
        if index < len(context.offered_options):
            name = context.offered_options[index]
            return select_program(context, name), name
    names.update(name for name, code in (*context.candidate_codes, *context.candidate_groups)
                 if key in (program_key(code), "mã " + program_key(code)))
    scope = program_key(context.program)
    level_matches = []
    for label, code in context.levels:
        short = program_key(label).removeprefix(scope + " ") if scope else program_key(label)
        if mentioned(label, text) or len(short.split()) > 1 and mentioned(short, text) or (
                code and key in (program_key(code), "mã " + program_key(code))):
            level_matches.append(label)
    if len(level_matches) == 1 and not DECLINES_PROGRAM.search(text):
        context = replace(context, level=level_matches[0])
    # A shorter course name can be a literal prefix of the course the caller named.
    names = list({program_key(name): name for name in sorted(names) if not any(
        not same_label(name, other) and mentioned(name, other) for other in names)}.values())
    correction, requested = named
    if requested and (NON_PROGRAM_PREFIX.match(requested) or not specific_subject(requested)
                      or (set(program_key(requested).split()) <= FOLLOWUP_WORDS
                          and not LOCATION_INTENT.search(text))):
        requested = None
    if not requested and not names and ALTERNATE_PROGRAM.search(text):
        return clear_program(context), None
    if not names and (requested or context.question in ("program", "offer")):
        spoken = unaccented(requested or text)
        options = (*context.courses, context.program, context.offer)
        aliases = {name for name in options if name and len(spoken.split()) >= 2 and unaccented(name) == spoken}
        if len(aliases) > 1:
            return context, None
        if len(aliases) == 1:
            name = aliases.pop()
            return select_program(context, name), name
    if (len(names) > 1 or DECLINES_PROGRAM.search(text)) and not (correction and requested):
        subject = context.program or context.requested_program
        rejects_current = subject and (mentioned(subject, text) or same_label(requested, subject)
                                      or re.search(r"\b(?:khóa(?: học)?|chương trình) (?:này|đó)\b", text, re.I))
        if rejects_current and DECLINES_PROGRAM.search(text) and not re.search(r"so sánh|khác nhau", text, re.I):
            context = clear_program(context)
        return context, None
    if requested and not same_label(requested, context.program):
        chosen = next((name for name in names if same_label(name, requested)), "")
        if PREFERENCE_SHIFT.search(text) and not chosen:
            context = replace(context, topic="", academy="", courses=(), candidate_codes=(), candidate_groups=(),
                              ambiguous_courses=(), discovery=None, discovery_topic="")
        if chosen:
            return select_program(context, chosen), chosen
        return clear_program(context, requested), requested
    if len(names) == 1:
        return select_program(context, names[0]), names[0]
    return context, requested


def relevant_arguments(scope, name, args):
    state = scope.state
    if name in (ACADEMY_MATCH, DISCOVERY):
        value = public_label(args.get("goal_or_interest" if name == ACADEMY_MATCH else "topic"))
        if not value or not specific_subject(value):
            return False
        if name == DISCOVERY and args.get("city") and not same_label(state.city, args["city"]):
            return False
        if name == DISCOVERY and scope.subject:
            return unaccented(value) == unaccented(scope.subject)
        if name == ACADEMY_MATCH and not scope.topic:
            return False
        subject = set(program_key(value).split()) - GENERIC_WORDS
        stated = set(scope.input_key.split()) | set(program_key(scope.topic).split()) | set(program_key(scope.course).split())
        return bool(subject) and subject <= stated
    if name == ACADEMY_PROGRAMS:
        value = public_label(args.get("academy_name"))
        return bool(value and (same_label(value, state.academy)
                               or program_key(value).startswith("học viện ") and mentioned(value, scope.input_key)))
    if name == COURSE_KNOWLEDGE:
        candidate = public_label(args.get("course_name"))
        if scope.status == "institution" or not candidate or args.keys() - {"course_name", "aspect"}:
            return False
        if scope.course:
            return same_label(candidate, scope.course)
        if scope.subject:
            return same_label(candidate, scope.subject)
        return mentioned(candidate, scope.input_key)
    if name in (TUITION, ROADMAP):
        expected = exact_arguments(name, scope.course, state)
        selector = {key: value for key, value in args.items() if key != "level_name"}
        allowed = ({key: value for key, value in expected.items() if key != "level_name"},
                   {"course_name_or_code" if name == ROADMAP else "course_name": scope.course})
        return bool(scope.course and selector in allowed
                    and ("level_name" not in args or same_label(args["level_name"], state.level)))
    return True


def requested_facts(utterance):
    return frozenset(name for phrase, name in EXPLICIT_LOOKUPS if intent_matches(utterance, phrase))


def resolve_turn(prior, text):
    key = program_key(text)
    facts = requested_facts(text)
    aspects = {"chung chi": "chứng chỉ", "van bang": "văn bằng", "chinh sach": "chính sách", "quy dinh": "quy định"}
    details = tuple(dict.fromkeys(aspects.get(unaccented(match[0]), "giáo trình")
                                  for match in DETAIL_INTENT.finditer(key)))
    detail = intent_matches(text, DETAIL_INTENT)
    if detail and not details:
        details = (aspects.get(unaccented(detail), "giáo trình"),)
    aspect = details[0] if details else ""
    location = bool(intent_matches(text, LOCATION_INTENT) or
                    (prior.program and key.startswith(("học ở ", "học tại "))) or
                    prior.question == "location_program")
    catalog_opening = bool(CATALOG_OPENING.fullmatch(key))
    options = bool(intent_matches(text, OPTIONS_INTENT) or catalog_opening)
    entry = bool(intent_matches(text, ENTRY_INTENT))
    named = named_program(prior, text)
    state, explicit = program_reference(caller_profile(prior, text), text, named, key)
    confirmation_key = key.removesuffix(" ạ")
    scope = TurnScope(state, "unresolved", facts, aspect, location, options, entry, input_key=key,
                      confirmation="yes" if confirmation_key in YES else "no" if confirmation_key in NO else "",
                      other_levels=bool(OTHER_LEVELS.search(key)), additional_aspects=details[1:])
    if key in GREETINGS:
        return replace(scope, status="greeting")
    if PRIVATE_FACT.search(key) or TUITION in facts and BRANCH.search(key):
        scope = replace(scope, policy_limit="unsupported_operational_fact")
    elif ADMISSIONS_INTENT.search(key) and not entry:
        scope = replace(scope, policy_limit="admissions_program_unverified")
    preference = TOPIC_PREFERENCE.search(text)
    preference_topic = field_candidate(preference[1]) if preference else ""
    learning_only = ((preference and not preference_topic) or
                     (not specific_subject(text) and (state.career_goal or state.goal or UNSPECIFIED_FIELD.search(text))))
    if intent_matches(text, COMPARISON):
        return replace(scope, state=clear_program(prior), status="comparison")
    if not explicit and (intent_matches(text, DECLINES_PROGRAM) or ALTERNATE_PROGRAM.search(text)):
        return replace(scope, status="ambiguous")
    if not explicit and INSTITUTION.search(key):
        return replace(scope, status="institution")
    if catalog_opening or not (explicit or facts or location or options or entry) and learning_only:
        return replace(scope, status="generic")
    confirm = scope.confirmation
    if confirm == "yes" and prior.question == "resume" and prior.program:
        return replace(scope, status="continuation", course=prior.program,
                       facts=frozenset(prior.fact_intent), aspect=prior.resume_aspect, confirmation="")
    if prior.question == "identity" and prior.identity_offer and prior.identity_offer.fresh():
        candidate = prior.identity_offer
        name = candidate.name
        if confirm == "yes" or same_label(explicit or key, name):
            state = replace(clear_program(state), program=name, program_code=candidate.course_code,
                            group_code=candidate.group_code, requested_program=name,
                            identity_offer=None)
            return replace(scope, state=state, status="identity_confirmed", course=name)
        if confirm == "no":
            return replace(scope, state=replace(clear_program(state), identity_offer=None), status="identity_declined")
        if same_label(explicit or key, prior.identity_offer.rejected_label):
            return replace(scope, state=clear_program(state), status="identity_pending")
    if confirm == "yes" and prior.question == "offer" and prior.offer:
        state = select_program(state, prior.offer)
        return replace(scope, state=state, status="selection", course=prior.offer, describe=True)
    city_match = CITY_PREFERENCE.search(text)
    city = public_label(city_match[1]) if city_match else ""
    if explicit and same_label(city, explicit):
        city = ""
    city_slot = prior.question == "city" and not explicit and not (facts or detail or options or entry or confirm)
    if city_slot and not city:
        # A place-marked reply can supply a location. A bare reply requires previously verified location evidence.
        marked = re.match(r"^(?:(?:ở|tại)\s+(.+)|((?:tỉnh|thành phố)\s+.+))$",
                          text.strip().rstrip(".?!"), re.I)
        verified_city = prior.discovery.city if prior.discovery and prior.discovery.reference(
            prior.discovery.topic, prior.discovery.city).get("listed_in_city") else ""
        city = public_label(next((part for part in marked.groups() if part), "")) if marked else ""
        city = city or (verified_city if same_label(verified_city, key) else "")
    city_answer = bool(city_slot and city and specific_subject(city))
    if city_slot and not city_answer:
        return replace(scope, state=replace(clear_program(state), location_subject=prior.location_subject),
                       status="city_unclear")
    if city:
        state = replace(state, city=city)
        scope = replace(scope, state=state, location=scope.location or city_answer)
    if city_answer and not (prior.location_subject or state.program or prior.requested_program):
        topic = state.topic or state.discovery_topic
        return replace(scope, status="field" if topic else "location_subject_required", topic=topic)
    profile = CITY_PREFERENCE.sub(" ", text)
    for pattern in (BUDGET, *(pattern for _, pattern in PREFERENCES)):
        profile = pattern.sub(" ", profile)
    remainder = "" if city_answer else program_key(profile)
    for pattern in (*(phrase for phrase, _ in EXPLICIT_LOOKUPS), FOLLOWUP_FORM, FULL_PROGRAM,
                    DETAIL_INTENT, LOCATION_INTENT, ENTRY_INTENT, OPTIONS_INTENT):
        remainder = intent_matches(remainder, pattern, strip=True)
    folded = program_key(remainder) == unaccented(remainder)
    words = {unaccented(w) for w in FOLLOWUP_WORDS} if folded else FOLLOWUP_WORDS
    known_level = state.level if state.level and (mentioned(state.level, text) or state.level != prior.level
                  or any(same_level(state.level, label) and mentioned(label.removeprefix(state.program + " "), text)
                         for label, _ in state.levels)) else ""
    if known_level:
        for label in (known_level, known_level.removeprefix(state.program + " ")):
            remainder = re.sub(r"\b(?:học phần |cấp độ )?" + re.escape(program_key(label)) + r"\b", " ", remainder)
    full_name = same_label(named[1], explicit)
    old_title_fragment = same_label(explicit, prior.program) and mentioned(explicit, key)
    if explicit and state.program and not full_name and (facts or detail or scope.location or entry or old_title_fragment):
        normalized = unaccented if folded else program_key
        remainder = re.sub(r"\b" + re.escape(normalized(explicit)) + r"\b", " ", remainder)
        if set(remainder.split()) - words:
            explicit = None
    bare_scope = set(remainder.split()) <= words
    if not bare_scope:
        known_level = ""
    if explicit or known_level or (bare_scope and not options and
            (facts or detail or scope.location or entry or re.search(r"\b(?:khóa|chương trình)\b", remainder))):
        course = explicit or ((prior.location_subject or state.program or prior.requested_program) if city_answer
                              else state.program)
        if course:
            status = ("selection" if explicit and prior.question == "program" else "named" if explicit
                      else "level" if known_level else "continuation")
            if not known_level and (explicit or intent_matches(text, FULL_PROGRAM)):
                state = replace(state, level="")
            describe = bool(explicit and not (facts or detail or scope.location or entry or options)
                            and (PROGRAM_SELECTION.search(text) or status == "selection" or state.program
                                 and not same_label(state.program, prior.program)))
            if prior.question == "program" and not (facts or aspect or scope.location or entry or options):
                facts = frozenset(prior.fact_intent)
            return replace(scope, state=state, course=course, status=status, describe=describe, facts=facts,
                           remembered=bool(prior.program and same_label(course, prior.program)))
    tokens = remainder.split()
    while tokens and tokens[0] in words:
        tokens.pop(0)
    while tokens and tokens[-1] in words:
        tokens.pop()
    subject = public_label(" ".join(tokens)) or ""
    if bare_scope and prior.question == "identity" and prior.identity_offer:
        return replace(scope, state=clear_program(state), status="identity_pending")
    if facts or detail or scope.location or entry:
        if not bare_scope:
            if scope.location and not (prior.program or prior.requested_program or facts or detail):
                return replace(scope, state=clear_program(state), status="field", topic=subject)
            return replace(scope, state=clear_program(state), subject=subject)
        return replace(scope, status="unscoped", topic=state.topic or state.discovery_topic)
    if bare_scope and profile != text and not options:
        return replace(scope, status="preference")
    broad = DISCOVERY_SUBJECT.search(text) if options else None
    topic = field_candidate(broad[1]) if broad else preference_topic
    if (not topic and prior.question == "field" and not (preference or city or options or confirm)
            and len(text) <= 55 and not (WORK_GOAL.search(text) or LEARNING_GOAL.search(text) or BUDGET.search(text))):
        topic = field_candidate(text)
    if options or prior.question == "field" or (preference and not scope.state.program):
        topic = topic or state.topic
    if topic and (options or preference or prior.question == "field"):
        state = clear_program(state)
        if not same_label(topic, state.topic):
            state = replace(state, topic=topic, academy="", courses=(), candidate_codes=(), candidate_groups=(),
                            ambiguous_courses=(), discovery=None, discovery_topic="")
        return replace(scope, state=state, status="field", topic=topic)
    if (options and re.fullmatch(r"(?:(?:bên mình|trường|học viện|ở đây)\s*)?(?:(?:hiện|đang)\s*)?(?:ạ)?",
                                 OPTIONS_INTENT.sub("", program_key(text)).strip())
            or learning_only):
        return replace(scope, status="generic")
    if (state.program or state.requested_program) and not (confirm or bare_scope):
        # A bare new label changes scope before any model request or playback.
        return replace(scope, state=clear_program(state), subject=subject)
    return scope


def clarification(context):
    if context.courses:
        options = " hay ".join(context.courses[:2])
        text = f"Anh chị muốn em xem thông tin khóa {options} ạ?"
        if len(text) <= MAX_SPOKEN_CHARS:
            return text
    if context.topic or context.academy:
        return f"Về {context.topic or context.academy}, anh chị muốn em xem học phí hoặc lộ trình khóa nào ạ?"
    return "Anh chị muốn em xem học phí hoặc lộ trình của khóa nào ạ?"


def use_reference(context, reference, requested):
    academy = reference.get("academy", "")
    courses = tuple(reference.get("courses", []))
    if academy and context.academy and not same_label(academy, context.academy):
        context = replace(context, courses=(), candidate_codes=(), candidate_groups=(), ambiguous_courses=())
    if academy:
        context = replace(context, academy=academy)
    if courses:
        context = replace(context, courses=tuple(dict.fromkeys((*courses, *context.courses)))[:5])
        codes = {**dict(context.candidate_codes), **reference.get("course_codes", {})}
        groups = {**dict(context.candidate_groups), **reference.get("group_codes", {})}
        ambiguous = tuple(dict.fromkeys((*context.ambiguous_courses, *reference.get("ambiguous_courses", ()))))
        context = replace(context, candidate_codes=tuple((course, codes[course]) for course in context.courses if course in codes),
                          candidate_groups=tuple((course, groups[course]) for course in context.courses if course in groups),
                          ambiguous_courses=ambiguous)
        matches = [course for course in courses if same_label(course, requested)]
        if requested and not matches:
            matches = [course for course in courses if unaccented(course) == unaccented(requested)]
        if len(matches) == 1 and not any(same_label(matches[0], option) for option in ambiguous):
            context = select_program(context, matches[0])
    return context


def remember_discovery(context, response, args, reference):
    context = replace(context, discovery_topic=args["topic"])
    fresh_until = (response.get("lookup") or {}).get("fresh_until_ms")
    if type(fresh_until) is int and fresh_until > time.time_ns() // 1_000_000:
        return replace(context, discovery=DiscoverySnapshot(
            args["topic"], args.get("city", ""), tuple(reference["courses"]),
            tuple(reference.get("listed_in_city", ())), fresh_until))
    return context


def render_reference(reference, location, program=""):
    if location:
        city, listed = reference.get("city"), reference.get("listed_in_city", [])
        course = next((name for name in listed if not program or same_label(name, program)), "")
        if city and course:
            return f"Dạ, danh mục có khóa {course} tại {city}. Anh chị muốn em xem thêm về khóa này không ạ?"
        return ""
    names, academy = reference.get("courses", []), reference.get("academy")
    if program:
        if any(same_label(program, name) for name in names):
            return f"Dạ, em đã tìm thấy khóa {program} trong danh mục."
        return ""
    if names:
        subject = f"Ở {academy}, em thấy có" if academy else "Dạ, anh chị có thể xem"
        options = ", ".join(names[:2])
        if len(f"{subject} {options}. Anh chị muốn tìm hiểu khóa nào ạ?") > MAX_SPOKEN_CHARS:
            options = names[0]
        return f"{subject} {options}. Anh chị muốn tìm hiểu khóa nào ạ?"
    if academy:
        return f"Em gợi ý anh chị tìm hiểu {academy}. Anh chị học để đi làm hay nâng cao kỹ năng ạ?"
    return ""


def enabled():
    return os.getenv("AAU_MCP_ENABLED", "").lower() == "true"


async def inference(adapter, call_id, model, messages, **options):
    body = {"model": model, "messages": messages, **options}
    if os.getenv("AVA_LLM_NON_THINKING", "false").lower() == "true":
        body["chat_template_kwargs"] = {"enable_thinking": False}
    return await adapter.post(call_id, model, release_on_error=False, json=body)


def tool_calls(payload):
    try:
        choice = payload["choices"][0]
        calls = choice["message"]["tool_calls"]
        if choice.get("finish_reason") != "tool_calls" or not isinstance(calls, list) or not 1 <= len(calls) <= 5:
            return []
        seen = set()
        parsed = []
        for call in calls:
            identifier, fn = call["id"], call["function"]
            name, raw = fn["name"], fn["arguments"]
            if (call.get("type") != "function" or not CALL_ID.fullmatch(identifier) or identifier in seen
                    or not TOOL_NAME.fullmatch(name) or not isinstance(raw, str) or len(raw) > 2048):
                return []
            args = json.loads(raw)
            if not isinstance(args, dict):
                return []
            seen.add(identifier)
            parsed.append((identifier, name, args, raw))
        return parsed
    except (KeyError, TypeError, ValueError, IndexError):
        return []


async def gateway_request(client, method, path, payload=None):
    if events.obsolete():
        raise asyncio.CancelledError
    token = os.getenv("AVA_EVENT_TOKEN", "")
    if not token:
        return {}
    async with client.request(method, GATEWAY + path,
                              headers={"Host": "localhost", "Authorization": f"Bearer {token}"},
                              json=payload, allow_redirects=False) as response:
        if response.status != 200 and path != "call":
            return {}
        data = bytearray()
        async for chunk in response.content.iter_chunked(8192):
            data.extend(chunk)
            if len(data) > 76800:
                return {"failure": "response_limit"}
        value = json.loads(data)
        if events.obsolete():
            raise asyncio.CancelledError
        if not isinstance(value, dict):
            return {}
        if response.status != 200:
            code = value.get("error")
            return {"failure": code if code in {"invalid_arguments", "response_limit", "program_or_level_ambiguous",
                                               "tuition_needs_review", "no_matching_data"}
                    else "upstream_tool_failure"}
        lookup = value.get("lookup") or {}
        if lookup.get("cache") == "hit" and lookup.get("fresh_until_ms", 0) <= time.time_ns() // 1_000_000:
            return {}
        return value


async def answer(adapter, call_id, model, messages, transcript, parse, final, contains_key):
    return await consult(adapter, call_id, model, messages, transcript, parse, contains_key)


async def consult(adapter, call_id, model, messages, transcript, parse, contains_key):
    if events.obsolete():
        raise asyncio.CancelledError
    start = time.monotonic()
    call = events.calls.get(call_id)
    if call is None:
        return SAFE_FALLBACK
    turn = call.turn
    generation = call.generation
    prior_context = call.consultation_context or ConsultationContext()
    scope = resolve_turn(prior_context, transcript)
    state = scope.state
    aspect, location = scope.aspect, scope.location
    confirm = scope.confirmation
    if scope.status == "greeting":
        return GREETING
    state = replace(state, question="", offer="", offered_options=(), fact_intent=(), identity_offer=None,
                    location_subject="", resume_aspect="")
    scope = replace(scope, state=state)
    # Fence the previous subject immediately. A newly selected identity is local until delivery.
    call.consultation_context = (clear_program(state, state.requested_program)
                                 if state.program and not same_label(state.program, prior_context.program) else state)
    call.consultation_pending = None
    call.consultation_task = asyncio.current_task()
    evidence = state
    snapshot = skill_cache.current()
    epoch = skill_cache.trust_epoch
    plan = None
    reserved = set()
    excerpt_reserved = False

    def reserve_excerpt():
        nonlocal excerpt_reserved
        check_turn()
        if excerpt_reserved:
            return False
        excerpt_reserved = True
        return True

    def trusted():
        return not snapshot or skill_cache.trusted(snapshot, epoch)

    def check_turn():
        if events.calls.get(call_id) is not call or call.turn != turn or call.generation != generation or events.obsolete():
            raise asyncio.CancelledError
        if not trusted():
            raise SnapshotRevoked

    async def lookup(name, args):
        check_turn()
        signature = (name, json.dumps(args, sort_keys=True))
        if not plan.permits(snapshot, scope, name, args) or len(reserved) >= plan.budget or signature in reserved:
            return {"failure": "requested_lookup_unavailable"}
        reserved.add(signature)
        try:
            response = await gateway_request(adapter.client, "POST", "call",
                                             {"call_id": call_id, "turn": turn, "name": name, "arguments": args})
        except (TimeoutError, OSError, ValueError, aiohttp.ClientError):
            response = {"failure": "upstream_tool_failure"}
        check_turn()
        expiry = (response.get("lookup") or {}).get("fresh_until_ms")
        if expiry and expiry <= time.time_ns() // 1_000_000:
            return {"failure": "program_reference_expired"}
        return response

    def stage_context(question="", offer="", options=()):
        check_turn()
        pending = replace(evidence, question=question, offer=offer, offered_options=tuple(options))
        call.consultation_pending = events.ConsultationPublication(turn, generation, pending, trusted)

    def stage_program(verified=()):
        nonlocal evidence
        if verified:
            name, code, group, levels, spoken_levels = verified
            prior = evidence
            evidence = select_program(evidence, name)
            if evidence.program:
                same = same_label(name, prior.program) or bool(
                    ({code.upper(), group.upper()} & {prior.program_code.upper(), prior.group_code.upper()}) - {""})
                if same and not prior.program_code and code.upper() == prior.group_code.upper():
                    code = ""
                evidence = replace(evidence, program_code=code or (prior.program_code if same else evidence.program_code),
                                   group_code=group or (prior.group_code if same else evidence.group_code),
                                   levels=levels or evidence.levels,
                                   spoken_levels=tuple(dict.fromkeys((*evidence.spoken_levels, *spoken_levels))))
        stage_context()

    async def describe(course, available, budget, aspect):
        if not evidence.program and any(same_label(course, name) for name in evidence.ambiguous_courses):
            return knowledge_fallback(call_id, start, "program_or_level_ambiguous")
        spoken, verified, candidate = await describe_selected(adapter, call_id, model, lookup, snapshot,
                                                               reserve_excerpt, evidence, start,
                                                               contains_key, parse, check_turn, available, budget,
                                                               aspect, course)
        if candidate:
            return confirm_identity(candidate)
        stage_program(verified)
        return spoken

    async def run_facts(course, selected, names, available, budget, detail_aspect=""):
        nonlocal evidence
        if not selected.program and any(same_label(course, name) for name in selected.ambiguous_courses):
            return knowledge_fallback(call_id, start, "program_or_level_ambiguous")
        review = selected.unresolved_tuition == (program_key(course), selected.level)
        if names == {TUITION} and review and not (detail_aspect or scope.additional_aspects or location):
            stage_context()
            return fallback(call_id, start, "tuition_needs_review",
                            "Dạ, lần tra trước báo học phí cần đối chiếu. Em có thể giúp anh chị xem các lựa chọn học phần ạ?")
        async def detail_lookup(aspect):
            return await lookup_course_detail(adapter, call_id, model, lookup, snapshot, reserve_excerpt,
                                              selected, course, aspect, parse, check_turn, contains_key)

        async def location_lookup():
            args = {"topic": course, "city": selected.city}
            response = await lookup(DISCOVERY, args)
            reference = consultation_reference(DISCOVERY, response.get("content"), args)
            listed = (reference or {}).get("listed_in_city", ())
            if not any(same_label(course, name) for name in listed):
                return DetailOutcome(failure="location_unverified")
            text = f"Danh mục có khóa này tại {selected.city}."
            return (DetailOutcome(text=text) if safe_program_name(selected.city, contains_key)
                    else DetailOutcome(failure="location_unverified"))

        extras = {label: (COURSE_KNOWLEDGE, lambda label=label: detail_lookup(label))
                  for label in (detail_aspect, *scope.additional_aspects) if label}
        if location and selected.city:
            extras["nơi học"] = (DISCOVERY, location_lookup)
        spoken, verified, reason, candidate = await exact_course_answer(
            lookup, call_id, sorted(names), course, start, selected,
            available, budget, scope.other_levels,
            extras, review)
        if reason == "tuition_needs_review":
            evidence = replace(evidence, unresolved_tuition=(program_key(course), selected.level))
        if candidate:
            return confirm_identity(candidate, spoken if verified else "")
        stage_program(verified)
        if location and not selected.city:
            evidence = replace(evidence, location_subject=course)
            question = "Anh chị muốn học ở tỉnh hoặc thành phố nào ạ?"
            if len(spoken) + len(question) + 1 <= MAX_SPOKEN_CHARS:
                stage_context("city")
                return spoken + " " + question
            stage_context()
        return spoken

    def no_location():
        topic = scope.course or scope.topic or scope.subject
        subject = f" cho {topic}" if topic else ""
        city = f" tại {state.city}" if state.city else ""
        text = f"Dạ, em chưa xác minh được nơi học{subject}{city}."
        if len(text) > MAX_SPOKEN_CHARS:
            text = "Dạ, em chưa xác minh được nơi học cho lựa chọn này."
        question = " Anh chị muốn xem nội dung khóa này không ạ?" if scope.course else " Anh chị đang quan tâm khóa nào ạ?"
        if scope.course and evidence.program and len(text + question) <= MAX_SPOKEN_CHARS:
            stage_context("offer", evidence.program)
        return fallback(call_id, start, "location_unverified",
                        text + question if len(text + question) <= MAX_SPOKEN_CHARS else text)

    def unresolved_program(reason):
        nonlocal evidence
        evidence = replace(clear_program(evidence), fact_intent=tuple(sorted(scope.facts)))
        stage_context("program")
        return fallback(call_id, start, reason, "Anh chị cho em xin tên chính xác của khóa muốn tìm hiểu được không ạ?")

    def confirm_identity(candidate, prefix=""):
        nonlocal evidence
        evidence = clear_program(evidence)
        question = f"Anh chị muốn hỏi khóa {candidate.name}, đúng không ạ?"
        if (not candidate.fresh() or len(question) > MAX_SPOKEN_CHARS
                or not safe_program_name(candidate.name, contains_key)):
            return unresolved_program("program_identity_mismatch")
        evidence = replace(evidence, identity_offer=candidate, fact_intent=tuple(sorted(scope.facts)))
        stage_context("identity")
        if prefix:
            prefix = prefix.removesuffix(".")
            if len(prefix) + len(question) + 3 <= MAX_SPOKEN_CHARS:
                return grounded_answer(call_id, start, "structured_program_fields", prefix + ". " + question)
            deferred = "Em sẽ tra tiếp phần còn lại sau khi xác nhận tên khóa."
            if len(question) + len(deferred) + 1 <= MAX_SPOKEN_CHARS:
                question += " " + deferred
        return fallback(call_id, start, "program_identity_confirmation", question)

    def acknowledge_program():
        nonlocal evidence
        spoken = f"Dạ, em đã xác nhận khóa {evidence.program}."
        candidate = prior_context.identity_offer
        if (scope.status == "identity_confirmed" and candidate
                and safe_program_name(candidate.requested_aspect, contains_key)):
            labels = {TUITION: "học phí", ROADMAP: "lộ trình", COURSE_KNOWLEDGE: "thời lượng"}
            parts = [labels[name] for name in prior_context.fact_intent if name in labels]
            if not (COURSE_KNOWLEDGE in prior_context.fact_intent and candidate.requested_aspect == "thời gian học"):
                parts.append(candidate.requested_aspect)
            follow_up = f" Anh chị muốn em tra tiếp {' và '.join(parts)} không ạ?"
            if len(spoken + follow_up) <= MAX_SPOKEN_CHARS:
                spoken += follow_up
            else:
                spoken += " Anh chị muốn em tra tiếp câu hỏi trước không ạ?"
            if len(spoken) <= MAX_SPOKEN_CHARS and safe_program_name(evidence.program, contains_key):
                resume = "" if candidate.requested_aspect == "thời gian học" else candidate.requested_aspect
                evidence = replace(evidence, fact_intent=prior_context.fact_intent, resume_aspect=resume)
                stage_context("resume")
                return grounded_answer(call_id, start, "reference_only", spoken)
        if len(spoken) > MAX_SPOKEN_CHARS or not safe_program_name(evidence.program, contains_key):
            return unresolved_program("program_unresolved")
        stage_program()
        return grounded_answer(call_id, start, "reference_only", spoken)

    def render_choice(reference):
        begin = time.monotonic()
        if not location and scope.course and not evidence.program:
            return ""
        requested = (evidence.program or scope.course) if scope.course else ""
        spoken = render_reference(reference, location, requested)
        if spoken and len(spoken) <= MAX_SPOKEN_CHARS and not contains_key(spoken):
            listed = reference.get("listed_in_city", ())
            offered = next((name for name in listed if not requested or same_label(name, requested)), "")
            if location and offered:
                stage_context("offer", offered)
            elif not requested:
                options = tuple(name for name in reference.get("courses", ())[:2] if mentioned(name, spoken))
                stage_context("program" if options else "goal", options=options)
            else:
                stage_context()
            return grounded_answer(call_id, begin, "reference_only", spoken)
        return ""

    async def discover(args, remaining, *, reuse=False):
        nonlocal evidence, scope
        if reuse and state.discovery:
            reference = state.discovery.reference(args["topic"], args.get("city", ""))
            if reference and (spoken := render_choice(reference)):
                events.emit(call_id, "mcp_context", "completed", code="fresh_discovery")
                return spoken, ""
        response = await lookup(DISCOVERY, args)
        reference = consultation_reference(DISCOVERY, response.get("content"), args)
        if reference:
            requested = scope.course or scope.subject
            evidence = remember_discovery(use_reference(evidence, reference, requested), response, args, reference)
            if scope.subject and not scope.course:
                if not evidence.program:
                    return "", "program_unresolved"
                scope = replace(scope, state=evidence, course=evidence.program, status="catalog")
                if scope.facts and remaining:
                    return await run_facts(scope.course, scope.state, scope.facts, available, remaining, aspect), ""
                if aspect and remaining and not location:
                    return await describe(scope.course, available, remaining, aspect), ""
                if not location:
                    if not (scope.facts or aspect):
                        return acknowledge_program(), ""
                    stage_program()
                    return course_limitation(call_id, start, scope.course, "thông tin anh chị vừa hỏi",
                                             "requested_lookup_unavailable", contains_key), ""
            if spoken := render_choice(reference):
                return spoken, ""
        return "", response.get("failure") or "no_verified_knowledge"

    try:
        if scope.policy_limit:
            return fallback(call_id, start, scope.policy_limit,
                            BIZ_FALLBACK if scope.policy_limit == "unsupported_operational_fact"
                            else "Dạ, em chưa xác nhận được thông tin tuyển sinh của khóa này. Anh chị muốn xem nội dung khóa trước không ạ?")
        if scope.status == "city_unclear":
            evidence = replace(evidence, location_subject=scope.state.location_subject or prior_context.location_subject)
            stage_context("city")
            return fallback(call_id, start, "location_or_program_unclear",
                            "Anh chị vừa nói tên khóa học hay tên tỉnh, thành phố ạ?")
        if scope.status == "location_subject_required":
            stage_context("location_program")
            return fallback(call_id, start, "program_name_required", "Anh chị muốn tìm nơi học cho khóa nào ạ?")
        if scope.status == "identity_pending":
            return (confirm_identity(prior_context.identity_offer) if snapshot
                    else fallback(call_id, start, "skills_unavailable"))
        if scope.status == "identity_declined":
            return unresolved_program("program_unresolved")
        if scope.status == "identity_confirmed":
            return acknowledge_program() if snapshot else fallback(call_id, start, "skills_unavailable")
        if scope.status in {"ambiguous", "comparison"}:
            evidence = replace(evidence, fact_intent=tuple(sorted(scope.facts))) if scope.status == "ambiguous" else evidence
            stage_context("program" if scope.status == "ambiguous" else "")
            question = ("Anh chị muốn so sánh những chương trình nào ạ?" if scope.status == "comparison"
                        else "Anh chị đang muốn hỏi khóa nào ạ?")
            return fallback(call_id, start, scope.status, question)
        if scope.status == "preference":
            stage_context(prior_context.question, prior_context.offer, prior_context.offered_options)
            return "Dạ, em đã ghi nhận ạ."
        if confirm and not scope.describe:
            if confirm == "no" and prior_context.question == "offer":
                if state.program:
                    stage_context()
                    return "Dạ, em hiểu ạ."
                stage_context("program", options=state.courses[:2])
                return fallback(call_id, start, "offer_declined", clarification(state))
            if state.program or state.requested_program:
                stage_context()
                return "Dạ, em hiểu ạ."
            stage_context(prior_context.question or "field", options=prior_context.offered_options)
            return fallback(call_id, start, "ambiguous_confirmation",
                            clarification(state) if state.courses else "Anh chị đang cân nhắc lĩnh vực nào ạ?")
        if scope.status == "generic":
            if state.topic and state.courses and not (state.program or state.requested_program):
                stage_context("program", options=state.courses[:2])
                question = clarification(state)
            elif state.topic:
                stage_context("goal")
                question = f"Dạ, em đã ghi nhận mục tiêu học {state.topic} của anh chị."
            else:
                stage_context("field")
                question = "Dạ, để chọn khóa phù hợp, anh chị đang cân nhắc nghề hoặc lĩnh vực nào ạ?"
            return fallback(call_id, start, "goal_needs_specialization", question)
        if location and scope.course and not (state.city or scope.facts or aspect):
            evidence = replace(evidence, location_subject=scope.course)
            stage_context("city")
            return fallback(call_id, start, "location_city_required", "Anh chị muốn học ở tỉnh hoặc thành phố nào ạ?")
        if scope.entry and not (scope.facts or aspect or location):
            return fallback(call_id, start, "admissions_program_unverified",
                            "Dạ, em chưa có thông tin tuyển sinh đã xác minh cho khóa này.")
        if not snapshot:
            return fallback(call_id, start, "skills_unavailable")
        deadline = int(os.getenv("AAU_MCP_TURN_SECONDS", "22"))
        async with asyncio.timeout(min(40, max(5, deadline))):
            manifest = await gateway_request(adapter.client, "GET", "tools")
            check_turn()
            descriptors = manifest.get("tools", [])
            if not descriptors:
                return fallback(call_id, start, "gateway_unavailable")
            plan = OperationPlan(BUSINESS_TOOLS.intersection(tool["name"] for tool in descriptors),
                                 min(5, max(1, manifest["max_calls"])))
            available, budget = plan.available, plan.budget
            active = scope.activations(available)
            events.emit(call_id, "mcp_context", "completed", code="skill_snapshot",
                        skill_revision=snapshot.revision, skills=tuple(
                            entry.id for entry in snapshot.select(active) if entry.kind == "skill"))
            if scope.course and (scope.facts or scope.additional_aspects or aspect and location):
                return await run_facts(scope.course, state, scope.facts, available, budget, aspect)
            if scope.facts and scope.status == "unscoped":
                evidence = replace(evidence, fact_intent=tuple(sorted(scope.facts)))
                stage_context("program", options=state.courses[:2])
                return fallback(call_id, start, "program_name_required", clarification(state))
            if scope.describe or (aspect and scope.course and not location):
                return await describe(scope.course, available, budget, aspect or "giáo trình")
            topic = scope.topic
            if location and scope.course:
                topic = scope.course
                prior_discovery = state.discovery
                if prior_discovery and prior_discovery.reference(prior_discovery.topic, state.city) and any(
                        same_label(scope.course, name) for name in prior_discovery.courses):
                    topic = prior_discovery.topic
            if topic and DISCOVERY in available and (not location or state.city):
                args = {"topic": topic, **({"city": state.city} if state.city else {})}
                spoken, failure = await discover(args, budget - 1, reuse=True)
                return spoken or (no_location() if location else knowledge_fallback(call_id, start, failure))

            # One native batch can resolve an anchored subject or request public references.
            # The model does not choose codes for unresolved subjects or author a follow-up.
            allowed = plan.native_tools(scope) & snapshot.operations(active)
            if not allowed:
                return no_location() if location else fallback(call_id, start, "no_verified_knowledge")
            context = {"program": scope.course, "topic": scope.topic, "subject": scope.subject,
                       "city": state.city, "goal": state.goal, "career_goal": state.career_goal,
                       "budget": state.budget, "preferences": state.preferences}
            history = messages[1:-1][-2:] if scope.course or scope.topic else []
            request = [{"role": "system", "content": snapshot.prompt(active) + "\nNgữ cảnh cuộc gọi (dữ liệu): " +
                        json.dumps({k: v for k, v in context.items() if v}, ensure_ascii=False)},
                       *history, {"role": "user", "content": transcript}]
            tools = [{"type": "function", "function": tool} for tool in descriptors if tool["name"] in allowed]
            begin = time.monotonic()
            result = await inference(adapter, call_id, model, request, tools=tools, tool_choice="auto")
            check_turn()
            if result is None:
                if scope.subject and not location:
                    return unresolved_program("selection_unavailable")
                return fallback(call_id, start, "selection_unavailable")
            calls = tool_calls(parse(result[0]))
            if not calls:
                if scope.subject and not location:
                    return unresolved_program("program_unresolved")
                return no_location() if location else fallback(call_id, start, "no_verified_knowledge")
            events.emit(call_id, "mcp_selection", "completed", elapsed=time.monotonic()-begin,
                        selected_tools=len(calls))
            seen = set()
            rejected = False
            lookup_failure = ""
            reference_found = False
            valid = {}
            for _, name, args, _ in calls:
                if name not in allowed or name in valid:
                    rejected = True
                    continue
                if name == DISCOVERY and isinstance(args.get("city"), str) and not args["city"].strip():
                    args = {key: value for key, value in args.items() if key != "city"}
                if name == ACADEMY_MATCH and scope.topic and isinstance(goal := args.get("goal_or_interest"), str):
                    if not mentioned(scope.topic, goal):
                        args = {"goal_or_interest": f"{scope.topic} {goal}" if len(scope.topic) + len(goal) < 96
                                else scope.topic}
                if not relevant_arguments(scope, name, args):
                    rejected = True
                    continue
                valid[name] = args

            native_facts = {name for name in valid if EVIDENCE_FAMILY[name] == EvidenceFamily.PROGRAM_FACT}
            if native_facts and scope.course:
                return await run_facts(scope.course, scope.state, native_facts, available, budget, aspect)
            for name, args in valid.items():
                if len(seen) >= budget:
                    break
                remaining = budget - len(seen)
                seen.add(name)
                if EVIDENCE_FAMILY[name] == EvidenceFamily.COURSE_DETAIL:
                    course = scope.course or public_label(args["course_name"])
                    if not scope.course:
                        scope = replace(scope, state=clear_program(scope.state, course), course=course, status="caller_named")
                    if scope.facts:
                        return await run_facts(scope.course, scope.state, scope.facts, available, remaining, aspect)
                    evidence = scope.state
                    selected_aspect = aspect or public_label(args.get("aspect")) or "giáo trình"
                    return await describe(scope.course, available - (seen - {name}), remaining, selected_aspect)
                if EVIDENCE_FAMILY[name] == EvidenceFamily.DISCOVERY:
                    if location and state.city:
                        args = {**args, "city": state.city}
                    spoken, failure = await discover(args, remaining - 1)
                    if spoken:
                        return spoken
                    lookup_failure = lookup_failure or failure
                    continue
                response = await lookup(name, args)
                lookup_failure = lookup_failure or response.get("failure", "")
                if reference := consultation_reference(name, response.get("content"), args):
                    reference_found = True
                    evidence = use_reference(evidence, reference, scope.course)
                    if not aspect and (spoken := render_choice(reference)):
                        return spoken
            if location:
                return no_location()
            if scope.course:
                stage_context()
                return course_limitation(call_id, start, scope.course, "thông tin anh chị vừa hỏi",
                                         lookup_failure or "no_verified_knowledge", contains_key)
            if scope.subject:
                return unresolved_program(lookup_failure or "program_unresolved")
            if reference_found:
                stage_context()
                return grounded_answer(call_id, begin, "reference_only",
                                       "Anh chị muốn tìm hiểu loại văn bằng nào ạ?" if aspect in {"chứng chỉ", "văn bằng"}
                                       or STRUCTURAL_KNOWLEDGE in seen else discovery_clarification(state))
            if lookup_failure == "invalid_arguments" or rejected and not seen:
                stage_context("program" if evidence.courses else "field", options=evidence.courses[:2])
                return fallback(call_id, start, lookup_failure or "unanchored_tool_arguments",
                                clarification(evidence) if evidence.courses else CLARIFY)
            return knowledge_fallback(call_id, start, lookup_failure or "no_verified_knowledge")
    except SnapshotRevoked:
        call.consultation_pending = None
        return fallback(call_id, start, "skills_unavailable")
    except (TimeoutError, OSError, ValueError, KeyError, TypeError, aiohttp.ClientError) as exc:
        if isinstance(exc, TimeoutError) and scope.subject and not scope.course:
            evidence = clear_program(evidence)
            stage_context("program")
        return fallback(call_id, start, "timeout" if isinstance(exc, TimeoutError) else "gateway_unavailable")
    finally:
        if call.consultation_task is asyncio.current_task():
            call.consultation_task = None


def fallback(call_id, start, code, text=SAFE_FALLBACK):
    events.emit(call_id, "mcp_fallback", "completed", elapsed=time.monotonic()-start, code=code, grounding="none")
    return text


def grounded_answer(call_id, begin, grounding, text):
    elapsed = time.monotonic()-begin
    events.emit(call_id, "response_generation", "completed", elapsed=elapsed)
    events.emit(call_id, "mcp_answer", "completed", elapsed=elapsed, grounding=grounding)
    return text


def discovery_clarification(context):
    if context.courses:
        return clarification(context)
    if context.goal:
        topic = context.topic or context.academy
        return (f"Về {topic}, anh chị đã có kinh nghiệm hay muốn bắt đầu từ cơ bản ạ?" if topic
                else "Với mục tiêu đó, anh chị muốn bắt đầu từ cơ bản hay học nâng cao ạ?")
    topic = context.topic or context.academy
    return f"Về {topic}, anh chị muốn học để đi làm hay theo sở thích ạ?" if topic else SAFE_FALLBACK


def knowledge_fallback(call_id, start, code):
    messages = {
        "program_identity_mismatch": "Dạ, kết quả tra cứu thuộc khóa khác. Anh chị có tên đầy đủ hoặc mã khóa để em đối chiếu không ạ?",
        "program_or_level_ambiguous": "Dạ, em cần xác nhận đúng khóa hoặc cấp độ. Anh chị muốn hỏi trọn khóa hay một học phần cụ thể ạ?",
        "tuition_needs_review": "Dạ, học phí khóa này đang cần đối chiếu. Em chưa có mức học phí trọn khóa đã xác nhận để báo anh chị.",
        "tuition_missing": "Dạ, nguồn tra cứu chưa có mức học phí đã xác nhận cho lựa chọn này.",
        "course_evidence_unrelated": "Dạ, tài liệu tra được chưa có nội dung đủ rõ cho đúng khóa này.",
        "program_evidence_unverified": "Dạ, em chưa có dữ liệu đã xác minh cho lựa chọn này.",
        "response_limit": "Dạ, kết quả tra cứu quá lớn để em xác minh đầy đủ. Anh chị muốn xem một học phần cụ thể không ạ?",
        "upstream_tool_failure": "Dạ, nguồn tra cứu hiện chưa trả được thông tin. Anh chị có thể hỏi em về phần khác ạ.",
    }
    return fallback(call_id, start, code, messages.get(code, SAFE_FALLBACK))


def exact_arguments(name, course, selected):
    if not same_label(course, selected.program):
        selected = clear_program(selected)
    code = selected.program_code
    if name == ROADMAP:
        return {"course_name_or_code": code or selected.group_code or course}
    args = ({"course_code": code} if code else {"group_code": selected.group_code}
            if selected.group_code else {"course_name": course})
    if name == COURSE_KNOWLEDGE:
        return {**args, "aspect": "thời gian học"}
    if selected.level:
        args["level_name"] = selected.level
    return args


async def exact_course_answer(execute, call_id, tools, course, start, selected,
                              available, budget, other_levels, extras, review):
    tasks = {}
    failures = {}
    for name in tools:
        if name == TUITION and review:
            failures[name] = "tuition_needs_review"
        elif name in available and len(tasks) < budget:
            tasks[name] = asyncio.create_task(execute(name, exact_arguments(name, course, selected)))
        else:
            failures[name] = "requested_lookup_unavailable"
    for label, (operation, fetch) in extras.items():
        if operation in available and len(tasks) < budget:
            tasks[label] = asyncio.create_task(fetch())
        else:
            failures[label] = "requested_lookup_unavailable"
    events.emit(call_id, "mcp_context", "completed", code="exact_program_route", selected_tools=len(tasks))
    try:
        results = dict(zip(tasks, await asyncio.gather(*tasks.values())))
    finally:
        for task in tasks.values():
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
    if events.obsolete():
        raise asyncio.CancelledError
    evidence = []
    details = []
    identity = ()
    candidate = None
    for label in (label for label in extras if label in results):
        detail_result = results.pop(label)
        if detail_result.text:
            details.append((label, detail_result.text))
        if detail_result.failure:
            failures[label] = detail_result.failure
        identity = identity or detail_result.identity
        candidate = candidate or detail_result.candidate
    code = selected.program_code or selected.group_code
    for name, result in results.items():
        lookup = result.get("lookup") or {}
        if lookup.get("fresh_until_ms") and lookup["fresh_until_ms"] <= time.time_ns() // 1_000_000:
            failures[name] = "program_reference_expired"
            continue
        value = result.get("content")
        level = selected.level if name == TUITION else ""
        fact = (extract_duration(value, course, "thời gian học", code, selected.level) if name == COURSE_KNOWLEDGE
                else extract_program(name, value, course, code, level))
        if fact is None:
            failures[name] = result.get("failure") or (
                "duration_unverified" if name == COURSE_KNOWLEDGE and standard_course(value, course, "thời gian học", code)
                else program_failure(name, value, course, code, level))
            if name == COURSE_KNOWLEDGE and not selected.program and not candidate:
                candidate = confirmation_candidate(value, course, "thời gian học", lookup.get("fresh_until_ms"))
        else:
            evidence.append(fact)
    reason = failures.get(TUITION) or next(iter(failures.values()), "")
    if not evidence and not details:
        if len(failures) == 1 and failures.get(COURSE_KNOWLEDGE) in {
                "program_evidence_unverified", "duration_unverified", "no_matching_data"}:
            return fallback(call_id, start, "duration_unverified",
                            "Dạ, em chưa xác minh được thời lượng của khóa này."), identity, reason, candidate
        return knowledge_fallback(call_id, start, reason), identity, reason, candidate
    begin = time.monotonic()
    labels = {TUITION: "học phí", ROADMAP: "lộ trình", COURSE_KNOWLEDGE: "thời lượng học"}
    note = f" Em chưa xác minh được {' và '.join(labels.get(name, name) for name in failures)}." if failures else ""
    deferred = " Anh chị muốn em xem tiếp phần còn lại không ạ?"
    if len(note) > 78:
        note = deferred
    omit = selected.spoken_levels if other_levels else ()
    text, spoken_levels = render_program_details(evidence, MAX_SPOKEN_CHARS - len(note), omit)
    if not text and evidence:
        text, spoken_levels = render_program_details(evidence, MAX_SPOKEN_CHARS, omit)
    if not text and len(evidence) > 1:
        # Keep one complete, qualified fact when the combined rendering cannot fit.
        note = deferred
        for fact in sorted(evidence, key=lambda item: item.tuition_vnd is None):
            text, spoken_levels = render_program_details([fact], MAX_SPOKEN_CHARS - len(note), omit)
            if text:
                break
    for label, detail in details:
        if len(text) + len(detail) + len(note) + bool(text) <= MAX_SPOKEN_CHARS or not text:
            text = " ".join(part for part in (text, detail) if part)
        else:
            note = note or f" Anh chị muốn nghe thêm về {label} không ạ?"
    if not text or UNSAFE_SPEECH.search(text):
        return fallback(call_id, start, "program_facts_inconsistent"), (), "program_facts_inconsistent", candidate
    if len(text + note) <= MAX_SPOKEN_CHARS:
        text += note
    elif note and len(text + deferred) <= MAX_SPOKEN_CHARS:
        text += deferred
    for name, failure in failures.items():
        events.emit(call_id, "mcp_context", "completed", code="duration_unverified" if name == COURSE_KNOWLEDGE else failure)
    name, code, group = identity[:3] if identity else (evidence[0].course if evidence else course, "", "")
    verified = (name, next((item.code for item in evidence if item.code), code), group,
                next((item.levels for item in evidence if item.levels), ()), spoken_levels) if evidence else identity
    return (grounded_answer(call_id, begin, "structured_program_fields" if evidence else "reference_only", text),
            verified, reason, candidate)


def course_limitation(call_id, start, course, aspect, code, contains_key):
    text = f"Dạ, em chưa xác minh được {aspect} của khóa {course}."
    if len(text) > MAX_SPOKEN_CHARS or UNSAFE_SPEECH.search(text) or contains_key(text):
        text = "Dạ, nguồn tra cứu chưa xác nhận được phần thông tin này cho khóa anh chị chọn."
    return fallback(call_id, start, code, text)


async def describe_selected(adapter, call_id, model, execute, snapshot, reserve_excerpt, state, start, contains_key, parse,
                            check_turn, available, remaining, aspect, course):
    failure = "curriculum_unavailable"
    identity = ()
    if COURSE_KNOWLEDGE in available and remaining:
        detail = await lookup_course_detail(adapter, call_id, model, execute, snapshot, reserve_excerpt,
                                            state, course, aspect,
                                            parse, check_turn, contains_key)
        failure, identity = detail.failure, detail.identity
        remaining -= 1
        if detail.candidate:
            return "", (), detail.candidate
        if detail.text:
            return grounded_answer(call_id, time.monotonic(), "reference_only", detail.text), identity, None
    if not state.level and ROADMAP in available and remaining and program_key(aspect) in {"giáo trình", "nội dung học", "nội dung khóa học"}:
        args = exact_arguments(ROADMAP, course, state)
        response = await execute(ROADMAP, args)
        fact = extract_program(ROADMAP, response.get("content"), course, state.program_code or state.group_code)
        if fact and not response.get("failure"):
            note = " Em chưa xác minh được giáo trình chi tiết."
            text, spoken = render_program_details([fact], MAX_SPOKEN_CHARS - len(note))
            name, code, group = identity[:3] if identity else (fact.course, "", "")
            identity = (name, fact.code or code, group, fact.levels, ())
            if (text and any(not same_label(label, course) for label, _ in fact.levels)
                    and not UNSAFE_SPEECH.search(text) and not contains_key(text)):
                answer = grounded_answer(call_id, time.monotonic(), "structured_program_fields", text + note)
                return answer, (*identity[:4], spoken), None
    return course_limitation(call_id, start, state.level or course, aspect, failure, contains_key), identity, None


def confirmation_candidate(value, requested, aspect, fresh_until):
    record = read_record(value) or {}
    canonical, anchor = record.get("canonical"), record.get("crm_anchor")
    if not isinstance(canonical, dict):
        return None
    anchor = anchor if isinstance(anchor, dict) else {}
    name = public_label(canonical.get("canonical_name_vi"))
    code = program_code(canonical.get("code"))
    group = program_code(anchor.get("group_code"))
    matched_group = code.upper() == group.upper() and same_label(name, anchor.get("group_name"))
    full = record.get("full_program")
    matched_course = (isinstance(full, dict) and full.get("available") is True
                      and same_label(full.get("program_name"), name)
                      and program_code(full.get("program_code")).upper() == code.upper())
    if (name and code and not same_label(name, requested) and (matched_group or matched_course)
            and standard_course(record, name, aspect, code)):
        max_expiry = time.time_ns() // 1_000_000 + 300_000
        return IdentityCandidate(name, "" if matched_group else code, group if matched_group else "", requested,
                                 min(max_expiry, fresh_until) if fresh_until else max_expiry, aspect)
    return None


async def lookup_course_detail(adapter, call_id, model, execute, snapshot, reserve_excerpt, state, course, aspect,
                               parse, check_turn, contains_key):
    args = {**exact_arguments(COURSE_KNOWLEDGE, course, state), "aspect": aspect}
    response = await execute(COURSE_KNOWLEDGE, args)
    if failure := response.get("failure"):
        return DetailOutcome(failure=failure)
    fresh_until = (response.get("lookup") or {}).get("fresh_until_ms")
    if fresh_until and fresh_until <= time.time_ns() // 1_000_000:
        return DetailOutcome(failure="program_reference_expired")
    value = response.get("content")
    code = state.program_code or state.group_code
    reference, failure = course_reference(value, args, course, code, state.level)
    identity = ()
    if standard := standard_course(value, course, aspect, code):
        canonical = standard["canonical"]
        anchor = standard.get("crm_anchor") or {}
        resolved_code = program_code(canonical.get("code"))
        group = program_code(anchor.get("group_code"))
        if resolved_code and resolved_code.upper() == group.upper() and same_label(
                canonical.get("canonical_name_vi"), anchor.get("group_name")):
            identity = (public_label(anchor["group_name"]), "", group, (), ())
        else:
            identity = (course, resolved_code, "", (), ())
    if reference:
        identity = identity or (course, "", "", (), ())
        text = await relevant_excerpt(adapter, call_id, model, snapshot, reserve_excerpt, reference,
                                      parse, check_turn, contains_key)
        if text:
            return DetailOutcome(text=text, identity=identity)
    candidate = confirmation_candidate(value, course, aspect, fresh_until) if not (state.program or identity) else None
    return DetailOutcome(failure=failure or "course_evidence_unrelated", identity=identity, candidate=candidate)


async def relevant_excerpt(adapter, call_id, model, snapshot, reserve_excerpt, reference, parse, check_turn, contains_key):
    # Keep curated passages whole so adjacent qualifications are retained.
    curated = "verified_text" in reference or "excerpts" in reference
    passages = ([reference["verified_text"]] if "verified_text" in reference else reference.get("excerpts")
                or re.split(r"(?<=[.!?])\s+", reference["excerpt"]))
    def safe_quote(text):
        if len(text) > MAX_SPOKEN_CHARS:
            return False
        if not curated:
            return safe_reference_answer(text, contains_key)
        return not (UNSAFE_SPEECH.search(text) or PRIVATE_FACT.search(text) or contains_key(text)
                    or BRANCH.search(text) or UNSUPPORTED_PROMISE.search(text) or OUT_OF_SCOPE_EXCERPT.search(text))

    passages = [text for text in passages if safe_quote(text)]
    if not passages:
        return ""
    if len(passages) == 1:
        return passages[0] if curated else ""
    if not reserve_excerpt():
        return ""
    name = "aau_select_course_excerpt"
    check_turn()
    result = await inference(adapter, call_id, model, [
        {"role": "system", "content": snapshot.prompt({"academic", "identity"}) + "\n" + (
            "Chọn chỉ số của đoạn cung cấp kỹ năng, bài tập hoặc chi tiết cụ thể đúng khóa và đúng khía cạnh. "
            "Đọc toàn đoạn để giữ điều kiện và phủ định. Bỏ qua đoạn chung chung hoặc lạc đề. "
            "Chỉ gọi công cụ với chỉ số, dùng 0 nếu không có đoạn phù hợp.")},
        {"role": "user", "content": f'Khóa {reference["course"]}, khía cạnh {reference["aspect"]}. '
         "Câu nào cung cấp chi tiết hữu ích về khía cạnh này?\n"
         + json.dumps(dict(enumerate(passages, 1)), ensure_ascii=False)},
    ], tools=[{"type": "function", "function": {
        "name": name, "description": "Select a numbered source sentence, or 0 if no sentence answers the question.",
        "parameters": {"type": "object", "properties": {"sentence": {"type": "integer", "minimum": 0,
                                                                      "maximum": len(passages)}},
                       "required": ["sentence"], "additionalProperties": False},
    }}], tool_choice="auto")
    check_turn()
    calls = tool_calls(parse(result[0])) if result else []
    number = calls[0][2].get("sentence") if len(calls) == 1 and calls[0][1] == name else None
    if type(number) is int and 1 <= number <= len(passages):
        return passages[number - 1]
    return ""


def safe_reference_answer(text, contains_key):
    return bool(text) and not (UNSAFE_SPEECH.search(text) or PRIVATE_FACT.search(text) or contains_key(text)
                              or UNVERIFIED_FACT.search(text) or BRANCH.search(text) or UNSUPPORTED_PROMISE.search(text))


def safe_program_name(text, contains_key):
    return bool(text) and not (UNSAFE_SPEECH.search(text) or PRIVATE_FACT.search(text) or contains_key(text))
