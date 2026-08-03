<script lang="ts">
  import { page } from '$app/stores';
  import SatelliteDetail from '$lib/SatelliteDetail.svelte';
  import TrackingMap from '$lib/TrackingMap.svelte';
  import { ApiError, getPass, getSatellites, type Pass, type Satellite } from '$lib/api';

  let pass: Pass | null = null;
  let sat: Satellite | undefined;
  let error = '';
  let loading = true;
  let loadedId = -1;

  async function load(id: number) {
    loading = true;
    error = '';
    try {
      const [p, sats] = await Promise.all([getPass(id), getSatellites()]);
      pass = p;
      sat = sats.find((s) => s.norad_id === p.norad_id);
    } catch (e) {
      error = e instanceof ApiError ? e.message : 'Failed to load pass';
      pass = null;
    } finally {
      loading = false;
    }
  }

  $: passId = Number($page.params.id);
  $: if (Number.isFinite(passId) && passId !== loadedId) {
    loadedId = passId;
    load(passId);
  }
</script>

<div class="content">
  {#if error}<div class="notice error">{error}</div>{/if}
  {#if loading && !pass}
    <div class="muted">Loading…</div>
  {:else if pass}
    <div class="split">
      <div class="card">
        <SatelliteDetail {pass} {sat} />
        <a class="back-link" href="/">← Back</a>
      </div>
      <TrackingMap passId={pass.id} />
    </div>
  {/if}
</div>
