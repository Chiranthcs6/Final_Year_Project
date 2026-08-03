<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import {
    ApiError,
    approvePass,
    getApprovalQueue,
    getUsers,
    isApprovalConflictDetail,
    rejectPass,
    type ApprovalConflictDetail,
    type ApprovalQueueBucket,
    type UserRow
  } from '$lib/api';
  import { fmtDateTime, fmtTime, timezone } from '$lib/stores';

  let buckets: ApprovalQueueBucket[] = [];
  let usersById = new Map<number, string>();
  let error = '';
  let poller: ReturnType<typeof setInterval> | null = null;
  let busyIds = new Set<number>();
  let conflictsByPass = new Map<number, ApprovalConflictDetail>();

  async function refresh() {
    try {
      const [b, users] = await Promise.all([getApprovalQueue(1), getUsers()]);
      buckets = b;
      usersById = new Map(users.map((u: UserRow) => [u.id, u.username]));
      error = '';
    } catch (e) {
      error = e instanceof ApiError ? e.message : 'Failed to load approval queue';
    }
  }
  onMount(() => {
    refresh();
    poller = setInterval(refresh, 4000);
  });
  onDestroy(() => {
    if (poller) clearInterval(poller);
  });

  const requesterNames = (ids: number[]) =>
    ids.map((id) => usersById.get(id) ?? `user #${id}`).join(', ');

  async function onApprove(passId: number, force = false) {
    busyIds.add(passId);
    busyIds = busyIds;
    conflictsByPass.delete(passId);
    conflictsByPass = conflictsByPass;
    try {
      await approvePass(passId, force);
      await refresh();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && isApprovalConflictDetail(e.detail)) {
        conflictsByPass.set(passId, e.detail);
        conflictsByPass = conflictsByPass;
      } else {
        error = e instanceof ApiError ? e.message : 'Approve failed';
      }
    } finally {
      busyIds.delete(passId);
      busyIds = busyIds;
    }
  }

  function onForceApprove(passId: number) {
    const conflict = conflictsByPass.get(passId);
    const names = conflict?.conflicts.map((c) => `#${c.pass_id} ${c.satellite_name}`).join(', ');
    const ok = window.confirm(
      `Force-approve pass #${passId}?\n\nThis will override a real scheduling conflict with: ${names}.\n` +
        'The conflicting pass(es) may be truncated or preempted. This cannot be undone.'
    );
    if (ok) onApprove(passId, true);
  }

  async function onReject(passId: number) {
    busyIds.add(passId);
    busyIds = busyIds;
    try {
      await rejectPass(passId);
      await refresh();
    } catch (e) {
      error = e instanceof ApiError ? e.message : 'Reject failed';
    } finally {
      busyIds.delete(passId);
      busyIds = busyIds;
    }
  }
</script>

<div class="content">
  <h2 class="page-title">Approval Queue</h2>
  <div class="hint">
    Nothing is auto-approved — every pending request (including your own bookings)
    waits here until approved or rejected. Passes competing for the same time window
    are grouped together so you can decide between them.
  </div>
  {#if error}<div class="notice error">{error}</div>{/if}

  {#if buckets.length === 0}
    <div class="muted">No pending requests.</div>
  {:else}
    {#each buckets as bucket (bucket.window_start)}
      <h3 class="subheading">
        {fmtDateTime(bucket.window_start, $timezone)} – {fmtTime(bucket.window_end, $timezone)}
        — {bucket.passes.length} {bucket.passes.length === 1 ? 'request' : 'requests'}
      </h3>
      {#each bucket.passes as p (p.pass_id)}
        <div class="card pass-card">
          <div class="pass-head">
            <h3>{p.satellite_name}</h3>
            <span class="badge b-{p.priority}">{p.priority}</span>
          </div>
          <div class="pass-meta">
            <span>AOS <b>{fmtTime(p.requested_aos, $timezone)}</b></span>
            <span>LOS <b>{fmtTime(p.requested_los, $timezone)}</b></span>
            <span>MAX EL <b>{p.max_elevation_deg == null ? '—' : `${p.max_elevation_deg.toFixed(0)}°`}</b></span>
            <span>Requested by <b>{requesterNames(p.requester_ids)}</b></span>
          </div>

          {#if conflictsByPass.has(p.pass_id)}
            <div class="notice error">
              {conflictsByPass.get(p.pass_id)?.message}
              <ul>
                {#each conflictsByPass.get(p.pass_id)?.conflicts ?? [] as c (c.pass_id)}
                  <li>
                    #{c.pass_id} {c.satellite_name} — requested by
                    {usersById.get(c.requested_by_id) ?? `user #${c.requested_by_id}`}
                    ({fmtTime(c.requested_aos, $timezone)} → {fmtTime(c.requested_los, $timezone)})
                  </li>
                {/each}
              </ul>
              <button class="danger small" on:click={() => onForceApprove(p.pass_id)}>
                Force approve anyway
              </button>
            </div>
          {/if}

          <div class="action-row">
            <button class="ok small" disabled={busyIds.has(p.pass_id)} on:click={() => onApprove(p.pass_id)}>
              Approve
            </button>
            <button class="danger small" disabled={busyIds.has(p.pass_id)} on:click={() => onReject(p.pass_id)}>
              Reject
            </button>
            <a class="track-link" href="/pass/{p.pass_id}">View →</a>
          </div>
        </div>
      {/each}
    {/each}
  {/if}
</div>
