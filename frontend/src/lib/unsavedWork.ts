import { useEffect, useLayoutEffect, useRef } from 'react';

// Work on the page that a save has not taken yet: each open dialog or form says, when asked,
// whether leaving the page would lose what the user put in it, or cut its upload off. The browser
// asks before it closes or reloads a page that holds any, `UnsavedWorkGuard` before the app opens
// another page, and an expired session leaves the page as it is (`endExpiredSession`).

type HoldsUnsavedWork = () => boolean;

const onPage = new Set<HoldsUnsavedWork>();

/** Whether the page holds work that a save has not taken. */
export const hasUnsavedWork = (): boolean => [...onPage].some((isUnsaved) => isUnsaved());

/** Whether the page may be left: it holds no unsaved work, or the user gives it up. */
export const confirmLeavingPage = (): boolean =>
  !hasUnsavedWork() ||
  window.confirm('This page holds changes you have not saved, or an upload that is still running. Leave it and lose them?');

/** Give up the page's unsaved work, so that leaving it asks nothing more. */
export const discardUnsavedWork = (): void => onPage.clear();

const askBeforeUnload = (event: BeforeUnloadEvent): void => {
  // The browser asks in words of its own.
  if (hasUnsavedWork()) event.preventDefault();
};

/** While the component is mounted, leaving the page asks first whenever `isUnsaved` says so. */
export function useUnsavedWork(isUnsaved: HoldsUnsavedWork): void {
  const latest = useRef(isUnsaved);
  useLayoutEffect(() => {
    latest.current = isUnsaved;
  });
  useEffect(() => {
    const read = () => latest.current();
    onPage.add(read);
    // Adding the one listener again changes nothing; it goes with the last form, because a page
    // that has one is left out of the browser's back/forward cache.
    window.addEventListener('beforeunload', askBeforeUnload);
    return () => {
      onPage.delete(read);
      if (onPage.size === 0) window.removeEventListener('beforeunload', askBeforeUnload);
    };
  }, []);
}
