<script lang="ts">
  import { onMount } from 'svelte'
  import VoiceAgent from './VoiceAgent.svelte'
  import VoiceProfiles from './VoiceProfiles.svelte'
  import Pagination from './Pagination.svelte'
  import HistoryFilters from './HistoryFilters.svelte'
  import DemoLab from './DemoLab.svelte'
  import ProviderPanel from './ProviderPanel.svelte'
  import MCPPanel from './MCPPanel.svelte'
  import { emptyFilters, query, type Page, type Filters } from './lab-api'

  type Call = { id: string; source: 'sip' | 'upload'; caller?: string; callee?: string; started: number; answered?: number; ended?: number; duration_seconds: number; status: string }
  type Job = { job_id: number; model: string; status: string; legacy: boolean }
  type Segment = { segment_id: number; index: number; start_ms: number; end_ms: number; status: string; text: string; error?: string; attempts: number }
  type Progress = { total: number; completed: number; failed: number; pending: number; processing: number; percent: number }
  type Transcript = Partial<Job> & { status: string; text?: string; error?: string; progress?: Progress; segments?: Segment[]; incomplete?: boolean }
  type Settings = { models: string[]; default_model: string; max_recording_seconds: number; chunk_seconds: number; upload_max_bytes: number }
  type Service = { state: string; conversation?: string; ari?: string; media?: string }
  type System = { backend: string; stt: string; asterisk: Service; ava: Service }
  let calls = $state<Call[]>([])
  let selected = $state<Call | null>(null)
  let selectedID = $state('')
  let transcript = $state<Transcript | null>(null)
  const progress = $derived(transcript?.progress)
  let jobs = $state<Job[]>([])
  let jobID = $state(0)
  let settings = $state<Settings | null>(null)
  let newModel = $state('')
  let player = $state<HTMLAudioElement>()
  let system = $state<System | null>(null)
  let pageNumber = $state(1)
  let pageSize = $state(10)
  let history = $state<Page<Call>>()
  let filters = $state<Filters>(emptyFilters())
  const sections = [['overview','Overview'],['history','Call History'],['studio','Audio Studio'],['agent','AI Voice Agent'],['demo','Demo Lab'],['diagnostics','Diagnostics'],['settings','Settings']]
  let route = $state('overview')
  let routeID = $state('')
  let loading = $state(true)
  let error = $state('')
  let uploadError = $state('')
  let actionError = $state('')
  let uploading = $state(false)
  let retrying = $state(false)
  let selectionRequest = 0
  let listRequest = 0
  let refreshing = false
  let submission: { call: string; model: string; key: string } | undefined

  const labels: Record<string, string> = {
    HEALTHY: 'Healthy', CONFIGURED: 'Configured', DISABLED: 'Disabled', NOT_CONFIGURED: 'Not configured',
    UNAVAILABLE: 'Unavailable', AUTH_FAILED: 'Authentication failed', DEGRADED: 'Degraded',
    PENDING: 'Pending', PROCESSING: 'Processing', COMPLETED: 'Completed', FAILED: 'Failed',
    CONNECTED: 'Connected', LISTENING: 'Listening', NOT_READY: 'Not ready'
  }
  const label = (state: string) => labels[state] ?? state
  const time = (stamp: number) => new Date(stamp * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
  const title = (call: Call) => call.source === 'upload' ? 'Audio upload' : call.caller + ' → ' + call.callee
  const path = (id: string) => '/api/calls/' + encodeURIComponent(id)
  const jobPath = (id: string, job: number) => path(id) + '/jobs/' + job
  const timestamp = (ms: number) => {
    const whole = Math.floor(ms / 1000)
    const hours = Math.floor(whole / 3600)
    const minutes = Math.floor(whole / 60) % 60
    const seconds = whole % 60
    return [hours || null, minutes, seconds].filter(value => value !== null)
      .map(value => String(value).padStart(2, '0')).join(':') + '.' + String(ms % 1000).padStart(3, '0')
  }

  async function request<T>(url: string, init?: RequestInit): Promise<T> {
    const response = await fetch(url, { ...init, signal: AbortSignal.timeout(15000) })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new Error(body.error ?? 'Request failed (HTTP ' + response.status + ')')
    }
    return response.json()
  }

  function message(error: unknown) {
    return error instanceof Error ? error.message : 'Request failed'
  }

  async function refreshSelection(id: string) {
    const version = ++selectionRequest
    const currentJob = jobID
    const [record, result, versions] = await Promise.all([
      request<Call>(path(id)),
      request<Transcript>(currentJob ? jobPath(id, currentJob) : path(id) + '/transcript'),
      request<Job[]>(path(id) + '/jobs')
    ])
    if (version === selectionRequest && selectedID === id && jobID === currentJob) {
      selected = record
      transcript = result
      jobs = versions
    }
  }

  async function select(call: Call) {
    selectedID = call.id
    selected = call
    jobID = 0
    jobs = []
    newModel = settings?.default_model || ''
    transcript = null
    actionError = ''
    try { await refreshSelection(call.id) }
    catch (error) { if (selectedID === call.id) actionError = message(error) }
  }

  async function switchJob(id: number) {
    jobID = id
    transcript = null
    actionError = ''
    try { await refreshSelection(selectedID) }
    catch (failure) { actionError = message(failure) }
  }

  async function loadSettings() {
    settings = await request<Settings>('/api/transcriptions/settings')
    newModel ||= settings.default_model
  }

  async function loadCalls() {
    const version = ++listRequest
    const records = await request<Page<Call>>('/api/history/calls?' + query(pageNumber,pageSize,filters))
    if (version === listRequest) { calls = records.items; history = records }
  }

  async function refresh() {
    if (refreshing) return
    refreshing = true
    try {
      const results = await Promise.allSettled([
        (route === 'overview' || !system) ? request<System>('/api/system/status').then(value => { system = value }).catch(error => { system = null; throw error }) : Promise.resolve(),
        ['overview','history'].includes(route) ? loadCalls() : Promise.resolve(),
        settings ? Promise.resolve() : loadSettings(),
        route === 'history' && selectedID && (!transcript || ['PENDING','PROCESSING'].includes(transcript.status)) ? refreshSelection(selectedID) : Promise.resolve()
      ])
      const failure = results.find(result => result.status === 'rejected')
      error = failure?.status === 'rejected' ? message(failure.reason) : ''
    } finally { loading = false; refreshing = false }
  }

  function page(number: number) {
    pageNumber = Math.max(1, number)
    loadCalls().catch(failure => { error = message(failure) })
  }

  async function upload(event: SubmitEvent) {
    event.preventDefault()
    const form = event.currentTarget as HTMLFormElement
    uploading = true
    uploadError = ''
    try {
      const call = await request<Call>('/api/transcriptions/upload', { method: 'POST', body: new FormData(form) })
      form.reset()
      pageNumber = 1
      await select(call)
      window.location.hash = 'history/' + call.id
      await loadCalls()
    } catch (failure) { uploadError = message(failure) }
    finally { uploading = false }
  }

  async function changeJob(id: string, route: string, init?: RequestInit) {
    retrying = true
    actionError = ''
    try {
      const job = await request<{job_id: number}>(route, { method: 'POST', ...init })
      if (selectedID === id) await switchJob(job.job_id)
      await loadCalls()
    } catch (failure) { if (selectedID === id) actionError = message(failure) }
    finally { retrying = false }
  }

  function retry(id: string, job?: number, index?: number) {
    const route = job ? jobPath(id, job) + (index === undefined ? '/retry' : '/segments/' + index + '/retry') : path(id) + '/transcribe'
    return changeJob(id, route)
  }

  async function queueVersion(id: string) {
    if (!submission || submission.call !== id || submission.model !== newModel) {
      submission = { call: id, model: newModel, key: crypto.randomUUID() }
    }
    await changeJob(id, path(id) + '/jobs', {
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': submission.key },
      body: JSON.stringify({ model: newModel })
    })
    if (!actionError) submission = undefined
  }

  async function seek(ms: number) {
    if (!player) return
    player.currentTime = ms / 1000
    try { await player.play() }
    catch (failure) { actionError = message(failure) }
  }

  onMount(() => {
    const navigate = () => {
      const [tab, id] = window.location.hash.slice(1).split('/')
      route = tab === 'upload' ? 'studio' : tab === 'agent-title' ? 'agent' : sections.some(([key]) => key === tab) ? tab : 'overview'
      routeID = id ?? ''
      if (route === 'history' && routeID && routeID !== selectedID) {
        request<Call>(path(routeID)).then(call => { if (routeID === call.id) void select(call) }).catch(failure => { error = message(failure) })
      }
      void refresh()
    }
    window.addEventListener('hashchange', navigate)
    navigate()
    const timer = window.setInterval(() => { if (!document.hidden) void refresh() }, 5000)
    return () => { window.clearInterval(timer); window.removeEventListener('hashchange', navigate) }
  })
</script>

<header class="masthead">
  <div class="shell header-content">
    <h1>AI Call Center</h1>
    <nav aria-label="Dashboard navigation">
      {#each sections as [key, name] (key)}
        <a href={'#' + key} aria-current={route === key ? 'page' : undefined}>{name}</a>
      {/each}
    </nav>
  </div>
</header>

<main class="shell">
  <section aria-labelledby="system-title" hidden={route !== 'overview'}>
    <h2 id="system-title">System status</h2>
    <dl class="status-grid">
      <div><dt>Backend</dt><dd class={{ good: system?.backend === 'HEALTHY' }}>{label(system?.backend ?? (loading ? 'Checking…' : 'UNAVAILABLE'))}</dd></div>
      <div><dt>Asterisk</dt><dd class={{ good: system?.asterisk.state === 'HEALTHY' }}>{label(system?.asterisk.state ?? '—')}</dd></div>
      <div><dt>GPUStack STT</dt><dd class={{ good: system?.stt === 'CONFIGURED' }}>{label(system?.stt ?? '—')}</dd></div>
      <div><dt>AVA Core</dt><dd class={{ good: system?.ava.state === 'HEALTHY' }}>{label(system?.ava.state ?? '—')}</dd>
        {#if system?.ava.conversation}
          <dd class="subtle">Conversation {label(system.ava.conversation).toLowerCase()}</dd>
        {/if}
        {#if system?.ava.ari && system?.ava.media}
          <dd class="subtle">ARI {label(system.ava.ari).toLowerCase()} · Media {label(system.ava.media).toLowerCase()}</dd>
        {/if}
      </div>
    </dl>
  </section>

  {#if error}<p role="alert" class="error">{error}</p>{/if}

  {#if route === 'overview'}
    <section class="panel panel-heading">
      <h2>Recent calls</h2>
      <ul>{#each calls.slice(0, 5) as call (call.id)}<li><a href={'#history/' + call.id}>{title(call)}</a> · {time(call.started)} · {label(call.status)}</li>{/each}</ul>
      <ProviderPanel compact />
    </section>
  {/if}
  <div class="workspace" hidden={route !== 'history'}>
    <section class="panel history" aria-labelledby="history-title">
      <div class="panel-heading"><h2 id="history-title">Call history</h2></div>
      <HistoryFilters models={settings?.models} apply={values => { filters = values; page(1) }} />
      {#if calls.length}
        <div class="table-wrap">
          <table>
            <thead><tr><th scope="col">Recording</th><th scope="col">Started</th><th scope="col">Duration</th><th scope="col">Status</th></tr></thead>
            <tbody>
              {#each calls as call (call.id)}
                <tr class={{ active: selectedID === call.id }}>
                  <td><button class="recording-link" onclick={() => select(call)} aria-pressed={selectedID === call.id}>{title(call)}<small>{call.id}</small></button></td>
                  <td>{time(call.started)}</td>
                  <td>{call.duration_seconds ? call.duration_seconds.toFixed(1) + ' s' : '—'}</td>
                  <td><span class="badge" data-state={call.status}>{label(call.status)}</span></td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {:else}
        <p class="empty">{loading ? 'Loading recordings…' : 'No recordings on this page. Place an internal call or upload an audio file.'}</p>
      {/if}
      <Pagination data={history} size={pageSize} navigate={page} resize={size => { pageSize = size; page(1) }} />
    </section>

    <section class="panel detail" aria-labelledby="details-title">
      <div class="panel-heading"><h2 id="details-title">Recording details</h2></div>
      {#if selected}
        <div class="detail-body">
          <h3>{title(selected)}</h3>
          <p class="subtle">{time(selected.started)}{selected.duration_seconds ? ' · ' + selected.duration_seconds.toFixed(2) + ' s' : ''}</p>
          {#key selected.id}
            <audio bind:this={player} controls preload="metadata" src={path(selected.id) + '/audio'} aria-label="Original recording"></audio>
          {/key}
          <a class="download" href={path(selected.id) + '/audio?download=1'}>Download original</a>
          {#if settings?.models.length}
            <div class="job-controls">
              <label>New job model
                <select bind:value={newModel}>
                  <option value="" disabled>Select a model</option>
                  {#each settings.models as name (name)}<option value={name}>{name}</option>{/each}
                </select>
              </label>
              <button class="secondary" onclick={() => selected && queueVersion(selected.id)}
                disabled={retrying || !newModel || selected.status === 'PROCESSING' || selected.status === 'PENDING'}>Start new transcription</button>
            </div>
          {/if}
          {#if jobs.length > 1}
            <label class="result-selector">Transcript version
              <select value={jobID} onchange={(event) => switchJob(Number(event.currentTarget.value))}>
                <option value={0}>Latest result</option>
                {#each jobs as version (version.job_id)}
                  <option value={version.job_id}>#{version.job_id} · {version.model || 'Model unknown'} · {label(version.status)}</option>
                {/each}
              </select>
            </label>
          {/if}
          <div class="transcript-header">
            <h3>Transcript</h3>
            <span class="badge" data-state={transcript?.status ?? selected.status}>
              {transcript?.incomplete && transcript.progress?.completed ? 'Partial' : label(transcript?.status ?? selected.status)}
            </span>
          </div>
          {#if transcript?.job_id}
            <p class="subtle">Job #{transcript.job_id} · {transcript.model || 'Model unknown'}</p>
          {/if}
          {#if progress?.total}
            <div class="job-progress" aria-live="polite">
              <p>{progress.completed}/{progress.total} segments completed ({progress.percent}%){progress.failed ? ' · ' + progress.failed + ' failed' : ''}</p>
              <progress aria-label="Completed segments" value={progress.completed} max={progress.total}></progress>
            </div>
          {/if}
          {#if transcript?.status === 'COMPLETED' || (transcript?.incomplete && transcript.text)}
            <p class="transcript" aria-live="polite">{transcript.text === '' ? 'GPUStack returned an empty transcript.' : transcript.text}</p>
          {/if}
          {#if transcript?.error}
            <p class="error" aria-live="polite">{transcript.error}</p>
          {/if}
          {#if transcript?.status === 'FAILED' || transcript?.status === 'NOT_CONFIGURED'}
            <button class="secondary" onclick={() => selected && retry(selected.id, transcript?.job_id)} disabled={retrying}>
              {retrying ? 'Queuing…' : transcript.progress?.failed ? 'Retry Failed Segments' : 'Retry transcription'}
            </button>
          {/if}
          {#if transcript?.job_id && (transcript.status === 'COMPLETED' || transcript.progress?.completed)}
            <div class="download-actions">
              <a href={jobPath(selected.id, transcript.job_id) + '/export/txt'}>Export TXT</a>
              <a href={jobPath(selected.id, transcript.job_id) + '/export/json'}>Export JSON</a>
            </div>
          {/if}
          {#if transcript?.segments?.length}
            <h3>Segments</h3>
            <ol class="segments">
              {#each transcript.segments as segment (segment.segment_id)}
                <li>
                  <div class="segment-heading">
                    <button class="recording-link" onclick={() => seek(segment.start_ms)} aria-label={'Seek to ' + timestamp(segment.start_ms)}>
                      {timestamp(segment.start_ms)} – {timestamp(segment.end_ms)}
                    </button>
                    <span class="badge" data-state={segment.status}>{label(segment.status)}</span>
                  </div>
                  {#if segment.text}<p class="transcript">{segment.text}</p>{/if}
                  {#if segment.error}<p class="error">{segment.error}</p>{/if}
                  {#if segment.status === 'FAILED' && transcript.status === 'FAILED'}
                    <button class="secondary" onclick={() => selected && retry(selected.id, transcript?.job_id, segment.index)} disabled={retrying}>Retry segment {segment.index + 1}</button>
                  {/if}
                </li>
              {/each}
            </ol>
          {/if}
          {#if actionError}<p role="alert" class="error">{actionError}</p>{/if}
        </div>
      {:else}
        <p class="empty">Select a recording to listen and view its transcript.</p>
      {/if}
    </section>
  </div>

  <section class="panel upload" id="upload" aria-labelledby="upload-title" hidden={route !== 'studio'}>
    <div>
      <h2 id="upload-title">Audio upload test</h2>
      <p class="subtle" id="upload-formats">WAV, MP3, FLAC or Ogg.{settings ? ' Maximum ' + timestamp(settings.max_recording_seconds * 1000).replace('.000', '') + ' and ' + settings.upload_max_bytes / 1048576 + ' MiB.' : ''}</p>
    </div>
    <form onsubmit={upload} enctype="multipart/form-data">
      <input type="file" name="file" accept=".wav,.mp3,.flac,.ogg" aria-label="Audio file" aria-describedby="upload-formats" required />
      {#if settings?.models.length}
        <label>STT model
          <select name="model" value={settings.default_model} required>
            <option value="" disabled>Select a model</option>
            {#each settings.models as name (name)}<option value={name}>{name}</option>{/each}
          </select>
        </label>
      {/if}
      <button class="primary" type="submit" disabled={uploading}>{uploading ? 'Uploading…' : 'Upload and transcribe'}</button>
    </form>
    {#if uploadError}<p role="alert" class="error">{uploadError}</p>{/if}
  </section>
  {#if ['agent','diagnostics'].includes(route)}<VoiceAgent target={routeID} mode={route} models={settings?.models ?? []} />{/if}
  {#if route === 'demo'}<DemoLab />{/if}
  {#if route === 'settings'}<VoiceProfiles /><ProviderPanel /><MCPPanel />{/if}
</main>
