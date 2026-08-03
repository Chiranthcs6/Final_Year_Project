<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import {
    ApiError,
    createUser,
    downloadBackup,
    featureSatellite,
    getSatellites,
    getStation,
    getUsers,
    getWorkerStatus,
    role,
    triggerDownload,
    unfeatureSatellite,
    type Satellite,
    type Station,
    type UserRow,
    type WorkerStatus
  } from '$lib/api';
  import { ago } from '$lib/stores';

  let currentRole: string | null = null;
  role.subscribe((v) => (currentRole = v));
  const isAdmin = () => currentRole === 'ADMIN';

  let station: Station | null = null;
  let workers: WorkerStatus[] = [];
  let users: UserRow[] = [];
  let satellites: Satellite[] = [];
  let error = '';
  let poller: ReturnType<typeof setInterval> | null = null;

  let nuName = '';
  let nuPass = '';
  let nuRole = 'REGULAR';
  let nuBusy = false;
  let nuErr = '';
  let nuMsg = '';

  let featureBusy = new Set<number>();
  let featureErr = '';
  let backupBusy = false;
  let backupErr = '';

  async function loadAdminData() {
    if (!isAdmin()) return;
    try {
      [users, satellites] = await Promise.all([getUsers(), getSatellites()]);
    } catch {
      /* non-admin or transient error */
    }
  }
  async function refresh() {
    try {
      [station, workers] = await Promise.all([getStation(), getWorkerStatus()]);
      error = '';
    } catch (e) {
      error = e instanceof ApiError ? e.message : 'Failed to load station info';
    }
    await loadAdminData();
  }

  async function toggleFeatured(sat: Satellite) {
    featureErr = '';
    featureBusy.add(sat.norad_id);
    featureBusy = featureBusy;
    try {
      if (sat.is_featured) await unfeatureSatellite(sat.norad_id);
      else await featureSatellite(sat.norad_id);
      satellites = await getSatellites();
    } catch (e) {
      featureErr = e instanceof ApiError ? e.message : 'Failed to update featured status';
    } finally {
      featureBusy.delete(sat.norad_id);
      featureBusy = featureBusy;
    }
  }

  async function onDownloadBackup() {
    backupErr = '';
    backupBusy = true;
    try {
      const { blob, filename } = await downloadBackup();
      triggerDownload(blob, filename);
    } catch (e) {
      backupErr = e instanceof ApiError ? e.message : 'Backup download failed';
    } finally {
      backupBusy = false;
    }
  }
  onMount(() => {
    refresh();
    poller = setInterval(refresh, 5000);
  });
  onDestroy(() => {
    if (poller) clearInterval(poller);
  });

  async function submitUser() {
    nuErr = '';
    nuMsg = '';
    if (nuName.trim().length < 3) {
      nuErr = 'Username must be at least 3 characters.';
      return;
    }
    if (nuPass.length < 8) {
      nuErr = 'Password must be at least 8 characters.';
      return;
    }
    nuBusy = true;
    try {
      const created = await createUser(nuName.trim(), nuPass, nuRole);
      nuMsg = `Created ${created.username} (${created.role}).`;
      nuName = '';
      nuPass = '';
      await loadAdminData();
    } catch (e) {
      nuErr = e instanceof ApiError ? e.message : 'Create failed';
    } finally {
      nuBusy = false;
    }
  }
</script>

<div class="content">
  <h2 class="page-title">Station Info</h2>
  {#if error}<div class="notice error">{error}</div>{/if}

  {#if station}
    <div class="card">
      <h2>Ground station</h2>
      <dl class="detail">
        <dt>Service</dt>
        <dd>{station.app_name} ({station.environment})</dd>
        <dt>Latitude</dt>
        <dd class="mono">{station.latitude.toFixed(5)}°</dd>
        <dt>Longitude</dt>
        <dd class="mono">{station.longitude.toFixed(5)}°</dd>
        <dt>Elevation</dt>
        <dd class="mono">{station.elevation_m} m</dd>
        <dt>Guard band</dt>
        <dd class="mono">{station.guard_band_seconds} s</dd>
        <dt>Sync horizon</dt>
        <dd class="mono">{station.sync_horizon_hours} h</dd>
      </dl>
    </div>
  {/if}

  <div class="card">
    <h2>Workers</h2>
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
            {w.tracking ? '🎯 tracking' : 'idle'} · {w.cached_pass_count} cached · seen {ago(w.last_seen)}
          </div>
        </div>
      {/each}
    {/if}
  </div>

  {#if isAdmin()}
    <div class="card">
      <div class="pass-head">
        <h2>Database</h2>
        <button class="ghost small" disabled={backupBusy} on:click={onDownloadBackup}>
          {backupBusy ? 'Preparing…' : 'Download backup'}
        </button>
      </div>
      {#if backupErr}<div class="notice error">{backupErr}</div>{/if}
    </div>

    <div class="card">
      <h2>Satellites</h2>
      {#if featureErr}<div class="notice error">{featureErr}</div>{/if}
      <table>
        <thead>
          <tr><th>Name</th><th>NORAD</th><th>Featured</th><th></th></tr>
        </thead>
        <tbody>
          {#each satellites as s (s.norad_id)}
            <tr>
              <td>{s.name}</td>
              <td class="mono">{s.norad_id}</td>
              <td>{#if s.is_featured}<span class="badge b-ADMIN">FEATURED</span>{/if}</td>
              <td>
                <button
                  class="ghost small"
                  disabled={featureBusy.has(s.norad_id)}
                  on:click={() => toggleFeatured(s)}
                >
                  {s.is_featured ? 'Unfeature' : 'Feature'}
                </button>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>

    <div class="card">
      <h2>Users</h2>
      <table>
        <thead>
          <tr><th>Username</th><th>Role</th><th>Active</th></tr>
        </thead>
        <tbody>
          {#each users as u (u.id)}
            <tr>
              <td>{u.username}</td>
              <td><span class="badge b-{u.role}">{u.role}</span></td>
              <td>{u.is_active ? 'yes' : 'no'}</td>
            </tr>
          {/each}
        </tbody>
      </table>

      <h3 class="subheading">Create user</h3>
      {#if nuErr}<div class="notice error">{nuErr}</div>{/if}
      {#if nuMsg}<div class="notice ok">{nuMsg}</div>{/if}
      <form on:submit|preventDefault={submitUser}>
        <div class="row">
          <div class="field">
            <label for="nu">Username</label>
            <input id="nu" bind:value={nuName} />
          </div>
          <div class="field">
            <label for="np">Password</label>
            <input id="np" type="password" bind:value={nuPass} />
          </div>
          <div class="field">
            <label for="nr">Role</label>
            <select id="nr" bind:value={nuRole}>
              <option value="REGULAR">Regular</option>
              <option value="ADMIN">Admin</option>
            </select>
          </div>
        </div>
        <button class="primary" type="submit" disabled={nuBusy}>
          {nuBusy ? 'Creating…' : 'Create user'}
        </button>
      </form>
    </div>
  {/if}
</div>
