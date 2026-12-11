import type { NextRequest } from 'next/server';

import { forwardAuthRequest } from '@/lib/auth-bff';

/**
 * Same-origin BFF proxy for session confirmation (GET /auth/me).
 *
 * The durable session is the backend-issued HttpOnly cookie, which the
 * exchange BFF relays as a first-party cookie on the frontend host. Confirming
 * the session must therefore go through a same-origin route so that cookie is
 * actually attached: a direct cross-origin call to the backend would drop it
 * and falsely report "session could not be confirmed" even though the
 * exchange succeeded.
 *
 * An upstream 401 means "no session", which is a normal state on public pages
 * (docs, landing). Relaying it verbatim made the browser log a failed-resource
 * console error on every anonymous visit, so it is mapped to an explicit
 * 200 marker. The client still distinguishes it from a transient failure
 * (502) and from a disabled account (403), and no request is authorized by
 * this: the backend remains the only authority.
 */
export async function GET(request: NextRequest) {
  const response = await forwardAuthRequest(request, '/auth/me', { method: 'GET' });
  if (response.status === 401) {
    return Response.json(
      { authenticated: false },
      {
        status: 200,
        headers: {
          'Cache-Control': 'no-store',
          'x-revora-auth': 'unauthenticated',
        },
      },
    );
  }
  return response;
}
