<script lang="ts">
  import { emptyFilters, humanExtensions, type Filters } from './lab-api'
  let { apply, agent = false, models = [] }: { apply: (filters: Filters) => void; agent?: boolean; models?: string[] } = $props()
  let current = $state(emptyFilters())
</script>
<form class="history-filters" onsubmit={event => { event.preventDefault(); apply({ ...current }) }}>
  <label>Call ID or extension<input type="search" bind:value={current.q} maxlength="80" /></label>
  <label>Call type
    <select bind:value={current.type}>
      <option value="">All</option>
      {#if !agent}<option value="human">Human-to-Human</option><option value="upload">Audio Upload</option>{/if}
      <option value="ai">Human-to-AI</option><option value="demo">Automated Demo</option>
    </select>
  </label>
  <label>Transcription
    <select bind:value={current.status}>
      <option value="">All statuses</option>
      {#each ['PENDING','PROCESSING','COMPLETED','FAILED','NOT_CONFIGURED'] as status (status)}
        <option value={status}>{status.replaceAll('_',' ').toLowerCase()}</option>
      {/each}
    </select>
  </label>
  <label>Caller
    <select bind:value={current.caller}><option value="">All</option>
      {#each [...humanExtensions, '9101', '9102'] as ext (ext)}<option value={ext}>{ext}</option>{/each}
    </select>
  </label>
  {#if !agent}
    <label>Callee
      <select bind:value={current.callee}><option value="">All</option>
        {#each [...humanExtensions, '7000', '9101', '9102'] as ext (ext)}<option value={ext}>{ext}</option>{/each}
      </select>
    </label>
  {/if}
  <label>STT model
    <select bind:value={current.model}><option value="">All</option>
      {#each models as model (model)}<option value={model}>{model}</option>{/each}
    </select>
  </label>
  <label>From (UTC)<input type="date" bind:value={current.from} /></label>
  <label>To (UTC)<input type="date" bind:value={current.to} /></label>
  <button class="secondary" type="submit">Apply filters</button>
  <button class="secondary" type="button" onclick={() => { current = emptyFilters(); apply(current) }}>Reset</button>
</form>
