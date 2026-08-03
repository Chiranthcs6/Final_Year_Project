<script lang="ts">
  import type { Pass, Satellite } from '$lib/api';
  import { fmtDateTime, fmtTime, timezone } from '$lib/stores';

  export let pass: Pass;
  export let sat: Satellite | undefined = undefined;

  const mhz = (hz: number | null) => (hz == null ? '—' : `${(hz / 1e6).toFixed(4)} MHz`);
</script>

<dl class="detail">
  <dt>Satellite</dt>
  <dd>{pass.satellite_name}</dd>

  <dt>Status</dt>
  <dd><span class="badge b-{pass.status}">{pass.status.replace('_', ' ')}</span></dd>

  <dt>Transmitter</dt>
  <dd>{sat?.transmitter ?? '—'}</dd>

  <dt>Transmitter Status</dt>
  <dd>{sat?.transmitter_status ?? '—'}</dd>

  <dt>Transmitter Frequency</dt>
  <dd class="mono">{mhz(pass.frequency_hz)}</dd>

  <dt>Transmitter Mode</dt>
  <dd>{sat?.mode ?? '—'}</dd>

  <dt>Timeframe</dt>
  <dd class="mono">{fmtDateTime(pass.aos, $timezone)} → {fmtTime(pass.los, $timezone)}</dd>

  <dt>Rise</dt>
  <dd class="mono">{fmtTime(pass.aos, $timezone)}</dd>

  <dt>Max</dt>
  <dd class="mono">{pass.max_elevation_deg == null ? '—' : `${pass.max_elevation_deg.toFixed(1)}°`}</dd>

  <dt>Set</dt>
  <dd class="mono">{fmtTime(pass.los, $timezone)}</dd>
</dl>
