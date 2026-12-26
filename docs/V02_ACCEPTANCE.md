# v0.2 acceptance

Validated on `feature/audio-stt-enhancement` from baseline `e465096` on December 26, 2026. Docker Desktop ran the app on the project's existing SQLite and recording volumes. The existing local configuration supplied a five-minute recording cap through `STT_MAX_AUDIO_SECONDS=300`. Individual GPUStack requests were capped at 25 seconds.

| ID | Result | Evidence |
| --- | --- | --- |
| V02-01 | PASS | Existing history, audio playback, legacy transcript access, health, and authenticated SIP/RTP worked on the upgraded app. Go tests and the Svelte build passed. |
| V02-02 | PASS | A 35.58-second generated speech WAV uploaded and completed through VieGem-ASR in two segments. |
| V02-03 | PASS | The 300-second PCM fixture split into 12 ordered WAVs of 25 seconds. The rejoined PCM digest matched the source exactly. |
| V02-04 | PASS | Segment states, attempts, WAV references, time boundaries, and text were persisted independently. The Linux integration test observed a mix of completed and failed segments in one job. |
| V02-05 | PASS | The SQLite test completed segments out of order and verified ordered aggregation. The real two-segment upload result and both exports matched the stored order. |
| V02-06 | PASS | The Linux HTTP test double returned a transient 503 and a permanent 422 for one chunk. Its manual retry sent only that chunk, kept the original model, and preserved both successful chunks and their attempt counts. |
| V02-07 | PASS | Automated assertions checked processing, failed, partial, and completed counts against stored rows. The browser displayed 2/2 and 100% for the real SIP result. |
| V02-08 | PASS | Both models were offered in the dashboard and returned real GPUStack results in separate jobs. The API rejected an unlisted model, and switching models preserved the first result. |
| V02-09 | PASS | Contiguous sample boundaries, a fractional tail, and quiet-cut behavior passed automated tests. Selecting the second segment of the real SIP call moved the original WAV player to 25.00 seconds. |
| V02-10 | PASS | TXT and JSON exports matched real GPUStack segment text and order. Tests also verified incomplete-result labels and omission of internal file references. |
| V02-11 | PASS | All eight existing call records remained available. The prior completed transcript hash matched before migration, after migration, and after an app restart. The real v0.2 SIP JSON export also matched before and after restart. |
| V02-12 | PASS | Real GPUStack requests completed for a 9.51-second VieGem-ASR upload, a 35.58-second VieGem-ASR upload, and a separate QUAN job on the 9.51-second upload. |
| V02-13 | PASS | Test clients registered as 1001 and 1002. A real 35-second SIP call exchanged generated speech both ways. The 34.92-second finalized WAV was transcribed in two VieGem-ASR segments, shown in Svelte, and exported as JSON. |
| V02-14 | PASS | Core and optional AVA Compose configurations validated. Asterisk stayed healthy with the same container ID and start time. The optional AVA service was left disabled during runtime validation. |

## Commands and coverage

```cmd
git status --short --branch
go test ./...
go vet ./...
go build -o bin\call-center.exe ./cmd/server
npm --prefix web run build
docker compose config --quiet
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava config --quiet
docker compose up -d --no-deps --build --wait app
docker compose restart app
docker compose up -d --no-deps --wait app
docker compose ps
```

The FFmpeg-specific Go tests were cross-compiled for Linux and run in the existing app container, where FFmpeg is installed. Audio tests cover 12, 25, 33, 50, and 300 seconds, including an exact boundary and the final remainder. The mock HTTP responses were confined to the Go tests. Runtime uploads and the SIP fixture used the configured GPUStack deployment and generated, non-sensitive speech.

The dashboard and playback were checked in a browser. Export bodies were checked through the same HTTP routes used by the dashboard. Speech recognition quality on human Vietnamese samples was outside this smoke test. To check it manually, upload or record an approved speech sample, compare the ordered result and timestamps against the original, and check the exported files. [GPUStack setup and manual upload commands](../README.md#configure-gpustack).

## Changed files

- Application and deployment: `cmd/server/main.go`, `docker-compose.yml`, and `.env.example`.
- Configuration and audio: `internal/config/config.go`, `internal/config/config_test.go`, `internal/audio/audio.go`, `internal/audio/chunks.go`, and `internal/audio/chunks_test.go`.
- Pipeline and provider: `internal/recording/worker.go`, `internal/recording/pipeline_test.go`, `internal/stt/gpustack.go`, and `internal/stt/gpustack_test.go`.
- Database: `internal/storage/storage.go`, `internal/storage/migration.go`, `internal/storage/jobs.go`, `internal/storage/results.go`, and `internal/storage/storage_test.go`.
- API and dashboard: `internal/api/api.go`, `internal/api/jobs.go`, `internal/api/export.go`, `internal/api/jobs_test.go`, `web/src/App.svelte`, `web/src/app.css`, `web/package.json`, and `web/package-lock.json`.
- Documentation: `README.md` and `docs/V02_ACCEPTANCE.md`.
