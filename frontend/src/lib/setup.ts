/**
 * First-run setup client.
 *
 * Talks only to the same-origin BFF (`/api/setup/*`), which forwards to the
 * backend and relays the HttpOnly admin cookie. No setup state is kept in the
 * browser: the authoritative state is the database, read on every page load.
 *
 * Dependency-free on purpose so the pure helpers can be exercised by the
 * existing `node --test` frontend suite.
 */

export type SetupState = 'required' | 'complete' | 'locked' | 'unavailable';

export interface SetupStatus {
  state: SetupState;
  setup_required: boolean;
  detail: string | null;
}

export interface SetupCredentials {
  username: string;
  password: string;
  confirmation: string;
}

export interface SetupResult {
  username: string;
  expires_at: string;
}

export const SETUP_USERNAME_MIN = 3;
export const SETUP_USERNAME_MAX = 64;
export const SETUP_PASSWORD_MIN = 12;
// bcrypt hashes at most 72 bytes; the browser counts UTF-8 bytes so a
// multi-byte password cannot pass the form and then be rejected by the server.
export const SETUP_PASSWORD_MAX_BYTES = 72;

const USERNAME_RE = /^[a-z0-9][a-z0-9._-]{2,63}$/;

export interface FieldErrors {
  username?: string;
  password?: string;
  confirmation?: string;
}

/** UTF-8 byte length, without allocating a TextEncoder per keystroke twice. */
export function utf8ByteLength(value: string): number {
  let bytes = 0;
  for (const char of value) {
    const code = char.codePointAt(0) ?? 0;
    if (code <= 0x7f) bytes += 1;
    else if (code <= 0x7ff) bytes += 2;
    else if (code <= 0xffff) bytes += 3;
    else bytes += 4;
  }
  return bytes;
}

/**
 * Client-side mirror of the server rules. The server remains authoritative;
 * this only makes the form fast and specific. It deliberately does not trim:
 * the backend rejects padded usernames instead of silently changing them.
 */
export function validateSetupCredentials(
  values: SetupCredentials,
): FieldErrors {
  const errors: FieldErrors = {};
  const username = values.username;

  if (!username) {
    errors.username = 'Enter a username.';
  } else if (username !== username.trim()) {
    errors.username = 'Username must not start or end with a space.';
  } else if (username.length < SETUP_USERNAME_MIN) {
    errors.username = `Username must be at least ${SETUP_USERNAME_MIN} characters.`;
  } else if (username.length > SETUP_USERNAME_MAX) {
    errors.username = `Username must be at most ${SETUP_USERNAME_MAX} characters.`;
  } else if (!USERNAME_RE.test(username.toLowerCase())) {
    errors.username =
      'Use letters, digits, dots, dashes or underscores, starting with a letter or digit.';
  }

  if (!values.password) {
    errors.password = 'Enter a password.';
  } else if (values.password.length < SETUP_PASSWORD_MIN) {
    errors.password = `Use at least ${SETUP_PASSWORD_MIN} characters.`;
  } else if (utf8ByteLength(values.password) > SETUP_PASSWORD_MAX_BYTES) {
    errors.password = `Use at most ${SETUP_PASSWORD_MAX_BYTES} bytes (bcrypt limit).`;
  } else if (values.password.trim() !== values.password) {
    errors.password = 'The password must not start or end with a space.';
  }

  if (!values.confirmation) {
    errors.confirmation = 'Repeat the password.';
  } else if (values.confirmation !== values.password) {
    errors.confirmation = 'The passwords do not match.';
  }

  return errors;
}

export function hasFieldErrors(errors: FieldErrors): boolean {
  return Boolean(errors.username || errors.password || errors.confirmation);
}

/** True when this state may render the first-run form. */
export function canSubmitSetup(status: SetupStatus | undefined | null): boolean {
  return Boolean(status && status.state === 'required' && status.setup_required);
}

export function setupStateMessage(state: SetupState): string {
  switch (state) {
    case 'complete':
      return 'Setup has already been completed for this installation.';
    case 'locked':
      return 'Setup was completed, but no administrator account exists.';
    case 'unavailable':
      return 'The setup state could not be read from the backend.';
    default:
      return 'Create the administrator account for this installation.';
  }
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

export async function fetchSetupStatus(
  signal?: AbortSignal,
): Promise<SetupStatus> {
  const response = await fetch('/api/setup/status', {
    cache: 'no-store',
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
    signal: signal ?? AbortSignal.timeout(15_000),
  });
  const payload = await readJson(response);
  if (!response.ok) {
    throw new Error(
      errorDetail(payload, 'The setup state could not be read from the backend.'),
    );
  }
  return payload as unknown as SetupStatus;
}

export async function submitSetup(
  values: SetupCredentials,
): Promise<SetupResult> {
  const response = await fetch('/api/setup/initialize', {
    method: 'POST',
    cache: 'no-store',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({
      username: values.username,
      password: values.password,
      confirmation: values.confirmation,
    }),
    signal: AbortSignal.timeout(45_000),
  });
  const payload = await readJson(response);
  if (!response.ok) {
    const error = new Error(
      errorDetail(payload, 'The administrator account could not be created.'),
    ) as Error & { status?: number };
    error.status = response.status;
    throw error;
  }
  return payload as unknown as SetupResult;
}
