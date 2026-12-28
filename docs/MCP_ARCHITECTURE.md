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

AVA uses Ornith's native assistant and tool messages and correlates references by `tool_call_id`. Topic discovery accepts named candidates and checks a positive declared city entry against the requested city and candidate identity. Location answers describe catalog listings. Academy and catalog lookups project public names. Curriculum lookups require a matching named course. Structural results require affirmative knowledge records, and playbooks provide guidance for follow-up questions. Numeric and sensitive business claims are excluded from general reference answers.

The call holds learning and career goals, field, city, budget concerns, study preferences, and the caller's requested program. Catalog candidates and codes stay separate from the selected canonical program. The last delivered question and its offered options resolve short replies. Caller choices survive failed lookups. Assistant questions, offers and new lookup evidence become reusable only after playback completes for the current turn and generation. The same consultation state serves both playback modes.

A generic employment goal triggers a question about the field or use of existing choices. A live request with only that goal demonstrated that the upstream academy matcher can return a named academy even when the caller supplied no sector. Model-selected discovery and academy arguments must be grounded in the caller's words or confirmed context. Program identity is retained when the caller changes cities.

A follow-up about the same topic and city can reuse a delivered discovery result until the original gateway freshness deadline. Location questions with a clear prior scope can go directly to discovery. General consultation uses dynamic tool selection with bounded recent history. Independent tuition and roadmap requests for the same program can run concurrently, and both must pass exact-program validation before AVA renders a combined answer.

The gateway cache is local to the process and scoped to its endpoint, credential, tool catalog and validated canonical request. Only positive tool-specific results are retained. Exact tuition and roadmap use a stricter name-based subset for caching and are checked again by AVA. Admission results bypass the cache. Identical active misses share provider work until the last waiting caller cancels. Explicit provider verification performs a fresh lookup.

| Setting | Default |
| --- | --- |
| `AAU_MCP_CACHE_ENTRIES` | 128 entries. Set it to `0` to disable the cache. |
| `AAU_MCP_REFERENCE_TTL_SECONDS` | 300 seconds for course discovery, catalogs and general references |
| `AAU_MCP_ROADMAP_TTL_SECONDS` | 120 seconds |
| `AAU_MCP_TUITION_TTL_SECONDS` | 30 seconds |

A TTL of zero disables that category. Source attribution and the original retrieval time stay attached to cached results. Tool or authorization invalidation clears the cache.

Tuition and roadmap queries use the explicitly named or previously established exact program. A discovery recommendation remains a candidate until the caller selects it. AVA renders the standard tuition and ordered roadmap from matching verified fields. When the program is ambiguous, it asks about the known options. The observed admissions response consists of class recommendations without a canonical program identity. AVA withholds admissions, schedules and availability claims from that shape. An empty structural result also triggers a clarification or fallback. Hangup cancels the consultation task, and Go propagates cancellation to the MCP request.

Duration uses the approved course-knowledge lookup for the same program. AVA speaks a duration only if the exact course and requested aspect match, attribution is verified, and the response provides an unambiguous course-level duration. Tuition may still be delivered when duration is unavailable. Roadmap stages and class schedules do not establish total study time.

Call state retains catalog course codes, discovery group codes and validated roadmap levels separately. It uses a canonical identifier where supported and checks the returned program identity again. A unique accentless label can resolve to an already offered candidate; conflicting aliases need clarification. Tuition marked for CRM review or containing only a first-stage amount cannot establish full-program tuition. AVA uses the tuition tool for fees and leaves conflicting roadmap amounts out of speech.

Roadmap responses have a separate 512 KiB transport ceiling. The gateway removes extended reference data and forwards the exact identity, attribution, factual fields and the complete bounded level list. It retains the configured normalized byte cap and rejects malformed or oversized lists. Single-package catalogs can have multiple entries at the same position; AVA describes them as options without imposing a stage order.

Course-knowledge results must match the requested identity and aspect, carry verified attribution and contain subject matter beyond an echoed program name. AVA speaks the validated source excerpt directly. Missing or unrelated evidence receives a specific fallback, and the model cannot expand a generic excerpt into program claims.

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
