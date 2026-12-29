# AAU MCP configuration

Set the following in the existing ignored `.env`. Enter the owner-supplied AAU key privately and retain the existing SIP, ARI, GPUStack and LAN values.

```dotenv
AAU_MCP_ENABLED=true
AAU_MCP_URL=https://chatbotv2.hocvienaau.edu.vn/api/mcp
AAU_MCP_API_KEY=
OPS_LOCAL_FEEDBACK_ENABLED=true
AAU_MCP_DISCOVERY_SECONDS=8
AAU_MCP_TOOL_SECONDS=6
AAU_MCP_TURN_SECONDS=22
AAU_MCP_MAX_CALLS=3
AAU_MCP_MAX_RESULT_BYTES=32768
```

The deadline covers consultation orchestration and excludes STT, synthesis and media playback. The Go gateway uses up to four concurrent upstream tool operations. Its discovery loop runs every two minutes with a five-minute catalog validity bound. The UI check is a fixed public academy lookup. Separate statuses distinguish reachable, authenticated, discovered and read-only inference verified. With the MCP flag unset or false, the general-purpose pipeline continues. Feedback has an independent flag.

Provider mode is selected by the reviewed tool policy and is not configurable by caller or model arguments. Course knowledge requests standard mode when the schema supports it. Other tools retain their advertised voice or default mode. Cache keys include the effective mode. Keep the existing local model, voice and barge-in flags enabled when recreating the application services. Compare resolved Compose settings with the running services first, especially if they were started with shell-specific overrides.

For an already running Asterisk and LAN stack, run from Windows CMD.

```cmd
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava config --quiet
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava up -d --build --wait --no-deps app ava
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava ps
curl.exe --fail http://127.0.0.1:18080/api/aau/status
curl.exe --fail -X POST -H "Content-Type: application/json" -d "{}" http://127.0.0.1:18080/api/aau/verify
start "" "http://127.0.0.1:18080/#settings"
```

For a stopped stack, omit `--no-deps app ava` to bring up the project services. To stop the project and retain data, use the following command.

```cmd
docker compose -f docker-compose.yml -f docker-compose.ava.yml --profile ava stop
```

To run offline verification, use `go test ./...`, `go vet ./...`, and `npm.cmd --prefix web run build`. For the authorized live Go package test, build a Linux test binary and use the app container's configured environment. The test reports statuses and timings without returned knowledge bodies.

```cmd
setlocal
set "GOOS=linux"
set "GOARCH=amd64"
set "CGO_ENABLED=0"
go test -c -o .cache\v040-aau.test ./internal/aau
endlocal
docker cp .cache\v040-aau.test ai-call-center-app-1:/tmp/v040-aau.test
docker exec -e AAU_MCP_LIVE_TEST=1 ai-call-center-app-1 /tmp/v040-aau.test -test.v -test.run TestLiveAAUPublicKnowledge
```

Use `config --quiet`. Full rendered Compose output and container environment inspection can include credentials. Git and Docker exclude the local environment, caches, recordings and databases. Keep the local dashboard on loopback. ARI and the AVA gateway need no extra published ports.

## Source packaging

From Windows CMD, generate a source ZIP for sharing:

```cmd
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\package-source.ps1
```

The script takes tracked and nonignored worktree source candidates so uncommitted implementation is included. It applies a separate source allowlist, excludes filesystem links, and verifies every ZIP entry before publishing the archive under `.cache`. The only environment file included is `.env.example` with empty credential fields. Git metadata, cache trees, recordings, and the entire private data directory are excluded.

The older local `ai-call-center.zip` was checked by ZIP directory metadata only and contained excluded environment files, Git metadata, caches, and private-data formats. Keep any copy of that older archive out of source distribution.
