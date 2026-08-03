// Typed client for the Dhritvan server API. Requests are proxied to the server
// via Vite (dev) so no CORS handling is needed here.
import { writable } from 'svelte/store';

const TOKEN_KEY = 'dhritvan_token';
const ROLE_KEY = 'dhritvan_role';

function initial(key: string): string | null {
  return typeof localStorage === 'undefined' ? null : localStorage.getItem(key);
}

export const token = writable<string | null>(initial(TOKEN_KEY));
export const role = writable<string | null>(initial(ROLE_KEY));
export const mustChange = writable<boolean>(false);

let currentToken: string | null = null;
token.subscribe((value) => {
  currentToken = value;
  if (typeof localStorage === 'undefined') return;
  if (value) localStorage.setItem(TOKEN_KEY, value);
  else localStorage.removeItem(TOKEN_KEY);
});
role.subscribe((value) => {
  if (typeof localStorage === 'undefined') return;
  if (value) localStorage.setItem(ROLE_KEY, value);
  else localStorage.removeItem(ROLE_KEY);
});

export interface Satellite {
  norad_id: number;
  name: string;
  frequency_hz: number | null;
  pipeline: string | null;
  mode: string | null;
  modulation: string | null;
  bandwidth_hz: number | null;
  symbol_rate: number | null;
  transmitter: string | null;
  transmitter_status: string | null;
  min_elevation_deg: number;
  is_featured: boolean;
}

export interface GeoPoint {
  t: number;
  lat: number;
  lon: number;
  alt_km: number;
}

export interface GroundTrack {
  norad_id: number;
  generated_at: string;
  station_lat: number;
  station_lon: number;
  current: GeoPoint | null;
  points: GeoPoint[];
}

export interface Observation {
  id: number;
  satellite_name: string;
  norad_id: number;
  aos: string;
  los: string;
  status: string;
  outcome: string;
  max_elevation_deg: number | null;
  resolution_note: string | null;
}

export interface Station {
  app_name: string;
  environment: string;
  latitude: number;
  longitude: number;
  elevation_m: number;
  guard_band_seconds: number;
  sync_horizon_hours: number;
  worker_offline_after_seconds: number;
}

export interface UserRow {
  id: number;
  username: string;
  role: string;
  is_active: boolean;
  must_change_password: boolean;
  created_at: string;
}

export interface Pipeline {
  id: string;
  name: string;
  description: string;
}

export interface Pass {
  id: number;
  satellite_name: string;
  norad_id: number;
  frequency_hz: number | null;
  pipeline: string | null;
  requested_aos: string;
  requested_los: string;
  aos: string;
  los: string;
  max_elevation_deg: number | null;
  status: string;
  priority: string;
  resolution_note: string | null;
  requested_by_id: number;
}

export interface WorkerStatus {
  worker_id: string;
  last_seen: string;
  online: boolean;
  cached_pass_count: number;
  tracking: boolean;
}

export interface BookingInput {
  norad_id: number;
  satellite_name?: string | null;
  frequency_hz?: number | null;
  pipeline?: string | null;
  requested_aos?: string | null;
  requested_los?: string | null;
  tle?: { name: string; line1: string; line2: string } | null;
}

export interface PassConflictInfo {
  pass_id: number;
  satellite_name: string;
  priority: string;
  aos: string;
  los: string;
}

export interface PassPreviewResponse {
  outcome: string;
  would_conflict: boolean;
  requested_aos: string;
  requested_los: string;
  effective_aos: string | null;
  effective_los: string | null;
  reason: string;
  conflicts: PassConflictInfo[];
}

export interface ApprovalConflictDetail {
  message: string;
  pass_id: number;
  conflicts: {
    pass_id: number;
    satellite_name: string;
    requested_aos: string;
    requested_los: string;
    requested_by_id: number;
  }[];
}

export function isApprovalConflictDetail(x: unknown): x is ApprovalConflictDetail {
  return !!x && typeof x === 'object' && Array.isArray((x as ApprovalConflictDetail).conflicts);
}

export interface ApprovalQueuePass {
  pass_id: number;
  satellite_name: string;
  norad_id: number;
  priority: string;
  status: string;
  requested_aos: string;
  requested_los: string;
  max_elevation_deg: number | null;
  requester_ids: number[];
}

export interface ApprovalQueueBucket {
  window_start: string;
  window_end: string;
  passes: ApprovalQueuePass[];
}

export interface ArtifactInfo {
  name: string;
  size_bytes: number;
  modified_at: string;
}

export class ApiError extends Error {
  status: number;
  /** Parsed JSON error body's `detail` field — a string for most errors, but a
   * structured object for the 409 approval-conflict response. */
  detail: unknown;
  retryAfterSeconds?: number;
  constructor(status: number, message: string, detail?: unknown, retryAfterSeconds?: number) {
    super(message);
    this.status = status;
    this.detail = detail;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

async function parseErrorDetail(res: Response): Promise<{ message: string; detail: unknown }> {
  let detail: unknown = res.statusText;
  try {
    const body = await res.json();
    detail = body.detail ?? body;
  } catch {
    /* non-JSON error body */
  }
  const message =
    typeof detail === 'string'
      ? detail
      : isApprovalConflictDetail(detail)
        ? detail.message
        : JSON.stringify(detail);
  return { message, detail };
}

async function api<T>(path: string, opts: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { ...((opts.headers as Record<string, string>) ?? {}) };
  if (currentToken) headers['Authorization'] = `Bearer ${currentToken}`;
  const res = await fetch(`/api${path}`, { ...opts, headers });
  if (res.status === 401) {
    token.set(null);
    role.set(null);
    throw new ApiError(401, 'Session expired — please log in again.');
  }
  if (!res.ok) {
    const { message, detail } = await parseErrorDetail(res);
    const retryAfter = res.headers.get('Retry-After');
    throw new ApiError(res.status, message, detail, retryAfter ? Number(retryAfter) : undefined);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Fetch a binary response (artifact/backup download) with auth, as a Blob. */
async function apiBlob(path: string): Promise<{ blob: Blob; filename: string }> {
  const headers: Record<string, string> = {};
  if (currentToken) headers['Authorization'] = `Bearer ${currentToken}`;
  const res = await fetch(`/api${path}`, { headers });
  if (!res.ok) {
    const { message, detail } = await parseErrorDetail(res);
    throw new ApiError(res.status, message, detail);
  }
  const disposition = res.headers.get('Content-Disposition') ?? '';
  const match = /filename="?([^"]+)"?/.exec(disposition);
  const filename = match ? match[1] : path.split('/').pop() ?? 'download';
  return { blob: await res.blob(), filename };
}

export function triggerDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export interface Me {
  id: number;
  username: string;
  role: string;
  must_change_password: boolean;
}

export const getMe = () => api<Me>('/auth/me');

export async function login(username: string, password: string): Promise<void> {
  const res = await fetch('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ username, password })
  });
  if (!res.ok) {
    const { message, detail } = await parseErrorDetail(res);
    const retryAfter = res.headers.get('Retry-After');
    throw new ApiError(res.status, message, detail, retryAfter ? Number(retryAfter) : undefined);
  }
  const data = await res.json();
  token.set(data.access_token);
  const me = await getMe();
  role.set(me.role);
  mustChange.set(me.must_change_password);
}

export function logout(): void {
  token.set(null);
  role.set(null);
  mustChange.set(false);
}

export const changePassword = (current_password: string, new_password: string) =>
  api<void>('/auth/change-password', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ current_password, new_password })
  });

export const getSatellites = () => api<Satellite[]>('/satellites');
export const getPipelines = () => api<Pipeline[]>('/pipelines');
export const getPasses = (status?: string) =>
  api<Pass[]>(`/passes${status ? `?status=${encodeURIComponent(status)}` : ''}`);
export const getPass = (id: number) => api<Pass>(`/passes/${id}`);
export const getGroundTrack = (id: number) => api<GroundTrack>(`/passes/${id}/groundtrack`);
export const getObservations = () => api<Observation[]>('/observations');
export const getStation = () => api<Station>('/station');
export const getUsers = () => api<UserRow[]>('/users');
export const getWorkerStatus = () => api<WorkerStatus[]>('/worker/status');
export const approvePass = (id: number, force = false) =>
  api<Pass>(`/passes/${id}/approve${force ? '?force=true' : ''}`, { method: 'POST' });
export const rejectPass = (id: number) => api<Pass>(`/passes/${id}/reject`, { method: 'POST' });
export const bookPass = (input: BookingInput) =>
  api<Pass>('/passes/book', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input)
  });
export const previewPass = (input: {
  norad_id?: number;
  requested_aos: string;
  requested_los: string;
}) =>
  api<PassPreviewResponse>('/passes/preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input)
  });
export const createUser = (username: string, password: string, role: string) =>
  api<UserRow>('/users', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password, role })
  });

export const getApprovalQueue = (bucketHours = 1) =>
  api<ApprovalQueueBucket[]>(`/admin/approval-queue?bucket_hours=${bucketHours}`);

export const featureSatellite = (noradId: number) =>
  api<Satellite>(`/satellites/${noradId}/feature`, { method: 'POST' });
export const unfeatureSatellite = (noradId: number) =>
  api<Satellite>(`/satellites/${noradId}/unfeature`, { method: 'POST' });

export const getArtifacts = (passId: number) => api<ArtifactInfo[]>(`/passes/${passId}/artifacts`);
export const downloadArtifact = (passId: number, filename: string) =>
  apiBlob(`/passes/${passId}/artifacts/${encodeURIComponent(filename)}`);

export const downloadBackup = () => apiBlob('/admin/backup');
