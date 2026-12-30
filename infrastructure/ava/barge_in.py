"""Interruptible turns for the GPUStack AudioSocket pipeline."""
import asyncio
import audioop
from collections import deque
from contextlib import aclosing
import time

from src import voice_agent, voice_events as events


class EchoReference:
    """Compare inbound speech against the last ~480 ms actually sent on AudioSocket."""

    def __init__(self):
        self.frames = deque()
        self.last_frame = 0
        self.resample_state = None

    def add(self, pcm, rate):
        now = time.monotonic()
        if now - self.last_frame > 0.1:
            self.frames.clear()
            self.resample_state = None
        self.last_frame = now
        downsampled, self.resample_state = audioop.ratecv(pcm, 2, 1, rate, 2000, self.resample_state, 1, 2)
        self.frames.append((now, downsampled))
        while self.frames and (now - self.frames[0][0] > 0.48 or len(self.frames) > 48):
            self.frames.popleft()

    def matches(self, pcm):
        cutoff = time.monotonic() - 0.48
        reference = b"".join(frame for at, frame in self.frames if at >= cutoff)
        if not reference:
            return False
        sample, _ = audioop.ratecv(pcm, 2, 1, voice_agent.RATE, 2000, None, 1, 2)
        sample_rms = audioop.rms(sample, 2)
        if not sample_rms:
            return False
        # A 1 ms search step allows for packet and handset delay. A high normalized
        # correlation rejects echo while permitting speech over the same playback.
        for offset in range(0, len(reference)-len(sample)+1, 4):
            window = reference[offset:offset+len(sample)]
            reference_rms = audioop.rms(window, 2)
            if reference_rms > 16 and abs(audioop.findfactor(sample, window))*reference_rms >= 0.84*sample_rms:
                return True
        return False


class Dialog:
    def __init__(self, engine, session, pipeline, stt_options, llm_options):
        self.engine = engine
        self.session = session
        self.call_id = session.call_id
        self.call = events.calls[self.call_id]
        self.pipeline = pipeline
        self.stt_options = stt_options
        self.llm_options = llm_options
        self.playback = engine.streaming_playback_manager
        self.echo = EchoReference()
        self.count = 0
        self.response = None
        self.responses = set()
        self.starting = None
        self.stopping = None
        self.history = list(session.conversation_history or [])

    @property
    def responding(self):
        return self.response is not None and not self.response.done() and self.call.playback_result != "completed"

    def interrupt(self):
        turn = self.call.turn
        self.count += 1
        self.call.interruption_turn = turn + 1
        self.call.generation += 1
        detected = time.time_ns() // 1_000_000
        stream = self.playback.active_streams.get(self.call_id)
        if stream:
            stream["end_reason"] = "interrupted"
            stream["stop_requested"] = True
        events.emit(self.call_id, "barge_in", "interrupted", turn=turn, code="speech_detected",
                    interruption_count=self.count, speech_detected_at_ms=detected, interrupted_turn=turn)
        self.response.cancel()
        events.emit(self.call_id, "barge_in", "interrupted", turn=turn, code="obsolete_response",
                    interruption_count=self.count, interrupted_turn=turn)
        # Do not block the audio reader while AVA cleans up the pacer and jitter queue.
        if not self.stopping or self.stopping.done():
            self.stopping = asyncio.create_task(self.stop_playback(turn, self.count, detected))

    async def stop_playback(self, turn, count=0, detected=0):
        if self.starting and not self.starting.done():
            await asyncio.gather(asyncio.shield(self.starting), return_exceptions=True)
        stream = self.playback.active_streams.get(self.call_id)
        if not stream:
            if self.call.expected_samples:
                events.playback_end(self.call_id, "interrupted" if count else "channel-ended")
            return
        stream["end_reason"] = "interrupted" if count else "channel-ended"
        stopped = await self.playback.stop_streaming_playback(self.call_id)
        if count:
            events.emit(self.call_id, "barge_in", "completed" if stopped else "failed", turn=turn,
                        code="playback_stopped" if stopped else "playback_stop_failed",
                        interruption_count=count, interrupted_turn=turn, speech_detected_at_ms=detected,
                        **({"playback_stopped_at_ms": time.time_ns() // 1_000_000} if stopped else {}))

    def start(self, *, audio=None, text="", greeting=False):
        generation = self.call.generation
        self.call.playback_result = ""
        scope = events.response_scope.set((self.call_id, generation))
        try:
            self.response = asyncio.create_task(self.respond(self.call.turn, audio, text, greeting))
        finally:
            events.response_scope.reset(scope)
        self.responses.add(self.response)
        self.response.add_done_callback(self.responses.discard)

    async def process_audio(self, audio):
        self.start(audio=audio)

    async def notify(self):
        self.start(text="Bạn vui lòng chia câu hỏi thành các phần ngắn hơn.")

    async def remember(self, role, content):
        self.history.append({"role": role, "content": content, "timestamp": time.time()})
        self.history = self.history[-12:]
        self.session.conversation_history = list(self.history)
        await self.engine.session_store.upsert_call(self.session)

    async def respond(self, turn, audio, text, greeting):
        try:
            if audio is not None:
                transcript = await self.pipeline.stt_adapter.transcribe(
                    self.call_id, audio, voice_agent.RATE, self.stt_options)
                if events.obsolete() or not transcript:
                    return
                prior = list(self.history)
                await self.remember("user", transcript)
                if events.obsolete():
                    return
                text = await self.pipeline.llm_adapter.generate(
                    self.call_id, transcript, {"prior_messages": prior}, self.llm_options)
            if events.obsolete() or not text:
                return
            if await self.speak(text, greeting) and not events.obsolete() and self.call.turn == turn:
                await self.remember("assistant", text)
                events.emit(self.call_id, "playback", "saved", turn=turn, code="delivered_response", assistant=text)
        except asyncio.CancelledError:
            raise
        except Exception:
            if not events.obsolete() and self.call.turn == turn:
                events.emit(self.call_id, "playback", "failed", code="response_failed",
                            message="AVA could not complete the voice response.")
                await self.stop_playback(self.call.turn)
        finally:
            if self.call.turn == turn:
                voice_agent.release(self.call_id)

    async def start_stream(self, queue, greeting):
        # The AVA stream tasks own their diagnostic lifetime even if the response
        # that started them is later invalidated.
        scope = events.response_scope.set(None)
        try:
            return await self.playback.start_streaming_playback(
                self.call_id, queue, playback_type="pipeline-tts-greeting" if greeting else "pipeline-tts",
                source_encoding="slin", source_sample_rate=8000)
        finally:
            events.response_scope.reset(scope)

    async def speak(self, text, greeting):
        receipt = (self.call.turn, self.call.generation)
        if self.stopping:
            await asyncio.shield(self.stopping)
        if events.obsolete() or not self.engine._pipeline_output_allowed(self.call_id, self.session, stage="pre-output"):
            return False
        queue = asyncio.Queue(maxsize=16)
        stream_id = None
        async with aclosing(self.pipeline.tts_adapter.synthesize(self.call_id, text, self.pipeline.tts_options)) as speech:
            async for chunk in speech:
                if events.obsolete():
                    return False
                if not chunk:
                    continue
                if stream_id is None:
                    self.starting = asyncio.create_task(self.start_stream(queue, greeting))
                    stream_id = await asyncio.shield(self.starting)
                    if events.obsolete():
                        return False
                    if not stream_id:
                        events.playback_end(self.call_id, "stream-failure")
                        return False
                await self.engine._put_pipeline_stream_chunk(self.call_id, stream_id, queue, chunk)
        if not stream_id or events.obsolete():
            return False
        await self.engine._put_pipeline_stream_chunk(self.call_id, stream_id, queue, None)
        if not events.obsolete():
            await self.playback.stop_streaming_playback(self.call_id, drain=True, drain_timeout=35)
        return self.call.completed_playback == receipt

    async def run(self, queue, greeting):
        self.call.dialog = self
        try:
            if greeting:
                self.start(text=greeting, greeting=True)
            await voice_agent.utterances(queue, self.process_audio, self.call_id, self.notify, self)
        finally:
            self.call.generation += 1
            responses = tuple(self.responses)
            for response in responses:
                response.cancel()
            if self.stopping:
                await asyncio.shield(self.stopping)
            await self.stop_playback(self.call.turn)
            await asyncio.gather(*responses, return_exceptions=True)
            self.call.dialog = None
