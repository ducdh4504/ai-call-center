<script lang="ts">
  import type { Page } from './lab-api'
  let { data, size, navigate, resize }: { data?: Page<unknown>; size: number; navigate: (page: number) => void; resize: (size: number) => void } = $props()
</script>

<div class="history-pager">
  <label>Rows per page
    <select value={size} onchange={event => resize(Number(event.currentTarget.value))}>
      {#each [5, 10, 20, 50, 100] as option (option)}<option value={option}>{option}</option>{/each}
    </select>
  </label>
  {#if data}
    <span class="subtle">{data.first}–{data.last} of {data.total} · Page {data.total_pages ? data.page : 0} of {data.total_pages}</span>
    <div class="pager">
      <button disabled={data.page <= 1} onclick={() => navigate(1)}>First</button>
      <button disabled={data.page <= 1} onclick={() => navigate(data.page - 1)}>Previous</button>
      <button disabled={data.page >= data.total_pages} onclick={() => navigate(data.page + 1)}>Next</button>
      <button disabled={data.page >= data.total_pages} onclick={() => navigate(data.total_pages)}>Last</button>
    </div>
  {/if}
</div>
