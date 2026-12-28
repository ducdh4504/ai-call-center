<script lang="ts">
  import { onMount } from 'svelte'
  import { api, detail, json, localTime } from './lab-api'

  type Tool = { name: string; description: string; parameters: { properties: Record<string, unknown> } }
  type State = {
    status: { enabled: boolean; configured: boolean; reachable: boolean; authenticated: boolean; discovered: boolean;
      server?: string; server_version?: string; protocol?: string; synced_ms?: number; verified_ms?: number; error_code?: string }
    tools: Tool[]
    feedback_enabled: boolean
  }
  let data = $state<State>()
  let busy = $state(false)
  let error = $state('')

  async function read(action = '') {
    busy = true
    error = ''
    try {
      data = await api<State>('/api/aau/' + (action || 'status'), action ? json('POST', {}) : undefined, 17000)
    } catch (failure) {
      error = detail(failure)
    } finally {
      busy = false
    }
  }
  onMount(() => { void read() })
</script>

<section class="panel">
  <div class="panel-heading"><h2>AAU knowledge provider</h2></div>
  <div class="consultation-body">
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    {#if data}
      <dl class="mcp-status">
        <div><dt>Mode</dt><dd>{data.status.enabled ? (data.status.configured ? 'Configured' : 'Missing configuration') : 'Disabled'}</dd></div>
        <div><dt>Reachability</dt><dd>{data.status.reachable ? 'Reached' : 'Unverified'}</dd></div>
        <div><dt>Authentication</dt><dd>{data.status.authenticated ? 'Verified' : 'Unverified'}</dd></div>
        <div><dt>Discovery</dt><dd>{data.status.discovered ? data.tools.length + ' approved tools' : 'Unavailable'}</dd></div>
        <div><dt>Protocol and server</dt><dd>{[data.status.protocol, data.status.server, data.status.server_version].filter(Boolean).join(' · ') || '—'}</dd></div>
        <div><dt>Last successful sync</dt><dd>{localTime(data.status.synced_ms)}</dd></div>
        <div><dt>Last read-only verification</dt><dd>{localTime(data.status.verified_ms)}</dd></div>
        <div><dt>Local operator feedback</dt><dd>{data.feedback_enabled ? 'Enabled' : 'Disabled'}</dd></div>
      </dl>
      {#if data.status.error_code}<p class="subtle">{data.status.error_code.replaceAll('_', ' ')}</p>{/if}
      <div class="download-actions">
        <button class="secondary" disabled={busy || !data.status.configured} onclick={() => read('refresh')}>Refresh discovery</button>
        <button class="secondary" disabled={busy || !data.tools.some(tool => tool.name === 'aau_match_academy_by_goal')} onclick={() => read('verify')}>Verify public academy lookup</button>
      </div>
      {#if data.tools.length}
        <details><summary>Approved tool schemas</summary>
          <ul>{#each data.tools as tool (tool.name)}<li><strong>{tool.name}</strong><br />{tool.description}<br /><span class="subtle">{Object.keys(tool.parameters.properties).join(', ')}</span></li>{/each}</ul>
        </details>
      {/if}
    {:else if busy}<p class="subtle">Loading AAU status…</p>{/if}
  </div>
</section>

<style>
  .consultation-body { display: grid; gap: .75rem; padding: 1rem; }
  .mcp-status { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit,minmax(11rem,1fr)); }
</style>
