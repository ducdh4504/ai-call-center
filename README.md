# AI Call Center v0.4.2

A standalone local prototype for eight human SIP extensions, call recording, and post-call transcription through GPUStack. The Go service uses SQLite and FFmpeg, and the Svelte dashboard shows segment progress, retries, timestamps, versions, and exports. The optional AVA profile adds a Vietnamese voice agent at extension 7000, with live conversation history and per-turn audio diagnostics.

Use **Overview** for service and model status, **Call History** for filters and recordings, **Audio Studio** for uploads, **AI Voice Agent** for conversation history and interruption status, **Demo Lab** for synthetic SIP/RTP calls, **Diagnostics** for measured turn timings and paginated events, and **Settings** for voice profiles and provider checks.

```cmd
set "DEMO_ENABLED=1"
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava up -d --build --wait
start "" "http://127.0.0.1:18080/#demo"
```

The lab uses isolated SIP identities 9101 and 9102 and allows one active run. See the [Demo Lab guide](docs/DEMO_LAB.md), [performance benchmark](docs/PERFORMANCE_BENCHMARK.md) and [acceptance results](docs/V031_ACCEPTANCE.md).

Optional AAU consultation mode uses the approved read-only knowledge catalog through the Go MCP gateway. See [configuration and Windows CMD commands](docs/MCP_CONFIGURATION.md), [architecture](docs/MCP_ARCHITECTURE.md), and [v0.4.0 acceptance](docs/MCP_V040_ACCEPTANCE.md).

See the [Voice Agent guide](docs/AI_VOICE_AGENT.md) for voice preview, configuration precedence, interruption behavior, and the current GPUStack preset limitation.

```mermaid
flowchart LR
    P[Human extensions 1001–1008] <-->|SIP / RTP| A[Asterisk 22]
    A -->|MixMonitor WAV + ready marker| R[(Recording volume)]
    R -->|Read-only| G[Go app and job workers]
    U[Svelte dashboard] <-->|HTTP and audio upload| G
    G -->|FFmpeg| N[(Original uploads and normalized WAVs)]
    G <-->|Job state and transcripts| D[(SQLite)]
    G <-->|Multipart WAV and JSON result| S[Existing GPUStack / VieGem-ASR]
    A <-.->|Optional ARI and AudioSocket| V[AVA Core]
```

## Repository

```text
cmd/server/             Go entry point and graceful shutdown
cmd/stt-benchmark/      Controlled benchmark for approved WAV fixtures
internal/
  api/                  Dashboard API, uploads, audio and static assets
  audio/                FFmpeg normalization and WAV validation
  config/               Environment configuration
  demo/                 Local SIP/RTP runner and provider verification
  recording/            Marker discovery and background processing
  storage/              SQLite records and job lifecycle
  stt/                  GPUStack HTTP provider
  telephony/            Asterisk and AVA status probes
web/                    Svelte, TypeScript, Vite and npm lockfile
infrastructure/
  asterisk/             Pinned build, PJSIP, RTP, ARI and dialplan
  ava/                  Pinned engine configuration and upstream license
scripts/setup.ps1       Generates local SIP and ARI credentials
docs/                   Acceptance evidence and remaining checks
data/                   Ignored native development data
Dockerfile              Builds frontend, Go binary and FFmpeg runtime
docker-compose.yml      Asterisk, dashboard and persistent volumes
docker-compose.ava.yml  Optional AVA override
.env.example            Configuration template
```

## Start on Windows

Use Windows 11 with Docker Desktop running Linux containers via WSL 2, Git, and Windows PowerShell. Start a **CMD** session in the repository root. Native Go and Node are optional when using Docker.

```cmd
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\setup.ps1
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
curl.exe --fail http://127.0.0.1:18080/api/health
start "" http://127.0.0.1:18080/
```

The first build downloads base images and dependencies and compiles Asterisk with two build jobs. On a fresh setup, the setup script generates independent SIP and ARI passwords in the ignored `.env`. On upgrades, it fills missing passwords for 1003–1008 and preserves existing secrets and LAN settings. Read credentials privately from the local file. Use `docker compose config --quiet` for validation because full Compose output contains credentials.

The dashboard binds to Windows loopback port 18080. The default SIP and RTP bindings are loopback UDP 15060 and 18000–18019. Existing LAN deployments retain the explicitly configured host address. ARI has no host port. For conflicts, set `APP_PORT`, `SIP_PORT`, and an even-start/odd-end RTP range in `.env`. For Compose subnet conflicts, choose a free `LAB_SUBNET` and an `ASTERISK_IP` within it. Set a unique `COMPOSE_PROJECT_NAME` for a separate instance. Stop the current project before changing its project name or network subnet.

```cmd
docker compose logs --tail 60 asterisk app
docker compose stop
```

`docker compose down` removes the project containers and network while keeping their named volumes. Keep volumes when retaining calls and transcripts.

## Register and call

Use two running clients, such as MicroSIP and another softphone, or two independent softphone instances with separate local SIP and media ports. In MicroSIP select **Add Account**, then enter the following for each account.

| Field | Value |
| --- | --- |
| SIP server and domain | Configured Windows host address and `SIP_PORT` |
| Username and login | Assigned extension `1001`–`1008` |
| Password | Matching local `SIP_<extension>_PASSWORD` |
| Transport | UDP |
| Proxy, STUN and ICE | Leave unset or disabled |
| Audio codec | PCMU or PCMA |

Use headphones or mute loudspeakers to avoid feedback on a shared Windows machine. Verify registration with `docker compose exec -T asterisk asterisk -rx "pjsip show contacts"`. Dial another assigned extension, answer, and speak on both sides for roughly 15–25 seconds. Hang up, then open the new row in the dashboard and play the original. Repeat in the opposite direction. Human accounts can also dial **7000** with the AVA profile active. **9101** and **9102** are private Demo Lab endpoints. [LAN deployment and member test steps](docs/MEMBER_DEMO_GUIDE.md)

Asterisk anchors media with `direct_media=no`. It publishes the configured Windows address in SIP/SDP and uses symmetric RTP and contact rewriting for Docker Desktop’s port forwarding. If local testing is explicitly approved from a second LAN device, set both `SIP_BIND_IP` and `SIP_ADVERTISE_IP` to the Windows host’s specific LAN IPv4 address, recreate Asterisk with `docker compose up -d --force-recreate asterisk`, and use that address with the configured SIP port on both phones. Use existing authorized firewall rules. Leave the dashboard on Windows loopback.

## Configure GPUStack

Update the ignored `.env` with the values from the known-working curl command. Enter the API key without the `Bearer ` prefix. Use HTTPS when the deployment offers it. The base URL can include a reverse-proxy prefix. Put the transcription path in its own setting, for example `/v1/audio/transcriptions`. Avoid duplicating path segments.

| Setting | Value |
| --- | --- |
| `STT_PROVIDER` | `gpustack` |
| `STT_BASE_URL` | Existing GPUStack HTTP(S) URL, reachable from the app container |
| `STT_TRANSCRIBE_PATH` | Exact path from the successful request |
| `STT_MODEL_NAME` | Default GPUStack model sent as `model` for SIP calls and uploads without a selection |
| `STT_ALLOWED_MODELS` | Comma-separated allowlist. The implicit list includes `viegem-asr`, `quan-transcribe-1.0`, and the existing default if set |
| `STT_LANGUAGE` | `auto` by default. Set an empty value to omit the multipart language field |
| `STT_API_KEY` | Existing GPUStack bearer token |
| `STT_TIMEOUT_SECONDS` | `120` by default |
| `STT_MAX_RECORDING_SECONDS` | Maximum total decoded duration. Defaults to `1800` seconds when neither recording limit is set |
| `STT_MAX_AUDIO_SECONDS` | Legacy total recording limit. Used only when the new recording limit is absent or empty |
| `STT_CHUNK_SECONDS` | Maximum duration per request. Defaults to `25` seconds. Accepted range is 1–30 seconds |
| `STT_WORKERS` | `1` by default |
| `UPLOAD_MAX_MIB` | `20` by default |

```cmd
docker compose up -d --no-deps --build --wait app
curl.exe --fail http://127.0.0.1:18080/api/system/status
```

`CONFIGURED` means the GPUStack connection settings are present. An actual upload verifies the endpoint, credentials, model, and response. In Recording Details, retry a job or a failed segment with its original model. To use another model or intentionally rerun all audio, select **Start new transcription**. The dashboard keeps each result as a separate version.

Each request sends bearer authentication and multipart fields `model`, `language` (default `auto`), and `file` (`audio/wav`). The expected response is a 2xx JSON object with a string field `text`. Optional provider segment offsets are validated against the submitted chunk and stored separately as `model_timestamps`. An empty returned string is preserved. The adapter bounds responses, rejects redirects, and records sanitized errors. [GPUStack transcription API](https://docs.gpustack.ai/latest/using-models/using-audio-models/).

FFmpeg normalizes audio to WAV signed 16-bit PCM at 16 kHz mono. The app looks for a quiet cut in the final 1.5 seconds before each chunk limit, falls back to cutting at the exact limit, and preserves every normalized sample. Chunk timestamps are boundaries in the audio. Exact positions are available as 16 kHz sample offsets alongside millisecond values. VieGem-ASR documents audio up to 30 seconds per inference. Its model card specifies non-commercial research use under **CC BY-NC-SA 4.0**. [VieGem-ASR model card](https://huggingface.co/5CD-AI/VieGem-ASR).

Uploads are accepted into the queue after format and size validation. The worker checks the total decoded duration and fails over-limit jobs with an explicit error while preserving the original. Leave existing `.env` settings in place during upgrades. For example, `STT_MAX_AUDIO_SECONDS=300` still yields a five-minute recording limit unless `STT_MAX_RECORDING_SECONDS` is set.

## Test an independent upload

Upload a short speech sample through **Audio upload test**, or use CMD. Supported extensions are WAV, MP3, FLAC, and Ogg with audio.

```cmd
curl.exe --fail -F "file=@C:\path\to\sample.wav" -F "model=viegem-asr" http://127.0.0.1:18080/api/transcriptions/upload
set CALL_ID=PASTE_ID_FROM_JSON
set JOB_ID=PASTE_JOB_ID_FROM_JSON
curl.exe --fail http://127.0.0.1:18080/api/calls/%CALL_ID%
curl.exe --fail http://127.0.0.1:18080/api/calls/%CALL_ID%/transcript
curl.exe --fail -o original.wav "http://127.0.0.1:18080/api/calls/%CALL_ID%/audio?download=1"
curl.exe --fail -X POST http://127.0.0.1:18080/api/calls/%CALL_ID%/transcribe
curl.exe --fail -o transcript.txt http://127.0.0.1:18080/api/calls/%CALL_ID%/jobs/%JOB_ID%/export/txt
curl.exe --fail -o transcript.json http://127.0.0.1:18080/api/calls/%CALL_ID%/jobs/%JOB_ID%/export/json
```

### Transcription API

| Endpoint | Contract |
| --- | --- |
| `GET /api/transcriptions/settings` | Available models, default model, and effective upload, recording, and chunk limits |
| `POST /api/transcriptions/upload` | Multipart `file` and optional `model`, in either order. Returns HTTP 202 with the recording `id` and `job_id` |
| `GET /api/calls/{id}/transcript` | Latest result. Preserves the existing route with additional job and segment fields |
| `GET /api/calls/{id}/jobs` | Result versions, newest first |
| `POST /api/calls/{id}/jobs` | Explicit full transcription with JSON `{"model":"quan-transcribe-1.0"}`. An optional `Idempotency-Key` reuses the same request. Returns HTTP 202 |
| `GET /api/calls/{id}/jobs/{job}` | One version with status, text, duration, model, ordered segments, and persisted progress counts and percentage |
| `POST /api/calls/{id}/jobs/{job}/retry` | Queue failed segments in the version. Returns HTTP 202 |
| `POST /api/calls/{id}/jobs/{job}/segments/{index}/retry` | Queue one failed segment by its zero-based index. Returns HTTP 202 |
| `POST /api/calls/{id}/transcribe` | Compatibility route for retrying the latest failed or unconfigured transcription |
| `GET /api/calls/{id}/jobs/{job}/export/{format}` | Download `txt` or `json` in segment order. Incomplete results are explicitly marked |

An unlisted model returns HTTP 400. An active job or a retry with nothing eligible returns HTTP 409. The original call history and audio endpoints remain available. Jobs use `PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`, and `NOT_CONFIGURED`. Each segment uses the first four states. Progress is completed segments divided by the required total. If preparation is still running the total is zero. A partial result includes only completed segment text in index order and sets `incomplete: true`.

Timeouts, transient network failures, HTTP 429, and selected 5xx responses receive up to two automatic retries per segment with backoff. The worker honors Retry-After up to ten seconds. Authentication failures and exhausted rate limits defer remaining requests for the job until manual retry. A saved completed segment is skipped during retry and recovery.

### Database upgrade

The app applies SQLite schema version 2 in a transaction on startup. It adds `transcription_jobs` and `transcription_segments` with uniqueness constraints for segment order, request deduplication, and one active job per recording. Existing completed and other terminal v0.1 results become historical versions. Their model and segment timestamps are unavailable when the v0.1 database did not store them. The original `calls` table continues to expose the latest job state and duration. Startup requeues interrupted work, keeping results that were already saved.

## Recording storage and privacy

Asterisk starts MixMonitor on the answered leg with bridge-only capture. A hangup handler runs StopMixMonitor before atomically publishing the corresponding `.ready` sidecar. The generated ID uses Asterisk’s unique channel ID with a per-start instance prefix. The dialplan passes fixed, authenticated extension identifiers. The app scans the read-only recording volume, deduplicates by call ID in SQLite, and claims transcription jobs atomically. On app restart it requeues interrupted jobs. An interrupted GPUStack request may be submitted again after restart. Keep one app replica per state volume.

The Asterisk volume holds mixed originals and sidecars. The app volume holds uploaded originals, normalized WAVs and chunk WAVs per job, and SQLite metadata and transcripts. Keep access to Docker, `.env`, and exported data restricted. Record and upload test speech with the participants’ consent and send it only to the approved GPUStack deployment. Retention is manual. Remove the original, marker, per-job audio files, and corresponding database data together during maintenance. Removing a database row while keeping its marker causes rediscovery. Keep database files, recordings, transcripts, model files, private keys, and credentials out of Git.

## Troubleshooting and limitations

| Symptom | Check |
| --- | --- |
| Registration fails | Check UDP transport, SIP port, the matching username and password, and `pjsip show contacts`. Use separate client-side SIP ports for two clients on one machine. |
| One-way or silent calls | Verify the Windows address advertised in SDP, the published UDP RTP range, client codecs, and approved firewall policy. Use `docker compose exec -T asterisk asterisk -rx "pjsip show transport transport-udp"`. |
| No recording row after hangup | Confirm the peer answered, audio crossed the bridge, and `docker compose exec -T asterisk ls -l /recordings` shows both the WAV and its matching marker. Unanswered calls and empty media are skipped. A crash can leave WAV files without completion markers. |
| GPUStack times out or returns an error | Confirm the container can route to the endpoint and its certificate is trusted. A host-side service on Windows would be reached through `host.docker.internal` from the container. Inspect the recorded error and compare deployment name and path with the successful curl command. |
| App reports unsupported duration | Compare the decoded duration to the dashboard recording limit. Use a shorter sample or update the total recording limit and start a new job. |
| AVA is healthy and conversation is not ready | Check liveness, ARI, AudioSocket, and the STT, LLM and TTS configuration in the AI Voice Agent panel. A live call validates the providers. |

The dashboard is local and has no user authentication. SIP and RTP use plain UDP and are intended for controlled test traffic. Meeting recording privacy, production security, and high-concurrency operation would require a separate qualification. The app supports one instance with bounded workers. The scope is two internal extensions and post-call transcription.

## Vietnamese voice agent

Activate the optional profile from Windows CMD, then dial **7000** from either registered extension.

```cmd
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava up -d --build --wait
curl.exe --fail http://127.0.0.1:18080/api/agent/status
```

The voice pipeline uses AVA's AudioSocket bridge, WebRTC speech boundaries, conversational STT, Ornith and GPUStack TTS. SQLite stores agent calls, turns, diagnostic events, and voice profiles. The AI call shares its recording ID with Call History. Live conversation messages have their own view beside the post-call transcript. See [voice agent configuration](docs/AI_VOICE_AGENT.md), [diagnostic events and API](docs/AUDIO_PIPELINE_DIAGNOSTICS.md), and the [member demo guide](docs/MEMBER_DEMO_GUIDE.md).

The Asterisk image uses the bundled PJProject and includes both upstream licenses under `/usr/share/doc`. Its build validates the checksum of the official release. [Asterisk 22.12.0](https://github.com/asterisk/asterisk/releases/tag/22.12.0).

See the [v0.3 acceptance report](docs/V03_ACCEPTANCE.md), the [v0.2 acceptance report](docs/V02_ACCEPTANCE.md), and the [v0.1 acceptance matrix](docs/PROTOTYPE_ACCEPTANCE.md).
