"""Validated local view of the private Go skill catalog."""
import asyncio
import base64
import binascii
import hashlib
import json
import os
import time
from dataclasses import dataclass

import aiohttp

from src.logging_config import get_logger

ABI = 2
TTL_SECONDS = 300
REFRESH_SECONDS = 30
MAX_PAYLOAD = 12 << 10
MAX_RESPONSE = 17 << 10
ENTRY_IDS = {
    "always": frozenset(("identity-and-scope", "security-grounding", "voice-response-policy",
                         "subject-context-policy", "tool-execution-policy", "conversation-recovery")),
    "contextual": frozenset(("course-discovery-policy", "tuition-policy", "academic-policy",
                             "admissions-location-policy", "roadmap-policy", "consultation-guidance-policy")),
    "skill": frozenset(("career-and-course-discovery", "program-knowledge-advisor", "program-roadmap-advisor",
                        "tuition-advisor", "admissions-location-advisor", "consultation-playbook",
                        "clarification-and-recovery")),
}
ACTIVATIONS = {
    **dict.fromkeys(ENTRY_IDS["always"], ("always",)),
    "academic-policy": ("academic",),
    "admissions-location-policy": ("location",),
    "admissions-location-advisor": ("location",),
    "career-and-course-discovery": ("discovery",),
    "clarification-and-recovery": ("recovery",),
    "consultation-guidance-policy": ("guidance",),
    "consultation-playbook": ("guidance",),
    "course-discovery-policy": ("discovery",),
    "program-knowledge-advisor": ("identity", "academic",),
    "program-roadmap-advisor": ("roadmap",),
    "roadmap-policy": ("roadmap",),
    "tuition-advisor": ("tuition",),
    "tuition-policy": ("tuition",),
}
SKILL_OPERATIONS = {
    "career-and-course-discovery": frozenset(["aau_match_academy_by_goal","aau_list_programs_by_academy","aau_discover_courses_by_topic"]),
    "program-knowledge-advisor": frozenset(["aau_query_course_knowledge","aau_query_structural_knowledge"]),
    "program-roadmap-advisor": frozenset(["aau_get_program_roadmap_and_levels"]),
    "tuition-advisor": frozenset(["aau_lookup_tuition"]),
    "admissions-location-advisor": frozenset(["aau_discover_courses_by_topic"]),
    "consultation-playbook": frozenset(["aau_query_consult_playbooks"]),
    "clarification-and-recovery": frozenset([]),
}
log = get_logger(__name__)


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate catalog property")
    return result


@dataclass(frozen=True)
class Entry:
    kind: str
    id: str
    activate: tuple[str, ...]
    body: str
    operations: tuple[str, ...]


@dataclass(frozen=True)
class Snapshot:
    revision: str
    entries: tuple[Entry, ...]
    expires: float

    def select(self, activations):
        return tuple(entry for entry in self.entries
                     if entry.kind == "always" or activations.intersection(entry.activate))

    def prompt(self, activations):
        return "\n".join(entry.body for entry in self.select(activations))

    def operations(self, activations):
        return frozenset(operation for entry in self.select(activations) for operation in entry.operations)


def parse_snapshot(wire, now):
    if not isinstance(wire, dict) or wire.keys() != {"abi", "revision", "payload"}:
        raise ValueError("invalid snapshot envelope")
    if type(wire["abi"]) is not int or wire["abi"] != ABI:
        raise ValueError("incompatible snapshot ABI")
    encoded = wire["payload"]
    if not isinstance(encoded, str) or len(encoded) > MAX_RESPONSE:
        raise ValueError("invalid snapshot payload")
    try:
        payload = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("invalid snapshot encoding") from exc
    revision = hashlib.sha256(payload).hexdigest()
    if not payload or len(payload) > MAX_PAYLOAD or wire["revision"] != revision:
        raise ValueError("invalid snapshot revision")
    entries = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(entries, list) or len(entries) != sum(map(len, ENTRY_IDS.values())):
        raise ValueError("invalid catalog length")
    previous = ""
    validated = []
    for item in entries:
        if not isinstance(item, dict) or item.keys() != {"kind", "id", "activate", "body", "operations"}:
            raise ValueError("invalid catalog entry")
        kind, name, activate, body = (item[field] for field in ("kind", "id", "activate", "body"))
        if not isinstance(kind, str) or kind not in ENTRY_IDS:
            raise ValueError("invalid catalog kind")
        if not isinstance(name, str) or name <= previous or name not in ENTRY_IDS[kind]:
            raise ValueError("invalid catalog ID or order")
        if not isinstance(activate, list) or tuple(activate) != ACTIVATIONS[name]:
            raise ValueError("invalid catalog activation")
        if (not isinstance(body, str) or not body or body != body.strip()
                or len(body.encode("utf-8")) > 384 or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in body)):
            raise ValueError("invalid catalog body")
        operations = item["operations"]
        maximum = SKILL_OPERATIONS.get(name, ())
        if (not isinstance(operations, list) or len(operations) > len(maximum)
                or any(not isinstance(op, str) or op not in maximum for op in operations)
                or len(set(operations)) != len(operations)):
            raise ValueError("invalid catalog operations")
        previous = name
        validated.append(Entry(kind, name, tuple(activate), body, tuple(operations)))
    return Snapshot(revision, tuple(validated), now + TTL_SECONDS)


class SnapshotCache:
    def __init__(self):
        self.snapshot = None
        self.task = None
        self.trust_epoch = 0

    def revoke(self):
        self.snapshot = None
        self.trust_epoch += 1

    def trusted(self, snapshot, epoch):
        return self.trust_epoch == epoch and snapshot.expires > time.monotonic()

    def current(self):
        snapshot = self.snapshot
        if snapshot and snapshot.expires <= time.monotonic():
            self.snapshot = None
            return None
        return snapshot

    def install(self, wire):
        try:
            snapshot = parse_snapshot(wire, time.monotonic())
        except (ValueError, TypeError):
            self.revoke()
            raise
        self.snapshot = snapshot

    async def refresh(self, client, token):
        try:
            async with client.get("http://app:8080/api/internal/agent/skills", allow_redirects=False,
                                  headers={"Authorization": f"Bearer {token}", "Host": "localhost"}) as response:
                if response.status >= 500 or response.status == 429:
                    self.current()
                    return
                if response.status != 200:
                    self.revoke()
                    return
                data = bytearray()
                async for chunk in response.content.iter_chunked(4096):
                    data.extend(chunk)
                    if len(data) > MAX_RESPONSE:
                        raise ValueError("snapshot exceeds wire bound")
                self.install(json.loads(data, object_pairs_hook=unique_object))
        except (aiohttp.ClientError, TimeoutError):
            self.current()
        except (ValueError, TypeError):
            self.revoke()
            log.warning("Invalid agent skill snapshot")

    async def run(self, token):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as client:
            while True:
                await self.refresh(client, token)
                await asyncio.sleep(REFRESH_SECONDS)

    def start(self):
        token = os.getenv("AVA_EVENT_TOKEN", "")
        if not token or self.task and not self.task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.task = loop.create_task(self.run(token))


cache = SnapshotCache()
