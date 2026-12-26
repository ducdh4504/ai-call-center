<script lang="ts">
  import { onMount } from 'svelte'

  type Call = { id: string; source: 'sip' | 'upload'; caller?: string; callee?: string; started: number; answered?: number; ended?: number; duration_seconds: number; status: string }
  type Transcript = { status: string; text?: string; error?: string }
  type Service = { state: string; conversation?: string; ari?: string; media?: string }
  type System = { backend: string; stt: string; asterisk: Service; ava: Service }
  let calls = $state<Call[]>([])
  let selected = $state<Call | null>(null)
  let selectedID = $state('')
  let transcript = $state<Transcript | null>(null)
  let system = $state<System | null>(null)
  let offset = $state(0)
  let loading = $state(true)
  let error = $state('')
  let uploadError = $state('')
  let actionError = $state('')
  let uploading = $state(false)
  let retrying = $state(false)
  let selectionRequest = 0
  let listRequest = 0
  let refreshing = false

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
    const [record, result] = await Promise.all([
      request<Call>(path(id)), request<Transcript>(path(id) + '/transcript')
    ])
    if (version === selectionRequest && selectedID === id) {
      selected = record
      transcript = result
    }
  }

  async function select(call: Call) {
    selectedID = call.id
    selected = call
    transcript = null
    actionError = ''
    try { await refreshSelection(call.id) }
    catch (error) { if (selectedID === call.id) actionError = message(error) }
  }

  async function loadCalls() {
    const version = ++listRequest
    const records = await request<Call[]>('/api/calls?offset=' + offset)
    if (version === listRequest) calls = records
  }

  async function refresh() {
    if (refreshing) return
    refreshing = true
    try {
      const results = await Promise.allSettled([
        request<System>('/api/system/status').then(value => { system = value }).catch(error => { system = null; throw error }),
        loadCalls(),
        selectedID ? refreshSelection(selectedID) : Promise.resolve()
      ])
      const failure = results.find(result => result.status === 'rejected')
      error = failure?.status === 'rejected' ? message(failure.reason) : ''
    } finally { loading = false; refreshing = false }
  }

  function page(change: number) {
    offset = Math.max(0, offset + change)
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
      offset = 0
      await select(call)
      await loadCalls()
    } catch (failure) { uploadError = message(failure) }
    finally { uploading = false }
  }

  async function retry(id: string) {
    retrying = true
    actionError = ''
    try {
      await request(path(id) + '/transcribe', { method: 'POST' })
      if (selectedID === id) await refreshSelection(id)
      await loadCalls()
    } catch (failure) { if (selectedID === id) actionError = message(failure) }
    finally { retrying = false }
  }

  onMount(() => {
    void refresh()
    const timer = window.setInterval(refresh, 3000)
    return () => window.clearInterval(timer)
  })
</script>

<header class="masthead">
  <div class="shell header-content">
    <h1>AI Call Center</h1>
    <a href="#upload">Test audio upload <span aria-hidden="true">↗</span></a>
  </div>
</header>

<main class="shell">
  <section aria-labelledby="system-title">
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

  <div class="workspace">
    <section class="panel history" aria-labelledby="history-title">
      <div class="panel-heading"><h2 id="history-title">Call history</h2></div>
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
      {#if offset || calls.length === 50}
        <div class="pager"><button disabled={!offset} onclick={() => page(-50)}>Previous</button><button disabled={calls.length < 50} onclick={() => page(50)}>Next</button></div>
      {/if}
    </section>

    <section class="panel detail" aria-labelledby="details-title">
      <div class="panel-heading"><h2 id="details-title">Recording details</h2></div>
      {#if selected}
        <div class="detail-body">
          <h3>{title(selected)}</h3>
          <p class="subtle">{time(selected.started)}</p>
          {#key selected.id}
            <audio controls preload="none" src={path(selected.id) + '/audio'} aria-label="Original recording"></audio>
          {/key}
          <a class="download" href={path(selected.id) + '/audio?download=1'}>Download original</a>
          <div class="transcript-header"><h3>Transcript</h3><span class="badge" data-state={transcript?.status ?? selected.status}>{label(transcript?.status ?? selected.status)}</span></div>
          {#if transcript?.status === 'COMPLETED'}
            <p class="transcript" aria-live="polite">{transcript.text === '' ? 'GPUStack returned an empty transcript.' : transcript.text}</p>
          {:else if transcript?.error}
            <p class="error" aria-live="polite">{transcript.error}</p>
          {/if}
          {#if transcript?.status === 'FAILED' || transcript?.status === 'NOT_CONFIGURED'}
            <button class="secondary" onclick={() => selected && retry(selected.id)} disabled={retrying}>{retrying ? 'Queuing…' : transcript.status === 'FAILED' ? 'Retry transcription' : 'Transcribe'}</button>
          {/if}
          {#if actionError}<p role="alert" class="error">{actionError}</p>{/if}
        </div>
      {:else}
        <p class="empty">Select a recording to listen and view its transcript.</p>
      {/if}
    </section>
  </div>

  <section class="panel upload" id="upload" aria-labelledby="upload-title">
    <div>
      <h2 id="upload-title">Audio upload test</h2>
      <p class="subtle" id="upload-formats">WAV, MP3, FLAC or Ogg. Use a 15–30 second speech sample.</p>
    </div>
    <form onsubmit={upload} enctype="multipart/form-data">
      <input type="file" name="file" accept=".wav,.mp3,.flac,.ogg" aria-label="Audio file" aria-describedby="upload-formats" required />
      <button class="primary" type="submit" disabled={uploading}>{uploading ? 'Uploading…' : 'Upload and transcribe'}</button>
    </form>
    {#if uploadError}<p role="alert" class="error">{uploadError}</p>{/if}
  </section>
</main>
