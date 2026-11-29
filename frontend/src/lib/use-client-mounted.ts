'use client';

import { useSyncExternalStore } from 'react';

const subscribe = () => () => {};
const getClientSnapshot = () => true;
const getServerSnapshot = () => false;

/**
 * False on the server and during hydration, true once the client tree is
 * attached. Gate queries on it instead of `typeof window`: the window check is
 * true during hydration, so the query starts on the first client render and the
 * markup diverges from the server HTML.
 */
export function useClientMounted(): boolean {
  return useSyncExternalStore(subscribe, getClientSnapshot, getServerSnapshot);
}
