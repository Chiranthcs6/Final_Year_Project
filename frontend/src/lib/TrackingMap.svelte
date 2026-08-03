<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { ApiError, getGroundTrack, type GroundTrack } from '$lib/api';
  import { ago } from '$lib/stores';

  export let passId: number;

  const W = 720;
  const H = 360;
  let track: GroundTrack | null = null;
  let error = '';
  let poller: ReturnType<typeof setInterval> | null = null;

  const px = (lon: number) => ((lon + 180) / 360) * W;
  const py = (lat: number) => ((90 - lat) / 180) * H;

  async function load() {
    try {
      track = await getGroundTrack(passId);
      error = '';
    } catch (e) {
      error = e instanceof ApiError ? e.message : 'tracking map unavailable';
    }
  }

  onMount(() => {
    load();
    poller = setInterval(load, 5000);
  });
  onDestroy(() => {
    if (poller) clearInterval(poller);
  });

  // Split the ground track at antimeridian crossings so lines don't wrap across.
  function buildSegments(t: GroundTrack | null): string[] {
    if (!t) return [];
    const segments: string[] = [];
    let current: string[] = [];
    let prevLon: number | null = null;
    for (const p of t.points) {
      if (prevLon !== null && Math.abs(p.lon - prevLon) > 180) {
        if (current.length > 1) segments.push(current.join(' '));
        current = [];
      }
      current.push(`${px(p.lon).toFixed(1)},${py(p.lat).toFixed(1)}`);
      prevLon = p.lon;
    }
    if (current.length > 1) segments.push(current.join(' '));
    return segments;
  }

  $: segments = buildSegments(track);
  const gridLons = [-150, -120, -90, -60, -30, 0, 30, 60, 90, 120, 150];
  const gridLats = [-60, -30, 0, 30, 60];
</script>

<div class="map-wrap">
  <div class="map-title">Live Tracking Map</div>
  {#if error}
    <div class="notice error">{error}</div>
  {/if}
  <div class="map">
    <svg viewBox="0 0 {W} {H}" role="img" aria-label="Satellite ground track">
      <rect x="0" y="0" width={W} height={H} fill="var(--map-ocean)" rx="8" />
      {#each gridLons as lon}
        <line x1={px(lon)} y1="0" x2={px(lon)} y2={H} stroke="var(--map-grid)" stroke-width={lon === 0 ? 1.3 : 0.5} />
      {/each}
      {#each gridLats as lat}
        <line x1="0" y1={py(lat)} x2={W} y2={py(lat)} stroke="var(--map-grid)" stroke-width={lat === 0 ? 1.3 : 0.5} />
      {/each}

      {#each segments as seg}
        <polyline points={seg} fill="none" stroke="var(--accent)" stroke-width="2" opacity="0.85" />
      {/each}

      {#if track}
        <!-- ground station -->
        <polygon
          points="{px(track.station_lon)},{py(track.station_lat) - 6} {px(track.station_lon) - 5},{py(track.station_lat) + 4} {px(track.station_lon) + 5},{py(track.station_lat) + 4}"
          fill="var(--warn)"
        />
      {/if}

      {#if track?.current}
        <circle cx={px(track.current.lon)} cy={py(track.current.lat)} r="9" fill="var(--danger)" opacity="0.25">
          <animate attributeName="r" values="6;12;6" dur="2s" repeatCount="indefinite" />
        </circle>
        <circle cx={px(track.current.lon)} cy={py(track.current.lat)} r="4" fill="var(--danger)" />
      {/if}
    </svg>
  </div>
  <div class="map-readout">
    {#if track?.current}
      <span>lat <b>{track.current.lat.toFixed(2)}°</b></span>
      <span>lon <b>{track.current.lon.toFixed(2)}°</b></span>
      <span>alt <b>{track.current.alt_km.toFixed(0)} km</b></span>
      <span>updated <b>{ago(track.generated_at)}</b></span>
    {:else}
      <span>computing ground track…</span>
    {/if}
    <span>▲ station · ● satellite · — track</span>
  </div>
</div>
