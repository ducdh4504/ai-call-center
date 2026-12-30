"""Call-scoped media measurements and bounded asynchronous event delivery."""
import asyncio
import audioop
from contextvars import ContextVar
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import time
from typing import Callable, NamedTuple
import uuid

import aiohttp
from src.logging_config import get_logger

log = get_logger(__name__)
calls = {}
outbox = asyncio.Queue(maxsize=1024)
sender = None
response_scope = ContextVar("voice_response", default=None)


def barge_enabled():
    return os.getenv("BARGE_IN_ENABLED", "false").lower() == "true"


def obsolete():
    scope = response_scope.get()
    if scope is None:
        return False
    call_id, generation = scope
    call = calls.get(call_id)
    return call is None or call.generation != generation


class ConsultationPublication(NamedTuple):
    turn: int
    generation: int
    context: object
    trusted: Callable[[], bool]


@dataclass
class Call:
    caller: str
    turn: int = 0
    last_speech: float = 0
    busy: bool = False
    started: float = 0
    sent_samples: int = 0
    expected_samples: int = 0
    playback_failed: bool = False
    wire_rate: int = 0
    wire_codec: str = ""
    wire_bytes: int = 0
    wire_peak: int = 0
    hold_until: float = 0
    consultation_task: asyncio.Task | None = None
    consultation_context: object | None = None
    consultation_pending: ConsultationPublication | None = None
    generation: int = 0
    interruption_turn: int = -1
    dialog: object | None = None
    playback_turn: int = 0
    playback_generation: int = 0
    playback_result: str = ""
    completed_playback: tuple[int, int] | None = None


async def deliver():
    key = os.getenv("AVA_EVENT_TOKEN", "")
    if not key:
        return
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as client:
        while True:
            event = await outbox.get()
            for attempt in range(2):
                try:
                    async with client.post(
                        "http://app:8080/api/agent/events", json=event,
                        headers={"Authorization": f"Bearer {key}", "Host": "localhost"},
                        allow_redirects=False,
                    ) as response:
                        if response.status < 300:
                            break
                        log.warning("Voice diagnostic rejected", status=response.status)
                        if response.status < 500:
                            break
                except (aiohttp.ClientError, TimeoutError):
                    log.warning("Voice diagnostic delivery failed")
                if attempt == 0:
                    await asyncio.sleep(0.2)


def emit(call_id, stage, status, *, elapsed=None, code="", message="", turn=None, **fields):
    global sender
    call = calls.get(call_id)
    if call is None or obsolete():
        return
    if sender is None or sender.done():
        sender = asyncio.create_task(deliver())
    event = dict(event_id=uuid.uuid4().hex, call_id=call_id, caller=call.caller,
                 turn=call.turn if turn is None else turn, stage=stage, status=status, at_ms=time.time_ns() // 1_000_000,
                 code=code, error=message, metrics=fields)
    if elapsed is not None:
        event["elapsed_ms"] = round(elapsed * 1000, 1)
    try:
        outbox.put_nowait(event)
    except asyncio.QueueFull:
        log.warning("Voice diagnostic queue is full")


def start(call_id, channel):
    if not call_id or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,79}", call_id):
        return
    match = re.fullmatch(r"PJSIP/(100[1-8]|9101)-[0-9a-fA-F]+", channel.get("name", ""))
    if not match or channel.get("dialplan", {}).get("exten") != "7000":
        return
    calls[call_id] = Call(match.group(1))
    emit(call_id, "session", "started", barge_in_enabled=barge_enabled())


def end(call_id, status="ended"):
    if call_id in calls:
        task = calls[call_id].consultation_task
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        playback_end(call_id, "channel-ended")
        emit(call_id, "session", status)
        calls.pop(call_id, None)


def wire(call_id, encoding, rate, audio):
    call = calls.get(call_id)
    if call is None:
        return
    if not call.wire_rate:
        emit(call_id, "media", "received", transport="AudioSocket", codec=encoding,
             sample_rate=rate, channels=1, bytes=len(audio))
    call.wire_codec, call.wire_rate = encoding, rate
    call.wire_bytes += len(audio)
    if len(audio) % 2 == 0:
        call.wire_peak = max(call.wire_peak, audioop.rms(audio, 2))


def playback_owner(call_id):
    call = calls.get(call_id)
    return (call, call.turn, call.generation) if call else None


def matches_playback(call, owner):
    return (owner is None or owner[0] is call and owner[1:] == (call.playback_turn, call.playback_generation))


def playback_frame(call_id, chunk, encoding, rate, success, *, owner=None):
    call = calls.get(call_id)
    if call is None or not call.expected_samples or not matches_playback(call, owner):
        return
    if not success:
        if not call.playback_failed:
            call.playback_failed = True
            emit(call_id, "playback", "failed", code="transport_write", message="AudioSocket write failed.",
                 turn=call.playback_turn)
        return
    if encoding not in ("slin", "slin16", "linear16", "pcm16") or len(chunk) % 2:
        return
    if call.dialog is not None:
        call.dialog.echo.add(chunk, rate)
    if not call.started and audioop.rms(chunk, 2) > 16:
        call.started = time.monotonic()
        delay = call.started - call.last_speech if call.turn and call.last_speech else None
        emit(call_id, "playback", "started", elapsed=delay, sample_rate=rate, turn=call.playback_turn,
             codec=encoding, clock="last voiced frame to first non-silent AudioSocket write")
    if call.started:
        call.sent_samples += len(chunk) // 2


def playback_end(call_id, reason, *, owner=None, drained=False):
    call = calls.get(call_id)
    if call is None or not matches_playback(call, owner):
        return
    if call.expected_samples:
        interrupted = any(word in reason for word in ("stop", "cancel", "interrupt", "barge", "hangup", "channel-ended"))
        status = "interrupted" if interrupted else "completed"
        code = ""
        if not interrupted and (call.playback_failed or not call.started or not drained or reason != "end-of-stream"):
            status, code = "failed", "no_audio_delivery"
        call.playback_result = status
        if status == "completed":
            call.completed_playback = (call.playback_turn, call.playback_generation)
        pending = call.consultation_pending
        if pending and (pending.turn, pending.generation) == (call.playback_turn, call.playback_generation):
            if (status == "completed" and owner is not None and pending.generation == call.generation
                    and pending.turn == call.turn and pending.trusted()):
                call.consultation_context = pending.context
                emit(call_id, "mcp_context", "completed", code="context_committed", turn=pending.turn)
            else:
                emit(call_id, "mcp_context", "completed", code="context_discarded", turn=pending.turn)
            call.consultation_pending = None
        emit(call_id, "playback", status,
             elapsed=time.monotonic()-call.started if call.started else None, code=code,
             reason=reason, sent_samples=call.sent_samples, drained=drained, turn=call.playback_turn)
    call.expected_samples = call.sent_samples = 0
    call.started = 0
    call.playback_failed = False
    call.busy = False
    call.hold_until = time.monotonic() + 0.25


def artifact(call_id, name, data):
    call = calls.get(call_id)
    if call is None or os.getenv("AVA_DEBUG_CALLER") != call.caller or call.turn > 20:
        return
    target = Path("/app/data/voice-debug")
    try:
        target.mkdir(mode=0o700, exist_ok=True)
        # One private directory per engine; the quota applies across calls and restarts.
        if len(data) > 2_000_000 or sum(p.stat().st_size for p in target.iterdir()) + len(data) > 20_000_000:
            return
        path = target / f"{call_id}-{call.turn}-{name}"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        emit(call_id, "artifact", "saved", artifact=name, bytes=len(data))
    except OSError:
        log.warning("Voice debug artifact could not be written")
