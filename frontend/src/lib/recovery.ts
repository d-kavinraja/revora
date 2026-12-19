/**
 * Administrator credential recovery client.
 *
 * The browser never learns usernames and never resets a password on its own:
 * it can only redeem a short-lived code minted by the local terminal CLI
 * (`python scripts/admin_cli.py recovery-token`). Setup state still comes
 * from the backend (`/api/setup/status`) on every load.
 *
 * Dependency-free on purpose so the pure helpers can be exercised by the
 * existing `node --test` frontend suite.
 */

import {
  SETUP_PASSWORD_MAX_BYTES,
  SETUP_PASSWORD_MIN,
  utf8ByteLength,
  type SetupState,
} from './setup.ts';

export interface RecoveryValues {
  token: string;
  password: string;
  confirmation: string;
}

export interface RecoveryFieldErrors {
  token?: string;
  password?: string;
  confirmation?: string;
}

/**
 * Where a recovery visitor belongs for a given setup state: with no
 * administrator row the answer is always first-run setup (a stale cookie or
 * marker proves nothing); with an administrator the recovery page itself is
 * the right place; `unavailable` is rendered in place, never guessed.
 */
export function recoveryDestination(state: SetupState): string | null {
  if (state === 'required' || state === 'locked') return '/setup';
  return null;
}

export function validateRecoveryForm(values: RecoveryValues): RecoveryFieldErrors {
  const errors: RecoveryFieldErrors = {};

  if (!values.token.trim()) {
    errors.token = 'Enter the recovery code from the terminal.';
  }

  if (!values.password) {
    errors.password = 'Enter a new password.';
  } else if (values.password.length < SETUP_PASSWORD_MIN) {
    errors.password = `Use at least ${SETUP_PASSWORD_MIN} characters.`;
  } else if (utf8ByteLength(values.password) > SETUP_PASSWORD_MAX_BYTES) {
    errors.password = `Use at most ${SETUP_PASSWORD_MAX_BYTES} bytes (bcrypt limit).`;
  } else if (values.password.trim() !== values.password) {
    errors.password = 'The password must not start or end with a space.';
  }

  if (!values.confirmation) {
    errors.confirmation = 'Repeat the new password.';
  } else if (values.confirmation !== values.password) {
    errors.confirmation = 'The passwords do not match.';
  }

  return errors;
}

export function hasRecoveryErrors(errors: RecoveryFieldErrors): boolean {
  return Boolean(errors.token || errors.password || errors.confirmation);
}

async function readJson(response: Response): Promise<Record<string, unknown>> {
  try {
    return (await response.json()) as Record<string, unknown>;
  } catch {
    return {};
  }
}

function errorDetail(payload: Record<string, unknown>, fallback: string): string {
  return typeof payload.detail === 'string' && payload.detail.trim()
    ? payload.detail
    : fallback;
}

export async function submitRecoveryReset(
  values: RecoveryValues,
): Promise<{ username: string }> {
  const response = await fetch('/api/setup/recover', {
    method: 'POST',
    cache: 'no-store',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({
      token: values.token.trim(),
      password: values.password,
      confirmation: values.confirmation,
    }),
    signal: AbortSignal.timeout(45_000),
  });
  const payload = await readJson(response);
  if (!response.ok) {
    const fallback =
      response.status === 429
        ? 'Too many attempts. Wait a minute, then try again.'
        : 'The recovery code is invalid or has expired.';
    const error = new Error(errorDetail(payload, fallback)) as Error & {
      status?: number;
    };
    error.status = response.status;
    throw error;
  }
  return payload as unknown as { username: string };
}
