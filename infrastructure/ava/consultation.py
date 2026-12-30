"""Private AAU Gateway transport and the AVA consultation entry point."""
import asyncio
import json
import os
import time

from src import grounding, voice_events as events

GATEWAY = "http://app:8080/api/internal/aau/"
BUSINESS_TOOLS = frozenset((
    grounding.ACADEMY_MATCH, grounding.ACADEMY_PROGRAMS, grounding.ADMISSIONS,
    grounding.COURSE_KNOWLEDGE, grounding.DISCOVERY, grounding.PLAYBOOKS,
    grounding.ROADMAP, grounding.STRUCTURAL_KNOWLEDGE, grounding.TUITION,
))
GREETING = "Em chào anh chị. Em là trợ lý tư vấn Hướng Nghiệp Á Âu. Anh chị đang muốn tìm hiểu khóa học nào ạ?"


def enabled():
    return os.getenv("AAU_MCP_ENABLED", "").lower() == "true"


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
            return {"failure": code if isinstance(code, str) and code in {
                        "invalid_arguments", "response_limit", "program_or_level_ambiguous", "tuition_needs_review",
                        "no_matching_data", "turn_inactive_or_budget_exhausted"}
                    else "upstream_tool_failure"}
        lookup = value.get("lookup") or {}
        if lookup.get("cache") == "hit" and lookup.get("fresh_until_ms", 0) <= time.time_ns() // 1_000_000:
            return {}
        return value


async def answer(adapter, call_id, model, messages, transcript, parse, final, contains_key):
    from src.agent_orchestrator import run_turn

    return await run_turn(adapter, call_id, model, transcript, messages[1:-1], parse, contains_key)
