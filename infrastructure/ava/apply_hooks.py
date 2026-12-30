"""Apply fail-closed hooks to the pinned AVA source in its derived image."""
from pathlib import Path


def replace(path, edits):
    file = Path("/app/src") / path
    content = file.read_text(encoding="utf-8")
    for old, new in edits:
        if content.count(old) != 1:
            raise RuntimeError(f"Pinned AVA hook missing or ambiguous in {path}: {old!r}")
        content = content.replace(old, new)
    file.write_text(content, encoding="utf-8")


replace("pipelines/orchestrator.py", [
    ("        self._register_builtin_factories()",
     "        self._register_builtin_factories()\n"
     "        from src.voice_agent import register\n"
     "        register(self)"),
])
replace("engine.py", [
    ("from src.pipelines.base import LLMResponse",
     "from src.pipelines.base import LLMResponse\n"
     "from src import barge_in, voice_agent, voice_events"),
    ('            await self._handle_caller_stasis_start_hybrid(channel_id, channel)\n        elif',
     '            voice_events.start(channel_id, channel)\n'
     '            await self._handle_caller_stasis_start_hybrid(channel_id, channel)\n        elif'),
    ('            logger.info("Stasis ended", channel_id=channel_id)',
     '            logger.info("Stasis ended", channel_id=channel_id)\n'
     '            voice_events.end(channel_id)'),
    ('            # Track frame count per call\n',
     '            voice_events.wire(caller_channel_id, frame_format, frame_rate, audio_bytes)\n'
     '            # Track frame count per call\n'),
    ('            # CRITICAL FIX: Check for pipeline mode FIRST before routing to monolithic providers\n'
     '            if self._pipeline_forced.get(caller_channel_id):\n'
     '                # AAVA-28: Check gating to prevent agent from hearing its own TTS output\n'
     '                if not session.audio_capture_enabled:\n'
     '                    # Pipelines: allow barge-in detection during TTS gating, but do not forward audio until triggered.\n',
     '            # CRITICAL FIX: Check for pipeline mode FIRST before routing to monolithic providers\n'
     '            if self._pipeline_forced.get(caller_channel_id):\n'
     '                # The GPUStack dialog owns VAD during overlap and needs pre-roll.\n'
     '                voice_call = voice_events.calls.get(caller_channel_id)\n'
     '                if not session.audio_capture_enabled and not (voice_call and voice_call.dialog):\n'
     '                    # Pipelines: allow barge-in detection during TTS gating, but do not forward audio until triggered.\n'),
    ('                                self._resample_state_pipeline16k[caller_channel_id] = state\n'
     '                            except (TypeError, ValueError, IndexError):\n'
     '                                pcm16 = pcm_bytes\n'
     '                        if pcm16:\n'
     '                            q.put_nowait(pcm16)\n'
     '                        return\n'
     '                    except asyncio.QueueFull:\n'
     '                        logger.debug("Pipeline queue full; dropping AudioSocket frame", call_id=caller_channel_id)\n'
     '                        return\n\n'
     '            # Unconditional continuous-input forward:',
     '                                self._resample_state_pipeline16k[caller_channel_id] = state\n'
     '                            except (TypeError, ValueError, IndexError):\n'
     '                                if caller_channel_id in voice_events.calls:\n'
     '                                    voice_events.emit(caller_channel_id, "normalization", "failed",\n'
     '                                        code="resample_failed", message="AVA could not resample input PCM.")\n'
     '                                    return\n'
     '                                pcm16 = pcm_bytes\n'
     '                        if pcm16:\n'
     '                            q.put_nowait(pcm16)\n'
     '                        return\n'
     '                    except asyncio.QueueFull:\n'
     '                        logger.debug("Pipeline queue full; dropping AudioSocket frame", call_id=caller_channel_id)\n'
     '                        return\n\n'
     '            # Unconditional continuous-input forward:'),
    ('            logger.info("AudioSocket connection disconnected", conn_id=conn_id, caller_channel_id=caller_channel_id)',
     '            if caller_channel_id in voice_events.calls and not self.channel_to_conns.get(caller_channel_id):\n'
     '                async def close_lost_media():\n'
     '                    await asyncio.sleep(0.4)\n'
     '                    if caller_channel_id in voice_events.calls and not self.channel_to_conns.get(caller_channel_id):\n'
     '                        voice_events.emit(caller_channel_id, "media", "disconnected", transport="AudioSocket")\n'
     '                        voice_events.end(caller_channel_id, "disconnected")\n'
     '                        await self._cleanup_call(caller_channel_id, force_caller_hangup=True)\n'
     '                asyncio.create_task(close_lost_media())\n'
     '            logger.info("AudioSocket connection disconnected", conn_id=conn_id, caller_channel_id=caller_channel_id)'),
    ('                async def stt_worker() -> None:\n                    local_buf = bytearray()',
     '                async def overlong_notice() -> None:\n'
     '                    queue: asyncio.Queue = asyncio.Queue(maxsize=256)\n'
     '                    stream = await self.streaming_playback_manager.start_streaming_playback(\n'
     '                        call_id, queue, playback_type="pipeline-tts", source_encoding="slin", source_sample_rate=8000)\n'
     '                    if not stream:\n'
     '                        voice_agent.release(call_id)\n'
     '                        voice_events.emit(call_id, "playback", "failed", code="stream_failed")\n'
     '                        return\n'
     '                    try:\n'
     '                        text = "Bạn vui lòng chia câu hỏi thành các phần ngắn hơn."\n'
     '                        async for chunk in pipeline.tts_adapter.synthesize(call_id, text, pipeline.tts_options):\n'
     '                            await self._put_pipeline_stream_chunk(call_id, stream, queue, chunk)\n'
     '                        await self._put_pipeline_stream_chunk(call_id, stream, queue, None)\n'
     '                    except _PipelinePlaybackInterrupted:\n'
     '                        voice_agent.release(call_id)\n'
     '\n'
     '                async def stt_worker() -> None:\n'
     '                    if pipeline.stt_key == "gpustack_stt":\n'
     '                        await voice_agent.utterances(buffer_queue, process_audio, call_id, overlong_notice)\n'
     '                        await transcript_queue.put(None)\n'
     '                        return\n'
     '                    local_buf = bytearray()'),
    ("                    context_for_llm = {\"prior_messages\": _sanitize_for_llm(conversation_history)}\n",
     "                    if pipeline.llm_key == 'gpustack_llm':\n"
     "                        conversation_history = conversation_history[-12:]\n"
     "                    context_for_llm = {\"prior_messages\": _sanitize_for_llm(conversation_history)}\n"),
    ('                                logger.error("Pipeline streaming playback failed; falling back to file playback", call_id=call_id, exc_info=True)',
     '                                if pipeline.tts_key == "gpustack_tts":\n'
     '                                    voice_events.emit(call_id, "playback", "failed", code="stream_failed", message="AVA could not stream speech.")\n'
     '                                    await self.streaming_playback_manager.stop_streaming_playback(call_id)\n'
     '                                    voice_agent.release(call_id)\n'
     '                                    return\n'
     '                                logger.error("Pipeline streaming playback failed; falling back to file playback", call_id=call_id, exc_info=True)'),
    ('            # Final pass: ensure greeting can safely reference template variables.',
     '            if pipeline.tts_key == "gpustack_tts":\n'
     '                greeting = os.getenv("AVA_GREETING") or (voice_agent.consultation.GREETING if voice_agent.consultation.enabled() else greeting)\n'
     '            # Final pass: ensure greeting can safely reference template variables.'),
    ('            # Bound pipeline greeting handoff just like monolithic providers.',
     '            if (call_id in voice_events.calls and voice_events.barge_enabled()\n'
     '                    and pipeline.stt_key == "gpustack_stt" and pipeline.llm_key == "gpustack_llm"\n'
     '                    and pipeline.tts_key == "gpustack_tts" and self.config.audio_transport == "audiosocket"):\n'
     '                inbound = self._pipeline_queues.get(call_id)\n'
     '                if inbound is not None:\n'
     '                    await self._stop_connection_audio(session, reason="pipeline-ready")\n'
     '                    await self._no_input_mark_ready(call_id)\n'
     '                    if call_id in voice_events.calls:\n'
     '                        dialog = barge_in.Dialog(self, session, pipeline, stt_options, llm_options)\n'
     '                        await dialog.run(inbound, greeting)\n'
     '                return\n\n'
     '            # Bound pipeline greeting handoff just like monolithic providers.'),
    ('                "status": "healthy" if is_ready else "degraded",',
     '                "status": "healthy" if is_ready else "degraded",\n'
     '                "barge_in_enabled": voice_events.barge_enabled(),\n'
     '                "voice_components": {name: {"configured": voice_agent.configured(name),\n'
     '                    "model": os.getenv(settings[3]) or settings[4]} for name, settings in voice_agent.STAGES.items()},'),
])
replace("ari_client.py", [
    ('        self._set_module_inventory_unavailable("ARI connection is disconnected")',
     '        self._set_module_inventory_unavailable("ARI connection is disconnected")\n'
     '        from src import voice_events\n'
     '        for call_id in tuple(voice_events.calls):\n'
     '            voice_events.emit(call_id, "ari", "disconnected", code="ari_disconnected",\n'
     '                message="Asterisk ARI event connectivity was interrupted.")\n'
     '            try:\n'
     '                await asyncio.wait_for(self.hangup_channel(call_id), timeout=1)\n'
     '            except Exception:\n'
     '                pass'),
])
replace("core/streaming_playback_manager.py", [
    ("from src.core.session_store import SessionStore",
     "from src.core.session_store import SessionStore\nfrom src import voice_events"),
    ("                'audio_source_queue': audio_chunks,",
     "                'audio_source_queue': audio_chunks,\n"
     "                'voice_playback_owner': voice_events.playback_owner(call_id),"),
    ('            if jitter_buffer.empty():\n                return "finished"',
     '            if jitter_buffer.empty():\n'
     '                stream_info["voice_delivery_drained"] = (\n'
     '                    stream_info.get("stream_id") == stream_id and not stream_info.get("stop_requested"))\n'
     '                return "finished"'),
    ('                if self.audio_capture_manager:\n'
     '                    try:\n'
     '                        self.audio_capture_manager.append_encoded(\n'
     '                            call_id,\n'
     '                            "agent_out_to_caller",\n'
     '                            chunk,\n'
     '                            target_fmt or self.audiosocket_format,\n'
     '                            int(target_rate or self.sample_rate),\n'
     '                        )\n'
     '                    except Exception:\n'
     '                        logger.debug("Outbound audio capture failed", call_id=call_id, exc_info=True)\n', ''),
    ('                if not success:\n                    logger.warning("AudioSocket streaming send failed"',
     '                voice_events.playback_frame(call_id, chunk, fmt, sample_rate, success,\n'
     '                    owner=stream_info.get("voice_playback_owner"))\n'
     '                if success and self.audio_capture_manager:\n'
     '                    try:\n'
     '                        self.audio_capture_manager.append_encoded(call_id, "agent_out_to_caller", chunk, fmt, sample_rate)\n'
     '                    except Exception:\n'
     '                        logger.debug("Outbound audio capture failed", call_id=call_id, exc_info=True)\n'
     '                if not success:\n                    logger.warning("AudioSocket streaming send failed"'),
    ('        """Fallback to file-based playback when streaming fails."""\n        try:',
     '        """Fallback to file-based playback when streaming fails."""\n'
     '        voice_call = voice_events.calls.get(call_id)\n'
     '        if voice_call and voice_call.dialog:\n'
     '            return\n'
     '        try:'),
    ('            # Observe segment duration and end reason',
     '            voice_events.playback_end(call_id, str(current.get("end_reason") or "streaming-ended"),\n'
     '                owner=current.get("voice_playback_owner"),\n'
     '                drained=bool(current.get("voice_delivery_drained") and not current.get("stop_requested")))\n'
     '            # Observe segment duration and end reason'),
])
