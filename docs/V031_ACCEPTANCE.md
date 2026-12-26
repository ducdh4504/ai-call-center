# v0.3.1 acceptance

Validated on `feature/ai-voice-agent` from `2264270`. The tests used the existing local Compose project and volumes and the company GPUStack inference endpoints. SIP calls used synthetic Vietnamese caller audio.

| ID | Result | Evidence |
| --- | --- | --- |
| AC-01 | PASS | Tests verify page sizes 5, 10, 20, 50 and 100, default size 10, invalid-size rejection, stable ordering, displayed ranges and last-page clamping. |
| AC-02 | PASS | SQL test covers combined type, status, date, caller, extension search and model filters. `EXPLAIN QUERY PLAN` verified the call, model, conversation and event indexes. |
| AC-03 | PASS | The production Svelte build and browser run verified navigation, live results, diagnostics and recording links. Existing upload and post-call flows are covered separately below. |
| AC-04 | PASS | Microsoft Edge **Run Demo** started a real SIP call. The browser showed an asynchronous running state and completion. |
| AC-05 | PASS | AI call `acc-68d312fd-0a7-1798279283.6` registered 9101 and reached 7000. The client received 181 greeting and 419 reply speech-bearing RTP frames. |
| AC-06 | PASS | The browser-started single turn produced real VieGem-ASR, Ornith and Kokoro events with HTTP 200 and a received RTP reply. A separate custom Vietnamese turn ran successfully after the final app update. |
| AC-07 | PASS | Call `acc-68d312fd-0a7-1798278977.0` completed three turns. The third live reply correctly recalled Minh and xanh. The client received speech on all four playbacks. |
| AC-08 | PASS | The browser displayed actual caller text, assistant reply, finalized recording controls and completed post-call transcription. |
| AC-09 | PASS | Repeating the same request key returned the existing run ID. A distinct concurrent key returned 409. Cancellation during the greeting finalized `CANCELLED`. Both demo SIP contacts were offline after cleanup. |
| AC-10 | PASS | `acc-68d312fd-0a7-1798279056.2` completed 9101↔9102 with 155 and 144 received speech-bearing frames. FFprobe verified a 9.60-second 8 kHz mono PCM16 recording. The real post-call transcript contained both injected Vietnamese lines. |
| AC-11 | PASS | A lightweight probe reported REACHABLE separately from explicit inference. Successful tests reported VERIFIED and persisted their result and timestamp. |
| AC-12 | PASS | Edge Settings ran VieGem-ASR, Ornith and Kokoro checks, all HTTP 200. The same endpoint also verified QUAN with real speech. Kokoro audio was validated and exposed through a WAV player. |
| AC-13 | PASS | Browser diagnostics displayed measured VAD, STT, LLM, TTS, conversion and first AudioSocket timings. RTP receive timing is available for demo calls with measurable output. |
| AC-14 | PASS | Linux FFmpeg tests covered 12, 25, 33, 50 and 300 seconds and preserved every sample. The segment test retained successful text and retried only the failing audio with the original model. TXT and JSON downloads from an existing QUAN job and from a new live conversation returned attachment responses. |
| AC-15 | PASS | Real GPUStack benchmark ran 3.8, 20 and 120 seconds with identical input for both STT models. All 14 chunk requests succeeded. |
| AC-16 | PASS | Fresh baseline and v0.3.1 turn samples report measured min, average, max, P50 and P95. See the benchmark for clock definitions and sample limits. |
| AC-17 | PASS | Sequential synthetic SIP and AI runs completed, live cancellation released contacts, and the restart test verified recovery of a persisted incomplete run. |
| AC-18 | PASS | An AVA-only TTS connection fault failed the greeting at the TTS stage. Ordinary 1001→1002 calling passed during the fault, with 338 and 355 received speech-bearing RTP frames. After restoration the reverse 1002→1001 call also passed, with 348 and 356 speech-bearing frames. |
| AC-19 | PASS | SQLite migrated to schema v4 and existing histories, jobs and conversations survived app recreation. A focused restart test also verified that an abandoned demo no longer occupies the active slot. |
| AC-20 | PASS | Go tests, vet and build, Svelte check/build, Compose validation, Linux FFmpeg regressions, and all four AVA tests passed. The new focused suites covered SQLite plans and restart, idempotency, mock provider reply handling and invalid WAV rejection. |
| AC-21 | PASS | Local app, Asterisk and AVA passed Compose health checks after deployment. |
| AC-22 | PENDING | Register a human-operated microphone client as 1001 or 1002 and speak three live turns to 7000. |
| AC-23 | PENDING | Register 1001 and 1002 on separate human-operated softphones and verify two-way live speech. |

Schema v4 adds `demo_runs` and `provider_tests`, plus a partial unique index enforcing one active demo, a run ordering index and a latest-test index. Existing call and transcription tables gain `calls_started` and `jobs_model_call`. Existing conversation and event ordering indexes are reused. Original recordings remain in the recordings volume.

The generated voices reached actual Asterisk and RTP endpoints. The human-operated tests remain separate. The [benchmark](PERFORMANCE_BENCHMARK.md), [Demo Lab guide](DEMO_LAB.md) and [member demo instructions](MEMBER_DEMO_GUIDE.md) describe the measured results and remaining manual checks.
