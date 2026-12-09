import type { NextRequest } from 'next/server';

import { forwardAuthRequest } from '@/lib/auth-bff';

/**
 * Same-origin BFF proxy for the zero-sign-in local workspace session.
 *
 * The backend mints the HttpOnly session cookie; relaying it first-party is
 * what makes the local workspace survive a reload exactly like a GitHub
 * session. Without this proxy the cookie would be issued for the backend
 * origin and the edge gate would never see it.
 */
export async function POST(request: NextRequest) {
  return forwardAuthRequest(request, '/auth/local-session', {
    method: 'POST',
    relayCookies: true,
  });
}
