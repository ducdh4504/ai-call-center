<script lang="ts">
  import { onMount, onDestroy } from 'svelte'
  import { api, detail, json } from './lab-api'

  type Role = 'consultant' | 'customer'
  type Profiles = Record<Role, string>
  type Settings = {
    profiles: Profiles
    provider: string
    model: string
    catalog: { region: string; voices: string[] }[]
  }
  const roles: [Role, string][] = [['consultant', 'AI Consultant'], ['customer', 'Simulated Customer']]
  let settings = $state<Settings>()
  let selection = $state<Profiles>({ consultant: '', customer: '' })
  let running = $state(false)
  let error = $state('')
  let status = $state('')
  let preview = $state<{ voice: string; url: string }>()
  let mounted = true

  function clearPreview() {
    if (preview) URL.revokeObjectURL(preview.url)
    preview = undefined
  }

  async function load(action = '') {
    running = true
    error = status = ''
    try {
      const base = '/api/voice/profiles'
      const response = await api<Settings>(
        action === 'reset' ? base + '/reset' : base,
        action ? json('POST', action === 'save' ? { ...selection } : {}) : undefined
      )
      if (!mounted) return
      settings = response
      selection = { ...response.profiles }
      if (action === 'reset') clearPreview()
      if (action) status = action === 'reset' ? 'Default profiles restored.' : 'Voice profiles saved.'
    } catch (failure) { error = detail(failure) }
    finally { running = false }
  }

  async function play(role: Role, voice: string) {
    running = true
    error = status = ''
    clearPreview()
    try {
      const res = await fetch('/api/voice/preview', {
        ...json('POST', { role, voice }), signal: AbortSignal.timeout(35000)
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.error || 'Preview failed (HTTP ' + res.status + ')')
      }
      const wav = await res.blob()
      if (mounted) preview = { voice, url: URL.createObjectURL(wav) }
    } catch (failure) { error = detail(failure) }
    finally { running = false }
  }

  onMount(() => { void load() })
  onDestroy(() => { mounted = false; clearPreview() })
</script>

<section class="panel" aria-labelledby="voice-profile-heading">
  <div class="panel-heading"><h2 id="voice-profile-heading">Voice Profile</h2></div>
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  {#if status}<p role="status">{status}</p>{/if}
  {#if settings}
    <p class="subtle">{settings.provider} · {settings.model}</p>
    <div class="provider-grid">
      {#each roles as [role, label] (role)}
        <div class="provider-card">
          <label for={'voice-' + role}>{label}</label>
          <select id={'voice-' + role} bind:value={selection[role]} disabled={running}>
            {#each settings.catalog as group (group.region)}
              <optgroup label={group.region}>
                {#each group.voices as voice (voice)}<option value={voice}>{voice}</option>{/each}
              </optgroup>
            {/each}
          </select>
          <button class="secondary" onclick={() => play(role, selection[role])} disabled={running}>Preview {label}</button>
        </div>
      {/each}
    </div>
    {#if preview}
      <p class="subtle">Voice preview · {preview.voice}</p>
      <audio controls src={preview.url} aria-label={'Voice preview for ' + preview.voice}></audio>
    {/if}
    <div class="actions">
      <button onclick={() => load('save')} disabled={running}>Save settings</button>
      <button class="secondary" onclick={() => load('reset')} disabled={running}>Restore defaults</button>
    </div>
  {:else if running}
    <p class="subtle">Loading voice profiles…</p>
  {:else}
    <button class="secondary" onclick={() => load()}>Retry</button>
  {/if}
</section>
