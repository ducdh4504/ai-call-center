# Audio pipeline diagnostics

In AAU consultation mode, Conversation Diagnostics also shows sanitized tool calls and approved argument field names, accumulated tool-selection time, final-answer time, verification and fallback state. Use the per-tool duration for MCP execution and the response summary for the time to first AudioSocket output. [AAU benchmark](MCP_PERFORMANCE_BENCHMARK.md)

The v0.3.1 Diagnostics tab pages events and filters by stage. VAD start measures the time from the first voiced candidate to confirmation. VAD end measures from the last voiced frame to closure. Demo receiver timing measures the end of caller RTP transmission to the first speech-bearing inbound frame. The engine's response measurement ends at its first non-silent AudioSocket output. Handset acoustic timing remains unavailable. [Demo Lab API](DEMO_LAB.md)

Open **AI Voice Agent · 7000**, select a call, and expand a turn under **Audio pipeline diagnostics**. The timeline groups persisted events by Asterisk channel ID and turn number. Turn 0 covers the greeting and startup media. Times shown in the timeline come from actual AVA observations.

| Stage | Observable evidence |
| --- | --- |
| Session and media | Session start/end, first AudioSocket frame, wire codec and sample rate, cumulative bytes and peak frame RMS at turn submission |
| VAD | Speech start, rejection or speech end, voiced and submitted duration, silence window or media idle |
| Normalization | AVA-resampled 16 kHz PCM, WAV container creation, sample count and duration before/after wrapping |
| STT | Effective model, HTTP status when received, request latency, text availability |
| LLM and consultation | End-to-end consultation elapsed, which includes selection, lookups and response generation when AAU mode is enabled |
| MCP selection and context | LLM selection execution or the time used for deterministic routing and reuse of a fresh call-scoped result |
| MCP lookup | Gateway elapsed time, cache access and age, miss or shared lookup status, plus upstream execution on uncached work |
| Response generation | Final model execution or deterministic rendering time |
| TTS | Effective model, configured and requested voice, provider outcome and HTTP status, response size, elapsed request time and WAV format |
| Conversion | FFmpeg decode and resample elapsed time, output sample rate, channels, sample count and duration |
| Playback | First successful non-silent AudioSocket write, local stream cleanup or interruption, and transport-write errors |
| Barge-in | Enabled state at session start, interruption count, interrupted turn, obsolete response discarded, speech confirmation and local playback stop timestamps |
| ARI | Lost ARI event transport, when observable |

The response latency is measured from the last VAD-classified voiced frame to the first successful non-silent AudioSocket write. It includes end-of-speech detection, provider calls, conversion, and local buffering. It does not measure acoustic arrival at the handset. Playback completion is local stream completion. AudioSocket supplies no remote playout acknowledgement. Stage measurements and failures are shown independently.

Use the first-write latency to compare complete turns. Selection and response-generation times sit inside consultation elapsed time, and parallel tools overlap. A shared lookup reports the same upstream execution for each waiter. A cache hit reports access time and age from the original lookup. Existing calls recorded before cache diagnostics have no cache timing.

## APIs

| Route | Result |
| --- | --- |
| `GET /api/agent/status` | Engine liveness, ARI, media listener, conversation readiness, Barge-in state and configured models |
| `GET /api/agent/calls` | Newest 50 conversations |
| `GET /api/agent/calls/{id}` | Caller, extension, timestamps, duration, status and recording availability |
| `GET /api/agent/calls/{id}/turns` | Ordered live messages, timestamps and model names |
| `GET /api/agent/calls/{id}/diagnostics` | Timeline and measured per-turn summary |
| `POST /api/agent/events` | Private AVA event ingestion using a bearer token and validated, bounded JSON |

The private sender uses `AVA_EVENT_TOKEN` or, when unset, the existing AVA ARI secret. An app with the core-only configuration will reject ingestion. Diagnostic delivery has a bounded in-memory queue and one retry. SQLite deduplicates event IDs. An engine crash or prolonged app outage can leave gaps in the timeline. Inspect the finalized WAV when a stage is unavailable.

## Private audio artifacts

Set `AVA_DEBUG_CALLER=1001` or `1002` only for a controlled test. Recreate the AVA service to apply it. Clear that setting immediately after the test. Artifacts are stored under `/app/data/voice-debug` in the private AVA volume and have no dashboard download route. An operator with Docker access can copy specifically approved files after the call.

The collection includes the accepted PCM utterance from AVA's 16 kHz queue, the WAV sent to STT, the original GPUStack response, and the converted WAV prepared for playback. The prepared WAV can contain speech that was never sent, while the finalized Asterisk recording captures channel audio. Debug capture is disabled by default. It is restricted to the selected caller, the first 20 turns, and a 20 MB total directory quota.
