# AAU consultation architecture

```mermaid
flowchart LR
  P[SIP extensions 1001–1008] --> A[Asterisk 22.12.0]
  A -->|7000 via ARI and AudioSocket| V[AVA 7.6.3]
  V <-->|Speech and chat completions| I[Existing GPUStack models]
  V -->|Private bearer, call and turn ID| G[Go AAU gateway]
  G <-->|Read-only Streamable HTTP| M[AAU MCP]
  G --> D[(SQLite)]
  S[Svelte dashboard on loopback] --> G
```

The local `crm-ai` implementation supplied the numbered JSON-RPC envelope, authentication and lookup contract, JSON/SSE parsing patterns, allowlist, schema checks, result projection, local feedback design and the AAU knowledge advisor's source boundaries. The Call Center implements those boundaries in its own Go gateway and a compact Vietnamese AVA consultation policy. The CRM repository remained read-only. CRM tools, SQL Server, skills loader, Chatwoot and remote feedback are outside this integration.

Discovery uses the MCP 2025-06-18 handshake, the initialized notification, an optional negotiated session header, bounded pagination, response IDs, and atomic replacement of the supported catalog. JSON and SSE are accepted. A failed refresh clears the executable registry. AAU reported resource capability during discovery. Resource access and server requests for client-side capabilities are excluded. [MCP transport and session rules](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports) · [MCP lifecycle](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle)

Only the Go process gets the AAU key. AVA uses the existing private AVA bearer with the internal Go routes. Browser routes can inspect sanitized catalog state and invoke one predefined public lookup. The gateway uses the exact authorized HTTPS endpoint and blocks redirects and external JSON Schema references. Runtime arguments must match a reviewed local property subset and the discovered remote schema. Text lengths, request deadlines, response size and nesting, retries and concurrency are bounded. Raw MCP payloads and argument values are not stored with diagnostics. Normalized results exclude resource payloads, connection metadata and recognized contact or secret fields. These controls narrow what flows to the model. They do not independently verify the factual accuracy of upstream content.

AVA uses Ornith's native assistant/tool messages and correlates each general reference result by `tool_call_id`. Explicit tuition and roadmap questions use the full spoken program name and tool-specific affirmative evidence. AVA renders the standard tuition and ordered roadmap deterministically for that program. The inspected admissions result does not identify a canonical program, so admissions claims are withheld. General references remain unverified, with numeric and sensitive business claims excluded from spoken model output. AVA uses Vietnamese fallback wording when evidence cannot be used. It cancels its consultation task on session end. Go propagates HTTP cancellation and attempts MCP cancellation for a timed-out or cancelled execution.

AAU is the source for public programs, course content, roadmaps, standard tuition, public entry-stage admissions and consultation playbooks. Branch prices, exact schedules, real-time seats, promotions, and customer records require another approved source. No such source is wired here. Existing SIP, recording, transcription, and exports remain available with MCP disabled.

Schema v5 adds `aau_tool_calls` and `consultation_feedback` plus a call/turn index. Tool records keep names, approved argument field names, elapsed time, state and safe code. Feedback is a local per-conversation or per-turn assessment; its comments are not sent to inference or AAU. Existing call and transcript schemas were preserved.

| Local interface | Purpose |
| --- | --- |
| GET `/api/aau/status` | Provider state, last successful verification and sanitized approved schemas |
| POST `/api/aau/refresh` | Bounded discovery refresh |
| POST `/api/aau/verify` | Body `{}`; fixed public academy lookup |
| GET `/api/internal/aau/tools` | Bearer-protected AVA manifest and turn budget |
| POST `/api/internal/aau/call` | Bearer-protected `call_id`, `turn`, `name`, `arguments`; requires an active conversation and persisted caller turn |
| GET `/api/agent/calls/{id}/consultation` | Invocation summaries and enabled local feedback |
| POST `/api/agent/calls/{id}/feedback` | `turn` (0 for full call), `useful` (boolean), optional `reason` and `comment` |

Feedback reasons are `incorrect_information`, `incomplete_response`, `wrong_tool` and `excessive_latency`. Saving again updates the same call/turn assessment. Conversation exports include tool invocation summaries. Feedback comments and tool payloads remain outside exports.
