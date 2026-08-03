<script lang="ts">
  import { page } from '$app/stores';
  import SatelliteDetail from '$lib/SatelliteDetail.svelte';
  import {
    ApiError,
    downloadArtifact,
    getArtifacts,
    getPass,
    getSatellites,
    triggerDownload,
    type ArtifactInfo,
    type Pass,
    type Satellite
  } from '$lib/api';

  const tabs = ['Waterfall', 'Audio', 'Data'] as const;
  type Tab = (typeof tabs)[number];
  let activeTab: Tab = 'Waterfall';

  let pass: Pass | null = null;
  let sat: Satellite | undefined;
  let error = '';
  let loading = true;
  let loadedId = -1;

  // Artifact metadata (name/size only) is small and shared across tabs — fetched
  // once per pass. The actual bytes for a given tab are only fetched the moment
  // that tab is clicked, and cached afterwards so re-clicking doesn't re-fetch.
  let artifactList: ArtifactInfo[] | null = null;
  let artifactListError = '';

  interface TabState {
    loading: boolean;
    error: string;
    url: string | null;
    filename: string | null;
    checked: boolean; // true once we've determined availability for this tab
  }
  const emptyTabState = (): TabState => ({ loading: false, error: '', url: null, filename: null, checked: false });
  let tabState: Record<Tab, TabState> = {
    Waterfall: emptyTabState(),
    Audio: emptyTabState(),
    Data: emptyTabState()
  };

  const EXT_BY_TAB: Record<Tab, string[]> = {
    Waterfall: ['.png', '.jpg', '.jpeg'],
    Audio: ['.wav', '.mp3', '.flac', '.ogg'],
    Data: ['.json', '.csv', '.bin', '.raw', '.txt']
  };

  function matchForTab(tab: Tab, list: ArtifactInfo[]): ArtifactInfo | undefined {
    const exts = EXT_BY_TAB[tab];
    return list.find((a) => exts.some((ext) => a.name.toLowerCase().endsWith(ext)));
  }

  async function load(id: number) {
    loading = true;
    error = '';
    artifactList = null;
    tabState = { Waterfall: emptyTabState(), Audio: emptyTabState(), Data: emptyTabState() };
    try {
      const [p, sats] = await Promise.all([getPass(id), getSatellites()]);
      pass = p;
      sat = sats.find((s) => s.norad_id === p.norad_id);
    } catch (e) {
      error = e instanceof ApiError ? e.message : 'Failed to load observation';
      pass = null;
    } finally {
      loading = false;
    }
  }

  $: obsId = Number($page.params.id);
  $: if (Number.isFinite(obsId) && obsId !== loadedId) {
    loadedId = obsId;
    load(obsId);
  }

  async function ensureArtifactList(): Promise<ArtifactInfo[]> {
    if (artifactList) return artifactList;
    try {
      artifactList = await getArtifacts(loadedId);
      artifactListError = '';
    } catch (e) {
      artifactListError = e instanceof ApiError ? e.message : 'Failed to list artifacts';
      artifactList = [];
    }
    return artifactList;
  }

  async function selectTab(tab: Tab) {
    activeTab = tab;
    const state = tabState[tab];
    if (state.checked || state.loading) return;
    state.loading = true;
    tabState = { ...tabState, [tab]: state };
    const list = await ensureArtifactList();
    const match = matchForTab(tab, list);
    if (!match) {
      tabState = { ...tabState, [tab]: { ...state, loading: false, checked: true } };
      return;
    }
    try {
      const { blob, filename } = await downloadArtifact(loadedId, match.name);
      const url = URL.createObjectURL(blob);
      tabState = { ...tabState, [tab]: { loading: false, error: '', url, filename, checked: true } };
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : 'Failed to load artifact';
      tabState = { ...tabState, [tab]: { loading: false, error: msg, url: null, filename: null, checked: true } };
    }
  }

  function downloadCurrent() {
    const state = tabState[activeTab];
    if (state.url && state.filename) {
      fetch(state.url)
        .then((r) => r.blob())
        .then((b) => triggerDownload(b, state.filename as string));
    }
  }

  // Kick off the default tab's lazy fetch once the pass has loaded.
  $: if (pass && !tabState.Waterfall.checked && !tabState.Waterfall.loading) {
    selectTab('Waterfall');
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
        <a class="back-link" href="/past-passes">← Back</a>
      </div>
      <div class="card">
        <div class="tabs">
          {#each tabs as t (t)}
            <button class="tab" class:active={activeTab === t} on:click={() => selectTab(t)}>
              {t}
            </button>
          {/each}
        </div>
        {#if artifactListError}<div class="notice error">{artifactListError}</div>{/if}
        <div class="tab-panel">
          {#if tabState[activeTab].loading}
            Loading {activeTab.toLowerCase()}…
          {:else if tabState[activeTab].error}
            {tabState[activeTab].error}
          {:else if !tabState[activeTab].url}
            No {activeTab.toLowerCase()} available for this capture.
          {:else if activeTab === 'Waterfall'}
            <img src={tabState.Waterfall.url} alt="Waterfall capture" style="max-width:100%;max-height:100%" />
          {:else if activeTab === 'Audio'}
            <audio controls src={tabState.Audio.url ?? undefined}></audio>
          {:else}
            <div>
              <div class="muted">{tabState.Data.filename}</div>
              <button class="ghost small" on:click={downloadCurrent}>Download</button>
            </div>
          {/if}
        </div>
        <div class="hint">
          Each tab fetches its own capture artifact only when clicked, and is cached
          for the rest of this visit.
        </div>
      </div>
    </div>
  {/if}
</div>
