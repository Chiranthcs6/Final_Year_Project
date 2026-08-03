<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { ApiError, getObservations, type Observation } from '$lib/api';
  import { fmtDateTime, fmtTime, timezone } from '$lib/stores';

  const PAGE_SIZE = 10;

  let observations: Observation[] = [];
  let error = '';
  let poller: ReturnType<typeof setInterval> | null = null;
  let page = 0;

  // GET /api/observations has no limit/offset (or any) query param today, so this
  // paginates client-side over one fetched list — see DEVELOPMENT_LOG.md for the
  // flagged backend follow-up to add real server-side pagination.
  async function load() {
    try {
      observations = await getObservations();
      error = '';
      const maxPage = Math.max(0, Math.ceil(observations.length / PAGE_SIZE) - 1);
      if (page > maxPage) page = maxPage;
    } catch (e) {
      error = e instanceof ApiError ? e.message : 'Failed to load observations';
    }
  }
  onMount(() => {
    load();
    poller = setInterval(load, 5000);
  });
  onDestroy(() => {
    if (poller) clearInterval(poller);
  });

  $: pageCount = Math.max(1, Math.ceil(observations.length / PAGE_SIZE));
  $: pageItems = observations.slice(page * PAGE_SIZE, page * PAGE_SIZE + PAGE_SIZE);
</script>

<div class="content">
  <h2 class="page-title">Recent Observations</h2>
  {#if error}<div class="notice error">{error}</div>{/if}
  {#if observations.length === 0}
    <div class="muted">No observations yet — they appear once the worker has tracked a pass.</div>
  {:else}
    <div class="card">
      <table>
        <thead>
          <tr>
            <th>Satellite</th>
            <th>Timeframe</th>
            <th>Status</th>
          </tr>
        </thead>
        <tbody>
          {#each pageItems as o (o.id)}
            <tr>
              <td><a href="/observation/{o.id}">{o.satellite_name}</a></td>
              <td class="mono">{fmtDateTime(o.aos, $timezone)} → {fmtTime(o.los, $timezone)}</td>
              <td><span class="badge b-{o.outcome}">{o.outcome === 'GOOD' ? 'Good' : 'Failed'}</span></td>
            </tr>
          {/each}
        </tbody>
      </table>
      <div class="action-row">
        <button class="ghost small" disabled={page === 0} on:click={() => (page -= 1)}>← Previous</button>
        <span class="muted">Page {page + 1} of {pageCount}</span>
        <button class="ghost small" disabled={page >= pageCount - 1} on:click={() => (page += 1)}>Next →</button>
      </div>
    </div>
  {/if}
</div>
