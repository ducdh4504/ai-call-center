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

AVA first resolves the caller's subject, the active program and level, and the facts requested in the current turn. Unresolved discovery and semantic requests use Ornith's native tool calls with bounded recent history and `tool_call_id` correlation. General model replies can ask a concise follow-up. Factual replies use deterministic fields or complete approved excerpts. A positive catalog city listing is distinct from a class schedule or real-time availability claim. Playbooks guide clarification.

The call holds goals, preferences, catalog candidates, confirmed program and level, and pending clarification separately. New explicit requests take priority. Prior intent is eligible only during a delivered program clarification or an interrupted repair. Caller choices survive failed lookups. Assistant evidence, offers and spoken roadmap options become reusable after playback completes for the current turn and generation. The same state serves both playback modes.

A generic employment goal triggers a question about the field or use of existing choices. A live request with only that goal demonstrated that the upstream academy matcher can return a named academy even when the caller supplied no sector. Model-selected discovery and academy arguments must be grounded in the caller's words or confirmed context. Program identity is retained when the caller changes cities.

A follow-up about the same topic and city can reuse a delivered discovery result until its original gateway freshness deadline. Location questions with a clear prior scope can go directly to discovery. Independent requested facts run within the same turn budget. A failed, stale or conflicting lookup is evaluated separately from its siblings. A reply can quote a verified fact and identify another requested fact as unavailable.

The gateway cache is local to the process and scoped to its endpoint, credential, tool catalog and effective schema-validated arguments, including the provider mode. Only tool-specific eligible results are retained. AVA grounds each hit again. Admissions bypasses the cache. Identical active misses share provider work until the last waiting caller cancels. Explicit provider verification performs a fresh lookup.

| Setting | Default |
| --- | --- |
| `AAU_MCP_CACHE_ENTRIES` | 128 entries. Set it to `0` to disable the cache. |
| `AAU_MCP_REFERENCE_TTL_SECONDS` | 300 seconds for course discovery, catalogs and general references |
| `AAU_MCP_ROADMAP_TTL_SECONDS` | 120 seconds |
| `AAU_MCP_TUITION_TTL_SECONDS` | 30 seconds |

A TTL of zero disables that category. Source attribution and the original retrieval time stay attached to cached results. Tool or authorization invalidation clears the cache.

### Go to AVA evidence contract

Each successful result has bounded `content` and lookup timing/freshness metadata. `content` is an object or one decoded text block for the supported exact contracts. `ok` and `success` are affirmative transport-level business statuses. Explicit ambiguity, errors and no match remain distinguishable from affirmative content. An affirmative status is insufficient for caching or factual speech. Each tool retains its own identity, scope, and evidence requirements.

| Source | Mode and evidence |
| --- | --- |
| Course knowledge | Standard mode. The gateway projects canonical and CRM identity, requested aspects, curated blocks, certificate records, study modes and bounded structured program/pathway fields. AVA checks the requested identity, aspect, evidence type and program or level scope. An accepted duration keeps its estimate and qualification. A verified certificate is attributed to its documented scope. |
| Roadmap | Voice mode. Retains the complete bounded level list, sequence flag, stage IDs, public numeric sessions and basis, hours, credential names/issuers, prerequisites and bounded pathway relationships. Pathway copy is supplementary. AVA presents non-sequential and elective entries as options and tracks those already delivered. It does not use roadmap prices as tuition. |
| Tuition | Voice mode. Only a supported exact standard price, independently matched to the program and selected level where relevant, is spoken. CRM review and first-stage-only amounts do not establish a full-program price. |
| Goal match, catalog, admissions | Voice mode where advertised. Catalog and goal results inform discovery. Admission class recommendations without program identity do not establish verified admissions claims. |
| Discovery, structural knowledge and playbooks | Their advertised mode, with a five-row request limit for discovery and playbooks. Structural credential rows are projected to public fields. Resources are reviewed outside the call pipeline. |

Roadmap and course knowledge have a 512 KiB wire ceiling to allow projection of standard and extended responses. The normalized byte limit still applies. The gateway permits public session fields only at reviewed educational paths with constrained types and continues to exclude transport session IDs, authentication credentials, secret/contact fields and provider instructions. Raw standard payloads never enter Ornith's prompt.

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
