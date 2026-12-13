import type { NextRequest } from 'next/server';

import { forwardAuthRequest } from '@/lib/auth-bff';

/**
 * Same-origin administrator password recovery.
 *
 * The body carries the one-time recovery code plus the new password; both
 * are forwarded to the backend and never echoed back. No session cookie is
 * issued by a reset — the operator signs in normally afterwards — so cookies
 * are not relayed here.
 */
export async function POST(request: NextRequest) {
  let body: string;
  try {
    body = await request.text();
    JSON.parse(body);
  } catch {
    return Response.json({ detail: 'Invalid JSON body.' }, { status: 400 });
  }
  return forwardAuthRequest(request, '/setup/recover', {
    method: 'POST',
    body,
  });
}
