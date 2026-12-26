# AI Call Center v0.1

A standalone local prototype for two SIP extensions, call recording, and post-call transcription through an existing GPUStack deployment of VieGem-ASR. The Go service uses SQLite, runs FFmpeg jobs, and serves the Svelte dashboard. The core starts with Asterisk and the app. AVA Core has a separate Compose override.

```mermaid
flowchart LR
    P[Extension 1001] <-->|SIP / RTP| A[Asterisk 22]
    Q[Extension 1002] <-->|SIP / RTP| A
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
internal/
  api/                  Dashboard API, uploads, audio and static assets
  audio/                FFmpeg normalization and WAV validation
  config/               Environment configuration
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

The first build downloads base images and dependencies and compiles Asterisk with two build jobs. The setup script generates four independent random passwords in the ignored `.env` and preserves an existing file. Open `.env` locally for the two SIP passwords. Use `docker compose config --quiet` for validation because full Compose output contains credentials.

The dashboard binds to Windows loopback port 18080. SIP uses UDP 15060 and RTP uses UDP 18000–18019, also bound to Windows loopback. ARI has no host port. For conflicts, set `APP_PORT`, `SIP_PORT`, and an even-start/odd-end RTP range in `.env`. For Compose subnet conflicts, choose a free `LAB_SUBNET` and an `ASTERISK_IP` within it. Set a unique `COMPOSE_PROJECT_NAME` for a separate instance. Stop the current project before changing its project name or network subnet.

```cmd
docker compose logs --tail 60 asterisk app
docker compose stop
```

`docker compose down` removes the project containers and network while keeping their named volumes. Keep volumes when retaining calls and transcripts.

## Register and call

Use two running clients, such as MicroSIP and another softphone, or two independent softphone instances with separate local SIP and media ports. In MicroSIP select **Add Account**, then enter the following for each account.

| Field | Extension 1001 | Extension 1002 |
| --- | --- | --- |
| SIP server and domain | `127.0.0.1:15060` | `127.0.0.1:15060` |
| Username and login | `1001` | `1002` |
| Password | `SIP_1001_PASSWORD` | `SIP_1002_PASSWORD` |
| Transport | UDP | UDP |
| Proxy, STUN and ICE | Leave unset or disabled | Leave unset or disabled |
| Audio codec | PCMU or PCMA | PCMU or PCMA |

Use headphones or mute loudspeakers to avoid feedback on a shared Windows machine. Verify registration with `docker compose exec -T asterisk asterisk -rx "pjsip show contacts"`. Dial **1002** from **1001**, answer, and speak on both sides for roughly 15–25 seconds. Hang up, then open the new row in the dashboard and play the original. Repeat in the opposite direction. The application polls for finalized calls every two seconds.

Asterisk anchors media with `direct_media=no`. It publishes the configured Windows address in SIP/SDP and uses symmetric RTP and contact rewriting for Docker Desktop’s port forwarding. If local testing is explicitly approved from a second LAN device, set both `SIP_BIND_IP` and `SIP_ADVERTISE_IP` to the Windows host’s specific LAN IPv4 address, recreate Asterisk with `docker compose up -d --force-recreate asterisk`, and use that address with the configured SIP port on both phones. Use existing authorized firewall rules. Leave the dashboard on Windows loopback.

## Configure GPUStack

Update the ignored `.env` with the values from the known-working curl command. Enter the API key without the `Bearer ` prefix. Use HTTPS when the deployment offers it. The base URL can include a reverse-proxy prefix. Put the transcription path in its own setting, for example `/v1/audio/transcriptions`. Avoid duplicating path segments.

| Setting | Value |
| --- | --- |
| `STT_PROVIDER` | `gpustack` |
| `STT_BASE_URL` | Existing GPUStack HTTP(S) URL, reachable from the app container |
| `STT_TRANSCRIBE_PATH` | Exact path from the successful request |
| `STT_MODEL_NAME` | Exact GPUStack deployment name sent as `model` |
| `STT_API_KEY` | Existing GPUStack bearer token |
| `STT_TIMEOUT_SECONDS` | `120` by default |
| `STT_MAX_AUDIO_SECONDS` | `30` by default. Change only after verifying the deployed model contract |
| `STT_WORKERS` | `1` by default |
| `UPLOAD_MAX_MIB` | `20` by default |

```cmd
docker compose up -d --wait app
curl.exe --fail http://127.0.0.1:18080/api/system/status
```

`CONFIGURED` means the settings are present. An actual upload verifies the endpoint, credentials, model, and response. A previously normalized job in `NOT_CONFIGURED` stays available and can be submitted from Recording Details after configuration. Failed jobs retain the received error and can be retried.

The app sends HTTP `POST` with `Authorization: Bearer <token>`, `Accept: application/json`, and a multipart body containing text field `model` and binary field `file` with content type `audio/wav` and filename `audio.wav`. The response is expected to be a 2xx JSON object with a string field `text`. An empty returned string is preserved as an empty transcript. The adapter rejects redirects, bounds response size, persists HTTP status and sanitized error details, and applies the configured request timeout. The deployment must accept the minimal non-streaming request.

FFmpeg converts audio to WAV signed 16-bit PCM, 16 kHz, mono. The model card documents mono 16 kHz audio up to 30 seconds. Jobs above the configured duration fail explicitly and preserve the original. The model is licensed **CC BY-NC-SA 4.0** and the model card specifies non-commercial research use. Obtain appropriate rights before any commercial use. [GPUStack transcription API](https://docs.gpustack.ai/latest/using-models/using-audio-models/), [VieGem-ASR model card](https://huggingface.co/5CD-AI/VieGem-ASR).

## Test an independent upload

Upload a short speech sample through **Audio upload test**, or use CMD. Supported extensions are WAV, MP3, FLAC, and Ogg with audio.

```cmd
curl.exe --fail -F "file=@C:\path\to\sample.wav" http://127.0.0.1:18080/api/transcriptions/upload
set CALL_ID=PASTE_ID_FROM_JSON
curl.exe --fail http://127.0.0.1:18080/api/calls/%CALL_ID%
curl.exe --fail http://127.0.0.1:18080/api/calls/%CALL_ID%/transcript
curl.exe --fail -o original.wav "http://127.0.0.1:18080/api/calls/%CALL_ID%/audio?download=1"
curl.exe --fail -X POST http://127.0.0.1:18080/api/calls/%CALL_ID%/transcribe
```

The upload and eligible retries return HTTP 202. You can use `GET /api/calls?offset=50` for the next history page. Job states are `PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`, and `NOT_CONFIGURED`.

## Recording storage and privacy

Asterisk starts MixMonitor on the answered leg with bridge-only capture. A hangup handler runs StopMixMonitor before atomically publishing the corresponding `.ready` sidecar. The generated ID uses Asterisk’s unique channel ID with a per-start instance prefix. The dialplan passes fixed, authenticated extension identifiers. The app scans the read-only recording volume, deduplicates by call ID in SQLite, and claims transcription jobs atomically. On app restart it requeues interrupted jobs. An interrupted GPUStack request may be submitted again after restart. Keep one app replica per state volume.

The Asterisk volume holds the mixed originals and sidecars. The app volume holds uploaded originals, normalized WAVs, and SQLite metadata and transcripts. Keep access to Docker, `.env`, and any exported data restricted. Record and upload test speech with the participants’ consent and send it only to the approved GPUStack deployment. Retention is manual. Use a lab-specific retention window and remove the original, marker, normalized audio, and corresponding database row together during maintenance. Removing a database row while keeping its marker causes rediscovery. Keep database files, recordings, transcripts, model files, private keys, and credentials out of Git.

## Troubleshooting and limitations

| Symptom | Check |
| --- | --- |
| Registration fails | Check UDP transport, SIP port, the matching username and password, and `pjsip show contacts`. Use separate client-side SIP ports for two clients on one machine. |
| One-way or silent calls | Verify the Windows address advertised in SDP, the published UDP RTP range, client codecs, and approved firewall policy. Use `docker compose exec -T asterisk asterisk -rx "pjsip show transport transport-udp"`. |
| No recording row after hangup | Confirm the peer answered, audio crossed the bridge, and `docker compose exec -T asterisk ls -l /recordings` shows both the WAV and its matching marker. Unanswered calls and empty media are skipped. A crash can leave WAV files without completion markers. |
| GPUStack times out or returns an error | Confirm the container can route to the endpoint and its certificate is trusted. A host-side service on Windows would be reached through `host.docker.internal` from the container. Inspect the recorded error and compare deployment name and path with the successful curl command. |
| App reports unsupported duration | Record or upload a shorter sample. The prototype handles whole recordings within the verified model limit. |
| AVA is healthy and conversation is not ready | Check the optional engine's liveness, ARI, and AudioSocket status separately. The supplied AVA profile has no conversation pipeline. |

The dashboard is local and has no user authentication. SIP and RTP use plain UDP and are intended for controlled test traffic. Meeting recording privacy, production security, and high-concurrency operation would require a separate qualification. The app supports one instance with bounded workers. The scope is two internal extensions and post-call transcription.

## AVA and roadmap

See the [optional AVA deployment](infrastructure/ava/README.md) for the pinned image and health checks. Future milestones are GPUStack deployment qualification with human Vietnamese speech, model-limit-aware chunking if needed, a measured AVA utterance integration, and only then a separately configured real-time conversation pipeline.

The Asterisk image uses the bundled PJProject and includes both upstream licenses under `/usr/share/doc`. Its build validates the checksum of the [official Asterisk 22.12.0 release](https://github.com/asterisk/asterisk/releases/tag/22.12.0). See the upstream [NAT configuration](https://docs.asterisk.org/Configuration/Channel-Drivers/SIP/Configuring-res_pjsip/Configuring-res_pjsip-to-work-through-NAT/) and [MixMonitor finalization](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/Dialplan_Applications/StopMixMonitor/) documentation for the telephony behavior. Local validation is recorded in the [acceptance matrix](docs/PROTOTYPE_ACCEPTANCE.md).
