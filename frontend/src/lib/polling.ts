/**
 * How a list that other people's work changes is kept current. Every poll is an audited
 * request, so a list polls fast only while something in it is active and slowly otherwise
 * (`false` for a list that a reload or its own control refreshes). A hidden tab does not poll:
 * React Query pauses an interval while the tab is hidden, and the list refreshes the moment
 * the tab is visible again.
 */
export const IDLE_POLL_MS = 120_000;

export const pollInterval = (
  active: boolean,
  activeMs: number,
  idleMs: number | false = IDLE_POLL_MS
): number | false => (active ? activeMs : idleMs);

export const VISIBLE_TAB_POLLING = {
  refetchIntervalInBackground: false,
  refetchOnWindowFocus: true,
} as const;
