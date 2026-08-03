import { writable } from 'svelte/store';

export type Theme = 'dark' | 'light';
export type Tz = 'UTC' | 'IST';

function stored<T extends string>(key: string, fallback: T): T {
  if (typeof localStorage === 'undefined') return fallback;
  return (localStorage.getItem(key) as T | null) ?? fallback;
}

export const theme = writable<Theme>(stored('dhritvan_theme', 'dark'));
export const timezone = writable<Tz>(stored('dhritvan_tz', 'UTC'));

theme.subscribe((value) => {
  if (typeof document !== 'undefined') document.documentElement.dataset.theme = value;
  if (typeof localStorage !== 'undefined') localStorage.setItem('dhritvan_theme', value);
});
timezone.subscribe((value) => {
  if (typeof localStorage !== 'undefined') localStorage.setItem('dhritvan_tz', value);
});

export const toggleTheme = () => theme.update((t) => (t === 'dark' ? 'light' : 'dark'));
export const toggleTimezone = () => timezone.update((t) => (t === 'UTC' ? 'IST' : 'UTC'));

const TZ_MAP: Record<Tz, string> = { UTC: 'UTC', IST: 'Asia/Kolkata' };

export function fmtTime(iso: string | null | undefined, tz: Tz): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: TZ_MAP[tz],
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false
  }).format(date);
}

export function fmtDateTime(iso: string | null | undefined, tz: Tz): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  const day = new Intl.DateTimeFormat('en-CA', {
    timeZone: TZ_MAP[tz],
    year: 'numeric',
    month: '2-digit',
    day: '2-digit'
  }).format(date);
  return `${day} ${fmtTime(iso, tz)}`;
}

export function ago(iso: string): string {
  const secs = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (secs < 90) return `${Math.round(secs)}s ago`;
  if (secs < 5400) return `${Math.round(secs / 60)}m ago`;
  return `${Math.round(secs / 3600)}h ago`;
}
