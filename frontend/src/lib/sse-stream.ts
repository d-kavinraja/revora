/**
 * Pure decisions for the review SSE client.
 *
 * Kept free of React so the reconnect, resume and de-duplication rules can be
 * unit-tested without a DOM. `events.ts` is the only caller.
 */

/**
 * A resumed stream replays events: ignore anything the tab already handled.
 * Events without a numeric seq are always accepted (e.g. heartbeat).
 */
export function shouldAcceptEvent(seq: unknown, lastSeq: number): boolean {
  if (typeof seq !== 'number' || !Number.isFinite(seq)) return true;
  return seq > lastSeq;
}

/** Highest seq seen so far; used for the Last-Event-ID header. */
export function nextEventCursor(seq: unknown, lastSeq: number): number {
  if (typeof seq !== 'number' || !Number.isFinite(seq)) return lastSeq;
  return seq > lastSeq ? seq : lastSeq;
}

/** Exponential reconnect backoff, capped so a dead stream does not spin. */
export const MAX_RETRY_DELAY_MS = 15_000;

export function nextRetryDelay(currentMs: number): number {
  const base = Number.isFinite(currentMs) && currentMs > 0 ? currentMs : 2_000;
  return Math.min(base * 2, MAX_RETRY_DELAY_MS);
}

/** A terminal event or an aborted connection must never reconnect. */
export function shouldReconnect(terminalSeen: boolean, aborted: boolean): boolean {
  return !terminalSeen && !aborted;
}
