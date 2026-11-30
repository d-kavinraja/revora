import axios from 'axios';
import { useAuthStore, normalizeUserProfile } from '@/store/useAuthStore';
import { API_BASE } from '@/lib/api-transport';
import {
  classifyUserSessionFailure,
} from '@/lib/auth-session';

// Re-exported for existing consumers (events.ts, SSE/media URLs). The value
// now comes from the single shared transport config, which next.config.ts
// also reads for its /api/v1 rewrite — the two can no longer disagree.
export { API_BASE };

// Marks the session-restore request so the 401 interceptor skips it —
// restore failures belong to the dashboard guard (which routes
// `unauthorized` to /login and `unreachable` to the waking-up flow),
// never to the auto-logout path.
declare module 'axios' {
  interface AxiosRequestConfig {
    __revoraRestore?: boolean;
  }
}

export const apiClient = axios.create({
  baseURL: API_BASE,
  // Cookie-based session: the HttpOnly revora_auth_token cookie rides along
  // on every request (cross-origin). The Bearer header below is only the
  // in-memory token for the current tab — never persisted anywhere.
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
    'ngrok-skip-browser-warning': 'true'
  },
});

// Admin authentication is deliberately isolated from the user API client:
// no user Bearer token or user-session response interceptor is involved. The
// dedicated same-origin BFF relays only the opaque admin cookie.
const adminAuthClient = axios.create({
  baseURL: '/api/admin/auth',
  withCredentials: true,
  timeout: 30_000,
  headers: { 'Content-Type': 'application/json' },
});

/** Ping the backend health endpoint. Returns true if server is alive, false if sleeping/unreachable. */
let healthCheckInFlight: Promise<boolean> | null = null;
export function checkHealth(): Promise<boolean> {
  // The dashboard layout, global server overlay and waking-up page all probe
  // health. Share the in-flight request so one navigation cannot fan out into
  // several simultaneous health calls (and several wake-up redirects).
  if (healthCheckInFlight) return healthCheckInFlight;
  healthCheckInFlight = (async () => {
    try {
      const res = await fetch(`${API_BASE}/health`, {
        signal: AbortSignal.timeout(12000),
      });
      return res.ok;
    } catch {
      return false;
    } finally {
      healthCheckInFlight = null;
    }
  })();
  return healthCheckInFlight;
}

// Attach JWT token on every request (in-memory only; HttpOnly cookie is
// attached automatically via withCredentials for post-reload restores).
apiClient.interceptors.request.use((config) => {
  const token = useAuthStore.getState().token;
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

/**
 * Anonymous device id — scopes announcement dismissals to one browser.
 *
 * Not a credential: it grants no access, it only keeps one user's
 * dismissal from hiding an announcement for someone else on a shared
 * device. Signed-in users are tracked by their account instead.
 */
const DEVICE_ID_STORAGE_KEY = 'revora.device-id';

export function readDeviceId(): string | null {
  if (typeof window === 'undefined') return null;
  try {
    const existing = window.localStorage.getItem(DEVICE_ID_STORAGE_KEY);
    if (existing) return existing;
    const generated =
      typeof crypto !== 'undefined' && 'randomUUID' in crypto
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
    window.localStorage.setItem(DEVICE_ID_STORAGE_KEY, generated);
    return generated;
  } catch {
    return null;
  }
}

apiClient.interceptors.request.use((config) => {
  const deviceId = readDeviceId();
  if (deviceId) {
    config.headers['X-Announcement-Device-Id'] = deviceId;
  }
  return config;
});

/**
 * Restore the session after a full page reload. The JWT lives only in the
 * HttpOnly cookie (never localStorage), so the store starts with no token;
 * `/auth/me` proves the cookie is valid and repopulates the non-secret
 * profile. Safe to call at app start — resolves false when logged out.
 */
/**
 * Result of a session-restore attempt. `unauthorized` means the backend
 * rejected the credential (genuinely signed out / expired / revoked);
 * `unreachable` means no answer arrived at all (backend asleep, cold
 * start, timeout, network error) — never treat this as expiry.
 */
export type RestoreOutcome =
  | { ok: true }
  | { ok: false; reason: 'unauthorized' | 'unreachable' | 'disabled' };

// One bounded restore attempt with a cold-start-tolerant timeout (Render
// Free Tier regularly needs 30-60s to wake). Retry UX belongs to the
// waking-up page, not to a polling loop here.
const RESTORE_TIMEOUT_MS = 60_000;

// Each new restore generation owns the right to update the auth store. A
// recovery restore deliberately supersedes the request that was started while
// the backend was waking, so its eventual timeout/502 cannot re-latch
// `restoreReason` after the recovered session has been confirmed.
let restoreSessionGeneration = 0;
let restoreSessionSingleFlight: Promise<RestoreOutcome> | null = null;

async function performSessionRestore(requestId: number): Promise<RestoreOutcome> {
  const isCurrentRequest = () => requestId === restoreSessionGeneration;

  // Session confirmation goes through the same-origin BFF (/api/auth/me) so
  // the first-party session cookie set by the exchange BFF is actually
  // attached. A direct cross-origin call to the backend would drop it and
  // falsely report "session could not be confirmed" even though the exchange
  // succeeded (the bug seen after a restart / on cross-origin setups).
  try {
    const res = await fetch('/api/auth/me', {
      cache: 'no-store',
      credentials: 'same-origin',
      signal: AbortSignal.timeout(RESTORE_TIMEOUT_MS),
    });
    if (!res.ok) {
      let data: { detail?: unknown; code?: unknown } = {};
      try {
        data = (await res.json()) as { detail?: unknown; code?: unknown };
      } catch {
        data = {};
      }
      const reason = classifyUserSessionFailure(res.status, data);
      if (isCurrentRequest()) {
        useAuthStore.setState({ restoreReason: reason });
      }
      return { ok: false, reason };
    }
    const data = (await res.json()) as {
      id: string;
      email: string;
      name: string;
      role: string;
      image?: string;
      avatar_url?: string | null;
      github_username?: string;
      onboarding_completed?: boolean | null;
    };
    if (isCurrentRequest()) {
      useAuthStore.setState({
        token: null, // never reintroduce a JS-readable token
        user: normalizeUserProfile(data),
        isAuthenticated: true,
        restoreReason: null,
      });
    }
    return { ok: true };
  } catch {
    // Network failure / timeout: backend unreachable. Never treat this as a
    // permanent auth failure — the dashboard guard routes to the waking-up
    // flow instead of signing the user out.
    if (isCurrentRequest()) {
      useAuthStore.setState({ restoreReason: 'unreachable' });
    }
    return { ok: false, reason: 'unreachable' };
  } finally {
    // Unblock auth guards: the restore attempt has settled either way.
    if (isCurrentRequest()) {
      useAuthStore.getState().markSessionChecked();
    }
  }
}

/**
 * Share normal concurrent app-shell/callback confirmation attempts. A forced
 * recovery starts a new generation instead, superseding an older request that
 * may have begun while the backend was unavailable.
 */
export function restoreSession(options: { force?: boolean } = {}): Promise<RestoreOutcome> {
  if (!options.force && restoreSessionSingleFlight) {
    return restoreSessionSingleFlight;
  }

  const requestId = ++restoreSessionGeneration;
  const request = performSessionRestore(requestId);
  restoreSessionSingleFlight = request;

  void request
    .finally(() => {
      if (restoreSessionSingleFlight === request) {
        restoreSessionSingleFlight = null;
      }
    })
    .catch(() => {
      // The caller observes the original promise. This catch handles only the
      // promise returned by finally(), avoiding an unhandled rejection.
    });

  return request;
}

/** Routes that require a session; mirrors proxy.ts AUTHENTICATED_ROUTE_PREFIXES. */
const PROTECTED_ROUTE_PREFIXES = [
  '/dashboard',
  '/settings',
  '/repositories',
  '/reviews',
  '/chat',
  '/model-lab',
];

function isProtectedPath(pathname: string): boolean {
  return PROTECTED_ROUTE_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`)
  );
}

// Auto-logout on 401 — local-only by default: a failed request must never
// revoke a session that may still be valid server-side (e.g. the cookie
// never reached us, or the backend hiccupped). Server-side revocation
// happens solely on explicit user sign-out. Clears local state and, when
// on a protected route, hard-navigates to /login so a revoked/expired
// session can never strand the user on a screen stuck retrying requests.
apiClient.interceptors.response.use(
  (res) => res,
  (error) => {
    const status = error.response?.status;
    const data = error.response?.data;
    const detail = String(data?.detail ?? '');
    const code = String(data?.code ?? '');
    const isDisabled403 =
      status === 403 &&
      (code === 'account_disabled' || detail.toLowerCase().includes('disabled'));
    if (status === 401 || isDisabled403) {
      const url =
        typeof error.config?.url === 'string' ? error.config.url : '';
      const isRestore = !!error.config?.__revoraRestore;
      // Public endpoint: no session expected, nothing to clear.
      const isPublic = url.includes('/auth/config');
      // Admin console endpoints use their own isolated session/cookie and
      // self-guard at /admin/login. A 401 there (e.g. no admin cookie) must
      // never clear or redirect the *user* session.
      const isAdminEndpoint = url.includes('/admin/');
      const state = useAuthStore.getState();
      const onProtected =
        typeof window !== 'undefined' &&
        isProtectedPath(window.location.pathname);
      const loginTarget = isDisabled403 ? '/login?reason=disabled' : '/login';
      // Restore failures belong to the dashboard guard; public endpoints
      // and already-signed-out states need no logout round-trip. Logout
      // itself is single-flighted in the store, so concurrent 401s share
      // one clearing pass instead of stampeding.
      if (!isRestore && !isPublic && !isAdminEndpoint && state.isAuthenticated) {
        // Await the cookie-clearing logout BEFORE any hard navigation, so the
        // edge gate cannot bounce us straight back to the dashboard.
        void (async () => {
          await useAuthStore.getState().logout({ revoke: false });
          if (
            onProtected &&
            typeof window !== 'undefined' &&
            window.location.pathname !== '/login'
          ) {
            window.location.assign(loginTarget);
          }
        })();
      } else if (
        !state.isAuthenticated &&
        onProtected &&
        typeof window !== 'undefined' &&
        window.location.pathname !== '/login'
      ) {
        window.location.assign(loginTarget);
      }
    }
    return Promise.reject(error);
  }
);

export type ReviewStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled' | 'stopped' | 'timed_out' | 'waiting' | 'skipped' | 'queued';

export interface PullRequestInfo {
  id: string;
  pr_number: number;
  title: string;
  author: string;
  status: string;
  head_branch: string;
  base_branch: string;
  additions: number;
  deletions: number;
  changed_files: number;
}

export interface KllmReadinessProjection {
  model: string;
  state: 'ready' | 'loading_model' | 'unavailable' | string;
  reason_code: string;
  checked_at: string | null;
}

export interface ReviewSelection {
  repository_mapping_status: 'mapped' | 'not_mapped' | 'unknown' | string;
  repository_provider: string | null;
  repository_model: string | null;
  selection_source:
    | 'repository_mapping'
    | 'routing_fallback'
    | 'unresolved'
    | 'unknown'
    | string;
  selected_provider: string | null;
  selected_provider_slug: string | null;
  selected_provider_name: string | null;
  selected_model: string | null;
  actual_execution_provider: string | null;
  actual_execution_model: string | null;
  execution_status: string | null;
  execution_started: boolean;
  fallback_used?: boolean;
  fallback_reason?: string | null;
  kllm_readiness?: KllmReadinessProjection | null;
}

export interface Review extends ReviewSelection {
  id: string;
  status: ReviewStatus;
  summary: string | null;
  stats: Record<string, unknown>;
  started_at: string | null;
  completed_at: string | null;
  error_message: string | null;
  created_at: string | null;
  github_pr_state: string;
  pr_has_active_review: boolean;
  latest_review_id?: string | null;
  pull_request: PullRequestInfo;
  repository: { id?: string; name: string; full_name: string };
  current_execution?: ReviewExecutionDetail | null;
  last_completed_execution?: ReviewExecutionDetail | null;
}

export interface ReviewExecutionDetail extends ReviewSelection {
  id: string;
  execution_number: number;
  status: string;
  provider: string | null;
  model: string | null;
  summary: string | null;
  stats: Record<string, unknown>;
  duration_ms: number | null;
  started_at: string | null;
  completed_at: string | null;
  error_message?: string | null;
}

export interface ReviewExecution extends ReviewSelection {
  id: string;
  execution_number: number;
  trigger: string;
  status: string;
  started_at: string | null;
  completed_at: string | null;
  duration_ms: number | null;
  model: string | null;
  provider: string | null;
  tokens: Record<string, unknown>;
  summary?: string | null;
  stats?: Record<string, unknown>;
  error_message?: string | null;
}

export interface Repository {
  id: string;
  name: string;
  full_name: string;
  description: string | null;
  language: string | null;
  is_private: boolean;
  is_archived: boolean;
  reviews_enabled: boolean;
  total_reviews: number;
  active_review_status?: 'queued' | 'pending' | 'running' | null;
  last_synced_at: string | null;
  last_reviewed_at: string | null;
  removed_at: string | null;
  permissions_ok: boolean;
  status?: 'active' | 'removed' | 'permission_required' | 'disabled' | 'installation_suspended' | 'installation_inaccessible';
  last_sync?: {
    completed_at: string | null;
    status: string | null;
    error: string | null;
    reason: string | null;
  } | null;
  // Durable per-repository sync state (backend source of truth — survives
  // browser refresh). "running" = sync in progress; "queued" = sync requested;
  // "stale" = orphaned run; "success"/"partial"/"failed" = terminal states.
  sync_state?: {
    status: string | null;
    reason: string | null;
    started_at: string | null;
    completed_at: string | null;
    error: string | null;
    prs_found?: number | null;
    prs_updated?: number | null;
    jobs_enqueued?: number | null;
  } | null;
  settings?: {
    assigned_provider?: string;
    assigned_model?: string;
    assigned_key_id?: string;
    fallback_enabled?: boolean;
  };
  fallback_enabled?: boolean;
}

export interface SyncRun {
  id: string;
  reason: 'startup' | 'background' | 'manual' | 'webhook' | 'recovery' | 'login' | string;
  status: 'running' | 'success' | 'partial' | 'failed' | 'queued' | 'stale' | string;
  started_at: string | null;
  completed_at: string | null;
  error: string | null;
  repo_count: number;
  repos_added: number;
  repos_updated: number;
  repos_removed: number;
  repos_failed: number;
  prs_found: number;
  prs_updated: number;
  jobs_enqueued: number;
  details: Record<string, string> | null;
}

export interface DashboardStats {
  connected_repos: number;
  total_prs_reviewed: number;
  total_issues_caught: number;
  total_completed_reviews: number;
  total_failed_reviews: number;
  issues_caught_available: boolean;
  issues_caught_reason: string | null;
  suggestions_count: number;
  critical_count: number;
  high_count: number;
  medium_count: number;
  low_count: number;
  other_severity_count: number;
}

export interface ApiKey {
  id: string;
  provider: string;
  label: string;
  masked_key: string;
  is_valid: boolean;
  is_enabled: boolean;
  last_used_at: string | null;
  created_at: string;
}

export interface ApiKeyCreate {
  provider: string;
  label: string;
  api_key: string;
}

export interface ApiKeyUpdate {
  label?: string;
  api_key?: string;
}

export interface ThemeConfig {
  theme: string;
  glassmorphic: boolean;
  primary_color: string;
  background_blur: string;
  border_opacity: number;
}

export interface ModelMetadata {
  model_name: string;
  provider: string;
  accessible: boolean;
  admin_disabled?: boolean;
  deprecated: boolean;
  preview: boolean;
  experimental: boolean;
  enterprise_only: boolean;
  region_supported: boolean;
  context_window?: number;
  input_cost?: number;
  output_cost?: number;
  supports_streaming: boolean;
  supports_function_calling: boolean;
  supports_vision: boolean;
  supports_reasoning: boolean;
  status: string;
  validation_timestamp: string;
  /** Managed (kLLM) models only: backend-computed readiness projection. */
  readiness?: string;
  reason_code?: string;
  /** True when the model is not loaded but approved for on-demand loading. */
  loads_on_demand?: boolean;
}

// BYOK Orchestrator types
export interface Provider {
  id: string;
  name: string;
  display_name: string;
  slug: string;
  litellm_provider: string;
  api_key_prefix: string | null;
  api_key_min_length: number;
  default_model: string;
  timeout_seconds: number;
  max_retries: number;
  priority: number;
  supports_streaming: boolean;
  supports_vision: boolean;
  supports_function_calling: boolean;
  supports_reasoning: boolean;
  is_enabled: boolean;
  status: string;
  status_message: string | null;
  status_expires_at: string | null;
  allow_key_addition: boolean;
  /** Server-owned provider (kLLM): no user key, no key UI. */
  is_managed?: boolean;
  created_at: string | null;
  updated_at: string | null;
}

// Managed local kLLM provider (server-owned; the frontend never calls kLLM).
export interface KllmModel {
  key: string;
  status: 'loaded' | 'loading' | 'unloaded' | 'failed' | string;
  loaded: boolean;
  ready: boolean;
  readiness: 'ready' | 'loading' | 'unloaded' | 'failed' | 'unavailable' | 'stale' | string;
  reason_code: string;
  context_window: number | null;
  vision: boolean;
  tags: string[];
  backend_count: number;
}

export interface KllmModelOption {
  model_name: string;
  canonical_model_name: string;
  provider: string;
  readiness: string;
  reason_code: string;
  loads_on_demand: boolean;
  context_window: number | null;
  supports_vision: boolean;
  status: string;
  validation_timestamp: string;
}

export interface KllmBackend {
  /** Opaque control handles are exposed only in the admin namespace. */
  id: string | null;
  model: string | null;
  healthy: boolean;
  state: 'running' | 'draining' | 'retiring' | 'unhealthy' | string;
  up_s: number | null;
  left_s: number | null;
  draining: boolean;
  replaced_by: string | null;
  sessions: number | null;
  inflight: number | null;
  idle_s: number | null;
  errors_5m: number;
  pinned: boolean;
  rpm: number | null;
  quota_used_h: number | null;
  quota_limit_h: number | null;
  gpu: {
    count: number;
    used_mib: number | null;
    total_mib: number | null;
    util: number | null;
    age_s: number | null;
    status: string | null;
  } | null;
}

export interface KllmPending {
  /** Opaque control handles are exposed only in the admin namespace. */
  id: string | null;
  model: string | null;
  phase: string;
  failed: boolean;
  age_s: number | null;
}

export interface KllmSummary {
  backends: number;
  healthy_backends: number;
  running_backends: number;
  draining_backends: number;
  pinned_backends: number;
  sessions: number;
  inflight: number;
  loaded_models: number;
  ready_models: number;
  loading_models: number;
  failed_models: number;
  pending_backends: number;
}

export interface KllmStatus {
  enabled: boolean;
  configured: boolean;
  reachable: boolean;
  stale: boolean;
  generated_at: string;
  age_seconds: number;
  error: string | null;
  relay_health: { ok: boolean; inflight: number };
  summary: KllmSummary;
  models: KllmModel[];
  backends: KllmBackend[];
  pending: KllmPending[];
  clients: Array<{ kind: string; sessions: number; rpm: number | null }>;
  traffic: { rpm: number | null; ttft_p50: number | null };
  supervisor: boolean;
  autoscale: boolean;
}

// Unified Chat model catalog (kLLM + Revora-managed hosted Ollama).
export interface ChatCatalogModel {
  key: string;
  provider: 'kllm' | 'hosted-ollama' | string;
  category: 'kllm' | 'hosted' | string;
  display_name: string;
  status: string;
  loaded: boolean;
  ready: boolean;
  installed: boolean;
  admin_loadable: boolean;
  digest: string | null;
  last_verified_at: string | null;
  runtime_unknown: boolean;
  partial: boolean;
  load_state: string | null;
  readiness: string;
  reason_code: string;
  context_window: number | null;
  vision: boolean;
  tags: string[];
  resident: boolean;
  backend_count: number;
}

export interface ChatCatalogProvider {
  provider: string;
  enabled: boolean;
  configured: boolean;
  reachable: boolean;
  stale: boolean;
  error: string | null;
  wake_enabled: boolean;
  waking: boolean;
  installed_count: number;
  loaded_count: number;
  last_verified_at: string | null;
  discovery_partial: boolean;
  state: string;
  reason: string;
  discovery_ok: boolean;
  last_success_at: string | null;
  cooldown_until: string | null;
}

export interface ChatCatalog {
  enabled: boolean;
  reachable: boolean;
  stale: boolean;
  generated_at: string;
  providers: ChatCatalogProvider[];
  models: ChatCatalogModel[];
}

// kLLM Cloud (independent managed provider: admin-approved Chat + Review models)
export interface CloudModelStatus {
  key: string;
  model_id: string;
  display_name: string;
  description: string | null;
  category: string;
  context_window: number | null;
  vision: boolean;
  tags: string[];
  chat_enabled: boolean;
  review_enabled: boolean;
  /** Per-surface readiness; absent on older admin payloads. */
  chat_ready?: boolean;
  review_ready?: boolean;
  chat_reason_code?: string;
  review_reason_code?: string;
  /** @deprecated Chat alias kept for older clients. */
  ready: boolean;
  /** @deprecated Chat alias kept for older clients. */
  reason_code: string;
  runtime_state?: string;
  runtime_reason?: string | null;
}

export interface CloudStatus {
  provider: string;
  name: string;
  attribution: string;
  enabled: boolean;
  configured: boolean;
  reachable: boolean;
  stale: boolean;
  state: string;
  reason: string;
  last_success_at: string | null;
  models: CloudModelStatus[];
  counts: Record<string, number>;
}

export interface AdminCloudModel extends CloudModelStatus {
  classification: string;
  canonical: string | null;
  family: string | null;
  approved: boolean;
  disabled: boolean;
  available: boolean;
}

export interface CloudBackendWarm {
  state: string;
  checked_at: string | null;
  detail: string | null;
}

export interface AdminCloudDiagnostics {
  provider: string;
  name: string;
  enabled: boolean;
  configured: boolean;
  credential_configured: boolean;
  reachable: boolean;
  stale: boolean;
  state: string;
  reason: string;
  error: string | null;
  error_reason: string | null;
  last_success_at: string | null;
  catalog_age_seconds: number | null;
  cache_ttl_seconds: number;
  concurrency_limit: number;
  queue_timeout_seconds: number;
  counts: Record<string, number>;
  overlay: Record<string, number>;
  backend_warm: CloudBackendWarm;
  models: AdminCloudModel[];
}

export interface AdminCloudActionResult {
  status: string;
  model: AdminCloudModel | null;
  refreshed?: boolean | null;
  throttled?: boolean | null;
  advertised?: number | null;
  backend_warm?: CloudBackendWarm | null;
}

export interface AdminCloudModelUpdate {
  approved?: boolean;
  disabled?: boolean;
  chat_enabled?: boolean;
  review_enabled?: boolean;
  message?: string | null;
}
export interface SpeechConfig {
  enabled: boolean;
  max_recording_seconds: number;
  max_audio_mb: number;
}

export interface SpeechStatus {
  enabled: boolean;
  state: 'disabled' | 'ready' | 'unavailable' | 'recovering' | 'authentication_error' | 'configuration_error' | 'error';
  ready: boolean;
  max_recording_seconds: number;
  max_audio_mb: number;
}

export interface AdminSpeechEngine {
  model: string;
  device: string;
  compute_type: string;
  language: string;
  max_concurrent_inferences: number;
}

export interface AdminSpeechService {
  configured: boolean;
  reachable: boolean;
  ready: boolean;
  active: number;
  queued: number;
  capacity: number;
  error: string | null;
}

export interface AdminSpeechStatus {
  enabled: boolean;
  environment_enabled: boolean;
  version: number;
  max_recording_seconds: number;
  max_audio_mb: number;
  queue_timeout_s: number;
  engine: AdminSpeechEngine;
  service: AdminSpeechService;
}

export interface AdminSpeechUpdate {
  enabled: boolean;
  max_recording_seconds?: number;
  max_audio_mb?: number;
  queue_timeout_s?: number;
  version: number;
}

// Admin hosted-Ollama controls.
export interface AdminHostedModel {
  key: string;
  model: string;
  status: string;
  loaded: boolean;
  ready: boolean;
  readiness: string;
  reason_code: string;
  context_window: number | null;
  vision: boolean;
  tags: string[];
  resident: boolean;
}

export interface AdminHostedConcurrency {
  max_concurrent_requests: number;
  max_concurrent_requests_per_model: number;
  queue_timeout_s: number;
  inflight: number;
  queued: number;
  inflight_by_model: Record<string, number>;
  distributed: boolean;
}

export interface AdminHostedWake {
  enabled: boolean;
  configured: boolean;
  waking: boolean;
  last_error: string | null;
}

export interface AdminHostedStatus {
  enabled: boolean;
  env_enabled: boolean;
  selection_enabled: boolean;
  configured: boolean;
  reachable: boolean;
  stale: boolean;
  generated_at: string;
  age_seconds: number;
  error: string | null;
  version: string | null;
  models: AdminHostedModel[];
  concurrency: AdminHostedConcurrency;
  wake: AdminHostedWake;
}

export interface KllmAutoloadGroup {
  enabled: boolean;
  allowed_models: string[];
}

export interface KllmAutoloadPolicy {
  review_autoload: KllmAutoloadGroup;
  login_preload: KllmAutoloadGroup;
  active_session_autoload: KllmAutoloadGroup;
  load_timeout_seconds: number;
  max_concurrent_loads: number;
  login_preload_cooldown_seconds: number;
  changed_at: string | null;
  changed_by: string | null;
  version: number;
}

export interface AdminKllmBackend extends KllmBackend {
  id: string;
}

export interface AdminKllmPending extends KllmPending {
  id: string;
}

export interface KllmManualUnloadBlock {
  model: string;
  blocked_at: string;
  blocked_by: string;
  reason: string;
}

export interface AdminKllmStatus
  extends Omit<KllmStatus, 'backends' | 'pending'> {
  backends: AdminKllmBackend[];
  pending: AdminKllmPending[];
  autoload: KllmAutoloadPolicy;
  manual_unload_blocks: KllmManualUnloadBlock[];
  active_sessions: number;
  always_on_size: number | null;
  always_on_desired_pool: number | null;
  always_on_min_backends: number | null;
  always_on_verified: boolean;
  default_model: string | null;
}

export interface KllmSessionRead {
  active: boolean;
  last_seen_at: string | null;
  expires_at: string | null;
}

export interface KllmSessionReconciliation {
  model: string;
  state: string;
  reason_code: string;
  status?: string | null;
}

export interface KllmSessionHeartbeatResponse {
  session: KllmSessionRead;
  models: KllmSessionReconciliation[];
}

export interface KllmActionResult {
  status: string;
  model?: string | null;
  automatic_loading_blocked?: boolean;
  always_on_disabled?: boolean;
  manual_block_cleared?: boolean;
  models_affected?: string[];
  size?: number | null;
  desired_pool_size?: number | null;
  effective_min_backends?: number | null;
  effective_size?: number | null;
  effectively_disabled?: boolean | null;
  verified?: boolean;
  stopped?: number | null;
  pending_stopped?: number | null;
  targets?: number | null;
  remaining_backends?: number | null;
  remaining_pending?: number | null;
  sessions_affected?: number | null;
  inflight_affected?: number | null;
  errors?: number | null;
}

export interface KllmTelemetry {
  available: boolean;
  stale: boolean;
  generated_at: string;
  age_seconds: number;
  error: string | null;
  reason: string | null;
  gpus: Array<{
    index: number | null;
    used_mib: number | null;
    total_mib: number | null;
    util: number | null;
    temp: number | null;
  }>;
  backends: Array<{
    id: string | null;
    model: string | null;
    gpu_used_mib: number | null;
    gpu_total_mib: number | null;
    gpu_util: number | null;
    sessions: number;
    inflight: number;
    rpm: number | null;
  }>;
  totals: {
    gpu_used_mib: number;
    gpu_total_mib: number;
    gpu_util: number | null;
    backends: number;
    sessions: number;
    inflight: number;
    rpm: number;
  };
}

export interface KllmActivityItem {
  id: string;
  status: string;
  model: string | null;
  repository_full_name: string | null;
  pr_number: number | null;
  started_at: string | null;
  completed_at: string | null;
  duration_ms: number | null;
  total_tokens: number | null;
  has_error: boolean;
}

export interface DiscoveredModel {
  id: string;
  provider_slug: string;
  model_id: string;
  display_name: string;
  context_window: number | null;
  is_free: boolean;
  description: string | null;
  last_synced_at: string;
}

export interface ProviderHealth {
  id: string;
  provider: string;
  status: string;
  avg_latency_ms: number;
  success_rate: number;
  error_rate: number;
  total_requests: number;
  failed_requests: number;
  circuit_state: string;
  circuit_opened_at: string | null;
  consecutive_failures: number;
  last_error: string | null;
  last_error_at: string | null;
  last_checked_at: string | null;
  last_latency_ms: number | null;
  last_model: string | null;
  created_at: string | null;
}

export interface ApiKeyHealth {
  id: string;
  key_id: string;
  status: string;
  error_type: string | null;
  error_message: string | null;
  latency_ms: number | null;
  model_name?: string | null;
  checked_at: string;
}

export interface OperationItemResult {
  status: string;
  message: string;
  error_type: string | null;
  model: string | null;
  latency_ms: number | null;
  checked_at: string | null;
}

export interface OperationJob {
  id: string;
  operation_type: string;
  status: string;
  payload: Record<string, unknown> | null;
  result: {
    summary?: { total: number; succeeded: number; failed: number; busy: number };
    items?: Record<string, OperationItemResult>;
    provider?: string;
    status?: string;
    message?: string;
    error_type?: string | null;
    model?: string | null;
    latency_ms?: number | null;
    checked_at?: string | null;
    progress_current?: number;
  } | null;
  progress_current: number;
  progress_total: number;
  created_at: string | null;
  updated_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  error_text: string | null;
}

export interface UsageSummary {
  period: string;
  total_cost_usd: number;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  request_count: number;
  by_provider: Record<string, number>;
  by_model: Record<string, number>;
  by_feature: Record<string, number>;
}

export interface DailyCost {
  date: string;
  cost_usd: number;
  tokens: number;
}

export interface UsageRecord {
  id: string;
  provider: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  total_cost_usd: number;
  feature: string;
  latency_ms: number;
  is_fallback: boolean;
  created_at: string;
}

export interface CostBudget {
  id: string;
  user_id: string;
  budget_type: string;
  limit_usd: number;
  spent_usd: number;
  provider: string | null;
  feature: string | null;
  is_active: boolean;
  reset_at: string | null;
}

export interface FailoverLog {
  id: string;
  user_id: string;
  feature: string;
  failed_provider: string;
  failed_model: string;
  failure_reason: string;
  fallback_provider: string;
  fallback_model: string;
  attempt_number: number;
  total_latency_ms: number;
  created_at: string;
}

export interface LLMRequestLog {
  id: string;
  request_id: string;
  provider: string;
  model: string;
  feature: string;
  status: string;
  error_type: string | null;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  was_fallback: boolean;
  attempt_number: number;
  started_at: string;
}

export interface ModelRoute {
  provider: string;
  model: string;
  litellm_model: string;
  api_key_id: string | null;
  estimated_cost_per_1k: number;
}

export interface HealthDashboard {
  providers: ProviderHealth[];
  recent_failovers: FailoverLog[];
  circuit_breakers: Record<string, string>;
}

export interface CostBudgetCreate {
  budget_type: string;
  limit_usd: number;
  provider?: string;
  feature?: string;
}

export interface LLMExecuteRequest {
  messages: Array<{ role: string; content: string }>;
  feature?: string;
  preferred_provider?: string;
  preferred_model?: string;
  api_key_id?: string;
}

export interface LLMExecuteResponse {
  content: string;
  provider: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  latency_ms: number;
  estimated_cost_usd: number;
  is_fallback: boolean;
}

export interface RepoGithubStats {
  stars: number;
  forks: number;
  open_issues: number;
  contributors: number;
  owner_avatar_url: string | null;
  homepage: string | null;
  topics: string[];
  watchers: number;
}

export interface UsageFilters {
  provider?: string;
  api_key_id?: string;
  model?: string;
  repo_id?: string;
  start_date?: string;
  end_date?: string;
}

const buildFilterQuery = (filters?: UsageFilters) => {
  if (!filters) return '';
  const params = new URLSearchParams();
  if (filters.provider) params.append('provider', filters.provider);
  if (filters.api_key_id) params.append('api_key_id', filters.api_key_id);
  if (filters.model) params.append('model', filters.model);
  if (filters.repo_id) params.append('repo_id', filters.repo_id);
  if (filters.start_date) params.append('start_date', filters.start_date);
  if (filters.end_date) params.append('end_date', filters.end_date);
  const q = params.toString();
  return q ? `&${q}` : '';
};

export const api = {
  // Repository Lifecycle
  refreshInstallation: () => apiClient.post<{ status: string; message: string; new_count: number; removed_count: number; updated_count: number; synced: string[] }>('/repositories/refresh-installation').then((r) => r.data),
  getRepositoryStatus: (id: string) => apiClient.get<{ id: string; full_name: string; status: string; reviews_enabled: boolean; last_synced_at: string | null; settings: Record<string, unknown>; permissions: Record<string, unknown> }>(`/repositories/${id}/status`).then((r) => r.data),

  // Review Lifecycle
  rerunReview: (id: string) => apiClient.post<{ status: string; message: string; new_review_id: string }>(`/reviews/${id}/rerun`).then((r) => r.data),
  retryReview: (id: string) => apiClient.post<{ status: string; message: string; new_review_id: string }>(`/reviews/${id}/retry`).then((r) => r.data),
  restartReview: (id: string) => apiClient.post<{ status: string; message: string; new_review_id: string }>(`/reviews/${id}/restart`).then((r) => r.data),
  getReviewHistory: (id: string) =>
    apiClient
      .get<{
        current_review_id: string;
        current_status: string;
        history: Review[];
        executions: ReviewExecution[];
      }>(`/reviews/${id}/history`)
      .then((r) => r.data),
  getReviewTimeline: (id: string) => apiClient.get<{ review_id: string; timeline: Array<{ id: string; stage: string; status: string; started_at: string | null; completed_at: string | null; duration_ms: number | null; message: string | null; metrics: Record<string, unknown> }> }>(`/reviews/${id}/timeline`).then((r) => r.data),

  // Existing
  getStats: () => apiClient.get<DashboardStats>('/dashboard/stats').then((r) => r.data),
  getReviews: (limit = 20) => apiClient.get<Review[]>(`/reviews?limit=${limit}`).then((r) => r.data),
  getReview: (id: string) => apiClient.get<Review>(`/reviews/${id}`).then((r) => r.data),
  cancelReview: (id: string) => apiClient.post<{ status: string; message: string }>(`/reviews/${id}/cancel`).then((r) => r.data),
  getRepositories: (includeRemoved = false) =>
    apiClient.get<Repository[]>('/repositories', { params: { include_removed: includeRemoved } }).then((r) => r.data),
  getSyncRuns: (limit = 50) =>
    apiClient.get<SyncRun[]>('/repositories/sync-runs', { params: { limit } }).then((r) => r.data),
  syncRepository: (id: string) => apiClient.post<{ status: string; message: string }>(`/repositories/${id}/sync`).then((r) => r.data),
  syncAllRepositories: () => apiClient.post<{ status: string; message: string }>('/repositories/sync-all').then((r) => r.data),
  getRepoGithubStats: (id: string) => apiClient.get<RepoGithubStats>(`/repositories/${id}/github-stats`).then((r) => r.data),
  getApiKeys: () => apiClient.get<ApiKey[]>('/api-keys').then((r) => r.data),
  createApiKey: (data: ApiKeyCreate) => apiClient.post<ApiKey>('/api-keys', data).then((r) => r.data),
  updateApiKey: (id: string, data: ApiKeyUpdate) => apiClient.put<ApiKey>(`/api-keys/${id}`, data).then((r) => r.data),
  deleteApiKey: (id: string) => apiClient.delete<void>(`/api-keys/${id}`).then((r) => r.data),
  testApiKey: (id: string) => apiClient.post<OperationJob>(`/api-keys/${id}/test`).then((r) => r.data),
  getThemeConfig: () => apiClient.get<ThemeConfig>('/ui/settings/theme').then((r) => r.data),
  validateForm: (data: { provider: string; api_key: string; label: string }) =>
    apiClient.post<{ valid: boolean; errors: Record<string, string> }>('/ui/settings/validate-form', data).then((r) => r.data),
  getAvailableModels: () =>
    apiClient.get<Record<string, ModelMetadata[]>>(
      '/repositories/available-models',
      // Live provider probing on the backend can run well past 15s with
      // several keys (each provider is a separate network round-trip);
      // keep a generous cap so a stuck request can't spin forever.
      { timeout: 90_000 },
    ).then((r) => r.data),
  updateRepositoryConfig: (id: string, config: { assigned_provider?: string; assigned_model?: string; assigned_key_id?: string; reviews_enabled?: boolean; fallback_enabled?: boolean }) =>
    apiClient.patch<Repository>(`/repositories/${id}/config`, config).then((r) => r.data),
  getAuthConfig: () => apiClient.get<{ github_client_id: string }>('/auth/config').then((r) => r.data),
  completeOnboarding: () =>
    apiClient
      .post<{ status: string; onboarding_completed: boolean }>('/auth/onboarding/complete', {})
      .then((r) => r.data),

  // OAuth login-CSRF state (single-use; verified at POST /auth/github)
  startOAuthState: () => apiClient.get<{ state: string }>('/auth/oauth/start').then((r) => r.data),

  // API Keys - Enhanced
  rotateApiKey: (id: string, newKey: string) =>
    apiClient.post<ApiKey>(`/api-keys/${id}/rotate`, { api_key: newKey }).then((r) => r.data),
  validateAllKeys: () =>
    apiClient.post<OperationJob>(
      '/api-keys/validate-all',
      {},
      // Enqueue only; the worker performs validation asynchronously.
      { timeout: 30000 },
    ).then((r) => r.data),
  getKeyHealth: (id: string) =>
    apiClient.get<ApiKeyHealth[]>(`/api-keys/${id}/health`).then((r) => r.data),
  getOperation: (id: string) =>
    apiClient.get<OperationJob>(`/operations/${id}`).then((r) => r.data),
  listOperations: (params?: { active_only?: boolean; operation_type?: string; limit?: number }) =>
    apiClient.get<OperationJob[]>('/operations', { params }).then((r) => r.data),

  // Providers
  getProviders: () => apiClient.get<Provider[]>('/providers').then((r) => r.data),
  getProvider: (slug: string) => apiClient.get<Provider>(`/providers/${slug}`).then((r) => r.data),
  updateProvider: (slug: string, data: Partial<Provider>) =>
    apiClient.put<Provider>(`/providers/${slug}`, data).then((r) => r.data),
  toggleProvider: (slug: string, enabled: boolean) =>
    apiClient.post<Provider>(`/providers/${slug}/toggle`, { is_enabled: enabled }).then((r) => r.data),
  getProviderCapabilities: () =>
    apiClient.get<Record<string, string[]>>('/providers/capabilities').then((r) => r.data),
  syncProviderModels: (slug: string) =>
    apiClient.post<DiscoveredModel[]>(`/providers/${slug}/sync-models`).then((r) => r.data),
  getProviderModels: (slug: string) =>
    apiClient.get<DiscoveredModel[]>(`/providers/${slug}/models`).then((r) => r.data),

  // Managed local kLLM (server-owned; proxied through the Revora backend)
  getChatModels: (signal?: AbortSignal) =>
    apiClient
      .get<ChatCatalog>('/chat/models', { signal })
      .then((r) => r.data),
  getCloudStatus: (signal?: AbortSignal) =>
    apiClient.get<CloudStatus>('/kllm-cloud/status', { signal }).then((r) => r.data),
  getChatModes: (signal?: AbortSignal) =>
    apiClient.get<ChatModeSettings>('/platform/chat-modes', { signal }).then((r) => r.data),
  listPersistentChats: () =>
    apiClient.get<PersistentConversationSummary[]>('/persistent-chat/conversations').then((r) => r.data),
  getPersistentChat: (id: string) =>
    apiClient.get<PersistentConversation>(`/persistent-chat/conversations/${id}`).then((r) => r.data),
  createPersistentChat: (data: { title?: string; model?: string | null }) =>
    apiClient.post<PersistentConversation>('/persistent-chat/conversations', data).then((r) => r.data),
  renamePersistentChat: (id: string, title: string) =>
    apiClient.patch<PersistentConversationSummary>(`/persistent-chat/conversations/${id}`, { title }).then((r) => r.data),
  deletePersistentChat: (id: string) =>
    apiClient.delete<void>(`/persistent-chat/conversations/${id}`).then((r) => r.data),
  editPersistentMessage: (chatId: string, messageId: string, data: { content: string; model?: string }) =>
    apiClient.put(`/persistent-chat/conversations/${chatId}/messages/${messageId}`, data),
  regeneratePersistentMessage: (chatId: string, messageId: string, model?: string) =>
    apiClient.post(`/persistent-chat/conversations/${chatId}/messages/${messageId}/regenerate`, { model }),
  getSpeechConfig: (signal?: AbortSignal) =>
    apiClient
      .get<SpeechConfig>('/stt/config', { signal })
      .then((r) => r.data),
  getSpeechStatus: (signal?: AbortSignal) =>
    apiClient
      .get<SpeechStatus>('/stt/status', { signal })
      .then((r) => r.data),
  getKllmStatus: (signal?: AbortSignal) =>
    apiClient
      .get<KllmStatus>('/kllm/status', { signal })
      .then((r) => r.data),
  sessionHeartbeat: (
    clientSessionId: string,
    active = true,
    signal?: AbortSignal,
  ) =>
    apiClient
      .post<KllmSessionHeartbeatResponse>(
        '/kllm/session/heartbeat',
        {
          client_session_id: clientSessionId,
          active,
        },
        { signal },
      )
      .then((r) => r.data),
  endKllmSession: (clientSessionId: string) =>
    apiClient
      .post<KllmSessionRead>('/kllm/session/end', {
        client_session_id: clientSessionId,
        active: false,
      })
      .then((r) => r.data),
  getKllmSessionStatus: (clientSessionId: string, signal?: AbortSignal) =>
    apiClient
      .get<KllmSessionRead>('/kllm/session', {
        params: { client_session_id: clientSessionId },
        signal,
      })
      .then((r) => r.data),
  getKllmReadyModels: () =>
    apiClient.get<KllmModel[]>('/kllm/models').then((r) => r.data),
  getKllmModelOptions: () =>
    apiClient.get<KllmModelOption[]>('/kllm/models/options').then((r) => r.data),
  getKllmTelemetry: (signal?: AbortSignal) =>
    apiClient.get<KllmTelemetry>('/kllm/telemetry', { signal }).then((r) => r.data),
  getKllmActivity: (limit = 20, signal?: AbortSignal) =>
    apiClient
      .get<{ enabled: boolean; items: KllmActivityItem[] }>('/kllm/activity', {
        params: { limit },
        signal,
      })
      .then((r) => r.data),

  // Usage
  getUsageSummary: (period = 'month', filters?: UsageFilters) =>
    apiClient.get<UsageSummary>(`/platform-usage/summary?period=${period}${buildFilterQuery(filters)}`).then((r) => r.data),
  getUsageTrend: (days = 30, filters?: UsageFilters) =>
    apiClient.get<DailyCost[]>(`/platform-usage/trend?days=${days}${buildFilterQuery(filters)}`).then((r) => r.data),
  getUsageBreakdown: (period = 'month', filters?: UsageFilters) =>
    apiClient.get<Record<string, unknown>>(`/platform-usage/breakdown?period=${period}${buildFilterQuery(filters)}`).then((r) => r.data),
  getUsageRecords: (limit = 50, offset = 0, filters?: UsageFilters) =>
    apiClient.get<UsageRecord[]>(`/platform-usage/records?limit=${limit}&offset=${offset}${buildFilterQuery(filters)}`).then((r) => r.data),

  // Budgets
  getBudgets: () => apiClient.get<CostBudget[]>('/platform-usage/budgets').then((r) => r.data),
  createBudget: (data: { budget_type: string; limit_usd: number; provider?: string; feature?: string }) =>
    apiClient.post<CostBudget>('/platform-usage/budgets', data).then((r) => r.data),
  updateBudget: (id: string, data: Partial<CostBudget>) =>
    apiClient.put<CostBudget>(`/platform-usage/budgets/${id}`, data).then((r) => r.data),
  deleteBudget: (id: string) =>
    apiClient.delete<void>(`/platform-usage/budgets/${id}`).then((r) => r.data),

  // Health
  getProviderHealth: () => apiClient.get<ProviderHealth[]>('/health/providers').then((r) => r.data),
  getProviderHealthDetail: (slug: string) =>
    apiClient.get<ProviderHealth>(`/health/providers/${slug}`).then((r) => r.data),
  checkProviderHealth: (slug: string) =>
    apiClient.post<OperationJob>(`/health/providers/${slug}/check`).then((r) => r.data),
  getFailovers: () => apiClient.get<FailoverLog[]>('/health/failovers').then((r) => r.data),
  getCircuitBreakers: () => apiClient.get<Record<string, string>>('/health/circuit-breakers').then((r) => r.data),

  // Routing
  getRoutes: (feature = 'code_review') =>
    apiClient.get<{ routes: ModelRoute[] }>(`/routing/routes?feature=${feature}`).then((r) => r.data),
  recommendRoute: (feature: string) =>
    apiClient.get<ModelRoute>(`/routing/recommend/${feature}`).then((r) => r.data),
  getRoutingPreferences: () =>
    apiClient.get<{ routing: Record<string, { provider: string; model: string }> }>('/routing/preferences').then((r) => r.data),
  updateRoutingPreferences: (routing: Record<string, { provider: string; model: string }>) =>
    apiClient.put<{ status: string; routing: Record<string, { provider: string; model: string }> }>('/routing/preferences', { routing }).then((r) => r.data),
  getModelsPerProvider: () =>
    apiClient.get<Record<string, Array<{model: string; litellm_model: string}>>>(
      '/routing/models-per-provider',
      // Same live-probe path as getAvailableModels — generous per-call cap.
      { timeout: 90_000 },
    ).then((r) => r.data),

  // Analytics
  getRequestLogs: (limit = 50, offset = 0, filters?: UsageFilters) => {    let query = `/platform-analytics/requests?limit=${limit}&offset=${offset}`;
    if (filters) {
        query += buildFilterQuery(filters);
    }
    return apiClient.get<LLMRequestLog[]>(query).then((r) => r.data);
  },
  getErrorSummary: (filters?: UsageFilters) => {
    let query = '/platform-analytics/errors';
    if (filters) {
        query += `?${buildFilterQuery(filters).substring(1)}`;
    }
    return apiClient.get<{ total_errors: number; by_type: Record<string, number>; by_provider: Record<string, number>; error_rate: number }>(query).then((r) => r.data);
  },
  getLatencyStats: (filters?: UsageFilters) => {
    let query = '/platform-analytics/latency';
    if (filters) {
        query += `?${buildFilterQuery(filters).substring(1)}`;
    }
    return apiClient.get<Record<string, number>>(query).then((r) => r.data);
  },
  getFeatureUsage: (filters?: UsageFilters) => {
    let query = '/platform-analytics/features';
    if (filters) {
        query += `?${buildFilterQuery(filters).substring(1)}`;
    }
    return apiClient.get<Array<{ feature: string; request_count: number; total_cost_usd: number; total_tokens: number; avg_latency_ms: number }>>(query).then((r) => r.data);
  },
  getProviderComparison: (filters?: UsageFilters) => {
    let query = '/platform-analytics/providers';
    if (filters) {
        query += `?${buildFilterQuery(filters).substring(1)}`;
    }
    return apiClient.get<Array<{ provider: string; request_count: number; success_rate: number; avg_latency_ms: number; total_cost_usd: number; total_tokens: number }>>(query).then((r) => r.data);
  },

  // Platform status (public, unauthenticated): maintenance state, feature
  // flags and blocked-provider explanations.
  getPlatformStatus: () =>
    apiClient.get<PublicPlatformStatus>('/platform/status').then((r) => r.data),

  // Feature flags (public): status + admin message per key — powers the
  // dashboard gating wrappers and sidebar hiding (§11.1).
  getPlatformFeatures: () =>
    apiClient.get<PlatformFeatures>('/platform/features').then((r) => r.data),
  getUsageAnalyticsStatus: () =>
    apiClient.get<{ enabled: boolean }>('/platform/usage-analytics').then((r) => r.data),

  // Phase 7 — public announcement feed (published + active only).
  getAnnouncements: () =>
    apiClient.get<PublicAnnouncementRead[]>('/platform/announcements').then((r) => r.data),
  // Dismissal / impression markers. Both are idempotent and scoped to the
  // calling subject (signed-in user, else anonymous device).
  dismissAnnouncement: (id: string) =>
    apiClient
      .post<{ status: string; id: string }>(`/platform/announcements/${id}/dismiss`)
      .then((r) => r.data),
  markAnnouncementSeen: (id: string) =>
    apiClient
      .post<{ status: string; id: string }>(`/platform/announcements/${id}/seen`)
      .then((r) => r.data),
};

// ---------------------------------------------------------------------------
// Admin console API (isolated server-side session: revora_admin_session cookie)
// ---------------------------------------------------------------------------
export interface AdminSessionInfo {
  username: string;
  expires_at: string;
}

export interface ScalarMetric {
  available: boolean;
  value: number | string | null;
  reason: string | null;
}

export interface NumericMetric {
  available: boolean;
  value: number | null;
  reason: string | null;
  sample_size: number | null;
}

export interface AdminPeriodRead {
  key: string;
  start: string;
  end: string;
}

export interface AdminCredentialBreakdown {
  provider: string;
  total: number;
  valid: number;
  invalid: number;
  enabled: number;
  disabled: number;
}

export interface AdminProviderModelCount {
  provider: string | null;
  model: string | null;
  count: number;
}

export interface AdminFailureCategory {
  category: string;
  count: number;
}

export interface AdminExecutionOutcomes {
  successful: number;
  failed: number;
  cancelled: number;
  processing: number;
  other: number;
  eligible: number;
  total: number;
}

export interface AdminFailureBreakdown {
  provider: string | null;
  successful: number;
  failed: number;
  cancelled: number;
  processing: number;
  other: number;
  eligible: number;
  total: number;
  failure_rate: number | null;
}

export interface AdminFailureModelBreakdown {
  provider: string | null;
  model: string | null;
  successful: number;
  failed: number;
  cancelled: number;
  processing: number;
  other: number;
  eligible: number;
  total: number;
  failure_rate: number | null;
}

export interface AdminProviderHealthRead {
  provider: string;
  status: string;
  success_rate: number | null;
  circuit_state: string | null;
  last_error: string | null;
  last_error_at: string | null;
  snapshot_at: string | null;
}

export interface AdminMaintenanceState {
  enabled: boolean;
  title: string | null;
  message: string | null;
  expected_return_at: string | null;
}

export interface AdminMaintenanceFull extends AdminMaintenanceState {
  reason: string | null;
  changed_by: string | null;
  changed_at: string | null;
  version: number;
}

export interface AdminMaintenanceUpdate {
  enabled?: boolean | null;
  title?: string | null;
  message?: string | null;
  expected_return_at?: string | null;
  reason?: string | null;
  version?: number | null;
}

export interface AdminUsageAnalytics {
  enabled: boolean;
  changed_by: string | null;
  changed_at: string | null;
  version: number;
}

export interface AdminUsageAnalyticsUpdate {
  enabled: boolean;
  version?: number | null;
}

export interface PublicMaintenanceState {
  enabled: boolean;
  title: string | null;
  message: string | null;
  expected_return_at: string | null;
}

export interface DisabledProviderRead {
  slug: string;
  message: string | null;
  expires_at: string | null;
}

export interface PublicPlatformStatus {
  maintenance: PublicMaintenanceState;
  features: Record<string, string>;
  disabled_providers: DisabledProviderRead[];
}

export interface PublicAnnouncementRead {
  id: string;
  title: string;
  message: string;
  kind: string;
  starts_at: string | null;
  ends_at: string | null;
  link_url: string | null;
  link_label: string | null;
  is_dismissible: boolean;
  /** Published-content revision. A bumped version makes the announcement
   *  eligible again for users who dismissed the previous version. */
  version: number;
  /** once_until_dismissed | every_login | recurring */
  display_policy: string;
  /** Reappearance interval in minutes (recurring policy only). */
  recur_interval_minutes: number | null;
  /** Reserved targeting vocabulary. */
  audience: string;
  /** Whether the caller already dismissed this version. */
  dismissed: boolean;
}

export interface AdminAnnouncementRead {
  id: string;
  title: string;
  message: string;
  kind: string;
  state: string;
  starts_at: string | null;
  ends_at: string | null;
  link_url: string | null;
  link_label: string | null;
  is_enabled: boolean;
  is_dismissible: boolean;
  version: number;
  display_policy: string;
  recur_interval_minutes: number | null;
  audience: string;
  created_by: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface AdminAnnouncementCreate {
  title: string;
  message: string;
  kind?: string;
  starts_at?: string | null;
  ends_at?: string | null;
  link_url?: string | null;
  link_label?: string | null;
  is_enabled?: boolean | null;
  is_dismissible?: boolean | null;
  display_policy?: string | null;
  recur_interval_minutes?: number | null;
  audience?: string | null;
}

export interface AdminAnnouncementUpdate {
  title?: string | null;
  message?: string | null;
  kind?: string | null;
  state?: string | null;
  starts_at?: string | null;
  ends_at?: string | null;
  link_url?: string | null;
  link_label?: string | null;
  is_enabled?: boolean | null;
  is_dismissible?: boolean | null;
  display_policy?: string | null;
  recur_interval_minutes?: number | null;
  audience?: string | null;
}

export interface AdminAuditLogItem {
  id: string;
  actor_id: string | null;
  actor_type: string | null;
  action: string;
  entity_type: string;
  entity_id: string;
  outcome: string | null;
  details: Record<string, unknown> | null;
  ip_address: string | null;
  user_agent: string | null;
  created_at: string;
}

export interface AdminAuditListResponse {
  items: AdminAuditLogItem[];
  total: number;
}

export const ANNOUNCEMENT_KINDS = [
  'scheduled_maintenance',
  'upgrade',
  'service_interruption',
  'new_feature',
  'provider_update',
  'general',
] as const;

export interface PublicFeatureState {
  status: string;
  message: string | null;
}

export type PlatformFeatures = Record<string, PublicFeatureState>;

export interface ChatModeSettings {
  temporary_enabled: boolean;
  persistent_enabled: boolean;
  temporary_message: string | null;
  persistent_message: string | null;
  version: number;
}

export interface PersistentChatMessage {
  id: string;
  position: number;
  role: 'user' | 'assistant';
  content: string;
  status: string;
  model: string | null;
  finish_reason: string | null;
  created_at: string;
}

export interface PersistentConversation {
  id: string;
  title: string;
  model: string | null;
  created_at: string;
  updated_at: string;
  messages: PersistentChatMessage[];
}

export interface PersistentConversationSummary extends Omit<PersistentConversation, 'messages'> {
  message_count: number;
}

export interface AdminFeatureFlag {
  key: string;
  status: string;
  message: string | null;
}

export interface AdminModelOverride {
  provider_slug: string;
  model_id: string;
  status: string;
  message: string | null;
}

export interface AdminModelOverrideUpdate {
  provider_slug: string;
  model_id: string;
  status: string;
  message?: string | null;
}

export interface AdminOverview {
  period: AdminPeriodRead;
  users_total: number;
  users_new_in_period: number;
  signed_in_users: ScalarMetric;
  last_login_at: ScalarMetric;
  active_users: Record<string, ScalarMetric>;
  credentials_total: number;
  credentials_by_provider: AdminCredentialBreakdown[];
  repos_connected: number;
  reviews_total: number;
  reviews_in_period: number;
  reviews_by_status: Record<string, number>;
  reviews_by_provider_model: AdminProviderModelCount[];
  retries_in_period: number;
  duration_p50_ms: NumericMetric;
  duration_p95_ms: NumericMetric;
  failure_rate: NumericMetric;
  failure_rate_previous_period: NumericMetric;
  review_execution_outcomes: AdminExecutionOutcomes;
  failure_by_provider: AdminFailureBreakdown[];
  failure_by_model: AdminFailureModelBreakdown[];
  failure_categories: AdminFailureCategory[];
  provider_health: AdminProviderHealthRead[];
  maintenance: AdminMaintenanceState;
  features: Record<string, string>;
  token_usage: ScalarMetric;
  cost_totals: ScalarMetric;
}

export type AdminUserStatusFilter = 'active' | 'disabled';

export interface AdminUserListItem {
  id: string;
  name: string;
  email: string;
  github_username: string | null;
  created_at: string;
  last_login_at: string | null;
  status: string;
  repo_count: number;
  credential_count: number;
  review_count: number;
}

export interface AdminUserList {
  items: AdminUserListItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface AdminUserRepository {
  id: string;
  full_name: string;
  is_private: boolean;
  is_archived: boolean;
  removed_at: string | null;
  last_synced_at: string | null;
  mapping_provider: string | null;
  mapping_model: string | null;
  mapping_health: string;
}

export interface AdminUserCredential {
  id: string;
  label: string;
  provider: string;
  is_valid: boolean;
  is_enabled: boolean;
  last_used_at: string | null;
  created_at: string;
  last_health_status: string | null;
  last_health_at: string | null;
}

export interface AdminUserReview {
  id: string;
  status: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  repository_full_name: string;
  pr_number: number;
  pr_title: string;
  latest_provider: string | null;
  latest_model: string | null;
  latest_status: string | null;
  latest_duration_ms: number | null;
  latest_error: string | null;
}

export interface AdminUserError {
  provider: string | null;
  message: string;
  occurred_at: string | null;
}

export interface AdminAuditEvent {
  id: string;
  action: string;
  actor_id: string | null;
  actor_type: string;
  outcome: string | null;
  created_at: string;
}

export interface AdminUserProfile {
  id: string;
  name: string;
  email: string;
  github_username: string | null;
  avatar_url: string | null;
  role: string;
  status: string;
  is_verified: boolean;
  default_provider: string | null;
  created_at: string;
  disabled_at: string | null;
  last_login_at: string | null;
  last_active_at: string | null;
}

export interface AdminUserDetail {
  profile: AdminUserProfile;
  repositories: AdminUserRepository[];
  credentials: AdminUserCredential[];
  reviews: {
    items: AdminUserReview[];
    total: number;
    status_counts: Record<string, number>;
  };
  recent_errors: AdminUserError[];
  audit_events: AdminAuditEvent[];
}

export interface AdminUserStatus {
  id: string;
  status: string;
  disabled_at: string | null;
}

export interface AdminRepositoryItem {
  id: string;
  full_name: string;
  is_private: boolean;
  is_archived: boolean;
  removed_at: string | null;
  created_at: string;
  last_synced_at: string | null;
  owner_id: string;
  owner_email: string;
  owner_github_username: string | null;
  installation_account_login: string | null;
  installation_suspended_at: string | null;
  installation_permissions_ok: boolean | null;
  mapping_provider: string | null;
  mapping_model: string | null;
  mapping_health: string;
  review_count: number;
  last_review_at: string | null;
  recent_failures_7d: number;
}

export interface AdminRepositoryList {
  items: AdminRepositoryItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface AdminInstallationItem {
  id: string;
  installation_id: number;
  account_login: string | null;
  account_type: string | null;
  target_type: string | null;
  app_id: number | null;
  lifecycle_status: string;
  suspended_at: string | null;
  permissions_ok: boolean | null;
  last_auth_checked_at: string | null;
  last_auth_success_at: string | null;
  last_auth_error_category: string | null;
  auth_failure_count: number;
  retry_after: string | null;
  last_sync_status: string | null;
  last_sync_completed_at: string | null;
  last_sync_error: string | null;
  repository_count: number;
  created_at: string;
  updated_at: string | null;
}

export interface AdminInstallationList {
  items: AdminInstallationItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface AdminInstallationListParams {
  status?: string;
  q?: string;
  app_id?: number;
  limit?: number;
  offset?: number;
}

export interface AdminReviewItem {
  id: string;
  status: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  repository_id: string;
  repository_full_name: string;
  pr_number: number;
  pr_title: string;
  owner_email: string;
  configured_provider: string | null;
  configured_model: string | null;
  repository_mapping_status: string | null;
  repository_provider: string | null;
  repository_model: string | null;
  selection_source: string | null;
  selected_provider: string | null;
  selected_provider_slug: string | null;
  selected_provider_name: string | null;
  selected_model: string | null;
  provider: string | null;
  model: string | null;
  actual_execution_provider: string | null;
  actual_execution_model: string | null;
  execution_status: string | null;
  execution_started: boolean;
  fallback_used?: boolean;
  fallback_reason?: string | null;
  duration_ms: number | null;
  error: string | null;
}

export interface AdminReviewList {
  items: AdminReviewItem[];
  total: number;
  limit: number;
  offset: number;
}

// Phase 4 — provider / credential controls
export interface AdminProviderRead {
  id: string;
  name: string;
  display_name: string;
  slug: string;
  default_model: string;
  priority: number;
  is_enabled: boolean;
  status: string;
  status_message: string | null;
  status_expires_at: string | null;
  allow_key_addition: boolean;
  supports_streaming: boolean;
  supports_vision: boolean;
  supports_function_calling: boolean;
  supports_reasoning: boolean;
  keys_total: number;
  keys_enabled: number;
  keys_valid: number;
  mapped_repositories: number;
  models_count?: number;
  last_health_status: string | null;
  last_health_at: string | null;
}

export interface AdminProviderList {
  items: AdminProviderRead[];
}

export interface AdminProviderUpdate {
  status?: string;
  status_message?: string | null;
  status_expires_at?: string | null;
  is_enabled?: boolean;
  allow_key_addition?: boolean;
}

export interface AdminKeyRead {
  id: string;
  user_id: string;
  user_email: string;
  provider: string;
  label: string;
  is_valid: boolean;
  is_enabled: boolean;
  last_used_at: string | null;
  created_at: string | null;
}

export interface AdminKeyList {
  items: AdminKeyRead[];
  total: number;
  limit: number;
  offset: number;
}

export interface AdminKeyListParams {
  user_id?: string;
  provider?: string;
  limit?: number;
  offset?: number;
}

export interface AdminUserListParams {
  q?: string;
  status?: AdminUserStatusFilter;
  sort?: 'created' | 'last_login' | 'reviews';
  limit?: number;
  offset?: number;
}

export interface AdminRepositoryListParams {
  user?: string;
  provider?: string;
  mapping?: 'ok' | 'stale' | 'missing';
  limit?: number;
  offset?: number;
}

export interface AdminReviewListParams {
  user?: string;
  repo?: string;
  provider?: string;
  model?: string;
  status?: string;
  error?: string;
  period?: '24h' | '7d' | '30d';
  start?: string;
  end?: string;
  limit?: number;
  offset?: number;
}

export const adminApi = {
  login: (data: { username: string; password: string }) =>
    adminAuthClient.post<AdminSessionInfo>('login', data).then((r) => r.data),
  session: () =>
    adminAuthClient.get<AdminSessionInfo>('session').then((r) => r.data),
  logout: () =>
    adminAuthClient.post<{ status: string }>('logout').then((r) => r.data),

  // Phase 2 — read-only analytics
  overview: (params?: { period?: string; start?: string; end?: string }) =>
    apiClient.get<AdminOverview>('/admin/overview', { params }).then((r) => r.data),
  users: (params?: AdminUserListParams) =>
    apiClient.get<AdminUserList>('/admin/users', { params }).then((r) => r.data),
  user: (id: string, params?: { reviews_limit?: number; reviews_offset?: number }) =>
    apiClient.get<AdminUserDetail>(`/admin/users/${id}`, { params }).then((r) => r.data),
  disableUser: (id: string, data: { reason: string }) =>
    apiClient.post<AdminUserStatus>(`/admin/users/${id}/disable`, data).then((r) => r.data),
  enableUser: (id: string) =>
    apiClient.post<AdminUserStatus>(`/admin/users/${id}/enable`).then((r) => r.data),
  revokeUserSessions: (id: string) =>
    apiClient
      .post<{ revoked: boolean }>(`/admin/users/${id}/revoke-sessions`)
      .then((r) => r.data),
  repositories: (params?: AdminRepositoryListParams) =>
    apiClient.get<AdminRepositoryList>('/admin/repositories', { params }).then((r) => r.data),
  installations: (params?: AdminInstallationListParams) =>
    apiClient.get<AdminInstallationList>('/admin/installations', { params }).then((r) => r.data),
  reviews: (params?: AdminReviewListParams) =>
    apiClient.get<AdminReviewList>('/admin/reviews', { params }).then((r) => r.data),

  // Phase 4 — provider / credential controls
  providers: () =>
    apiClient.get<AdminProviderList>('/admin/providers').then((r) => r.data),
  updateProvider: (slug: string, data: AdminProviderUpdate) =>
    apiClient.put<AdminProviderRead>(`/admin/providers/${slug}`, data).then((r) => r.data),
  keys: (params?: AdminKeyListParams) =>
    apiClient.get<AdminKeyList>('/admin/keys', { params }).then((r) => r.data),
  disableKey: (id: string) =>
    apiClient.post<AdminKeyRead>(`/admin/keys/${id}/disable`).then((r) => r.data),
  enableKey: (id: string) =>
    apiClient.post<AdminKeyRead>(`/admin/keys/${id}/enable`).then((r) => r.data),

  // Phase 5 — maintenance mode
  maintenance: () =>
    apiClient.get<AdminMaintenanceFull>('/admin/maintenance').then((r) => r.data),
  updateMaintenance: (data: AdminMaintenanceUpdate) =>
    apiClient
      .put<AdminMaintenanceFull>('/admin/maintenance', data)
      .then((r) => r.data),

  // Usage analytics master switch
  usageAnalytics: () =>
    apiClient.get<AdminUsageAnalytics>('/admin/usage-analytics').then((r) => r.data),
  updateUsageAnalytics: (data: AdminUsageAnalyticsUpdate) =>
    apiClient
      .put<AdminUsageAnalytics>('/admin/usage-analytics', data)
      .then((r) => r.data),

  // Phase 6 — feature flags / model overrides
  features: () =>
    apiClient.get<AdminFeatureFlag[]>('/admin/features').then((r) => r.data),
  chatModes: () =>
    apiClient.get<ChatModeSettings>('/admin/chat-modes').then((r) => r.data),
  updateChatModes: (data: ChatModeSettings) =>
    apiClient.put<ChatModeSettings>('/admin/chat-modes', data).then((r) => r.data),
  updateFeature: (key: string, data: { status: string; message?: string | null }) =>
    apiClient
      .put<AdminFeatureFlag>(`/admin/features/${key}`, data)
      .then((r) => r.data),
  modelOverrides: () =>
    apiClient.get<AdminModelOverride[]>('/admin/models/overrides').then((r) => r.data),
  updateModelOverride: (data: AdminModelOverrideUpdate) =>
    apiClient
      .put<AdminModelOverride>('/admin/models/overrides', data)
      .then((r) => r.data),

  // Phase 7 — announcements
  announcements: () =>
    apiClient.get<AdminAnnouncementRead[]>('/admin/announcements').then((r) => r.data),
  createAnnouncement: (data: AdminAnnouncementCreate) =>
    apiClient.post<AdminAnnouncementRead>('/admin/announcements', data).then((r) => r.data),
  updateAnnouncement: (id: string, data: AdminAnnouncementUpdate) =>
    apiClient.put<AdminAnnouncementRead>(`/admin/announcements/${id}`, data).then((r) => r.data),
  deleteAnnouncement: (id: string) =>
    apiClient.delete<void>(`/admin/announcements/${id}`).then((r) => r.data),

  // Phase 7 — audit log viewer
  audit: (params?: {
    action?: string;
    actor?: string;
    entity_type?: string;
    period?: string;
    start?: string;
    end?: string;
    limit?: number;
    offset?: number;
  }) =>
    apiClient
      .get<AdminAuditListResponse>('/admin/audit', { params })
      .then((r) => r.data),

  // kLLM lifecycle controls (admin namespace only)
  kllm: (params?: { refresh?: boolean }) =>
    apiClient
      .get<AdminKllmStatus>('/admin/kllm', { params })
      .then((r) => r.data),
  refreshKllm: () =>
    apiClient.post<AdminKllmStatus>('/admin/kllm/refresh').then((r) => r.data),
  loadKllmModel: (model: string, confirm: boolean) =>
    apiClient
      .post<KllmActionResult>('/admin/kllm/models/load', { model, confirm })
      .then((r) => r.data),
  unloadKllmModel: (
    model: string,
    confirm: boolean,
    force = false,
    disableAlwaysOn = false,
  ) =>
    apiClient
      .post<KllmActionResult>('/admin/kllm/models/unload', {
        model,
        confirm,
        force,
        disable_always_on: disableAlwaysOn,
      })
      .then((r) => r.data),
  allowKllmAutoload: (model: string, confirm: boolean) =>
    apiClient
      .post<KllmActionResult>('/admin/kllm/models/allow-autoload', {
        model,
        confirm,
      })
      .then((r) => r.data),
  stopKllmBackend: (id: string, confirm: boolean, force = false) =>
    apiClient
      .post<KllmActionResult>(`/admin/kllm/backends/${id}/stop`, {
        confirm,
        force,
      })
      .then((r) => r.data),
  rotateKllmBackend: (id: string, confirm: boolean) =>
    apiClient
      .post<KllmActionResult>(`/admin/kllm/backends/${id}/rotate`, { confirm })
      .then((r) => r.data),
  pinKllmBackend: (id: string, pinned: boolean) =>
    apiClient
      .post<KllmActionResult>(`/admin/kllm/backends/${id}/pin`, { pinned })
      .then((r) => r.data),
  setKllmKeep: (size: number, confirm: boolean) =>
    apiClient
      .post<KllmActionResult>('/admin/kllm/keep', { size, confirm })
      .then((r) => r.data),
  kllmAutoload: () =>
    apiClient
      .get<KllmAutoloadPolicy>('/admin/kllm/autoload')
      .then((r) => r.data),
  updateKllmAutoload: (data: Partial<KllmAutoloadPolicy>) =>
    apiClient
      .put<KllmAutoloadPolicy>('/admin/kllm/autoload', data)
      .then((r) => r.data),

  // kLLM Cloud controls (admin namespace only; independent from local kLLM)
  kllmCloud: (signal?: AbortSignal) =>
    apiClient
      .get<AdminCloudDiagnostics>('/admin/kllm-cloud', { signal })
      .then((r) => r.data),
  refreshKllmCloud: () =>
    apiClient
      .post<AdminCloudActionResult>('/admin/kllm-cloud/refresh')
      .then((r) => r.data),
  probeKllmCloud: () =>
    apiClient
      .post<AdminCloudActionResult>('/admin/kllm-cloud/warm-probe')
      .then((r) => r.data),
  updateKllmCloudModel: (modelId: string, data: AdminCloudModelUpdate) =>
    apiClient
      .put<AdminCloudActionResult>(
        `/admin/kllm-cloud/models/${encodeURIComponent(modelId)}`,
        data,
      )
      .then((r) => r.data),
  revokeKllmCloudModel: (modelId: string) =>
    apiClient
      .delete<AdminCloudActionResult>(
        `/admin/kllm-cloud/models/${encodeURIComponent(modelId)}`,
      )
      .then((r) => r.data),
  // Hosted Ollama controls (admin namespace only; isolated from kLLM)
  hostedOllama: () =>
    apiClient
      .get<AdminHostedStatus>('/admin/hosted-ollama')
      .then((r) => r.data),
  setHostedSelection: (enabled: boolean) =>
    apiClient
      .put<AdminHostedStatus>('/admin/hosted-ollama/selection', { enabled })
      .then((r) => r.data),
  refreshHosted: () =>
    apiClient
      .post<AdminHostedStatus>('/admin/hosted-ollama/refresh')
      .then((r) => r.data),
  wakeHosted: () =>
    apiClient
      .post<AdminHostedStatus>('/admin/hosted-ollama/wake')
      .then((r) => r.data),
  hostedSpeech: (signal?: AbortSignal) =>
    apiClient
      .get<AdminSpeechStatus>('/admin/hosted-ollama/speech', { signal })
      .then((r) => r.data),
  updateHostedSpeech: (data: AdminSpeechUpdate) =>
    apiClient
      .put<AdminSpeechStatus>('/admin/hosted-ollama/speech', data)
      .then((r) => r.data),
};

export interface MouthMapConfig {
  model: string;
  model_version: string;
  input_frames: number;
  input_resolution: string;
  provider: string;
  compute: string;
  max_upload_mb: number;
  allowed_extensions: string[];
}

export interface MouthMapTestVideo {
  id: string;
  filename: string;
  duration_s: number | null;
  resolution: string | null;
  size_bytes: number | null;
  ground_truth: string | null;
  has_alignment: boolean;
  status: string;
}

export interface MouthMapInferenceResult {
  prediction: string;
  model: string;
  model_version: string | null;
  confidence: number | null;
  inference_time_ms: number | null;
  frames_processed: number | null;
  status: string;
  expected: string | null;
  is_match: boolean | null;
  raw: Record<string, unknown>;
}

export interface MouthMapHistoryItem {
  id: string;
  video_filename: string;
  source: string;
  test_video_id: string | null;
  prediction: string | null;
  expected: string | null;
  is_match: boolean | null;
  confidence: number | null;
  inference_time_ms: number | null;
  frames_processed: number | null;
  model_version: string | null;
  status: string;
  created_at: string | null;
}

// ─── BotaniQ types ───────────────────────────────────────────

export interface BotaniQTop5Item {
  rank: number;
  label: string;
  confidence: number;
}

export interface BotaniQConfig {
  model: string;
  model_version: string;
  input_resolution: string;
  provider: string;
  compute: string;
  max_upload_mb: number;
  allowed_extensions: string[];
  classes_available: number | null;
}

export interface BotaniQSampleImage {
  id: string;
  filename: string;
  size_bytes: number | null;
  label: string | null;
  plant_name: string | null;
  plant_type: string | null;
  status: string;
}

export interface BotaniQInferenceResult {
  prediction: string;
  predicted_class: string | null;
  plant_name: string | null;
  plant_type: string | null;
  confidence: number | null;        // 0–100
  model: string;
  model_version: string | null;
  classes_available: number | null;
  top_5_predictions: BotaniQTop5Item[];
  inference_time_ms: number | null;
  status: string;
  raw: Record<string, unknown>;
}

export interface BotaniQHistoryItem {
  id: string;
  image_filename: string;
  source: string;
  test_image_id: string | null;
  prediction: string | null;
  predicted_class: string | null;
  plant_name: string | null;
  plant_type: string | null;
  confidence: number | null;
  top_5_predictions: BotaniQTop5Item[];
  inference_time_ms: number | null;
  model_version: string | null;
  status: string;
  created_at: string | null;
}

export const botaniqApi = {
  getConfig: () => apiClient.get<BotaniQConfig>('/botaniq/config').then((r) => r.data),
  getHealth: () =>
    apiClient.get<{ status: string; endpoint: string; detail: string | null }>('/botaniq/health').then((r) => r.data),
  warm: (opts?: { signal?: AbortSignal }) =>
    apiClient
      .post<{ status: string }>('/botaniq/warm', null, { timeout: 200000, signal: opts?.signal })
      .then((r) => r.data),
  getDataset: () => apiClient.get<BotaniQSampleImage[]>('/botaniq/dataset').then((r) => r.data),
  streamUrl: (id: string) => `${API_BASE}/botaniq/dataset/${encodeURIComponent(id)}/stream`,
  getDatasetBlob: (id: string) =>
    apiClient
      .get<Blob>(`/botaniq/dataset/${encodeURIComponent(id)}/stream`, {
        responseType: 'blob',
      })
      .then((r) => r.data),
  runInferenceUrl: (imageUrl: string, opts?: { test_image_id?: string; signal?: AbortSignal }) => {
    const form = new FormData();
    form.append('image_url', imageUrl);
    if (opts?.test_image_id) form.append('test_image_id', opts.test_image_id);
    return apiClient
      .post<BotaniQInferenceResult>('/botaniq/inference/url', form, {
        transformRequest: [(data, headers) => {
          const h = headers as unknown as { delete?: (k: string) => void };
          if (typeof h?.delete === 'function') h.delete('Content-Type');
          else if (headers) delete (headers as Record<string, unknown>)['Content-Type'];
          return data;
        }],
        timeout: 200000,
        signal: opts?.signal,
      })
      .then((r) => r.data);
  },
  runInference: (
    file: Blob,
    filename: string,
    opts?: { test_image_id?: string; source?: string; signal?: AbortSignal },
    onUploadProgress?: (pct: number, uploadComplete: boolean) => void,
  ) => {
    const form = new FormData();
    form.append('image', file, filename);
    if (opts?.test_image_id) form.append('test_image_id', opts.test_image_id);
    form.append('source', opts?.source ?? 'upload');
    return apiClient
      .post<BotaniQInferenceResult>('/botaniq/inference', form, {
        transformRequest: [(data, headers) => {
          const h = headers as unknown as { delete?: (k: string) => void };
          if (typeof h?.delete === 'function') h.delete('Content-Type');
          else if (headers) delete (headers as Record<string, unknown>)['Content-Type'];
          return data;
        }],
        timeout: 200000,
        signal: opts?.signal,
        onUploadProgress: (e) => {
          if (onUploadProgress && e.total) {
            onUploadProgress(Math.round((e.loaded / e.total) * 100), e.loaded >= e.total);
          }
        },
      })
      .then((r) => r.data);
  },
  getHistory: (limit = 20, offset = 0) =>
    apiClient.get<BotaniQHistoryItem[]>(`/botaniq/history?limit=${limit}&offset=${offset}`).then((r) => r.data),
};

export const mouthmapApi = {
  getConfig: () => apiClient.get<MouthMapConfig>('/mouthmap/config').then((r) => r.data),
  getHealth: () =>
    apiClient.get<{ status: string; endpoint: string; detail: string | null }>('/mouthmap/health').then((r) => r.data),
  // Wake the hosted HF Space and confirm readiness. Called on demand when a
  // run starts (never on page load). The backend holds the request while the
  // Space boots, bounded by MOUTHMAP_WAKE_TIMEOUT_S; a warm Space returns fast.
  warm: (opts?: { signal?: AbortSignal }) =>
    apiClient
      .post<{ status: string }>('/mouthmap/warm', null, { timeout: 200000, signal: opts?.signal })
      .then((r) => r.data),
  getDataset: () => apiClient.get<MouthMapTestVideo[]>('/mouthmap/dataset').then((r) => r.data),
  streamUrl: (id: string) => `${API_BASE}/mouthmap/dataset/${encodeURIComponent(id)}/stream`,
  runInference: (file: Blob, filename: string, opts?: { test_video_id?: string; source?: string; signal?: AbortSignal }, onUploadProgress?: (pct: number, uploadComplete: boolean) => void) => {
    const form = new FormData();
    form.append('video', file, filename);
    if (opts?.test_video_id) form.append('test_video_id', opts.test_video_id);
    form.append('source', opts?.source ?? 'upload');
    return apiClient
      .post<MouthMapInferenceResult>('/mouthmap/inference', form, {
        // Do NOT set Content-Type manually: the browser must generate the
        // multipart boundary automatically. A hardcoded
        // 'multipart/form-data' header (without boundary) makes FastAPI
        // reject the request at form parsing, before it reaches the endpoint.
        // axios's default 'application/json' header is overridden here by
        // deleting it so the browser/XHR sets the correct multipart header.
        transformRequest: [(data, headers) => {
          const h = headers as unknown as {
            delete?: (k: string) => void;
          };
          if (typeof h?.delete === 'function') h.delete('Content-Type');
          else if (headers) delete (headers as Record<string, unknown>)['Content-Type'];
          return data;
        }],
        timeout: 200000,
        signal: opts?.signal,
        onUploadProgress: (e) => {
          if (onUploadProgress && e.total) {
            // uploadComplete is observed from the raw XHR event (all bytes
            // delivered) — never inferred from elapsed time or animation.
            onUploadProgress(Math.round((e.loaded / e.total) * 100), e.loaded >= e.total);
          }
        },
      })
      .then((r) => r.data);
  },
  getHistory: (limit = 20, offset = 0) =>
    apiClient.get<MouthMapHistoryItem[]>(`/mouthmap/history?limit=${limit}&offset=${offset}`).then((r) => r.data),
};






