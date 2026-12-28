<script lang="ts">
  import { onMount } from 'svelte'
  import { api, detail, json, localTime, timing } from './lab-api'
  type Test = { id: number; started_ms: number; elapsed_ms: number; http_status?: number; status: string; error?: string; output?: string; media_type?: string }
  type Model = { role: string; model: string; configured: boolean; reachability: string; checked_at_ms?: number; state: string; last_test?: Test }
  let { compact = false }: { compact?: boolean } = $props()
  let models = $state<Model[]>([])
  let input = $state<Record<string,string>>({})
  let running = $state('')
  let error = $state('')
  let loaded = $state(false)
  const key = (m: Model) => m.role + ':' + m.model

  async function load(probe = false) {
    if (probe) running = 'reach'
    try {
      models = await api<Model[]>(
        probe ? '/api/providers/reachability' : '/api/providers',
        probe ? { method: 'POST' } : undefined,
        14000
      )
      error = ''
    } catch (failure) { error = detail(failure) }
    finally { loaded = true; if (probe) running = '' }
  }

  async function verify(model: Model) {
    running = key(model)
    error = ''
    try {
      await api<Test>('/api/providers/test', json('POST', {role: model.role, model: model.model, text: input[key(model)] || ''}), 57000)
      await load()
    } catch (failure) { error = detail(failure) }
    finally { running = '' }
  }
  onMount(() => { void load() })
</script>

<section class={{ panel: !compact }} aria-labelledby="provider-heading">
  <div class="panel-heading provider-heading">
    <h2 id="provider-heading">Model health</h2>
    {#if !compact}<button class="secondary" onclick={() => load(true)} disabled={!!running}>{running === 'reach' ? 'Checking…' : 'Check reachability'}</button>{/if}
  </div>
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  {#if !loaded}<p class="empty">Loading model status…</p>{/if}
  <div class="provider-grid">
    {#each models as model (key(model))}
      <article class="provider-card">
        <h3>{model.role.toUpperCase()} · {model.model}</h3>
        <p class="subtle">{model.state.replaceAll('_',' ')} · {model.reachability.toLowerCase()}{model.checked_at_ms ? ' · ' + localTime(model.checked_at_ms) : ''}</p>
        {#if model.last_test}
          <p class="subtle">Last inference {localTime(model.last_test.started_ms)} · {model.last_test.status} · {timing(model.last_test.elapsed_ms)}{model.last_test.http_status ? ' · HTTP ' + model.last_test.http_status : ''}</p>
        {/if}
        {#if !compact}
          {#if model.last_test?.error}<p class="error">{model.last_test.error}</p>{/if}
          {#if model.last_test?.output}<p class="transcript">{model.last_test.output}</p>{/if}
          {#if model.last_test?.media_type}<audio controls preload="metadata" aria-label="Synthesized test speech" src={'/api/providers/tests/' + model.last_test.id + '/audio'}></audio>{/if}
          {#if model.role !== 'stt'}
            <label>Vietnamese test text <input maxlength="140" bind:value={input[key(model)]} placeholder="Use the default prompt" /></label>
          {:else}
            <p class="subtle">Uses a short synthetic Vietnamese speech fixture.</p>
          {/if}
          <button class="secondary" onclick={() => verify(model)} disabled={!model.configured || !!running}>
            {running === key(model) ? 'Testing…' : 'Test ' + model.role.toUpperCase()}
          </button>
        {/if}
      </article>
    {/each}
  </div>
</section>
