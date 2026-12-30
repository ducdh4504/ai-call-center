"""Offline tests. The mock HTTP provider performs no inference."""
import asyncio
import io
import math
import struct
import unittest
from unittest.mock import AsyncMock, patch
import wave

from aiohttp import web
from src import voice_agent, voice_events


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    def test_speech_chunks_preserve_long_response(self):
        sentence = "Danh mục ghi nhận nhiều lĩnh vực đào tạo, trong đó có marketing và âm nhạc."
        text = " ".join([sentence] * 12)
        chunks = voice_agent.speech_chunks(text, 200)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 200 for chunk in chunks))
        self.assertEqual(" ".join(chunks), text)

    async def test_long_speech_delivers_all_chunks_with_one_playback_receipt(self):
        call_id = "long-consultation-fixture"
        call = voice_events.calls[call_id] = voice_events.Call("1001", turn=2)
        self.addCleanup(voice_events.calls.pop, call_id, None)
        adapter = voice_agent.GPUStackTTS("gpustack_tts", {})
        adapter.voice = "Mai Anh"
        source = voice_agent.wav_bytes(struct.pack("<h", 850) * 2400, 24000)
        sentence = "Danh mục ghi nhận nhiều lĩnh vực đào tạo, trong đó có marketing và âm nhạc."
        text = " ".join([sentence] * 12)
        with patch.dict("os.environ", {"TTS_BASE_URL": "http://fixture.invalid", "AVA_TTS_CHUNK_CHARS": "200"}), \
                patch.object(adapter, "post", AsyncMock(return_value=(source, "audio/wav", 200, 0.01))) as post, \
                patch.object(voice_events, "emit"), patch.object(voice_events, "artifact"):
            output = b"".join([frame async for frame in adapter.synthesize(call_id, text, {})])
        sent = [invocation.kwargs["json"]["input"] for invocation in post.await_args_list]
        self.assertGreater(len(sent), 1)
        self.assertEqual(" ".join(sent), text)
        self.assertEqual(len(output) // 2, 800 * len(sent))
        self.assertEqual(call.expected_samples, len(output) // 2)
        self.assertEqual(call.playback_turn, 2)

    def test_agent_caller_extensions(self):
        with patch.object(voice_events, "calls", {}), patch.object(voice_events, "emit"):
            for extension in (*map(str, range(1001, 1009)), "9101"):
                channel = {"name": f"PJSIP/{extension}-000000ac", "dialplan": {"exten": "7000"}}
                voice_events.start(f"allowed-{extension}", channel)
                self.assertEqual(voice_events.calls[f"allowed-{extension}"].caller, extension)
            for extension, destination in (("1000", "7000"), ("1009", "7000"), ("9102", "7000"), ("1008", "1001")):
                channel = {"name": f"PJSIP/{extension}-000000ac", "dialplan": {"exten": destination}}
                voice_events.start(f"blocked-{extension}", channel)
                self.assertNotIn(f"blocked-{extension}", voice_events.calls)

    def test_reasoning_never_becomes_speech(self):
        body = {"choices": [{"message": {"content": "Xin chào.", "reasoning_content": "hidden",
                                         "reasoning": "also hidden"}}]}
        self.assertEqual(voice_agent.final_content(body), "Xin chào.")
        for text in ("<think>hidden</think> words", "<analysis>hidden</analysis>", "[analysis] hidden",
                     "<|channel|>analysis", "[tool] command", "Analysis: hidden\nFinal: Xin chào.", ""):
            body["choices"][0]["message"]["content"] = text
            self.assertEqual(voice_agent.final_content(body), "")
        body["choices"][0]["message"] = {"content": "hello", "tool_calls": [{}]}
        self.assertEqual(voice_agent.final_content(body), "")

    async def test_wav_converts_to_8k_and_rejects_invalid(self):
        source = voice_agent.wav_bytes(struct.pack("<h", 900)*24000, 24000)
        kind, info = voice_agent.source_format(source, "audio/wav", "wav")
        self.assertEqual(info["source_rate"], 24000)
        playback = await voice_agent.convert_playback(source, kind)
        self.assertEqual(len(playback), 16000)
        with self.assertRaises((ValueError, EOFError, wave.Error)):
            voice_agent.source_format(source[:-100], "audio/wav", "wav")
        with wave.open(io.BytesIO(voice_agent.wav_bytes(playback, 8000))) as reader:
            self.assertEqual(reader.getparams()[:4], (1, 2, 8000, 8000))

    async def test_provider_failure_is_stage_specific_and_does_not_retry(self):
        count = 0

        async def unavailable(request):
            nonlocal count
            count += 1
            self.assertEqual(await request.json(), {"model": "vienue-v3-turbo-enhanced", "voice": "Mai Anh",
                                                    "input": "Xin chào", "response_format": "wav", "speed": 1.10})
            return web.json_response({"error": "sensitive output from test double"}, status=503)

        app = web.Application()
        app.router.add_post("/v1/audio/speech", unavailable)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        base = f"http://127.0.0.1:{runner.addresses[0][1]}"
        adapter = voice_agent.GPUStackTTS("gpustack_tts", {})
        with patch.dict("os.environ", {"TTS_BASE_URL": base, "STT_API_KEY": "fixture-token", "TTS_RESPONSE_FORMAT": "wav",
                                      "TTS_MODEL_NAME": "vienue-v3-turbo-enhanced", "AVA_EVENT_TOKEN": "",
                                      "TTS_VOICE": "Mai Anh", "TTS_SPEECH_RATE": ""}), \
                patch.object(voice_events, "emit") as emit:
            await adapter.open_call("fixture", {})
            try:
                self.assertEqual([frame async for frame in adapter.synthesize("fixture", "Xin chào", {})], [])
            finally:
                await adapter.close_call("fixture")
            self.assertEqual(count, 1)
            self.assertEqual(emit.call_args.args, ("fixture", "tts", "failed"))
            self.assertEqual(emit.call_args.kwargs["http_status"], 503)
            self.assertEqual(emit.call_args.kwargs["requested_voice"], "Mai Anh")
            self.assertEqual(emit.call_args.kwargs["speech_rate"], 1.10)
            self.assertNotIn("sensitive", emit.call_args.kwargs["message"])

    async def test_consultant_playback_uses_the_returned_audio_sample_count(self):
        call_id = "native-rate"
        call = voice_events.calls[call_id] = voice_events.Call("1001")
        self.addCleanup(voice_events.calls.pop, call_id, None)
        adapter = voice_agent.GPUStackTTS("gpustack_tts", {})
        adapter.voice = "Mai Anh"
        # The provider has already applied speed before returning these 900 ms.
        audio = voice_agent.wav_bytes(struct.pack("<h", 900)*21600, 24000)
        with patch.dict("os.environ", {"TTS_BASE_URL": "http://fixture.invalid",
                                      "TTS_RESPONSE_FORMAT": "wav", "TTS_SPEECH_RATE": "1.10"}), \
                patch.object(adapter, "post", AsyncMock(return_value=(audio, "audio/wav", 200, 0.1))) as post, \
                patch.object(voice_events, "emit"):
            output = b"".join([chunk async for chunk in adapter.synthesize(call_id, "Xin chào.", {})])
        self.assertEqual(post.await_args.kwargs["json"]["speed"], 1.10)
        self.assertEqual(len(output), 14400)
        self.assertEqual(call.expected_samples, 7200)

    async def test_vad_rejects_overlong_audio_without_partial_transcription(self):
        queue = asyncio.Queue()
        call_id = "voice-vad-fixture"
        voice_events.calls[call_id] = voice_events.Call("1001")
        self.addCleanup(voice_events.calls.pop, call_id, None)
        audio = struct.pack("<320h", *(int(1500*math.sin(i*0.16)) for i in range(320)))
        submitted = []
        notices = []
        notice_ready = asyncio.Event()

        async def process(pcm):
            submitted.append(pcm)

        async def notify():
            notices.append(True)
            notice_ready.set()

        with patch("src.voice_agent.webrtcvad.Vad") as detector, patch.object(voice_events, "emit") as emit, \
                patch.dict("os.environ", {"AVA_MAX_UTTERANCE_MS": "1000", "AVA_VAD_MIN_MS": "100"}):
            detector.return_value.is_speech.return_value = True
            for _ in range(20):
                queue.put_nowait(bytes(640))
            for _ in range(60):
                queue.put_nowait(audio)
            queue.put_nowait(bytes(640))
            # End the fixture after the media-idle timer has handled the utterance.
            with patch.dict("os.environ", {"AVA_VAD_END_MS": "200"}):
                task = asyncio.create_task(voice_agent.utterances(queue, process, call_id, notify))
                try:
                    await asyncio.wait_for(notice_ready.wait(), 2)
                finally:
                    queue.put_nowait(None)
                    await task
        self.assertEqual(submitted, [])
        self.assertEqual(notices, [True])
        self.assertTrue(any(c.args[1:] == ("vad", "started") for c in emit.call_args_list))

    async def test_vad_default_keeps_speech_across_a_short_pause(self):
        queue = asyncio.Queue()
        call_id = "vad-short-pause"
        voice_events.calls[call_id] = voice_events.Call("1001")
        self.addCleanup(voice_events.calls.pop, call_id, None)
        first = struct.pack("<h", 1200)*320
        second = struct.pack("<h", 1800)*320
        captured = asyncio.Queue()

        async def process(pcm):
            captured.put_nowait(pcm)

        async def notify():
            self.fail("short utterance was rejected")

        with patch.dict("os.environ", {"AVA_VAD_END_MS": "500", "AVA_VAD_MIN_MS": "100"}), \
                patch("src.voice_agent.webrtcvad.Vad") as detector, patch.object(voice_events, "emit"):
            detector.return_value.is_speech.return_value = True
            for _ in range(12):
                queue.put_nowait(first)
            task = asyncio.create_task(voice_agent.utterances(queue, process, call_id, notify))
            try:
                await asyncio.sleep(0.28)
                self.assertTrue(captured.empty())
                queue.put_nowait(bytes(640))
                for _ in range(12):
                    queue.put_nowait(second)
                pcm = await asyncio.wait_for(captured.get(), 1.5)
                self.assertIn(first, pcm)
                self.assertTrue(pcm.endswith(second*12))
            finally:
                queue.put_nowait(None)
                await task


if __name__ == "__main__":
    unittest.main()
