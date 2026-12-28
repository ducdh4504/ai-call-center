# AI Voice Agent

With AAU mode enabled, extension 7000 uses the [v0.4.0 consultation flow](MCP_ARCHITECTURE.md). The general-purpose flow described below applies when AAU mode is disabled.

The [Demo Lab](DEMO_LAB.md) uses private SIP identity 9101 to exercise extension 7000 through Asterisk, AudioSocket, AVA VAD and GPUStack. The Go runner sends synthetic caller speech in PCMU over RTP. AVA receives 8 kHz mono signed-linear AudioSocket samples, sends 16 kHz PCM WAV to STT, and converts GPUStack TTS output to 8 kHz signed-linear playback.

Extension **7000** runs a Vietnamese voice agent when the optional AVA profile is active. Human extensions 1001–1008 can reach it or call each other. Each conversation belongs to one SIP call.

```mermaid
flowchart LR
    Phone[Human extensions 1001–1008] <-->|SIP and RTP| Asterisk
    Asterisk <-->|ARI and AudioSocket| AVA[AVA Core 7.6.3]
    AVA --> VAD[WebRTC VAD and utterance buffer]
    VAD --> STT[VieGem-ASR or QUAN]
    STT --> LLM[Ornith]
    LLM --> TTS[GPUStack TTS]
    TTS -->|FFmpeg 8 kHz slin| AVA
    AVA -->|Private event ingestion| App[Go and SQLite]
    Asterisk -->|Finalized MixMonitor WAV| App
```

## Configuration and startup

Keep the existing private deployment configuration and GPUStack token. The development TTS base is `http://192.168.1.137`. A blank `LLM_BASE_URL` inherits `STT_BASE_URL`. Put only the base URL in `LLM_BASE_URL` and `TTS_BASE_URL`. The app sends its existing bearer token to the configured endpoint.

| Role | Setting | Default |
| --- | --- | --- |
| STT | `AVA_STT_MODEL`, `AVA_STT_LANGUAGE`, `STT_TRANSCRIBE_PATH` | Existing default model or `viegem-asr`, `auto`, `/v1/audio/transcriptions` |
| LLM | `LLM_BASE_URL`, `LLM_CHAT_PATH`, `LLM_MODEL_NAME` | STT base, `/v1/chat/completions`, `ornith-1.5-35b-a3b` |
| TTS | `TTS_BASE_URL`, `TTS_SPEECH_PATH`, `TTS_MODEL_NAME`, `TTS_RESPONSE_FORMAT` | `http://192.168.1.137`, `/v1/audio/speech`, `vienue-v3-turbo-enhanced`, `wav` |
| Voice profiles | `TTS_VOICE`, `DEMO_CALLER_VOICE` | `Mai Anh` and `Minh Quân` |
| Consultant speech rate | `TTS_SPEECH_RATE` | `1.10`, with a configurable range of 0.5–2.0 |
| Turn detection | `AVA_VAD_END_MS`, `AVA_VAD_MIN_MS`, `AVA_MAX_UTTERANCE_MS` | 500 ms, 200 ms voiced audio, 12 seconds |
| Barge-in | `BARGE_IN_ENABLED`, `BARGE_IN_MIN_SPEECH_MS`, `BARGE_IN_MIN_RMS` | Compose defaults to `false`. The development `.env.example` enables it with 240 ms of consecutive speech and minimum PCM16 frame RMS 450. |
| Requests | `AVA_REQUEST_TIMEOUT_SECONDS` | 20 seconds per inference request |
| AAU voice inference | `AVA_LLM_NON_THINKING` | The development example enables this for the verified Ornith deployment. Unset or set `false` to use the provider default. |
| Conversation | `AVA_GREETING`, `AVA_SYSTEM_PROMPT` | Vietnamese greeting and knowledge-limited prompt in the AVA YAML |

From Windows CMD:

```cmd
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava config --quiet
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava up -d --build --wait
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava ps
curl.exe --fail http://127.0.0.1:18080/api/agent/status
start "" http://127.0.0.1:18080/
```

Use the existing [SIP softphone configuration](../README.md#register-and-call). Dial **7000** and ask a question. With Barge-in enabled, speak a correction while the agent is answering. With it disabled, wait for playback to finish before speaking again. The agent tracks recent turns and releases its active context on hangup. The Asterisk dialplan caps agent calls at 10 minutes.

`ps` reports the process. The Docker health check uses AVA's `/live`. The dashboard checks ARI, the AudioSocket listener, and AVA's `/ready` independently. Component readiness verifies local configuration. A successful SIP turn is the evidence that live inference and playback work.

## Voice profiles

Open **Settings → Voice Profile**. Choose independent consultant and customer voices, preview each selection, then save. The Backend generates a WAV preview and sends only audio to the browser. The profile pair is saved in SQLite on the existing `app-data` named volume. AVA fetches the consultant profile via the private authenticated Backend endpoint when it opens a call. The Demo Lab runner captures its customer voice when the run begins. Human extensions talking to each other use their microphone audio.

Saved profiles take precedence over `TTS_VOICE` and `DEMO_CALLER_VOICE`. The built-in defaults are **Mai Anh** (Northern, female, news) and **Minh Quân** (Northern, male, natural). **Restore defaults** removes the saved pair and applies the current environment or built-in defaults to the next call. Active calls keep their captured profiles.

The current GPUStack speech model applies the native `speed` field. The consultant role uses `TTS_SPEECH_RATE` for greetings, answers, fallbacks and previews. The simulated customer uses the provider's default speed. AVA measures the converted 8 kHz mono PCM16 audio before it starts playback.

With `AVA_LLM_NON_THINKING=true`, AAU tool selection and response generation send `chat_template_kwargs.enable_thinking=false`. The deployed Ornith endpoint returned a native tool call with valid JSON arguments and a separate final-text response without a reasoning field. Diagnostics show the requested mode and whether reasoning text was returned. API timing excludes SIP, STT, MCP and TTS.

The provider currently accepts Mai Anh and rejects Minh Quân with HTTP 400 `invalid_voice`. The dashboard groups owner presets missing from the provider's advertised list separately. Demo preparation reports the provider error if a preset is rejected. The requested voice remains selected until you choose a supported preset or the provider adds the requested one.

## Media, provider contracts and context

The derived AVA image keeps the original v7.6.3 digest and registers three supported modular component types. Its build checks each hook against the pinned source. AVA owns ARI, the bridge, the AudioSocket connection, and paced playback. The custom adapters provide file-based turn STT, bounded-context chat, GPUStack TTS conversion, and diagnostic events.

- The AudioSocket wire uses 8 kHz mono signed-linear PCM. AVA resamples inbound audio to 16 kHz before WebRTC VAD. The STT adapter wraps the complete accepted buffer as a 16 kHz mono PCM16 WAV. It submits multipart `model`, `file`, and configured `language`.
- The LLM adapter uses the configured **base plus complete path**, sends a system prompt and at most 12 prior user or assistant messages, and filters marked reasoning blocks. AAU mode resolves approved lookups through the existing MCP gateway and retains its grounding and safe fallback rules.
- GPUStack receives `model`, `voice`, `response_format`, and `input`. FFmpeg converts consultant audio to 8 kHz mono PCM16 for AVA's paced AudioSocket playback. The Demo Lab runner converts customer audio to 8 kHz PCMU.
- With Barge-in enabled, AVA feeds the normalized caller frames to WebRTC VAD during playback. The dialog confirms sustained speech, rejects frames correlated with recent AudioSocket output, retains bounded pre-roll, and cancels the previous response. AVA clears its output buffers without ending the call. The continuation uses the new utterance. Only completed playback adds assistant text to the live history in this mode. An interrupted turn records the interruption and transmitted sample count without estimating the spoken words.
- With Barge-in disabled, AVA gates media during playback and keeps its short echo guard. Both modes reject overlong utterances and can ask the caller to repeat in shorter parts.
- Provider timeout or rejection is recorded against its stage. The live adapters send each request once. A failed turn can be followed by another utterance while the caller remains connected.

AI calls use MixMonitor on the customer channel without the bridge-only flag. This records customer media and the assistant audio sent to that channel. The hangup handler closes and marks the WAV. The Asterisk channel ID joins AVA events to one call-history row and one automatic post-call job. Live messages and post-call transcripts are stored separately.

The service runs on a private Compose network, with the dashboard and SIP ports bound to the local lab interfaces. VieGem-ASR is designated for non-commercial research under CC BY-NC-SA 4.0. Review the other deployments' applicable terms before use beyond this lab. [VieGem-ASR model card](https://huggingface.co/5CD-AI/VieGem-ASR).
