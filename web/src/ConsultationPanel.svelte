<script lang="ts">
  import { onMount } from 'svelte'
  import { api, detail, json, localTime, timing } from './lab-api'
  type Lookup = { cache: 'hit' | 'miss' | 'shared' | 'bypass'; cache_ms: number; cache_age_ms: number; upstream_ms: number }
  type Invocation = { id: number; turn: number; name: string; argument_fields: string; elapsed_ms?: number; status: string; code?: string; lookup?: Lookup }
  type Feedback = { turn: number; useful: boolean; reason: string; comment: string; updated_ms: number }
  type Consultation = { tool_calls: Invocation[]; feedback_enabled: boolean; feedback: Feedback[] }
  let { callID, turnNumbers, snapshot }: { callID: string; turnNumbers: number[]; snapshot?: Consultation } = $props()
  let turn = $state(0)
  let useful = $state('yes')
  let reason = $state('')
  let comment = $state('')
  let error = $state('')
  let saved = $state<Feedback>()
  let pending = $state(false)
  const reasons = [['incorrect_information', 'Incorrect information'], ['incomplete_response', 'Incomplete response'], ['wrong_tool', 'Wrong tool selection'], ['excessive_latency', 'Excessive latency']]
  const feedback = $derived(saved?.turn === turn ? saved : snapshot?.feedback.find(item => item.turn === turn))

  function selectTurn(value: number) {
    turn = value
    const prior = saved?.turn === value ? saved : snapshot?.feedback.find(item => item.turn === value)
    useful = prior?.useful === false ? 'no' : 'yes'
    reason = prior?.reason ?? ''
    comment = prior?.comment ?? ''
    error = ''
  }

  async function save() {
    pending = true
    error = ''
    try {
      saved = await api<Feedback>('/api/agent/calls/' + encodeURIComponent(callID) + '/feedback',
        json('POST', { turn, useful: useful === 'yes', reason, comment }))
    } catch (failure) {
      error = detail(failure)
    } finally {
      pending = false
    }
  }
  onMount(() => selectTurn(0))
</script>

{#if snapshot?.tool_calls.length}
  <h3>AAU tool calls</h3>
  <p class="subtle">Tool calls can overlap. Shared lookups show the same upstream execution.</p>
  <ul>
    {#each snapshot.tool_calls as invocation (invocation.id)}
      <li><strong>Turn {invocation.turn} · {invocation.name}</strong>
        <span class="subtle"> · {invocation.status} · Gateway elapsed {timing(invocation.elapsed_ms)}
          {invocation.code ? ' · ' + invocation.code.replaceAll('_',' ') : ''}</span>
        {#if invocation.argument_fields}<span class="subtle"> · Arguments: {invocation.argument_fields}</span>{/if}
        {#if invocation.lookup}
          <p class="subtle">
            Cache {invocation.lookup.cache}
            {#if invocation.lookup.cache !== 'bypass'} · Access {timing(invocation.lookup.cache_ms)}{/if}
            {#if invocation.lookup.cache === 'hit'} · Age {timing(invocation.lookup.cache_age_ms)}
            {:else if invocation.lookup.upstream_ms > 0} · Upstream {timing(invocation.lookup.upstream_ms)}
            {/if}
          </p>
        {/if}
      </li>
    {/each}
  </ul>
{/if}

{#if snapshot?.feedback_enabled}
  <details>
    <summary>Local operator feedback</summary>
    <form class="feedback" onsubmit={event => { event.preventDefault(); void save() }}>
      <label>Applies to
        <select value={turn} onchange={event => selectTurn(Number(event.currentTarget.value))}>
          <option value={0}>Conversation</option>
          {#each turnNumbers.filter(n => n > 0) as n (n)}<option value={n}>Turn {n}</option>{/each}
        </select>
      </label>
      <label>Assessment<select bind:value={useful}><option value="yes">Useful</option><option value="no">Not useful</option></select></label>
      <label>Reason<select bind:value={reason}><option value="">None</option>
        {#each reasons as [key,label] (key)}<option value={key}>{label}</option>{/each}
      </select></label>
      <label>Comment <input bind:value={comment} maxlength="500" placeholder="Optional" /></label>
      <button class="secondary" disabled={pending}>{pending ? 'Saving…' : 'Save feedback'}</button>
      {#if feedback}<span class="subtle" role="status">Saved {feedback.useful ? 'Useful' : 'Not useful'} · {localTime(feedback.updated_ms)}</span>{/if}
      {#if error}<p class="error" role="alert">{error}</p>{/if}
    </form>
  </details>
{/if}

<style>
  .feedback { display: flex; flex-wrap: wrap; gap: .65rem; align-items: end; margin-top: .75rem; }
</style>
