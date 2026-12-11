'use client';

import { useEffect, type RefObject } from 'react';

const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Trap keyboard focus inside an open overlay and restore it on close.
 *
 * Focus moves to `initialFocus` (or the first focusable element) when the
 * overlay opens; Tab / Shift+Tab wrap inside it; on unmount, focus returns to
 * `returnFocus` (the trigger) or to whatever was focused before.
 */
export function useFocusTrap(
  container: RefObject<HTMLElement | null>,
  active: boolean,
  options: {
    initialFocus?: RefObject<HTMLElement | null>;
    returnFocus?: RefObject<HTMLElement | null>;
  } = {},
) {
  const { initialFocus, returnFocus } = options;

  useEffect(() => {
    if (!active) return;
    const node = container.current;
    if (!node) return;
    const previous = document.activeElement as HTMLElement | null;

    const focusable = () =>
      Array.from(node.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
        (element) =>
          element.getClientRects().length > 0 && element.getAttribute('aria-hidden') !== 'true',
      );

    (initialFocus?.current ?? focusable()[0] ?? node).focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return;
      const items = focusable();
      if (items.length === 0) {
        event.preventDefault();
        node.focus();
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      const current = document.activeElement;
      if (event.shiftKey && (current === first || !node.contains(current))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (current === last || !node.contains(current))) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener('keydown', onKeyDown, true);
    const returnFocusNode = returnFocus?.current ?? null;
    return () => {
      document.removeEventListener('keydown', onKeyDown, true);
      const target =
        previous && document.contains(previous) && previous.getClientRects().length > 0
          ? previous
          : returnFocusNode;
      target?.focus?.();
    };
  }, [active, container, initialFocus, returnFocus]);
}
