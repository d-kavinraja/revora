import { api } from '@/lib/api';

/**
 * Shared GitHub OAuth start helper (same-origin BFF).
 *
 * Mints a fresh single-use `oauth_state` via `/api/auth/start` (so a stale
 * cookie from a previous/failed attempt is overwritten) and redirects the
 * browser to GitHub's authorize URL. `switchAccount` appends
 * `prompt=select_account` to force GitHub's account picker — the supported
 * way to let a user pick a different GitHub identity (re-opening the same
 * URL otherwise silently re-authenticates the current session).
 */
export interface StartGitHubOAuthOptions {
  switchAccount?: boolean;
}

/**
 * GitHub sign-in is unavailable because the administrator has not configured
 * the required OAuth settings (GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET).
 * Carries the missing setting NAMES only — never a value.
 */
export class GitHubConfigError extends Error {
  readonly missingSettings: string[];

  constructor(message: string, missingSettings: string[] = []) {
    super(message);
    this.name = 'GitHubConfigError';
    this.missingSettings = missingSettings;
  }
}

export function isGitHubConfigError(err: unknown): err is GitHubConfigError {
  return err instanceof GitHubConfigError;
}

const NOT_CONFIGURED_MESSAGE =
  'GitHub sign-in is not configured on this Revora instance. ' +
  'An administrator must set the GitHub OAuth settings before sign-in is available.';

export async function startGitHubOAuth(
  options: StartGitHubOAuthOptions = {}
): Promise<void> {
  const { switchAccount = false } = options;

  const config = await api.getAuthConfig();
  const clientId = config.github_client_id;
  if (!clientId) {
    // Authoritative enough to skip the round trip: /auth/config reads the
    // backend's own settings, never a stale frontend variable.
    throw new GitHubConfigError(NOT_CONFIGURED_MESSAGE, ['GITHUB_CLIENT_ID']);
  }

  const startRes = await fetch('/api/auth/start', { cache: 'no-store' });
  if (!startRes.ok) {
    // The backend answers a missing OAuth configuration with a structured
    // 409 (github_oauth_not_configured + missing setting names). Surface it
    // as such instead of a generic "could not start" failure.
    try {
      const payload = (await startRes.json()) as {
        detail?: string;
        code?: string;
        missing_settings?: string[];
      };
      if (payload.code === 'github_oauth_not_configured') {
        throw new GitHubConfigError(
          payload.detail ?? NOT_CONFIGURED_MESSAGE,
          Array.isArray(payload.missing_settings)
            ? payload.missing_settings
            : [],
        );
      }
    } catch (err) {
      if (err instanceof GitHubConfigError) throw err;
      // fall through to the generic failure below (network/JSON problems)
    }
    throw new Error('Could not start the GitHub sign-in flow.');
  }
  const { state } = (await startRes.json()) as { state: string };

  const redirectUri = `${window.location.origin}/auth/callback`;
  const params = new URLSearchParams({
    client_id: clientId,
    redirect_uri: redirectUri,
    scope: 'read:user,user:email',
    state,
  });
  if (switchAccount) {
    params.set('prompt', 'select_account');
  }
  window.location.href = `https://github.com/login/oauth/authorize?${params.toString()}`;
}
