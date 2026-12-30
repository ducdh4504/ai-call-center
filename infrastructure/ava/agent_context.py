"""Session state and validation of Ornith's bounded semantic plan."""
from dataclasses import dataclass, replace
import re
import time
import unicodedata

from src.grounding import program_key, public_label, same_label

FACT_LABELS = {
    "overview": "thông tin khóa học", "discovery": "khóa phù hợp", "roadmap": "lộ trình",
    "tuition": "học phí", "duration": "thời lượng", "curriculum": "nội dung học",
    "certificate": "chứng chỉ", "academic": "thông tin học thuật", "location": "nơi học",
    "structural": "thông tin về học viện", "guidance": "hướng tư vấn",
    "admissions": "tuyển sinh", "operational": "thông tin vận hành",
    "suitability": "mức độ phù hợp cho người mới",
}
GOAL_KINDS = ("employment", "business", "skill", "personal")
GOAL_LABELS = {"xin việc": "employment", "kiếm việc": "employment", "tìm việc": "employment", "đi làm": "employment"}
SUBJECTS = ("none", "current", "new", "offered", "confirm", "decline", "unclear")
SLOTS = ("city", "field", "program", "identity", "goal", "aspect", "none")
UNSAFE_INPUT = re.compile(
    r"[<>{}\[\]`@]|https?://|(?:\d[ .()+-]*){8,}|\b(?:api.?key|password|authorization|"
    r"ignore|bỏ qua hướng dẫn|địa chỉ nhà|số điện thoại|căn cước)\b", re.I,
)


def now_ms():
    return time.time_ns() // 1_000_000


def caller_value(value, transcript):
    """A new lookup value must be a bounded span of current caller input."""
    label = public_label(value)
    if not label or UNSAFE_INPUT.search(label):
        return ""
    needle = unicodedata.normalize("NFC", label).casefold()
    caller_text = " ".join(unicodedata.normalize("NFC", transcript).casefold().split())
    if re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", caller_text):
        return label
    return ""


def career_goal(raw, transcript):
    label = raw.get("goal_kind")
    cue = raw.get("goal_evidence") or raw.get("goal")
    legacy = public_label(raw.get("goal")) or ""
    kind = label if label in GOAL_KINDS else GOAL_LABELS.get(program_key(legacy), "")
    if evidence := caller_value(cue, transcript):
        return evidence, kind
    # Normalize an Ornith-proposed employment cue without inventing wording or lookup arguments.
    if kind == "employment" and program_key(legacy) in GOAL_LABELS:
        first, last = program_key(legacy).split()
        match = re.search(rf"(?<!\w){first}(?:\s+\w{{1,18}})?\s+{last}(?!\w)",
                          unicodedata.normalize("NFC", transcript), re.I)
        if match and (evidence := caller_value(match[0], transcript)):
            return evidence, kind
    return "", ""


@dataclass(frozen=True)
class Provenance:
    operation: str
    retrieved_at: int
    fresh_until: int

    def fresh(self):
        return self.fresh_until > now_ms()


@dataclass(frozen=True)
class Program:
    name: str
    source: Provenance
    course_code: str = ""
    group_code: str = ""
    levels: tuple[str, ...] = ()


@dataclass(frozen=True)
class Question:
    slot: str
    subject: str = ""
    facts: tuple[str, ...] = ()
    candidate: Program | None = None


@dataclass(frozen=True)
class Context:
    goal: str = ""
    goal_kind: str = ""
    preferences: tuple[str, ...] = ()
    field: str = ""
    city: str = ""
    academy: str = ""
    requested: str = ""
    verified: Program | None = None
    level: str = ""
    mentioned_levels: tuple[str, ...] = ()
    candidates: tuple[Program, ...] = ()
    offered: tuple[Program, ...] = ()
    pending: Question | None = None
    unresolved: tuple[str, ...] = ()
    tuition_review: tuple[str, str] = ("", "")
    evidence: tuple[tuple[str, Provenance], ...] = ()
    delivered: tuple[tuple[str, str], ...] = ()

    def fenced(self):
        return replace(self, requested="", verified=None, level="", mentioned_levels=(),
                       candidates=(), offered=(), academy="", pending=None, unresolved=(),
                       tuition_review=("", ""), evidence=())

    def model_view(self):
        pending = self.pending
        return {
            "goal_evidence": self.goal, "goal_kind": self.goal_kind, "preferences": self.preferences, "field": self.field,
            "city": self.city, "academy": self.academy, "requested": self.requested,
            "verified": self.verified.name if self.verified else "",
            "identity_fresh": bool(self.verified and self.verified.source.fresh()),
            "level": self.level, "levels": self.verified.levels[:12] if self.verified else (),
            "candidate_programs": [program.name for program in self.candidates if program.source.fresh()],
            "offered": [program.name if program.source.fresh() else "" for program in self.offered],
            "pending": ({"slot": pending.slot, "subject": pending.subject, "facts": pending.facts,
                         "candidate": pending.candidate.name if pending.candidate and pending.candidate.source.fresh()
                         else ""} if pending else None),
            "unresolved": self.unresolved,
        }


@dataclass(frozen=True)
class Intent:
    subject: str
    name: str
    choice: int
    selection_reference: str
    level: int
    facts: tuple[str, ...]
    field: str
    city: str
    goal: str
    goal_kind: str
    preferences: tuple[str, ...]
    aspect: str
    missing: str
    resume: bool
    other_levels: bool


def named_values(values, permitted, limit):
    if not isinstance(values, list):
        return ()
    return tuple(dict.fromkeys(value for value in values[:limit] if isinstance(value, str) and value in permitted))


def intent_from_plan(raw, transcript, prior):
    def value(key):
        return caller_value(raw.get(key), transcript)

    subject = raw.get("subject")
    missing = raw.get("missing", "none")
    if subject not in SUBJECTS or missing not in SLOTS:
        return None
    choice, level = raw.get("choice"), raw.get("level")
    choice = choice if type(choice) is int and 0 < choice <= len(prior.offered) else 0
    level = level if type(level) is int and 0 < level <= 12 else 0
    preferences = raw.get("preferences", [])
    goal, goal_kind = career_goal(raw, transcript)
    return Intent(
        subject, value("program_name"), choice, value("selection_reference"), level,
        named_values(raw.get("facts"), FACT_LABELS, 6),
        value("field"), value("city"), goal, goal_kind,
        tuple(filter(None, (caller_value(item, transcript) for item in preferences[:3])))
        if isinstance(preferences, list) else (), value("aspect"), missing,
        raw.get("resume") is True, raw.get("other_levels") is True,
    )


OFFER_ORDINALS = (
    frozenset(("đầu tiên", "thứ nhất", "số một", "số 1", "thứ 1")),
    frozenset(("thứ hai", "thứ nhì", "số hai", "số 2", "thứ 2")),
)


def bind_intent(prior, intent, transcript):
    """Resolve model references without allowing it to invent an identity or selector."""
    pending = prior.pending
    city_answer = bool(intent.city and pending and pending.slot == "city")
    switches = (intent.subject in {"new", "offered", "unclear"}
                or intent.subject == "decline" and pending and pending.slot in {"identity", "program"})
    changes_field = bool(intent.field and not same_label(intent.field, prior.field)
                         and (intent.subject == "none" or "discovery" in intent.facts))
    # A city slot and a program selection cannot both be satisfied by the same bare span.
    if city_answer and (not intent.name or same_label(intent.name, intent.city)):
        switches = changes_field = False
        intent = replace(intent, subject="current", name="", choice=0, level=0)
    state = prior.fenced() if switches or changes_field else prior
    if switches or changes_field:
        state = replace(state, field=intent.field)
    facts = intent.facts
    if intent.subject == "new" and intent.name:
        state = replace(state, requested=intent.name)
        if pending and pending.slot == "program" and intent.resume:
            facts = tuple(dict.fromkeys((*facts, *pending.facts)))[:6]
    elif intent.subject == "offered":
        title = intent.name or intent.selection_reference
        exact = [item for item in prior.offered if item.source.fresh() and same_label(title, item.name)]
        selected = exact[0] if len(exact) == 1 else prior.offered[intent.choice - 1] if intent.choice else None
        reference = program_key(intent.selection_reference)
        for prefix in ("khóa ", "lựa chọn ", "phương án "):
            reference = reference.removeprefix(prefix)
        ordinal = (intent.choice and intent.choice <= len(OFFER_ORDINALS)
                   and reference in OFFER_ORDINALS[intent.choice - 1])
        if (selected and selected.source.fresh() and (not intent.name or same_label(selected.name, intent.name))
                and (len(prior.offered) == 1 or caller_value(selected.name, transcript) or ordinal)):
            state = replace(state, requested=selected.name, verified=selected)
            if pending and pending.slot == "program" and (intent.resume or not set(facts) - {"overview"}):
                resumed = tuple(fact for fact in pending.facts if fact != "discovery")
                if resumed:
                    facts = tuple(dict.fromkeys((*(fact for fact in facts if fact != "overview"), *resumed)))[:6]
        else:
            state = replace(state, offered=prior.offered, candidates=prior.candidates)
    elif intent.subject == "confirm" and pending and pending.slot == "identity":
        candidate = pending.candidate
        if candidate and candidate.source.fresh():
            state = replace(state, requested=candidate.name, verified=candidate, level="", evidence=())
            facts = facts or pending.facts
    elif intent.subject == "none" and any(fact in PROGRAM_REQUESTS for fact in facts):
        state = replace(state, requested="", verified=None, level="")
    if city_answer and intent.subject == "current" and not switches:
        state = replace(state, requested=state.requested or pending.subject)
        facts = tuple(dict.fromkeys((*facts, "location")))
    if intent.resume and not switches and intent.subject in {"current", "confirm"}:
        facts = tuple(dict.fromkeys((*facts, *prior.unresolved)))[:6]
    if intent.level and state.verified and state.verified.source.fresh() and intent.level <= len(state.verified.levels):
        state = replace(state, level=state.verified.levels[intent.level - 1])
    state = replace(state, city=intent.city or state.city, field=intent.field or state.field,
                    goal=intent.goal or state.goal,
                    goal_kind=intent.goal_kind if intent.goal else state.goal_kind,
                    preferences=tuple(dict.fromkeys((*intent.preferences, *state.preferences)))[:5])
    return state, facts, switches or changes_field


PROGRAM_REQUESTS = frozenset(("overview", "roadmap", "tuition", "duration", "curriculum", "certificate",
                              "academic", "suitability"))
