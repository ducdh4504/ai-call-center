# v0.3 acceptance

Validated on `feature/ai-voice-agent` from baseline `ad0ed06` on December 26, 2026. The local Asterisk, app, and optional AVA containers used the existing Compose volumes. SIP callers were test clients on the Windows host. Their three Vietnamese utterances were generated with Kokoro for this test. The replies came from the actual GPUStack deployments during the active call.

| ID | Result | Evidence |
| --- | --- | --- |
| V03-01 | PASS | Go regression tests, `go vet`, Svelte build, and Linux FFmpeg/chunking/segment-retry tests passed. The app retained prior v0.2 versions. A new 35.58-second upload returned two real QUAN segments and matching exports. |
| V03-02 | PASS | AVA container started and passed `/live`. ARI connected, AudioSocket listened, and the conversation readiness endpoint was ready. |
| V03-03 | PASS | Extension 1001 dialed 7000. Diagnostics recorded real AudioSocket `slin` at 8 kHz mono, with 320-byte initial frames and nonzero signal levels. |
| V03-04 | PASS | Three actual speech starts and ends triggered three submitted utterances. The focused VAD test verified that an overlong phrase is rejected without a partial request. |
| V03-05 | PASS | All three 16 kHz PCM WAV submissions returned actual VieGem-ASR text. The captured utterances measured 4.08, 4.06, and 3.42 seconds. |
| V03-06 | PASS | Ornith returned final assistant content in an independent Vietnamese request and all three live turns. |
| V03-07 | PASS | Kokoro returned HTTP 200 for a request without a voice field. FFprobe verified the WAV as 24 kHz mono PCM16 and the MP3 as 24 kHz mono MPEG audio. |
| V03-08 | PASS | FFmpeg converted 24 kHz WAV to 8 kHz mono PCM16 at the same duration. The SIP client received 181 speech-bearing RTP frames for the greeting and 167, 166, and 115 for the replies. |
| V03-09 | PASS | Three consecutive turns completed. In turn three, Ornith recalled the fictional name Minh and the favorite color xanh from earlier turns. |
| V03-10 | PASS | The independent Ornith response contained a separate reasoning field. Adapter tests verified exclusion of reasoning, tagged analysis, and tool-call payloads. Kokoro received final assistant content only. |
| V03-11 | PASS | The 33.74-second finalized original was linked to one call record. Actual post-call STT completed in two segments and recovered both the assistant greeting and customer facts. |
| V03-12 | PASS | The serialized live turns matched before and after restarting the app. |
| V03-13 | PASS | Persisted per-turn events contain real stage times and the measured last voiced frame to first non-silent AudioSocket write. Verified all four private audio artifact types during a controlled test, then disabled capture again. |
| V03-14 | PASS | A deliberately unreachable local TTS endpoint produced one persisted `tts/network` failure and silence instead of fabricated greeting. Ordinary SIP calls succeeded both ways during the outage. A separate offline HTTP test double verified 503 handling without retry. |
| V03-15 | PASS | 1001 and 1002 registered, called in both directions, and received more than 350 non-silent RTP packets on each endpoint in each test. |
| V03-16 | PASS | Edge displayed the actual greeting, three customer and assistant turns, model names, finalized recording player and measured response times. |

## Independent GPUStack checks

- **VieGem-ASR** accepted PCM16 WAV with multipart `model`, `file`, and `language=auto`, and returned 83 transcript characters for the generated 9.51-second fixture.
- **Ornith** returned a Vietnamese final answer in `content` and a separate reasoning field for the independent request. Only final content reached live TTS.
- **Kokoro** returned HTTP 200 for WAV, MP3, and raw PCM requests without `voice`. The WAV was 3.000 seconds, PCM signed 16-bit at 24 kHz mono. The MP3 was 3.048 seconds at 24 kHz mono. Raw PCM returned 144,000 bytes as `audio/pcm`. WAV was selected for the live path.

## Measured live call timing

Values are in milliseconds for one recorded call. Response latency starts at the last voiced frame measured by AVA and stops at the first successful non-silent AudioSocket write. Handset playout latency is unavailable. Playback elapsed measures local stream completion.

| Turn | STT request | LLM request | TTS request | Conversion | Response latency | Playback elapsed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 156.0 | 750.4 | 170.3 | 57.7 | 2071.3 | 4481.2 |
| 2 | 117.8 | 662.3 | 279.2 | 69.5 | 2003.8 | 4440.4 |
| 3 | 96.8 | 563.2 | 138.5 | 54.2 | 1743.8 | 3040.6 |

## Reproduce

```cmd
go test ./...
go vet ./...
npm --prefix web run build
docker compose config --quiet
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava up -d --build --wait
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava ps
curl.exe --fail http://127.0.0.1:18080/api/agent/status
```

The Linux audio and recording Go test binaries ran in the app image with FFmpeg. Four focused Python tests ran in the derived AVA container. The manual human softphone demo is **PENDING**. The generated-speech validation establishes live workflow behavior without evaluating recognition quality under real microphones, accents, or background noise. [Member demo procedure](MEMBER_DEMO_GUIDE.md).

## Changed files

- Telephony and deployment: `.env.example`, `docker-compose.yml`, `docker-compose.ava.yml`, `infrastructure/asterisk/config/extensions.conf`, `infrastructure/asterisk/finalize-recording.sh`.
- AVA build and pipeline: `infrastructure/ava/Dockerfile`, `ai-agent.yaml`, `apply_hooks.py`, `voice_agent.py`, `voice_events.py`, and `test_voice_agent.py` in that directory.
- Go: `cmd/server/main.go`, `internal/api/api.go`, `internal/api/agent.go`, `internal/api/agent_test.go`, `internal/recording/discovery.go`, `internal/storage/storage.go`, `internal/storage/migration.go`, `internal/storage/agent.go`, and `internal/telephony/status.go`.
- Dashboard: `web/src/App.svelte`, `web/src/VoiceAgent.svelte`, `web/package.json`, `web/package-lock.json`.
- Guides: `README.md`, `infrastructure/ava/README.md`, `docs/AI_VOICE_AGENT.md`, `docs/AUDIO_PIPELINE_DIAGNOSTICS.md`, `docs/MEMBER_DEMO_GUIDE.md`, and this report.
