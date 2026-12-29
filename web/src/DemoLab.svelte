<script lang="ts">
  import { onMount } from 'svelte'
  import { api, detail, json, localTime, timing, type Turn, type Page } from './lab-api'

  type Scenario = { id: string; label: string; messages: string[] | null }
  type Status = { enabled: boolean; scenarios: Scenario[]; asterisk: { state: string }; ava_configured: boolean; contacts: { extension: string; state: string }[]; sip_host: string; sip_port: string }
  type Run = { id: string; kind: string; status: string; stage: string; error?: string; turn: number; call_id?: string; started_ms: number; ended_ms?: number; evidence: { caller_rtp_frames?: number; receiver_rtp_frames?: number; reply_rtp_frames?: number[]; caller_tx_end_to_rtp_receive_ms?: (number | null)[]; post_call_status?: string; requested_voice?: string; tts_outcome?: string; tts_http_status?: number } }
  type Timing = { turn: number; stages_ms: Record<string,number>; speech_end_to_audio_socket_ms?: number; error?: string }
  let status = $state<Status>()
  let scenario = $state('single')
  let messages = $state<string[]>([])
  let run = $state<Run>()
  let runs = $state<Run[]>([])
  let turns = $state<Turn[]>([])
  let timings = $state<Timing[]>([])
  let error = $state('')
  let busy = $state(false)
  let cancelled = $state(false)
  let now = $state(Date.now())
  let requestKey = ''
  let priorInput = ''
  let refreshing = false
  let version = 0

  function setScenario(id: string) {
    scenario = id
    messages = [...(status?.scenarios.find(s => s.id === id)?.messages ?? [''])]
  }
  async function settings() {
    status = await api<Status>('/api/lab/status')
    if (!messages.length) setScenario(scenario)
  }
  async function list() {
    const rows = await api<Page<Run>>('/api/lab/runs?page_size=10')
    runs = rows.items
    if (!run && runs.length) await select(runs[0])
  }
  async function select(selected: Run) {
    if (run?.id !== selected.id) { turns = []; timings = []; version++ }
    run = selected
    cancelled = false
    await refreshRun(true)
  }
  async function refreshRun(force = false) {
    const id = run?.id
    if (!id || !force && run?.status !== 'RUNNING' || refreshing) return
    const current = version
    refreshing = true
    try {
      const next = await api<Run>('/api/lab/runs/' + id)
      if (current !== version) return
      run = next
      if (next.call_id && next.kind === 'ai') {
        const base = '/api/agent/calls/' + encodeURIComponent(next.call_id)
        const [newTurns, reports] = await Promise.allSettled([
          api<Turn[]>(base + '/turns'),
          api<{ turns: Timing[] }>(base + '/diagnostics?summary=1')
        ])
        if (current === version) {
          if (newTurns.status === 'fulfilled') turns = newTurns.value
          if (reports.status === 'fulfilled') timings = reports.value.turns
        }
      }
      if (next.status !== 'RUNNING') { cancelled = false; void list().catch(failure => { error = detail(failure) }) }
    } catch (failure) { error = detail(failure) }
    finally { refreshing = false }
  }
  async function start(kind: string) {
    busy = true
    error = ''
    const body = { kind, scenario: kind === 'ai' ? scenario : '', messages: kind === 'ai' ? [...messages] : [] }
    if (!requestKey || JSON.stringify(body) !== priorInput) { requestKey = crypto.randomUUID(); priorInput = JSON.stringify(body) }
    try {
      const next = await api<Run>('/api/lab/runs', json('POST', body, {'Idempotency-Key': requestKey}))
      requestKey = ''
      await select(next)
      await list()
    } catch (failure) { error = detail(failure) }
    finally { busy = false }
  }
  async function cancel() {
    if (!run) return
    cancelled = true
    try { await api('/api/lab/runs/' + run.id + '/cancel', { method: 'POST' }) }
    catch (failure) { error = detail(failure); cancelled = false }
  }
  onMount(() => {
    Promise.all([settings(), list()]).catch(failure => { error = detail(failure) })
    const timer = window.setInterval(() => { now = Date.now(); if (!document.hidden) void refreshRun() }, 1250)
    return () => window.clearInterval(timer)
  })
</script>

<div class="workspace lab-workspace">
  <section class="panel">
    <div class="panel-heading"><h2>Demo Lab</h2></div>
    <div class="lab-content">
      {#if !status}<p class="subtle">Loading lab status…</p>{/if}
      {#if status && !status.enabled}<p class="subtle">Set DEMO_ENABLED=1 and recreate the lab services to enable synthetic SIP calls.</p>{/if}
      <form class="lab-content" onsubmit={event => { event.preventDefault(); void start('ai') }}>
        <label>AI scenario
          <select value={scenario} onchange={event => setScenario(event.currentTarget.value)}>
            {#each status?.scenarios ?? [] as item (item.id)}<option value={item.id}>{item.label}</option>{/each}
          </select>
        </label>
        {#each messages as _, index (index)}
          <label>Caller message {index + 1}
            <textarea rows="2" maxlength="140" required bind:value={messages[index]}></textarea>
          </label>
        {/each}
        {#if scenario === 'custom'}
          <div class="download-actions">
            <button class="secondary" type="button" disabled={messages.length >= 10} onclick={() => { messages = [...messages, ''] }}>Add turn</button>
            <button class="secondary" type="button" disabled={messages.length <= 1} onclick={() => { messages = messages.slice(0, -1) }}>Remove last turn</button>
          </div>
        {/if}
        <p class="subtle">Kokoro generates the caller speech. The call uses SIP/RTP to extension 7000.</p>
        <button class="primary" disabled={!status?.enabled || !status.ava_configured || busy || run?.status === 'RUNNING'}>Run Demo</button>
      </form>
      <h3>Automated SIP/RTP Test — Synthetic Caller Audio</h3>
      <p class="subtle">Asterisk {status?.asterisk.state ?? 'checking'} · 9101 → 9102</p>
      <button class="secondary" onclick={() => start('sip')} disabled={!status?.enabled || busy || run?.status === 'RUNNING'}>Run SIP/RTP test</button>
      <button class="secondary" onclick={() => settings().catch(failure => { error = detail(failure) })}>Refresh contacts</button>
      <ul class="contacts">
        {#each status?.contacts ?? [] as contact (contact.extension)}<li>{contact.extension} · {contact.state}</li>{/each}
      </ul>
      <details><summary>MicroSIP setup</summary><p>Use UDP at {status?.sip_host ?? '127.0.0.1'}:{status?.sip_port ?? '15060'}. Use your assigned extension (1001–1008) as the username and its local password. Allow PCMU or PCMA.</p></details>
      {#if error}<p class="error" role="alert">{error}</p>{/if}
    </div>
  </section>

  <section class="panel">
    <div class="panel-heading"><h2>Run results</h2></div>
    <div class="lab-content">
      {#if runs.length}
        <label>Recent runs
          <select value={run?.id} onchange={event => { const id = event.currentTarget.value; const selected = runs.find(item => item.id === id); if (selected) void select(selected) }}>
            {#each runs as item (item.id)}<option value={item.id}>{item.kind.toUpperCase()} · {localTime(item.started_ms)} · {item.status}</option>{/each}
          </select>
        </label>
      {/if}
      {#if run}
        <p aria-live="polite"><strong>{run.status}</strong> · {run.stage}{run.turn ? ' · Turn ' + run.turn : ''} · {Math.max(0, ((run.ended_ms || now) - run.started_ms) / 1000).toFixed(1)} s</p>
        {#if run.status === 'RUNNING'}<button class="secondary" onclick={cancel} disabled={cancelled}>{cancelled ? 'Cancelling…' : 'Cancel'}</button>{/if}
        {#if run.error}<p class="error">{run.error}</p>{/if}
        {#if run.evidence.requested_voice}<p class="subtle">Caller voice {run.evidence.requested_voice} · GPUStack {run.evidence.tts_outcome}{run.evidence.tts_http_status ? ' · HTTP ' + run.evidence.tts_http_status : ''}</p>{/if}
        {#if run.evidence.caller_rtp_frames}<p class="subtle">Speech-bearing RTP frames received · Caller {run.evidence.caller_rtp_frames}{run.evidence.receiver_rtp_frames ? ' · Receiver ' + run.evidence.receiver_rtp_frames : ''}</p>{/if}
        {#if run.evidence.post_call_status}<p>Post-call transcription {run.evidence.post_call_status}</p>{/if}
        {#if run.call_id}
          {#if run.ended_ms && run.evidence.post_call_status}
            <audio controls preload="metadata" aria-label="Final demo recording" src={'/api/calls/' + run.call_id + '/audio'}></audio>
          {/if}
          <div class="download-actions">
            <a href={'#history/' + run.call_id}>Call History record</a>
            {#if run.kind === 'ai'}<a href={'#diagnostics/' + run.call_id}>Full conversation diagnostics</a>{/if}
          </div>
        {/if}
        <ol class="lab-turns">
          {#each turns as turn (turn.turn)}
            {const measured = $derived(timings.find(entry => entry.turn === turn.turn))}
            <li>
              <strong>{turn.turn ? 'Turn ' + turn.turn : 'Greeting'}</strong>
              {#if turn.customer}<p><strong>Caller</strong> {turn.customer}</p>{/if}
              {#if turn.assistant}<p><strong>AI Voice Agent</strong> {turn.assistant}</p>{/if}
              {#if measured?.speech_end_to_audio_socket_ms !== undefined}<p class="subtle">Speech end to AudioSocket {timing(measured.speech_end_to_audio_socket_ms)}</p>{/if}
              {#if run.evidence.caller_tx_end_to_rtp_receive_ms?.[turn.turn - 1] != null}
                <p class="subtle">Caller send end to RTP receive {timing(run.evidence.caller_tx_end_to_rtp_receive_ms![turn.turn - 1] ?? undefined)}</p>
              {/if}
            </li>
          {/each}
        </ol>
      {:else}
        <p class="empty">Run a scenario to see its conversation and recording.</p>
      {/if}
    </div>
  </section>
</div>
