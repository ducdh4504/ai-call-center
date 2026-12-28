# AI Voice Agent

With AAU mode enabled, extension 7000 uses the [v0.4.0 consultation flow](MCP_ARCHITECTURE.md). The general-purpose flow described below applies when AAU mode is disabled.

The v0.3.1 [Demo Lab](DEMO_LAB.md) uses private SIP identity 9101 to exercise extension 7000 through Asterisk, AudioSocket, AVA VAD and GPUStack. The Go runner sends synthetic caller speech in PCMU over RTP. AVA receives 8 kHz mono signed-linear AudioSocket samples, sends 16 kHz PCM WAV to STT, and converts Kokoro output to 8 kHz signed-linear playback.

Extension **7000** runs a Vietnamese voice agent when the optional AVA profile is active. Human extensions 1001–1008 can reach it or call each other. Each conversation belongs to one SIP call.

```mermaid
flowchart LR
    Phone[Human extensions 1001–1008] <-->|SIP and RTP| Asterisk
    Asterisk <-->|ARI and AudioSocket| AVA[AVA Core 7.6.3]
    AVA --> VAD[WebRTC VAD and utterance buffer]
    VAD --> STT[VieGem-ASR or QUAN]
    STT --> LLM[Ornith]
    LLM --> TTS[Kokoro]
    TTS -->|FFmpeg 8 kHz slin| AVA
    AVA -->|Private event ingestion| App[Go and SQLite]
    Asterisk -->|Finalized MixMonitor WAV| App
```

## Configuration and startup

Keep the existing ignored `.env` and its GPUStack token. The shared deployment's development URL is `http://192.168.1.137`. Set it in `STT_BASE_URL`; omitted LLM and TTS bases inherit that URL. If explicitly selecting the team's HTTPS LLM endpoint, put only the base URL in `LLM_BASE_URL`. The app will send the existing bearer token to the configured endpoint. Confirm its authorization there before switching.

| Role | Setting | Default |
| --- | --- | --- |
| STT | `AVA_STT_MODEL`, `AVA_STT_LANGUAGE`, `STT_TRANSCRIBE_PATH` | Existing default model or `viegem-asr`, `auto`, `/v1/audio/transcriptions` |
| LLM | `LLM_BASE_URL`, `LLM_CHAT_PATH`, `LLM_MODEL_NAME` | STT base, `/v1/chat/completions`, `ornith-1.5-35b-a3b` |
| TTS | `TTS_BASE_URL`, `TTS_SPEECH_PATH`, `TTS_MODEL_NAME`, `TTS_RESPONSE_FORMAT` | STT base, `/v1/audio/speech`, `kokoro-vietnamese`, `wav` |
| Turn detection | `AVA_VAD_END_MS`, `AVA_VAD_MIN_MS`, `AVA_MAX_UTTERANCE_MS` | 650 ms, 200 ms voiced audio, 12 seconds |
| Requests | `AVA_REQUEST_TIMEOUT_SECONDS` | 20 seconds per inference request |
| Conversation | `AVA_GREETING`, `AVA_SYSTEM_PROMPT` | Vietnamese greeting and knowledge-limited prompt in the AVA YAML |

From Windows CMD:

```cmd
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava config --quiet
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava up -d --build --wait
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava ps
curl.exe --fail http://127.0.0.1:18080/api/agent/status
start "" http://127.0.0.1:18080/
```

Use the existing [SIP softphone configuration](../README.md#register-and-call). Dial **7000**, wait for the greeting, speak a short Vietnamese sentence, and pause for a reply. Allow playback to finish before speaking again. The agent tracks relevant recent turns during the call and releases its active context on hangup. The Asterisk dialplan caps agent calls at 10 minutes.

`ps` reports the process. The Docker health check uses AVA's `/live`. The dashboard checks ARI, the AudioSocket listener, and AVA's `/ready` independently. Component readiness verifies local configuration. A successful SIP turn is the evidence that live inference and playback work.

## Media, provider contracts and context

The derived AVA image keeps the original v7.6.3 digest and registers three supported modular component types. Its build checks each hook against the pinned source. AVA owns ARI, the bridge, the AudioSocket connection, the dialog, and paced playback. The custom adapters provide file-based turn STT, bounded-context chat, Kokoro conversion, and diagnostic events.

- The AudioSocket wire uses 8 kHz mono signed-linear PCM. AVA resamples inbound audio to 16 kHz before WebRTC VAD. The STT adapter wraps the complete accepted buffer as a 16 kHz mono PCM16 WAV. It submits multipart `model`, `file`, and configured `language`.
- The LLM adapter uses the configured **base plus complete path**, sends a system prompt and at most 12 prior user/assistant messages, and accepts only the final `choices[0].message.content`. It rejects tool calls and marked reasoning blocks. There are no tool integrations, fallback endpoints, or extra model reasoning parameters.
- Kokoro receives `model`, `response_format`, and `input`. Both WAV and MP3 were verified without a voice parameter. WAV is the default because it exposes encoding and sample rate in the response. FFmpeg decodes either format to 8 kHz mono PCM16 for AVA's paced AudioSocket playback. Raw PCM inference returned bytes in testing. The integration uses WAV or MP3 to keep the decoding contract explicit.
- The prototype is half-duplex. AVA gates media during playback and the adapter holds a short echo guard at the end. Overlong continuous utterances are rejected rather than sent as a partial question. When speech ends, Kokoro can ask the caller to repeat in shorter parts. The Asterisk recording retains the media.
- Provider timeout or rejection is recorded against its stage. The live adapters send each request once. A failed turn can be followed by another utterance while the caller remains connected.

AI calls use MixMonitor on the customer channel without the bridge-only flag. This records customer media and the assistant audio sent to that channel. The hangup handler closes and marks the WAV. The Asterisk channel ID joins AVA events to one call-history row and one automatic post-call job. Live messages and post-call transcripts are stored separately.

The service runs on a private Compose network, with the dashboard and SIP ports bound to the local lab interfaces. VieGem-ASR is designated for non-commercial research under CC BY-NC-SA 4.0. Review the other deployments' applicable terms before use beyond this lab. [VieGem-ASR model card](https://huggingface.co/5CD-AI/VieGem-ASR).
