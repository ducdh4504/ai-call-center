"""GPUStack adapters for the pinned AVA modular pipeline."""
import asyncio
import audioop
from collections import deque
import io
import json
import os
import re
import shutil
import time
from urllib.parse import urlsplit
import wave

import aiohttp
import webrtcvad
from src.pipelines.base import STTComponent, LLMComponent, TTSComponent
from src import voice_events as events
from src import consultation

STAGES = {
    "stt": ("STT_BASE_URL", "STT_TRANSCRIBE_PATH", "/v1/audio/transcriptions", "AVA_STT_MODEL", "viegem-asr"),
    "llm": ("LLM_BASE_URL", "LLM_CHAT_PATH", "/v1/chat/completions", "LLM_MODEL_NAME", "ornith-1.5-35b-a3b"),
    "tts": ("TTS_BASE_URL", "TTS_SPEECH_PATH", "/v1/audio/speech", "TTS_MODEL_NAME", "kokoro-vietnamese"),
}
RATE = 16000
FRAME = 640  # 20 ms of mono PCM16
MAX_REPLY = 420
TTS_LIMIT = 2_000_000
HIDDEN = re.compile(
    r"<\s*(?:/?\s*(?:think|thinking|analysis|reasoning|reasoning_content|tool_calls?|tool_call_result|answer|final|response)\b|\|)"
    r"|\[(?:/?(?:analysis|reasoning|think|tool))\]|\x60{3}"
    r"|^\s*(?:analysis|reasoning|reasoning_content|tool_calls?)\s*:", re.IGNORECASE | re.MULTILINE,
)


def setting(name, default, low, high):
    try:
        number = int(os.getenv(name, str(default)))
    except ValueError:
        raise ValueError(f"Invalid {name}") from None
    if not low <= number <= high:
        raise ValueError(f"Invalid {name}")
    return number


def endpoint(stage):
    base_key, path_key, default_path, model_key, default_model = STAGES[stage]
    base = os.getenv(base_key) or os.getenv("STT_BASE_URL", "")
    path = os.getenv(path_key) or default_path
    parsed = urlsplit(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
        raise ValueError("Missing or invalid provider URL.")
    if not path.startswith("/") or path.startswith("//") or "?" in path or "#" in path:
        raise ValueError("Invalid provider request path.")
    return base.rstrip("/") + path, os.getenv(model_key) or default_model


def configured(stage):
    try:
        endpoint(stage)
        if not os.getenv("STT_API_KEY"):
            return False
        if stage == "stt":
            setting("AVA_VAD_END_MS", 650, 200, 2500)
            setting("AVA_MAX_UTTERANCE_MS", 12000, 1000, 28000)
            setting("AVA_VAD_MIN_MS", 200, 80, 1000)
        if stage == "tts" and (not shutil.which("ffmpeg") or os.getenv("TTS_RESPONSE_FORMAT", "wav") not in ("wav", "mp3")):
            return False
        setting("AVA_REQUEST_TIMEOUT_SECONDS", 20, 2, 90)
    except ValueError:
        return False
    return True


def wav_bytes(pcm, rate=RATE):
    output = io.BytesIO()
    with wave.open(output, "wb") as dest:
        dest.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        dest.writeframes(pcm)
    return output.getvalue()


def final_content(payload):
    try:
        choice = payload["choices"][0]
        message = choice["message"]
        content = message["content"]
    except (KeyError, IndexError, TypeError):
        return ""
    if (choice.get("finish_reason") in ("length", "tool_calls", "content_filter") or
            message.get("tool_calls") or message.get("function_call") or not isinstance(content, str)):
        return ""
    text = content.strip()
    if not text or len(text) > MAX_REPLY or HIDDEN.search(text):
        return ""
    return text


class ProviderError(Exception):
    def __init__(self, code, message, status=None):
        super().__init__(message)
        self.code, self.status = code, status


class GPUStackComponent:
    def __init__(self, key, _options):
        self.component_key = key
        self.stage = key.split("_")[-1]
        self.client = None

    async def validate_connectivity(self, _options):
        healthy = configured(self.stage)
        return {"healthy": healthy, "error": None if healthy else "Missing or invalid GPUStack configuration.",
                "details": {"check": "configuration"}}

    async def open_call(self, _call_id, _options):
        self.client = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=setting("AVA_REQUEST_TIMEOUT_SECONDS", 20, 2, 90)),
        )

    async def close_call(self, _call_id):
        if self.client:
            await self.client.close()

    async def post(self, call_id, model, release_on_error=True, **kwargs):
        url, _ = endpoint(self.stage)
        key = os.getenv("STT_API_KEY", "")
        start = time.monotonic()
        status = None
        try:
            if not key:
                raise ProviderError("not_configured", "GPUStack token is missing.")
            async with self.client.post(
                url, headers={"Authorization": f"Bearer {key}"}, allow_redirects=False, **kwargs,
            ) as response:
                status = response.status
                if status < 200 or status >= 300:
                    raise ProviderError(f"http_{status}", f"GPUStack returned HTTP {status}.", status)
                data = bytearray()
                cap = TTS_LIMIT if self.stage == "tts" else 1_000_000
                async for piece in response.content.iter_chunked(32768):
                    data.extend(piece)
                    if len(data) > cap:
                        raise ProviderError("response_limit", "GPUStack response exceeded the configured size bound.", status)
                return bytes(data), response.content_type, status, time.monotonic()-start
        except (aiohttp.ClientError, TimeoutError, ProviderError) as exc:
            code = exc.code if isinstance(exc, ProviderError) else ("timeout" if isinstance(exc, TimeoutError) else "network")
            message = str(exc) if isinstance(exc, ProviderError) else (
                "GPUStack request timed out." if code == "timeout" else "GPUStack connection failed."
            )
            event_stage = self.stage if release_on_error else "mcp_selection"
            events.emit(call_id, event_stage, "failed", elapsed=time.monotonic()-start,
                        code=code, message=message, http_status=status, model=model)
            if release_on_error:
                release(call_id)
            return None


def release(call_id):
    call = events.calls.get(call_id)
    if call:
        call.busy = False
        call.hold_until = time.monotonic() + 0.25


def parse_json(raw):
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (ValueError, UnicodeError):
        return {}


def contains_key(text):
    key = os.getenv("STT_API_KEY")
    return key and key in text


class GPUStackSTT(GPUStackComponent, STTComponent):
    async def transcribe(self, call_id, pcm, rate, options):
        _, model = endpoint("stt")
        start = time.monotonic()
        if rate != RATE or not pcm or len(pcm) % 2 or len(pcm)//2 > 30*RATE:
            events.emit(call_id, "normalization", "failed", code="invalid_pcm",
                        message="AVA did not supply valid bounded 16 kHz mono PCM.")
            release(call_id)
            return ""
        audio = wav_bytes(pcm)
        duration = len(pcm) / (2*rate)
        events.emit(call_id, "normalization", "completed", elapsed=time.monotonic()-start,
                    source="AVA-resampled PCM16", target="WAV PCM signed 16-bit LE", channels=1,
                    sample_rate=rate, input_duration_ms=round(duration*1000),
                    output_duration_ms=round(duration*1000), samples=len(pcm)//2)
        events.artifact(call_id, "captured.s16le", pcm)
        events.artifact(call_id, "stt.wav", audio)
        form = aiohttp.FormData()
        form.add_field("model", model)
        language = os.getenv("AVA_STT_LANGUAGE", "auto")
        if language:
            form.add_field("language", language)
        form.add_field("file", audio, filename="utterance.wav", content_type="audio/wav")
        result = await self.post(call_id, model, data=form)
        if result is None:
            return ""
        body, _, status, elapsed = result
        text = parse_json(body).get("text")
        if not isinstance(text, str) or not text.strip() or contains_key(text):
            events.emit(call_id, "stt", "empty" if isinstance(text, str) and not text.strip() else "failed",
                        elapsed=elapsed, code="no_transcript", message="GPUStack returned no usable transcript.",
                        model=model, http_status=status, text_available=False)
            release(call_id)
            return ""
        text = text.strip()[:2000]
        events.emit(call_id, "stt", "completed", elapsed=elapsed, model=model,
                    http_status=status, text_available=True, customer=text)
        return text


class GPUStackLLM(GPUStackComponent, LLMComponent):
    async def generate(self, call_id, transcript, context, options):
        _, model = endpoint("llm")
        messages = [{"role": "system", "content": os.getenv("AVA_SYSTEM_PROMPT") or options.get("system_prompt")
                     or "Bạn là trợ lý AI. Trả lời ngắn gọn, lịch sự bằng tiếng Việt."}]
        previous = context.get("prior_messages", [])[-12:]
        for item in previous:
            if item.get("role") in ("user", "assistant") and isinstance(item.get("content"), str):
                messages.append({"role": item["role"], "content": item["content"][:2000]})
        messages.append({"role": "user", "content": transcript})
        if consultation.enabled():
            started = time.monotonic()
            text = await consultation.answer(self, call_id, model, messages, transcript, parse_json, final_content, contains_key)
            events.emit(call_id, "llm", "completed", elapsed=time.monotonic()-started, model=model,
                        text_available=True, context_messages=len(messages)-2, assistant=text)
            return text
        result = await self.post(call_id, model, json={"model": model, "messages": messages})
        if result is None:
            return ""
        raw, _, status, elapsed = result
        text = final_content(parse_json(raw))
        if not text or contains_key(text):
            events.emit(call_id, "llm", "failed", elapsed=elapsed, code="no_final_content",
                        message="GPUStack returned no usable final assistant content.",
                        model=model, http_status=status, text_available=False)
            release(call_id)
            return ""
        events.emit(call_id, "llm", "completed", elapsed=elapsed, model=model, http_status=status,
                    text_available=True, context_messages=len(messages)-2, assistant=text)
        return text


def source_format(data, media, requested):
    if requested == "wav" and media in ("audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave", "application/octet-stream"):
        with wave.open(io.BytesIO(data), "rb") as source:
            frames = source.getnframes()
            rate = source.getframerate()
            channels = source.getnchannels()
            width = source.getsampwidth()
            if not frames or frames > 30*rate or len(source.readframes(frames)) != frames*channels*width:
                raise ValueError("Invalid WAV")
            return "wav", {"source_rate": rate, "source_channels": channels, "source_bits": width*8,
                           "source_duration_ms": round(frames*1000/rate)}
    if requested == "mp3" and media in ("audio/mpeg", "audio/mp3", "application/octet-stream"):
        if len(data) > 4 and (data.startswith(b"ID3") or (data[0] == 255 and data[1] & 224 == 224)):
            return "mp3", {}
    raise ValueError("Unexpected TTS media")


async def convert_playback(source, kind):
    process = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "pipe",
        "-f", kind, "-i", "pipe:0", "-map", "0:a:0", "-t", "31",
        "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        pcm, _ = await asyncio.wait_for(process.communicate(source), timeout=5)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode or len(pcm) < 160 or len(pcm) > 480000 or len(pcm) % 2 or audioop.rms(pcm, 2) <= 16:
        raise ValueError("Invalid or silent playback")
    return pcm


class GPUStackTTS(GPUStackComponent, TTSComponent):
    async def synthesize(self, call_id, text, options):
        _, model = endpoint("tts")
        if not text or len(text) > MAX_REPLY or HIDDEN.search(text) or contains_key(text):
            events.emit(call_id, "tts", "failed", code="unsafe_text", message="No usable customer-facing text.", model=model)
            release(call_id)
            return
        requested = os.getenv("TTS_RESPONSE_FORMAT", "wav")
        result = await self.post(call_id, model, json={"model": model, "input": text, "response_format": requested})
        if result is None:
            return
        audio, media, status, elapsed = result
        start = time.monotonic()
        try:
            kind, metadata = source_format(audio, media, requested)
        except (ValueError, wave.Error, EOFError):
            events.emit(call_id, "tts", "failed", elapsed=elapsed, code="invalid_audio",
                        message="Kokoro returned invalid or unsupported speech bytes.",
                        http_status=status, model=model, media_type=media)
            release(call_id)
            return
        events.emit(call_id, "tts", "completed", elapsed=elapsed, model=model, http_status=status,
                    media_type=media, format=kind, bytes=len(audio), **metadata)
        events.artifact(call_id, f"tts.{kind}", audio)
        try:
            pcm = await convert_playback(audio, kind)
        except (OSError, ValueError, TimeoutError):
            events.emit(call_id, "conversion", "failed", elapsed=time.monotonic()-start,
                        code="decode_failed", message="TTS audio could not be converted into playable PCM.")
            release(call_id)
            return
        call = events.calls.get(call_id)
        if not call:
            return
        call.expected_samples = len(pcm)//2
        events.emit(call_id, "conversion", "completed", elapsed=time.monotonic()-start,
                    source=kind, target="PCM signed 16-bit LE", sample_rate=8000, channels=1,
                    duration_ms=round(len(pcm)/16), samples=len(pcm)//2,
                    **({"assistant": text} if call.turn == 0 else {}))
        events.artifact(call_id, "playback.wav", wav_bytes(pcm, 8000))
        for i in range(0, len(pcm), 1600):
            yield pcm[i:i+1600]


async def utterances(queue, process_audio, call_id, notify):
    """Frame AVA's normalized inbound queue using the pinned WebRTC VAD."""
    detector = webrtcvad.Vad(2)
    end_ms = setting("AVA_VAD_END_MS", 650, 200, 2500)
    minimum = setting("AVA_VAD_MIN_MS", 200, 80, 1000)
    maximum = setting("AVA_MAX_UTTERANCE_MS", 12000, 1000, 28000)
    pre = deque(maxlen=8)
    current = bytearray()
    remainder = bytearray()
    consecutive = voiced = 0
    last_voice = 0.0
    onset = 0.0
    last_idle = time.monotonic()
    overflow = False

    async def finish(reason):
        nonlocal voiced, consecutive, last_voice, last_idle, overflow
        call = events.calls.get(call_id)
        if call and current:
            duration = len(current)//32
            if overflow:
                events.emit(call_id, "vad", "rejected", code="duration_limit", limit_ms=maximum,
                            message="The utterance exceeded the inference duration limit.")
                call.busy = True
                await notify()
            elif voiced*20 < minimum:
                events.emit(call_id, "vad", "rejected", code="too_short", duration_ms=duration, voiced_ms=voiced*20)
            else:
                call.last_speech, call.busy = last_voice, True
                events.emit(call_id, "media", "observed", transport="AudioSocket", codec=call.wire_codec,
                            sample_rate=call.wire_rate, channels=1, bytes=call.wire_bytes,
                            duration_ms=round(call.wire_bytes*500/max(1, call.wire_rate)),
                            peak_frame_rms=call.wire_peak)
                call.wire_bytes = call.wire_peak = 0
                events.emit(call_id, "vad", "ended", elapsed=time.monotonic()-last_voice,
                            duration_ms=duration, voiced_ms=voiced*20,
                            silence_timeout_ms=end_ms, reason=reason)
                await process_audio(bytes(current))
        current.clear()
        pre.clear()
        consecutive = voiced = 0
        last_voice = 0.0
        last_idle = time.monotonic()
        overflow = False

    while True:
        try:
            frame = await asyncio.wait_for(queue.get(), end_ms / 1000)
        except TimeoutError:
            if current:
                await finish("media_idle")
            continue
        if frame is None:
            if current:
                events.emit(call_id, "vad", "interrupted", code="media_ended")
            return
        call = events.calls.get(call_id)
        if not call or call.busy or time.monotonic() < call.hold_until:
            remainder.clear()
            pre.clear()
            consecutive = 0
            continue
        remainder.extend(frame)
        while len(remainder) >= FRAME:
            pcm = bytes(remainder[:FRAME])
            del remainder[:FRAME]
            now = time.monotonic()
            speech = audioop.rms(pcm, 2) > 100 and detector.is_speech(pcm, RATE)
            if not current:
                pre.append(pcm)
                if speech and consecutive == 0:
                    onset = now
                consecutive = consecutive + 1 if speech else 0
                if consecutive < 3:
                    if now - last_idle > 15:
                        events.emit(call_id, "vad", "rejected", code="no_speech", silence_timeout_ms=end_ms)
                        last_idle = now
                    continue
                call.turn += 1
                current.extend(b"".join(pre))
                voiced = consecutive
                last_voice = now
                events.emit(call_id, "vad", "started", elapsed=now-onset, silence_timeout_ms=end_ms)
                continue
            if len(current)+FRAME <= maximum*32:
                current.extend(pcm)
            elif not overflow and speech:
                overflow = True
                events.emit(call_id, "vad", "limited", code="duration_limit", limit_ms=maximum)
            if speech:
                voiced += 1
                last_voice = now
            if (now-last_voice)*1000 >= end_ms:
                await finish("silence")
                if call.busy:
                    remainder.clear()
                    break


def register(orchestrator):
    orchestrator.register_factory("gpustack_stt", GPUStackSTT)
    orchestrator.register_factory("gpustack_llm", GPUStackLLM)
    orchestrator.register_factory("gpustack_tts", GPUStackTTS)
