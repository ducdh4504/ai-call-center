"""Closed operation policy and turn-scoped Rules and Skills disclosure."""
from dataclasses import dataclass

from src import grounding as g
from src.agent_context import UNSAFE_INPUT, caller_value, now_ms
from src.agent_evidence import Result

POLICY = {
    "overview": {g.COURSE_KNOWLEDGE: "identity", g.DISCOVERY: "discovery"},
    "identity": {g.DISCOVERY: "discovery", g.COURSE_KNOWLEDGE: "identity"},
    "discovery": {g.DISCOVERY: "discovery", g.ACADEMY_MATCH: "discovery", g.ACADEMY_PROGRAMS: "discovery",
                  g.STRUCTURAL_KNOWLEDGE: "academic"},
    "location": {g.DISCOVERY: "location"},
    "roadmap": {g.ROADMAP: "roadmap"},
    "tuition": {g.TUITION: "tuition"},
    "duration": {g.COURSE_KNOWLEDGE: "academic"},
    "curriculum": {g.COURSE_KNOWLEDGE: "academic", g.ROADMAP: "roadmap"},
    "certificate": {g.COURSE_KNOWLEDGE: "academic"},
    "academic": {g.COURSE_KNOWLEDGE: "academic"},
    "suitability": {g.COURSE_KNOWLEDGE: "academic"},
    "structural": {g.STRUCTURAL_KNOWLEDGE: "academic"},
    "guidance": {g.PLAYBOOKS: "guidance"},
}
ASPECTS = {"overview": "giáo trình", "identity": "giáo trình", "duration": "thời gian học",
           "curriculum": "giáo trình", "certificate": "chứng chỉ", "suitability": "điều kiện đầu vào"}
RETRY_ASPECTS = {"curriculum": "nội dung khóa học", "suitability": "đối tượng học viên"}


class TurnSkills:
    def __init__(self, snapshot, report):
        self.snapshot = snapshot
        self.report = report
        self.loaded = {}

    def always(self):
        return "\n".join(entry.body for entry in self.snapshot.entries if entry.kind == "always")

    def index(self):
        return [{"id": entry.id, "when": entry.activate, "operations": entry.operations, "guidance": entry.body}
                for entry in self.snapshot.entries if entry.kind == "skill"]

    def contextual_index(self):
        return [{"id": entry.id, "when": entry.activate, "guidance": entry.body}
                for entry in self.snapshot.entries if entry.kind == "contextual"]

    def disclose(self, activations, selected=()):
        for entry in self.snapshot.select(activations):
            if entry.kind != "always" and entry.id not in self.loaded:
                self.loaded[entry.id] = entry
                self.report("instruction_disclosed", entry=entry.id, kind=entry.kind,
                            selected_by_model=entry.id in selected, skill_revision=self.snapshot.revision)

    def instructions(self):
        return "\n".join(entry.body for entry in self.loaded.values())

    def capable(self, tool, activation):
        return (entry.id for entry in self.loaded.values() if activation in entry.activate
                and entry.kind == "skill" and tool in entry.operations)


@dataclass(frozen=True)
class Operation:
    fact: str
    tool: str
    args: dict
    skill: str

    def signature(self):
        return self.tool, tuple(sorted(self.args.items()))


def operation_args(tool, fact, state, intent, transcript):
    subject = state.requested
    if fact == "discovery" and state.discovery.uncertain_exclusion:
        return {}
    if tool == g.DISCOVERY:
        topic = (subject if fact in {"identity", "overview", "location"} else
                 state.field or (next(iter(state.preferences), "")
                                 if not (state.discovery.exclusions or state.discovery.broad) else ""))
        if (not topic or fact == "location" and not state.city
                or fact == "discovery" and state.discovery.excludes(topic)):
            return {}
        return {"topic": topic, **({"city": state.city} if fact == "location" else {})}
    if tool == g.ACADEMY_MATCH:
        topic = state.field or (state.goal if state.goal_kind == "business" else "")
        return {"goal_or_interest": topic} if topic and not state.discovery.excludes(topic) else {}
    if tool == g.ACADEMY_PROGRAMS:
        return {"academy_name": state.academy} if (state.academy and state.academy_source
                and state.academy_source.fresh() and not state.discovery.excludes(state.academy)) else {}
    if tool == g.STRUCTURAL_KNOWLEDGE:
        if fact == "discovery" and ((state.discovery.exclusions or state.discovery.broad
                                     and not (state.goal_kind or state.preferences)) and not state.field
                                    or not (state.field or state.requested or state.preferences or state.goal_kind)):
            return {"topic": "organization_structure"}
        if fact == "structural":
            if intent.structural_topic:
                return {"topic": intent.structural_topic, **({"query": intent.aspect} if intent.aspect else {})}
            question = intent.aspect or transcript.strip().rstrip(".!?").strip()
            return {"query": question} if 2 <= len(question) <= 96 else {}
        return {}
    if tool == g.PLAYBOOKS:
        return {"query": intent.aspect} if intent.aspect else {}
    if not subject:
        return {}
    verified = state.verified
    code = verified.course_code if verified and verified.source.fresh() else ""
    group = verified.group_code if verified and verified.source.fresh() else ""
    if tool == g.ROADMAP:
        return {"course_name_or_code": code or group or subject}
    args = {"course_code": code} if code else {"group_code": group} if group else {"course_name": subject}
    if tool == g.TUITION:
        if state.level and not (verified and verified.source.fresh() and state.level in verified.levels):
            return {}
        if state.level:
            args["level_name"] = state.level
    if tool == g.COURSE_KNOWLEDGE:
        aspect = ASPECTS.get(fact, "") or caller_value(intent.aspect, transcript)
        if not aspect:
            return {}
        args["aspect"] = aspect
    return args


def applicable_facts(facts, state):
    return set(facts) | ({"identity"} if state.requested and not state.verified and facts else set())


def activation_set(facts):
    return {tag for fact in facts for tag in POLICY.get(fact, {}).values()}


def capability(fact, tool, facts, state, intent, transcript, available, skills, contains_key, recovery):
    tag = POLICY.get(fact, {}).get(tool)
    if not tag or fact not in applicable_facts(facts, state) or tool not in available:
        return None, "operation_outside_scope"
    exact_catalog = (state.academy_source and state.academy_source.fresh()
                     and state.academy_source.operation == g.STRUCTURAL_KNOWLEDGE)
    if fact == "discovery" and exact_catalog and tool != g.ACADEMY_PROGRAMS:
        return None, "academy_catalog_scope"
    if fact == "discovery" and state.field and tool in {g.ACADEMY_MATCH, g.ACADEMY_PROGRAMS} and not (recovery or exact_catalog):
        return None, "academy_discovery_recovery_only"
    if tool == g.ROADMAP and fact == "curriculum" and not recovery:
        return None, "roadmap_recovery_only"
    if tool == g.TUITION and state.requested and state.tuition_review == (g.program_key(state.requested), state.level):
        return None, "tuition_needs_review"
    if not (skill := next(skills.capable(tool, tag), "")):
        return None, "skill_does_not_authorize"
    args = operation_args(tool, fact, state, intent, transcript)
    if not args or any(UNSAFE_INPUT.search(value) or contains_key(value) for value in args.values()):
        return None, "argument_outside_scope"
    return Operation(fact, tool, args, skill), ""


def capabilities_for(facts, state, intent, transcript, available, skills, contains_key, recovery=False):
    scoped = applicable_facts(facts, state)
    return {
        (fact, tool): capability(fact, tool, scoped, state, intent, transcript, available, skills, contains_key, recovery)
        for fact in scoped for tool in POLICY.get(fact, {})
    }


FAILURES = frozenset(("invalid_arguments", "response_limit", "program_or_level_ambiguous", "tuition_needs_review",
                      "no_matching_data", "upstream_tool_failure", "program_reference_expired",
                      "turn_inactive_or_budget_exhausted"))


async def call_operation(request, client, call_id, turn, operation, check):
    from aiohttp import ClientError

    check()
    try:
        wire = await request(client, "POST", "call", {"call_id": call_id, "turn": turn,
                                                      "name": operation.tool, "arguments": operation.args})
    except (OSError, ValueError, ClientError, TimeoutError):
        wire = {"failure": "upstream_tool_failure"}
    check()
    if not isinstance(wire, dict) or not wire:
        return Result(operation.fact, failure="no_matching_data")
    if failure := wire.get("failure"):
        return Result(operation.fact, failure=failure if isinstance(failure, str) and failure in FAILURES
                      else "upstream_tool_failure")
    lookup = wire.get("lookup")
    if isinstance(lookup, dict) and type(expiry := lookup.get("fresh_until_ms")) is int and expiry <= now_ms():
        return Result(operation.fact, failure="program_reference_expired")
    return wire
