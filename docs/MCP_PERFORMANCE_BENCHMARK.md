# v0.4.0 consultation benchmark

The baseline replayed a synthetic public question over the existing private Demo Lab SIP route before deploying AAU mode. The first single-turn and repeated runs used the same text and the same configured STT, LLM and TTS models. The multi-turn run included an academy request, standard tuition, and an unsupported promotion/seats follow-up. Audio was synthesized rather than read into a physical microphone. Tests were sequential against the shared provider deployment.

- Voice latency measures the last voiced frame to the first non-silent AudioSocket write. It includes silence detection, STT, orchestration, TTS and conversion.
- MCP latency measures the Go invocation request including validation, transport and projection. Each speech result is checked against received RTP and finalized recording evidence.
- Runtime models were VieGem-ASR, Ornith 1.5 35B A3B and the already configured Vienue v3 Turbo Enhanced TTS. App and AVA ran in Docker Desktop next to the existing Asterisk container. Upstream cache state and background load were unobserved.

| Scenario | Samples | AudioSocket latency (ms) | MCP latency (ms) |
| --- | ---: | --- | --- |
| Non-MCP baseline, academy question | 1 turn | 3524.4 | — |
| First live single-tool smoke | 1 turn | 4821.2 | 643.1 |
| Single-tool controlled rerun | 1 turn | 8053.2 | 4581.4 |
| Repeated academy question using cached discovery | 1 turn | 8321.8 | 5170.5 |
| Three-turn academy, tuition, unsupported promotion/seats | 3 turns | 8704.9, 3058.2, 1463.1 | 4589.6, 252.6, — |
| Exact-course combined tuition and roadmap | 1 turn | 3565.4 | 270.6 roadmap, 306.7 tuition |
| Final v0.4.0 disabled-mode smoke, different greeting prompt | 1 turn | 2539.9 | — |

The repeated call reused discovered tool metadata and still executed a fresh MCP lookup. The results show upstream timing variation and do not isolate a cache or model speedup. Sample counts are too low for operational p50/p95 estimates. The first multi-turn run captured a real TTS size-limit error. The short-speech follow-up completed all turns. An earlier single-turn combined request exhausted the planning budget and played its fallback after 12286.3 ms. The final exact-course combined turn measured 4.0 ms for local tool selection and 1130.4 ms for the final LLM answer, in addition to both upstream tool measurements.

A 50 ms mock MCP timeout exercised request abortion and an explicit cancellation notification. Independent concurrent session isolation was tested offline with two simultaneous mocked AVA runs. Live concurrent benchmarking remains PENDING. The existing isolated Demo Lab takes one run at a time, and physical member registrations were not used for load testing.

To reproduce, use [the deployment and opt-in Go lookup commands](MCP_CONFIGURATION.md), then replay the [synthetic consultation scripts](MEMBER_DEMO_GUIDE.md) from Demo Lab. In the diagnostics summary and tool history record provider status, per-tool duration, answer latency, AudioSocket delay, and run count. Keep failed and successful runs identifiable.
