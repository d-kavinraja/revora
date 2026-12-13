import type { NextRequest } from 'next/server';

import { forwardAuthRequest } from '@/lib/auth-bff';

/**
 * Same-origin first-run status. Public by design: it reports only whether an
 * administrator exists yet, and the backend answers `complete`/`locked` as soon
 * as one does.
 */
export async function GET(request: NextRequest) {
  return forwardAuthRequest(request, '/setup/status', { method: 'GET' });
}
