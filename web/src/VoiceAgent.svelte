<script lang="ts">
  import { onMount, untrack } from 'svelte'
  import Pagination from './Pagination.svelte'
  import HistoryFilters from './HistoryFilters.svelte'
  import ConsultationPanel from './ConsultationPanel.svelte'
  import type { ComponentProps } from 'svelte'
  import { api, emptyFilters, query, type Filters, type Page } from './lab-api'
  let { target = '', mode = 'agent', models = [] }: {target?: string; mode?: string; models?: string[]} = $props()

  type Component = { model: string; configured: boolean }
  type Status = { state: string; live: boolean; ari?: string; media?: string; conversation?: string; voice_components?: Record<string, Component>; barge_in_enabled?: boolean }
  type Call = { id: string; caller: string; callee: string; started_ms: number; ended_ms?: number; status: string; recording_ready: boolean; duration_seconds: number }
  type Turn = { turn: number; customer?: string; assistant?: string; customer_at_ms?: number; assistant_at_ms?: number; stt_model?: string; llm_model?: string; tts_model?: string }
  type Event = { event_id: string; turn: number; stage: string; status: string; at_ms: number; elapsed_ms?: number; code?: string; error?: string; metrics: Record<string, string | number | boolean | null> }
  type Timing = { turn: number; stages_ms: Record<string, number>; speech_end_to_audio_socket_ms?: number; caller_tx_end_to_rtp_receive_ms?: number; failure_stage?: string; error?: string; verified_knowledge?: boolean; mcp_grounding?: string; mcp_fallback?: string; playback_status?: string; requested_voice?: string; interrupted?: boolean }
  type Diagnostics = { timeline: Event[]; turns: Timing[]; handset_audible_timestamp: string; barge_in_enabled: boolean | null; interruption_count: number }

  let status = $state<Status>()
  let calls = $state<Call[]>([])
  let selection = $state('')
  let call = $state<Call>()
  let turns = $state<Turn[]>([])
  let diagnostics = $state<Diagnostics>()
  type Consultation = NonNullable<ComponentProps<typeof ConsultationPanel>['snapshot']>
  let consultation = $state<Consultation>()
  let error = $state('')
  let busy = false
  let generation = 0
  let listing = $state<Page<Call>>()
  let pageNumber = $state(1)
  let size = $state(10)
  let filters = $state<Filters>(emptyFilters())
  let events = $state<Page<Event>>()
  let eventPage = $state(1)
  let eventSize = $state(10)
  let stage = $state('')
  let historyRequest = 0
  let eventRequest = 0

  const base = '/api/agent'
  const states: Record<string, string> = {
    HEALTHY: 'Healthy', DISABLED: 'Disabled', DEGRADED: 'Degraded', UNAVAILABLE: 'Unavailable',
    CONNECTED: 'Connected', LISTENING: 'Listening', READY: 'Ready', NOT_READY: 'Not ready',
    ACTIVE: 'Active', ENDED: 'Ended', DISCONNECTED: 'Disconnected',
  }
  const display = (value?: string) => value ? states[value] ?? value : 'Unavailable'
  const when = (ms: number) => new Date(ms).toLocaleString()
  const elapsed = (ms?: number) => ms === undefined ? 'Unavailable' : ms.toFixed(1) + ' ms'
  const timingLabels = {
    vad_ended: 'VAD end delay', stt: 'STT execution', llm: 'Consultation or LLM elapsed',
    mcp_selection: 'LLM tool selection', mcp_context: 'Context routing or reuse',
    response_generation: 'Response generation', tts: 'TTS generation', conversion: 'Audio conversion',
    playback: 'Local playback duration'
  }

  async function read<T>(path: string): Promise<T> {
    const response = await fetch(base + path, { signal: AbortSignal.timeout(7000) })
    if (!response.ok) throw new Error('AI Agent request failed (HTTP ' + response.status + ')')
    return response.json()
  }

  async function details(id: string) {
    const request = ++generation
    const path = '/calls/' + encodeURIComponent(id)
    const [next, nextTurns, nextDiagnostics, nextConsultation] = await Promise.all([
      read<Call>(path), read<Turn[]>(path + '/turns'), read<Diagnostics>(path + '/diagnostics?summary=1'),
      read<Consultation>(path + '/consultation'),
    ])
    if (request === generation && selection === id) {
      call = next
      turns = nextTurns
      diagnostics = nextDiagnostics
      consultation = nextConsultation
    }
  }

  async function select(id: string) {
    selection = id
    call = undefined
    turns = []
    diagnostics = undefined
    consultation = undefined
    events = undefined
    eventPage = 1
    error = ''
    try { await Promise.all([details(id), loadEvents()]) }
    catch (failure) { if (selection === id) error = String(failure) }
  }

  async function loadHistory() {
    const id = ++historyRequest
    const result = await api<Page<Call>>('/api/history/conversations?' + query(pageNumber,size,filters))
    if (id === historyRequest) { listing = result; calls = result.items }
  }
  async function loadEvents() {
    if (!selection) return
    const id = ++eventRequest
    const result = await read<Page<Event>>('/calls/' + encodeURIComponent(selection) + '/events?' + query(eventPage,eventSize,{stage}))
    if (id === eventRequest) events = result
  }
  function page(number: number) { pageNumber = number; void loadHistory().catch(failure => { error = String(failure) }) }
  function diagnosticPage(number: number) { eventPage = number; void loadEvents().catch(failure => { error = String(failure) }) }

  async function refresh() {
    if (busy) return
    busy = true
    try {
      const [engine] = await Promise.all([read<Status>('/status'), loadHistory()])
      status = engine
      if (selection && call?.status === 'ACTIVE') await Promise.all([details(selection),loadEvents()])
      error = ''
    } catch (failure) { error = String(failure) }
    finally { busy = false }
  }

  onMount(() => {
    void refresh()
    const timer = window.setInterval(() => { if (!document.hidden) void refresh() }, 6500)
    return () => window.clearInterval(timer)
  })
  $effect(() => { if (target && target !== untrack(() => selection)) void untrack(() => select(target)) })
</script>

<section class="panel agent" aria-labelledby="agent-title">
  <div class="panel-heading"><h2 id="agent-title">{mode === 'diagnostics' ? 'Audio Pipeline Diagnostics' : 'AI Voice Agent · 7000'}</h2></div>
  <div class="agent-body">
    <dl class="agent-status">
      <div><dt>Engine</dt><dd>{display(status?.state)}</dd></div>
      <div><dt>Liveness</dt><dd>{status?.live ? 'Live' : 'Unavailable'}</dd></div>
      <div><dt>ARI</dt><dd>{display(status?.ari)}</dd></div>
      <div><dt>AudioSocket</dt><dd>{display(status?.media)}</dd></div>
      <div><dt>Conversation readiness</dt><dd>{display(status?.conversation ?? status?.state)}</dd></div>
      <div><dt>Barge-in</dt><dd>{status?.barge_in_enabled === undefined ? 'Unavailable' : status.barge_in_enabled ? 'Enabled' : 'Disabled'}</dd></div>
      {#each ['stt', 'llm', 'tts'] as role (role)}
        <div><dt>{role.toUpperCase()}</dt><dd>{status?.voice_components?.[role]?.configured ? status.voice_components[role].model : 'Unavailable'}</dd></div>
      {/each}
    </dl>

    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <h3>Conversation history</h3>
    <HistoryFilters agent {models} apply={values => { filters = values; page(1) }} />
    {#if calls.length}
      <ul class="agent-history">
        {#each calls as row (row.id)}
          <li><button class="recording-link" aria-pressed={selection === row.id} onclick={() => select(row.id)}>
            {row.caller} → {row.callee} · {when(row.started_ms)} · {display(row.status)}
          </button></li>
        {/each}
      </ul>
    {:else}
      <p class="subtle">{listing ? 'No matching AI conversations.' : 'Loading conversations…'}</p>
    {/if}
    <Pagination data={listing} {size} navigate={page} resize={value => { size = value; page(1) }} />

    {#if call}
      <section class="agent-conversation" aria-label="AI conversation details">
        <h3>{call.caller} → {call.callee} · {display(call.status)}</h3>
        <p class="subtle">{call.id} · {call.caller === '9101' ? 'Automated demo · synthetic caller' : 'Human-to-AI route'} · Started {when(call.started_ms)}{call.ended_ms ? ' · Ended ' + when(call.ended_ms) : ''}{call.duration_seconds ? ' · ' + call.duration_seconds.toFixed(2) + ' s' : ''}</p>
        <div class="download-actions">
          <a href={'/api/agent/calls/' + call.id + '/export/txt'}>Export conversation TXT</a>
          <a href={'/api/agent/calls/' + call.id + '/export/json'}>Export conversation JSON</a>
        </div>
        {#if call.recording_ready}
          {#key call.id}
            <audio controls preload="metadata" aria-label="AI call recording" src={'/api/calls/' + encodeURIComponent(call.id) + '/audio'}></audio>
          {/key}
        {/if}
        <h3>Live conversation messages</h3>
        <ol class="agent-turns">
          {#each turns as turn (turn.turn)}
            <li>
              <strong>{turn.turn ? 'Turn ' + turn.turn : 'Greeting'}</strong>
              {#if turn.customer}<p><strong>Caller</strong> {turn.customer}</p>{/if}
              {#if turn.customer_at_ms}<p class="subtle">{when(turn.customer_at_ms)} · {turn.stt_model}</p>{/if}
              {#if turn.assistant}<p><strong>AI Voice Agent</strong> {turn.assistant}</p>{/if}
              {#if diagnostics?.turns.find(item => item.turn === turn.turn)?.interrupted}<p class="subtle">AI response interrupted</p>{/if}
              {#if turn.assistant_at_ms}<p class="subtle">{when(turn.assistant_at_ms)} · {[turn.llm_model, turn.tts_model].filter(Boolean).join(' · ')}</p>{/if}
            </li>
          {/each}
        </ol>
        {#key call.id}
          <ConsultationPanel callID={call.id} turnNumbers={turns.map(turn => turn.turn)} snapshot={consultation} />
        {/key}
        {#if diagnostics}
          <h3>Audio pipeline diagnostics</h3>
          {#if diagnostics.barge_in_enabled !== null}
            <p class="subtle">Barge-in {diagnostics.barge_in_enabled ? 'enabled' : 'disabled'} · {diagnostics.interruption_count} interruptions</p>
          {/if}
          <p class="subtle">Response timing ends at the first non-silent AudioSocket write. Consultation elapsed includes other steps and tool calls can overlap. Demo RTP timing starts at the end of caller transmission. Handset timing is unavailable.</p>
          {#each diagnostics.turns as timing (timing.turn)}
            <details>
              <summary>{timing.turn ? 'Turn ' + timing.turn : 'Greeting and media'}
                {#if timing.speech_end_to_audio_socket_ms !== undefined} · Response {elapsed(timing.speech_end_to_audio_socket_ms)}{/if}
                {#if timing.failure_stage} · {timing.failure_stage}: {timing.error || 'Unavailable'}{/if}
                {#if timing.interrupted} · Interrupted{/if}
                {#if timing.playback_status && !(timing.interrupted && timing.playback_status === 'interrupted')} · Playback {timing.playback_status}{/if}
                {#if timing.requested_voice} · {timing.requested_voice}{/if}
                {#if timing.verified_knowledge} · Matched AAU program fields
                {:else if timing.mcp_grounding === 'reference_only'} · AAU reference only
                {:else if timing.verified_knowledge === false && !timing.mcp_grounding} · Historical lookup, grounding unverified
                {/if}
                {#if timing.mcp_fallback} · {timing.mcp_fallback.replaceAll('_', ' ')}{/if}
              </summary>
              <dl class="agent-status">
                {#each Object.entries(timingLabels) as [step, label] (step)}
                  {#if timing.stages_ms[step] !== undefined}
                    <div><dt>{label}</dt><dd>{elapsed(timing.stages_ms[step])}</dd></div>
                  {/if}
                {/each}
                <div><dt>End of caller transmit to received RTP</dt><dd>{elapsed(timing.caller_tx_end_to_rtp_receive_ms)}</dd></div>
              </dl>
            </details>
          {/each}
          <label>Event stage <select bind:value={stage} onchange={() => diagnosticPage(1)}>
            <option value="">All stages</option>
            {#each ['session','media','vad','normalization','stt','llm','llm_inference','mcp_selection','mcp_context','response_generation','mcp_answer','mcp_fallback','tts','conversion','playback','barge_in','artifact','ari'] as name (name)}
              <option value={name}>{name}</option>
            {/each}
          </select></label>
          <ul class="agent-events">
            {#each events?.items ?? [] as event (event.event_id)}
              <li><strong>Turn {event.turn} · {event.stage} · {event.status}</strong>
                {#if event.elapsed_ms !== undefined} · {elapsed(event.elapsed_ms)}{/if}
                <span class="subtle"> · {when(event.at_ms)}</span>
                {#if event.error || event.code}<p class="error">{event.error || event.code}</p>{/if}
                {#if Object.keys(event.metrics).length}<p class="subtle">{Object.entries(event.metrics).filter(([, value]) => value !== null).map(([name, value]) => name.replaceAll('_', ' ') + ' ' + value).join(' · ')}</p>{/if}
              </li>
            {/each}
          </ul>
          <Pagination data={events} size={eventSize} navigate={diagnosticPage} resize={value => { eventSize = value; diagnosticPage(1) }} />
        {/if}
      </section>
    {/if}
  </div>
</section>

<style>
  .agent-body, .agent-conversation { display: grid; gap: .75rem; padding: 1rem 1.15rem; }
  .agent-conversation { padding: 1rem 0 0; border-top: 1px solid var(--line); }
  .agent-status { display: grid; grid-template-columns: repeat(auto-fit,minmax(11rem,1fr)); gap: .65rem; }
  .agent-status > div { background: #f7f8f5; padding: .6rem; border-radius: .35rem; }
  .agent-history, .agent-turns, .agent-events { margin: 0; padding-left: 1.2rem; }
  .agent-history { max-height: 13rem; overflow: auto; }
  li { margin-block: .35rem; overflow-wrap: anywhere; }
  .agent-turns li { padding: .5rem 0; border-bottom: 1px solid var(--line); }
  details { border: 1px solid var(--line); border-radius: .35rem; padding: .55rem .7rem; }
  summary { cursor: pointer; }
</style>
