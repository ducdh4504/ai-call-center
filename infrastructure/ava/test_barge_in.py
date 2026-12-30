"""Offline regression tests for the interruptible GPUStack dialog."""
import asyncio
from collections import defaultdict
import random
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from src import barge_in, voice_agent, voice_events as events


class Playback:
    def __init__(self):
        self.active_streams = {}
        self.started = asyncio.Queue()
        self.stopped = []

    async def start_streaming_playback(self, call_id, queue, **kwargs):
        self.active_streams[call_id] = {"queue": queue, "drain": asyncio.Event()}
        self.started.put_nowait(call_id)
        return "stream"

    async def stop_streaming_playback(self, call_id, *, drain=False, **kwargs):
        stream = self.active_streams[call_id]
        if drain:
            await stream["drain"].wait()
            self.active_streams.pop(call_id)
            events.playback_end(call_id, "end-of-stream", drained=True)
        else:
            self.active_streams.pop(call_id)
            self.stopped.append(call_id)
            while not stream["queue"].empty():
                stream["queue"].get_nowait()
            events.playback_end(call_id, stream["end_reason"])
        return True


class BargeInTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.playback = Playback()
        self.spoken = defaultdict(list)
        self.emit = self.enterContext(patch.object(events, "emit"))

    def dialog(self, call_id, llm=None, tts=None):
        async def synthesize(_, text, options):
            self.spoken[call_id].append(text)
            events.calls[call_id].expected_samples = 800
            events.calls[call_id].playback_turn = events.calls[call_id].turn
            events.calls[call_id].playback_generation = events.calls[call_id].generation
            yield bytes(1600)

        engine = SimpleNamespace(
            streaming_playback_manager=self.playback, _pipeline_output_allowed=Mock(return_value=True),
            _put_pipeline_stream_chunk=AsyncMock(side_effect=lambda *args: args[-2].put_nowait(args[-1])),
            session_store=SimpleNamespace(upsert_call=AsyncMock()),
        )
        pipe = SimpleNamespace(
            stt_adapter=SimpleNamespace(transcribe=AsyncMock(return_value="Câu hỏi mới")),
            llm_adapter=SimpleNamespace(generate=llm or AsyncMock(return_value="Câu trả lời mới")),
            tts_adapter=SimpleNamespace(synthesize=tts or synthesize), tts_options={},
        )
        call = events.calls[call_id] = events.Call("1001")
        self.addCleanup(events.calls.pop, call_id, None)
        dialog = barge_in.Dialog(engine, SimpleNamespace(call_id=call_id, conversation_history=[]), pipe, {}, {})
        call.dialog = dialog
        return dialog

    async def test_repeated_interruptions_stop_only_the_owning_stream(self):
        first, second = self.dialog("first"), self.dialog("second")
        second.start(text="Independent")
        self.assertEqual(await asyncio.wait_for(self.playback.started.get(), 1), "second")
        for turn in range(2):
            first.call.turn = turn
            first.start(text="Obsolete")
            self.assertEqual(await asyncio.wait_for(self.playback.started.get(), 1), "first")
            stream = self.playback.active_streams["first"]
            events.playback_frame("first", struct.pack("<h", 800)*160, "slin", 8000, True)
            first.interrupt()
            await asyncio.wait_for(first.stopping, 1)
            self.assertEqual(first.call.playback_result, "interrupted")
            self.assertTrue(stream["queue"].empty())
            self.assertIn("second", self.playback.active_streams)
            self.assertEqual(first.history, [])
        self.assertEqual(first.count, 2)
        self.assertEqual(self.playback.stopped, ["first", "first"])
        first.call.turn += 1
        await first.process_audio(b"complete caller audio")
        self.assertEqual(await asyncio.wait_for(self.playback.started.get(), 1), "first")
        for dialog in (first, second):
            events.playback_frame(dialog.call_id, struct.pack("<h", 800)*160, "slin", 8000, True)
            self.playback.active_streams[dialog.call_id]["drain"].set()
            await asyncio.wait_for(dialog.response, 1)
        self.assertEqual([msg["content"] for msg in first.history], ["Câu hỏi mới", "Câu trả lời mới"])
        self.assertEqual([msg["content"] for msg in second.history], ["Independent"])
        self.assertEqual(first.pipeline.stt_adapter.transcribe.await_args.args[1], b"complete caller audio")

    async def test_late_llm_or_tts_cannot_start_obsolete_playback(self):
        for provider in ("llm", "tts"):
            with self.subTest(provider=provider):
                started = asyncio.Event()
                cancelled = asyncio.Event()

                async def late(*_):
                    started.set()
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        cancelled.set()
                        return "Late result"

                async def late_tts(*args):
                    await late(*args)
                    yield b"late audio"

                dialog = self.dialog(provider, llm=late if provider == "llm" else None,
                                     tts=late_tts if provider == "tts" else None)
                await dialog.process_audio(b"old audio")
                await asyncio.wait_for(started.wait(), 1)
                dialog.interrupt()
                await asyncio.wait_for(dialog.response, 1)
                await asyncio.wait_for(dialog.stopping, 1)
                self.assertTrue(cancelled.is_set())
                self.assertNotIn(provider, self.playback.active_streams)
                self.assertFalse(any(msg["role"] == "assistant" for msg in dialog.history))

    async def test_vad_preserves_onset_and_ignores_short_noise_and_echo(self):
        call_id = "vad"
        events.calls[call_id] = events.Call("1001", busy=True)
        self.addCleanup(events.calls.pop, call_id, None)
        queue = asyncio.Queue()
        pcm = struct.pack("<h", 1500)*320
        echo = struct.pack("<h", 2300)*320
        onset = struct.pack("<h", 1600)*320
        for frame in [pcm]*4 + [bytes(640)]*2 + [echo]*14 + [onset] + [pcm]*13:
            queue.put_nowait(frame)
        dialog = SimpleNamespace(responding=True, interrupt=Mock(),
                                 echo=SimpleNamespace(matches=lambda audio: audio == echo))
        submitted = asyncio.Event()

        async def process(pcm):
            self.assertIn(onset, pcm)
            self.assertTrue(pcm.endswith(onset + struct.pack("<h", 1500)*320*13))
            submitted.set()

        with patch("src.voice_agent.webrtcvad.Vad") as detector, patch.dict(
            "os.environ", {"AVA_VAD_END_MS": "200", "BARGE_IN_MIN_SPEECH_MS": "240", "AVA_VAD_MIN_MS": "200"},
        ):
            detector.return_value.is_speech.return_value = True
            task = asyncio.create_task(voice_agent.utterances(queue, process, call_id, AsyncMock(), dialog))
            await asyncio.wait_for(submitted.wait(), 1)
            queue.put_nowait(None)
            await task
        dialog.interrupt.assert_called_once()

    def test_echo_reference_identifies_delayed_rendered_speech(self):
        randomizer = random.Random(71)
        rendered = struct.pack("<160h", *(randomizer.randint(-5000, 5000) for _ in range(160)))
        caller = struct.pack("<320h", *(randomizer.randint(-5000, 5000) for _ in range(320)))
        echo = barge_in.EchoReference()
        echo.add(rendered, 8000)
        self.assertTrue(echo.matches(audio_to_input(rendered)))
        self.assertFalse(echo.matches(caller))


def audio_to_input(pcm):
    samples = struct.unpack("<160h", pcm)
    return struct.pack("<320h", *(sample for sample in samples for _ in range(2)))
