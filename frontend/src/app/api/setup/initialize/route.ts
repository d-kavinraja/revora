import type { NextRequest } from 'next/server';

import { forwardAuthRequest } from '@/lib/auth-bff';

/**
 * Same-origin first-run administrator creation.
 *
 * The backend sets the opaque admin session cookie on success; this relay puts
 * it on the frontend origin so the console is authenticated immediately. The
 * token never appears in the JSON body, so there is nothing secret in the
 * response this handler returns.
 */
export async function POST(request: NextRequest) {
  let body: string;
  try {
    body = await request.text();
    JSON.parse(body);
  } catch {
    return Response.json({ detail: 'Invalid JSON body.' }, { status: 400 });
  }
  return forwardAuthRequest(request, '/setup/initialize', {
    method: 'POST',
    body,
    relayCookies: true,
  });
}
