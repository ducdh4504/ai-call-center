# v0.4.0 acceptance

Validated on `feature/implement-expand` with the existing uncommitted LAN extension changes. Live work used public synthetic prompts, the approved AAU MCP endpoint and the existing GPUStack deployments. The CRM reference at `C:\ducdh\repository\crm-pipeline-automation\crm-ai` was inspected in place.

| Gate | Status | Evidence |
| --- | --- | --- |
| G1 Discovery | PASS | Live AAU initialize and tools/list returned HTTP 200 with JSON; initialized notification returned HTTP 202. Server identified itself as aau-bot-mcp 3.1.0 on 2025-06-18. Go published nine approved descriptors. |
| G2 Gateway | PASS | All nine opt-in public lookup checks returned normalized content. Offline tests covered JSON and SSE, negotiated session headers, wrong and missing credentials, malformed replies, unsupported protocol, unavailable and timed-out requests, cancellation notification, empty and oversized results, invalid arguments, read-only allowlisting, redaction and blocked schema fetches. |
| G3 Text orchestration | PASS | Ornith accepted the native tools request and returned a structured tool call. Offline AVA verified assistant/tool ID correlation, duplicate-request reuse, hard budgets, safe output, timeout and cancellation, and call context isolation. Live SIP turns subsequently exercised the complete native round trip. |
| G4 Voice integration | PASS | A device-free call to 7000 used live academy lookup and returned Vietnamese speech. A separate three-turn call verified an academy lookup and standard tuition, handled an unsupported promotion/seats request, finalized the WAV and completed post-call STT. The final exact-course call executed roadmap and tuition in the same turn and delivered a verified reply naming the requested program. |
| G5 Dashboard and regression | PASS | Go tests and vet, Svelte check/build, Compose validation, and 13 AVA tests passed. Edge showed the live discovery panel, per-call AAU diagnostics, recording, and export controls. The app retained feedback and the verification timestamp after recreation. A final v0.4.0 call with MCP disabled returned a spoken reply and completed post-call STT. The isolated two-endpoint SIP test, a new audio upload, and the existing TTS provider check passed. Earlier FEAT-16 records and all eight contact slots remained available. |
| G6 Human-operated acceptance | PENDING | Project owner must complete a microphone call to 7000 and a two-person call on separate physical softphones. |

## Business acceptance

| Case | Evidence |
| --- | --- |
| Academy and program | Live academy recommendation over SIP. The opt-in gateway test also returned public program-list content. One differently worded first turn returned an irrelevant academy from upstream. The final policy asks AVA to omit mismatched results and clarify. |
| Course discovery, roadmap, admissions, course knowledge and playbooks | Each returned live normalized content through the Go gateway with fixed public queries. Roadmap was also verified in the spoken combined lookup. Full spoken evaluation of every tool remains PENDING. |
| Standard tuition | Real SIP turn selected `aau_lookup_tuition`, the backend recorded verified knowledge, and the caller-side RTP contained the reply. |
| Unsupported branch pricing, seats, or promotions | The synthetic promotion/seats turn played the conservative fallback with no tool call. |
| Initial multi-turn attempt | An overlong generated reply exceeded the existing TTS response-size bound. After restricting spoken answers, the repeat completed all three turns. |
| Exact course selection | An earlier native-only attempt shortened the requested program name and returned a different course. AVA now preserves the full spoken program name in explicit tuition and roadmap lookups, requires matching evidence, and uses fallback for mismatches. The final dual lookup returned the requested pastry program. |
| Local operator feedback | Save, disabled flag behavior, valid turn IDs, and data scoping are covered by API tests. A synthetic turn assessment was saved through the deployed API and read back after service recreation. It stayed out of TXT and JSON exports. |

Earlier FEAT-16 automated calls and current physical testing are separate. The number of registered SIP accounts does not establish call capacity. [Measured benchmark](MCP_PERFORMANCE_BENCHMARK.md) · [Member demo instructions](MEMBER_DEMO_GUIDE.md)

## Pre-checkpoint grounding stabilization

The legacy `verified` event flag indicated reference use and could overstate what was checked. Historical events retain their stored data, but the dashboard labels their grounding unverified. The compatibility field `verified_knowledge` is now true only for an answer rendered from structured fields belonging to the matched canonical program. General MCP-assisted prose is marked `reference_only`.

Live AAU results established the following response contracts:

- **Tuition** must report `status: ok`, an exactly matching `course_name`, affirmative source attribution, a supported pricing type, and a readable `primary_fee_spoken` in VND. The agent renders only that standard total. It excludes installments, stage fees and branch pricing.
- **Roadmap** must identify the same program and include a valid sequential `roadmap_stages` list. The agent renders the ordered stage names. AAU can use gaps in stage positions, such as 1, 2, and 5 for the tested course. Amounts, durations, credentials, and other roadmap metadata do not carry into the spoken answer.
- **Admissions** returned class recommendations without a canonical program identity in the inspected voice response. The agent declines to state program-specific admissions, schedules or availability through this route. The standalone endpoint remains a read-only lookup.

The live negative tuition probe echoed the requested name with `status: missing_param` and attribution marked `verified: true`. Neither echo nor source attribution alone qualifies as a match. The regression suite also covers conflicting program records, equal tuition amounts across different programs, error-shaped responses, and ungrounded numeric prose.

| Stabilization check | Result |
| --- | --- |
| Automated regressions | PASS. `go test -count=1 ./...`, `go vet ./...`, 21 AVA Python tests, and the Svelte production build passed. Tests cover the non-MCP LLM path and the new diagnostic semantics for historical events. |
| Public academy lookup | PASS. The updated Go provider check accepted an active academy in a successful live AAU result. |
| Exact named program | PASS. Synthetic SIP call `acc-a441663d-36d-1798433828.38` fetched roadmap and tuition for the same program and rendered them from matched structured fields. The negative lookup on turn 2 and the promotions/availability request on turn 3 both played safe, unverified replies. RTP playback and post-call transcription completed. |
| General consultation and admissions | PASS for conservative behavior. Synthetic SIP call `acc-a441663d-36d-1798433899.40` returned a qualitative academy recommendation marked `reference_only`, then used `admissions_program_unverified` for a class-opening question. Live tool inspection confirmed that the returned admissions rows did not identify a canonical program. |
| Packaging | A source-only ZIP built from the current worktree passed entry checks. Independent checks included synthetic exclusions for a database, JSON export, and recording. The old local archive failed directory inspection and was left in place. The remote Drive copy has not been verified. |

The supported contract covers canonical totals in the observed VND formats and sequential roadmap labels. Other price formats, fuzzy identities, ambiguous results and unmatched admissions require clarification. The new grounding marker identifies a validated field association within the returned AAU record. It is not an independent check of AAU's data currency. Physical softphone testing remains PENDING.

See [source packaging](MCP_CONFIGURATION.md#source-packaging) for the verified archive procedure.
