<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import {
    ApiError,
    getMe,
    getPasses,
    getSatellites,
    getWorkerStatus,
    role,
    type Pass,
    type Satellite,
    type WorkerStatus
  } from '$lib/api';
  import { fmtTime, timezone } from '$lib/stores';

  let currentRole: string | null = null;
  role.subscribe((v) => (currentRole = v));
  const isAdmin = () => currentRole === 'ADMIN';

  let meId: number | null = null;
  let satellites: Satellite[] = [];
  let passes: Pass[] = [];
  let workers: WorkerStatus[] = [];
  let loadError = '';
  let poller: ReturnType<typeof setInterval> | null = null;

  const satByNorad = (norad: number) => satellites.find((s) => s.norad_id === norad);

  // Filter to the still-upcoming statuses server-side (two targeted requests)
  // rather than pulling the entire pass history unfiltered on every load.
  async function refresh() {
    try {
      const [pending, approved, w] = await Promise.all([
        getPasses('PENDING_APPROVAL'),
        getPasses('APPROVED'),
        getWorkerStatus()
      ]);
      passes = [...pending, ...approved].sort(
        (a, b) => new Date(a.aos).getTime() - new Date(b.aos).getTime()
      );
      workers = w;
      loadError = '';
    } catch (e) {
      loadError = e instanceof ApiError ? e.message : 'Failed to load data';
    }
  }

  onMount(() => {
    (async () => {
      try {
        satellites = await getSatellites();
        const me = await getMe();
        meId = me.id;
      } catch (e) {
        loadError = e instanceof ApiError ? e.message : 'Failed to initialise';
      }
      await refresh();
      poller = setInterval(refresh, 4000);
    })();
  });
  onDestroy(() => {
    if (poller) clearInterval(poller);
  });
</script>

<div class="content">
  {#if loadError}<div class="notice error">{loadError}</div>{/if}

  <div class="card">
    <div class="pass-head">
      <h2>Worker status</h2>
    </div>
    {#if workers.length === 0}
      <div class="muted">No worker has reported in yet.</div>
    {:else}
      {#each workers as w (w.worker_id)}
        <div class="worker">
          <div>
            <span class="status-dot {w.online ? 'dot-online' : 'dot-offline'}"></span>
            <strong>{w.worker_id}</strong>
            <span class="muted ml-sm">{w.online ? 'online' : 'offline'}</span>
          </div>
          <div class="worker-meta">
            {w.tracking ? '🎯 tracking' : 'idle'} · {w.cached_pass_count} cached
          </div>
        </div>
      {/each}
    {/if}
  </div>

  <div class="pass-head">
    <h2 class="page-title">Upcoming passes</h2>
    <a href="/schedule"><button class="primary">Schedule a pass</button></a>
  </div>
  <div class="hint">
    The station has one antenna — this schedule shows every pending and approved
    request from everyone, so you can see what's already booked before requesting
    a pass yourself.
  </div>

  {#if passes.length === 0}
    <div class="muted">No upcoming passes. Schedule one above.</div>
  {:else}
    {#each passes as p (p.id)}
      {@const sat = satByNorad(p.norad_id)}
      <div class="card pass-card">
        <div class="pass-head">
          <h3>
            {p.satellite_name}
            {#if sat?.is_featured}<span class="badge b-ADMIN ml-sm">FEATURED</span>{/if}
          </h3>
          <span class="badge b-{p.status}">{p.status.replace('_', ' ')}</span>
        </div>
        <div class="pass-meta">
          <span>AOS <b>{fmtTime(p.aos, $timezone)}</b></span>
          <span>LOS <b>{fmtTime(p.los, $timezone)}</b></span>
          <span>MAX EL <b>{p.max_elevation_deg == null ? '—' : `${p.max_elevation_deg.toFixed(0)}°`}</b></span>
          <span>PIPELINE <b>{p.pipeline ?? 'baseband'}</b></span>
          {#if meId != null && p.requested_by_id === meId}
            <span class="muted">Requested by you</span>
          {/if}
        </div>
        <a class="track-link" href="/pass/{p.id}">Track satellite →</a>
      </div>
    {/each}
  {/if}

  {#if isAdmin()}
    <div class="hint">
      Nothing here auto-approves — review and approve/reject pending requests from the
      <a href="/admin/approvals">Approval Queue</a>.
    </div>
  {/if}
</div>
