<script lang="ts">
  import '../app.css';
  import { onMount } from 'svelte';
  import { page } from '$app/stores';
  import {
    ApiError,
    changePassword,
    getMe,
    login,
    logout,
    mustChange,
    role,
    token
  } from '$lib/api';
  import { theme, timezone, toggleTheme, toggleTimezone } from '$lib/stores';

  let currentToken: string | null = null;
  let currentRole: string | null = null;
  let needsChange = false;
  token.subscribe((v) => (currentToken = v));
  role.subscribe((v) => (currentRole = v));
  mustChange.subscribe((v) => (needsChange = v));

  let sidebarOpen = true;

  // --- login ---
  let username = 'admin';
  let password = '';
  let loginError = '';
  let loggingIn = false;
  async function doLogin() {
    loginError = '';
    loggingIn = true;
    try {
      await login(username.trim(), password);
      password = '';
    } catch (e) {
      if (e instanceof ApiError && e.status === 429) {
        loginError = `Too many failed attempts — locked out. ${e.message}`;
      } else {
        loginError = e instanceof ApiError ? e.message : 'Login failed';
      }
    } finally {
      loggingIn = false;
    }
  }

  // --- change password ---
  let showChangePw = false;
  let cpCurrent = '';
  let cpNew = '';
  let cpConfirm = '';
  let cpBusy = false;
  let cpErr = '';
  let cpMsg = '';
  async function submitChangePw() {
    cpErr = '';
    cpMsg = '';
    if (cpNew.length < 8) {
      cpErr = 'New password must be at least 8 characters.';
      return;
    }
    if (cpNew !== cpConfirm) {
      cpErr = 'New password and confirmation do not match.';
      return;
    }
    cpBusy = true;
    try {
      await changePassword(cpCurrent, cpNew);
      mustChange.set(false);
      showChangePw = false;
      cpCurrent = cpNew = cpConfirm = '';
      cpMsg = '';
    } catch (e) {
      cpErr = e instanceof ApiError ? e.message : 'Change failed';
    } finally {
      cpBusy = false;
    }
  }

  // Refresh identity (role + must-change) once when a token is present (e.g. reload).
  let refreshed = false;
  async function refreshMe() {
    if (refreshed || !currentToken) return;
    refreshed = true;
    try {
      const me = await getMe();
      role.set(me.role);
      mustChange.set(me.must_change_password);
    } catch {
      /* a 401 is handled inside api() and clears the token */
    }
  }
  onMount(refreshMe);
  $: if (currentToken && !refreshed) refreshMe();
  $: if (!currentToken) refreshed = false;

  const baseNav = [
    { href: '/', label: 'Home', icon: '⌂' },
    { href: '/schedule', label: 'Schedule', icon: '+' },
    { href: '/past-passes', label: 'Past Passes', icon: '◎' },
    { href: '/station', label: 'Station Info', icon: 'ⓘ' }
  ];
  const adminNav = { href: '/admin/approvals', label: 'Approvals', icon: '✓' };
  $: nav = currentRole === 'ADMIN' ? [...baseNav, adminNav] : baseNav;
  $: pathname = $page.url.pathname;
  // Longest-prefix match so /admin/approvals doesn't also light up under a shorter
  // overlapping prefix as more routes are added.
  $: activeHref = [...nav]
    .map((item) => item.href)
    .filter((href) => (href === '/' ? pathname === '/' : pathname.startsWith(href)))
    .sort((a, b) => b.length - a.length)[0];
  const isActive = (href: string) => href === activeHref;
</script>

{#if !currentToken}
  <div class="content">
    <div class="login-wrap card">
      <h1 class="brand-title">🛰️ Satellite Tracker</h1>
      <div class="muted brand-sub">Dhritvan Ground Station · Remote Access</div>
      {#if loginError}<div class="notice error">{loginError}</div>{/if}
      <form on:submit|preventDefault={doLogin}>
        <div class="field">
          <label for="u">Username</label>
          <input id="u" bind:value={username} autocomplete="username" />
        </div>
        <div class="field">
          <label for="p">Password</label>
          <input id="p" type="password" bind:value={password} autocomplete="current-password" />
        </div>
        <button class="primary full-width" type="submit" disabled={loggingIn}>
          {loggingIn ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
    </div>
  </div>
{:else}
  <div class="shell">
    <aside class="sidebar" class:collapsed={!sidebarOpen}>
      <nav class="nav">
        {#each nav as item (item.href)}
          <a href={item.href} class:active={isActive(item.href)}>{item.icon}&nbsp;&nbsp;{item.label}</a>
        {/each}
      </nav>
    </aside>

    <div class="main">
      <header class="topbar">
        <button class="icon-btn" on:click={() => (sidebarOpen = !sidebarOpen)} aria-label="Toggle menu">
          ☰
        </button>
        <div class="topbar-title">Satellite Tracker</div>
        <div class="topbar-right">
          <button class="toggle" on:click={toggleTheme}>
            {$theme === 'dark' ? '☀ Light' : '☾ Dark'}
          </button>
          <button class="toggle" on:click={toggleTimezone} aria-label="Toggle timezone">
            <b class:on={$timezone === 'UTC'}>UTC</b> / <b class:on={$timezone === 'IST'}>IST</b>
          </button>
          <span class="badge b-{currentRole}">{currentRole}</span>
          <button class="ghost small" on:click={() => (showChangePw = true)}>Password</button>
          <button class="ghost small" on:click={logout}>Sign out</button>
        </div>
      </header>

      <slot />
    </div>
  </div>

  {#if needsChange || showChangePw}
    <div class="modal-backdrop">
      <div class="modal card">
        <h2>Change password</h2>
        {#if needsChange}
          <div class="notice error">
            You are using the temporary password from <code>admin.login</code>. Set a new one now.
          </div>
        {/if}
        {#if cpErr}<div class="notice error">{cpErr}</div>{/if}
        <form on:submit|preventDefault={submitChangePw}>
          <div class="field">
            <label for="cp-cur">Current password</label>
            <input id="cp-cur" type="password" bind:value={cpCurrent} />
          </div>
          <div class="field">
            <label for="cp-new">New password</label>
            <input id="cp-new" type="password" bind:value={cpNew} />
          </div>
          <div class="field">
            <label for="cp-conf">Confirm new password</label>
            <input id="cp-conf" type="password" bind:value={cpConfirm} />
          </div>
          <div class="row">
            <button class="primary" type="submit" disabled={cpBusy}>
              {cpBusy ? 'Updating…' : 'Update password'}
            </button>
            {#if !needsChange}
              <button type="button" class="ghost" on:click={() => (showChangePw = false)}>Cancel</button>
            {/if}
          </div>
        </form>
      </div>
    </div>
  {/if}
{/if}
