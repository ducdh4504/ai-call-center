<script lang="ts">
  import { onMount } from 'svelte'

  type Component = { model: string; configured: boolean }
  type Status = { state: string; live: boolean; ari?: string; media?: string; conversation?: string; voice_components?: Record<string, Component> }
  type Call = { id: string; caller: string; callee: string; started_ms: number; ended_ms?: number; status: string; recording_ready: boolean; duration_seconds: number }
  type Turn = { turn: number; customer?: string; assistant?: string; customer_at_ms?: number; assistant_at_ms?: number; stt_model?: string; llm_model?: string; tts_model?: string }
  type Event = { event_id: string; turn: number; stage: string; status: string; at_ms: number; elapsed_ms?: number; code?: string; error?: string; metrics: Record<string, string | number | boolean | null> }
  type Timing = { turn: number; stages_ms: Record<string, number>; speech_end_to_audio_socket_ms?: number; failure_stage?: string; error?: string }
  type Diagnostics = { timeline: Event[]; turns: Timing[]; handset_audible_timestamp: string }

  let status = $state<Status>()
  let calls = $state<Call[]>([])
  let selection = $state('')
  let call = $state<Call>()
  let turns = $state<Turn[]>([])
  let diagnostics = $state<Diagnostics>()
  let error = $state('')
  let busy = false
  let generation = 0

  const base = '/api/agent'
  const states: Record<string, string> = {
    HEALTHY: 'Healthy', DISABLED: 'Disabled', DEGRADED: 'Degraded', UNAVAILABLE: 'Unavailable',
    CONNECTED: 'Connected', LISTENING: 'Listening', READY: 'Ready', NOT_READY: 'Not ready',
    ACTIVE: 'Active', ENDED: 'Ended', DISCONNECTED: 'Disconnected',
  }
  const display = (value?: string) => value ? states[value] ?? value : 'Unavailable'
  const when = (ms: number) => new Date(ms).toLocaleString()
  const elapsed = (ms?: number) => ms === undefined ? 'Unavailable' : ms.toFixed(1) + ' ms'

  async function read<T>(path: string): Promise<T> {
    const response = await fetch(base + path, { signal: AbortSignal.timeout(7000) })
    if (!response.ok) throw new Error('AI Agent request failed (HTTP ' + response.status + ')')
    return response.json()
  }

  async function details(id: string) {
    const request = ++generation
    const path = '/calls/' + encodeURIComponent(id)
    const [next, nextTurns, nextDiagnostics] = await Promise.all([
      read<Call>(path), read<Turn[]>(path + '/turns'), read<Diagnostics>(path + '/diagnostics'),
    ])
    if (request === generation && selection === id) {
      call = next
      turns = nextTurns
      diagnostics = nextDiagnostics
    }
  }

  async function select(id: string) {
    selection = id
    call = undefined
    turns = []
    diagnostics = undefined
    error = ''
    try { await details(id) }
    catch (failure) { if (selection === id) error = String(failure) }
  }

  async function refresh() {
    if (busy) return
    busy = true
    try {
      const [engine, history] = await Promise.all([read<Status>('/status'), read<Call[]>('/calls')])
      status = engine
      calls = history
      if (selection) await details(selection)
      error = ''
    } catch (failure) { error = String(failure) }
    finally { busy = false }
  }

  onMount(() => {
    void refresh()
    const timer = window.setInterval(refresh, 4000)
    return () => window.clearInterval(timer)
  })
</script>

<section class="panel agent" aria-labelledby="agent-title">
  <div class="panel-heading"><h2 id="agent-title">AI Voice Agent · 7000</h2></div>
  <div class="agent-body">
    <dl class="agent-status">
      <div><dt>Engine</dt><dd>{display(status?.state)}</dd></div>
      <div><dt>Liveness</dt><dd>{status?.live ? 'Live' : 'Unavailable'}</dd></div>
      <div><dt>ARI</dt><dd>{display(status?.ari)}</dd></div>
      <div><dt>AudioSocket</dt><dd>{display(status?.media)}</dd></div>
      <div><dt>Conversation readiness</dt><dd>{display(status?.conversation ?? status?.state)}</dd></div>
      {#each ['stt', 'llm', 'tts'] as role (role)}
        <div><dt>{role.toUpperCase()}</dt><dd>{status?.voice_components?.[role]?.configured ? status.voice_components[role].model : 'Unavailable'}</dd></div>
      {/each}
    </dl>

    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <h3>Conversation history</h3>
    {#if calls.length}
      <ul class="agent-history">
        {#each calls as row (row.id)}
          <li><button class="recording-link" aria-pressed={selection === row.id} onclick={() => select(row.id)}>
            {row.caller} → {row.callee} · {when(row.started_ms)} · {display(row.status)}
          </button></li>
        {/each}
      </ul>
    {:else}
      <p class="subtle">No AI conversations recorded.</p>
    {/if}

    {#if call}
      <section class="agent-conversation" aria-label="AI conversation details">
        <h3>{call.caller} → {call.callee} · {display(call.status)}</h3>
        <p class="subtle">{when(call.started_ms)}{call.duration_seconds ? ' · ' + call.duration_seconds.toFixed(2) + ' s' : ''}</p>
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
              {#if turn.customer}<p><strong>Customer</strong> {turn.customer}</p>{/if}
              {#if turn.customer_at_ms}<p class="subtle">{when(turn.customer_at_ms)} · {turn.stt_model}</p>{/if}
              {#if turn.assistant}<p><strong>Assistant</strong> {turn.assistant}</p>{/if}
              {#if turn.assistant_at_ms}<p class="subtle">{when(turn.assistant_at_ms)} · {[turn.llm_model, turn.tts_model].filter(Boolean).join(' · ')}</p>{/if}
            </li>
          {/each}
        </ol>
        {#if diagnostics}
          <h3>Audio pipeline diagnostics</h3>
          <p class="subtle">Response timing ends at the first non-silent AudioSocket write. Handset timing is unavailable.</p>
          {#each diagnostics.turns as timing (timing.turn)}
            <details>
              <summary>{timing.turn ? 'Turn ' + timing.turn : 'Greeting and media'}
                {#if timing.speech_end_to_audio_socket_ms !== undefined} · Response {elapsed(timing.speech_end_to_audio_socket_ms)}{/if}
                {#if timing.failure_stage} · {timing.failure_stage}: {timing.error || 'Unavailable'}{/if}
              </summary>
              <ul class="agent-events">
                {#each diagnostics.timeline.filter(event => event.turn === timing.turn) as event (event.event_id)}
                  <li><strong>{event.stage} · {event.status}</strong>
                    {#if event.elapsed_ms !== undefined} · {elapsed(event.elapsed_ms)}{/if}
                    <span class="subtle"> · {when(event.at_ms)}</span>
                    {#if event.error || event.code}<p class="error">{event.error || event.code}</p>{/if}
                    {#if Object.keys(event.metrics).length}
                      <p class="subtle">{Object.entries(event.metrics).filter(([, value]) => value !== null).map(([name, value]) => name.replaceAll('_', ' ') + ' ' + value).join(' · ')}</p>
                    {/if}
                  </li>
                {/each}
              </ul>
            </details>
          {/each}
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
