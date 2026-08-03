<script lang="ts">
  import { onMount } from 'svelte';
  import {
    ApiError,
    bookPass,
    getMe,
    getPipelines,
    getSatellites,
    previewPass,
    type BookingInput,
    type Pass,
    type PassPreviewResponse,
    type Pipeline,
    type Satellite
  } from '$lib/api';
  import { fmtTime, timezone } from '$lib/stores';

  let satellites: Satellite[] = [];
  let pipelines: Pipeline[] = [];
  let meId: number | null = null;
  let initError = '';

  let selNorad = '';
  let customNorad = '';
  let selPipeline = '';
  let customPipeline = '';
  let useCustomTle = false;
  let tleName = '';
  let tleLine1 = '';
  let tleLine2 = '';
  let aosLocal = '';
  let losLocal = '';

  let previewing = false;
  let previewErr = '';
  let preview: PassPreviewResponse | null = null;

  let booking = false;
  let bookErr = '';
  let bookedPass: Pass | null = null;
  let mergedIntoExisting = false;

  onMount(async () => {
    try {
      const [sats, pipes, me] = await Promise.all([getSatellites(), getPipelines(), getMe()]);
      satellites = sats;
      pipelines = pipes;
      meId = me.id;
      if (satellites.length) selNorad = String(satellites[0].norad_id);
    } catch (e) {
      initError = e instanceof ApiError ? e.message : 'Failed to load form data';
    }
  });

  function currentNorad(): number | null {
    const norad = selNorad === 'custom' ? parseInt(customNorad, 10) : parseInt(selNorad, 10);
    return Number.isFinite(norad) ? norad : null;
  }

  $: canPreview = !!aosLocal && !!losLocal && currentNorad() !== null;

  async function runPreview() {
    previewErr = '';
    preview = null;
    const norad = currentNorad();
    if (norad === null || !aosLocal || !losLocal) return;
    previewing = true;
    try {
      preview = await previewPass({
        norad_id: norad,
        requested_aos: new Date(aosLocal).toISOString(),
        requested_los: new Date(losLocal).toISOString()
      });
    } catch (e) {
      previewErr = e instanceof ApiError ? e.message : 'Preview failed';
    } finally {
      previewing = false;
    }
  }

  async function submitBooking() {
    bookErr = '';
    bookedPass = null;
    const norad = currentNorad();
    if (norad === null) {
      bookErr = 'Select or enter a valid NORAD id.';
      return;
    }
    if ((aosLocal && !losLocal) || (!aosLocal && losLocal)) {
      bookErr = 'Provide both AOS and LOS, or leave both blank to auto-predict.';
      return;
    }
    const input: BookingInput = { norad_id: norad };
    if (selPipeline === 'custom') input.pipeline = customPipeline.trim() || null;
    else if (selPipeline) input.pipeline = selPipeline;
    if (useCustomTle) {
      if (!tleLine1.trim().startsWith('1 ') || !tleLine2.trim().startsWith('2 ')) {
        bookErr = 'Custom TLE lines must start with "1 " and "2 ".';
        return;
      }
      input.tle = { name: tleName.trim() || `NORAD ${norad}`, line1: tleLine1.trim(), line2: tleLine2.trim() };
    }
    if (aosLocal && losLocal) {
      input.requested_aos = new Date(aosLocal).toISOString();
      input.requested_los = new Date(losLocal).toISOString();
    }
    booking = true;
    try {
      const created = await bookPass(input);
      bookedPass = created;
      // The API doesn't return an explicit "merged" flag; if the primary requester
      // on the returned pass isn't us, our booking was attached as a co-requester
      // to someone else's existing pass for the same overhead event instead of
      // creating a new one.
      mergedIntoExisting = meId != null && created.requested_by_id !== meId;
    } catch (e) {
      bookErr = e instanceof ApiError ? e.message : 'Booking failed';
    } finally {
      booking = false;
    }
  }
</script>

<div class="content">
  <h2 class="page-title">Schedule a pass</h2>
  {#if initError}<div class="notice error">{initError}</div>{/if}

  <div class="card">
    {#if bookedPass}
      <div class="notice ok">
        Booked pass #{bookedPass.id} for {bookedPass.satellite_name} —
        status <b>{bookedPass.status.replace('_', ' ')}</b>. Every booking, including an Admin's,
        starts pending and is resolved from the
        <a href="/admin/approvals">Approval Queue</a> — nothing is auto-approved.
        {#if mergedIntoExisting}
          <br />This overlaps with an existing request for the same pass, so you've been
          added as a co-requester on that shared booking rather than creating a duplicate.
        {/if}
      </div>
    {/if}
    {#if bookErr}<div class="notice error">{bookErr}</div>{/if}

    <form on:submit|preventDefault={submitBooking} class="form-block">
      <div class="row">
        <div class="field">
          <label for="sat">Satellite</label>
          <select id="sat" bind:value={selNorad}>
            {#each satellites as s (s.norad_id)}
              <option value={String(s.norad_id)}>
                {s.name} ({s.norad_id}){s.is_featured ? ' — FEATURED' : ''}
              </option>
            {/each}
            <option value="custom">Custom NORAD id…</option>
          </select>
        </div>
        <div class="field">
          <label for="pipe">Pipeline</label>
          <select id="pipe" bind:value={selPipeline}>
            <option value="">Satellite default</option>
            {#each pipelines as p (p.id)}
              <option value={p.id}>{p.name}</option>
            {/each}
            <option value="custom">Custom pipeline…</option>
          </select>
        </div>
      </div>
      {#if selNorad === 'custom'}
        <div class="field">
          <label for="cn">NORAD id</label>
          <input id="cn" bind:value={customNorad} placeholder="e.g. 25544" />
        </div>
      {/if}
      {#if selPipeline === 'custom'}
        <div class="field">
          <label for="cp">Custom pipeline id</label>
          <input id="cp" bind:value={customPipeline} placeholder="e.g. jason_3_doris" />
        </div>
      {/if}
      <div class="field checkbox-row">
        <input id="ctle" type="checkbox" bind:checked={useCustomTle} />
        <label for="ctle">Provide a custom TLE (else fetched from Celestrak)</label>
      </div>
      {#if useCustomTle}
        <div class="field"><input bind:value={tleName} placeholder="Name (optional)" /></div>
        <div class="field"><input bind:value={tleLine1} placeholder="1 25544U 98067A ..." /></div>
        <div class="field"><input bind:value={tleLine2} placeholder="2 25544  51.64 ..." /></div>
      {/if}
      <div class="row">
        <div class="field">
          <label for="aos">AOS (optional)</label>
          <input id="aos" type="datetime-local" bind:value={aosLocal} on:change={() => (preview = null)} />
        </div>
        <div class="field">
          <label for="los">LOS (optional)</label>
          <input id="los" type="datetime-local" bind:value={losLocal} on:change={() => (preview = null)} />
        </div>
      </div>
      <div class="hint">
        Leave AOS/LOS blank to auto-predict the next pass over the station. Conflict
        preview below needs an explicit AOS/LOS — an auto-predicted window is checked
        for conflicts when an Admin approves it.
      </div>

      <div class="action-row">
        <button type="button" class="ghost" disabled={!canPreview || previewing} on:click={runPreview}>
          {previewing ? 'Checking…' : 'Preview conflicts'}
        </button>
        <button class="primary" type="submit" disabled={booking}>
          {booking ? 'Booking…' : 'Request pass'}
        </button>
      </div>
    </form>

    {#if previewErr}<div class="notice error">{previewErr}</div>{/if}
    {#if preview}
      <div class="notice {preview.would_conflict ? 'error' : 'ok'}">
        <b>{preview.outcome}</b> — {preview.reason}
        {#if preview.effective_aos && preview.effective_los}
          <br />Effective window if approved now: {fmtTime(preview.effective_aos, $timezone)} →
          {fmtTime(preview.effective_los, $timezone)}
        {/if}
        {#if preview.conflicts.length}
          <ul>
            {#each preview.conflicts as c (c.pass_id)}
              <li>
                #{c.pass_id} {c.satellite_name} ({c.priority}) —
                {fmtTime(c.aos, $timezone)} → {fmtTime(c.los, $timezone)}
              </li>
            {/each}
          </ul>
        {/if}
      </div>
    {/if}
  </div>
</div>
