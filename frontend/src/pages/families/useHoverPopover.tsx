import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode, type SyntheticEvent } from 'react';
import { createPortal } from 'react-dom';

const VIEWPORT_MARGIN = 8;
const GAP = 6;
// How long the popover stays once the pointer leaves its anchor or itself: long enough to cross
// the gap between them.
const CLOSE_DELAY_MS = 150;
// The close of the popover shown: opening another closes it at once, so a pointer that sweeps
// over a row of anchors (a card's AFs) shows one popover at a time.
let closeShown: (() => void) | undefined;

/**
 * A variant's detail in a popover, shown at once on hover or focus of the element that takes
 * `anchorProps`, which makes it reachable by the keyboard too: a score's priority breakdown, a
 * ClinVar classification's review, a genotype's depths. It sits in document.body, fixed to the
 * viewport, so no scrolling table or card clips it, and it shows without the delay of a native
 * `title`.
 *
 * As WCAG 1.4.13 asks of content on hover or focus: Escape dismisses it, and the pointer can move
 * onto it, which keeps it open. It follows its anchor as the page scrolls or the window resizes.
 *
 * It sizes to its content (a tooltip cannot be scrolled): once rendered it is measured, then
 * clamped and flipped so it stays on screen, and it stays invisible until it is placed.
 */
export const useHoverPopover = (content: ReactNode) => {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const closeTimer = useRef<number | undefined>(undefined);
  const id = useId();

  const close = useCallback(() => {
    window.clearTimeout(closeTimer.current);
    if (closeShown === close) closeShown = undefined;
    setAnchor(null);
  }, []);
  useEffect(() => close, [close]);

  useLayoutEffect(() => {
    const popover = popoverRef.current;
    if (!anchor || !popover) return;
    const place = () => {
      const trigger = anchor.getBoundingClientRect();
      const { offsetWidth: width, offsetHeight: height } = popover;
      const left = Math.max(VIEWPORT_MARGIN, Math.min(trigger.left, window.innerWidth - width - VIEWPORT_MARGIN));
      // Below the anchor; above it where it would overrun the bottom edge.
      let top = trigger.bottom + GAP;
      if (top + height > window.innerHeight - VIEWPORT_MARGIN) {
        const above = trigger.top - height - GAP;
        top = above >= VIEWPORT_MARGIN ? above : Math.max(VIEWPORT_MARGIN, window.innerHeight - height - VIEWPORT_MARGIN);
      }
      setPos({ top, left });
    };
    const dismiss = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close();
    };
    place();
    // Capture: a scroll of any container the anchor sits in, not of the window alone.
    window.addEventListener('scroll', place, true);
    window.addEventListener('resize', place);
    document.addEventListener('keydown', dismiss);
    return () => {
      window.removeEventListener('scroll', place, true);
      window.removeEventListener('resize', place);
      document.removeEventListener('keydown', dismiss);
      setPos(null);
    };
  }, [anchor, close]);

  const stay = () => window.clearTimeout(closeTimer.current);
  const open = (event: SyntheticEvent<HTMLElement>) => {
    if (closeShown !== close) closeShown?.();
    closeShown = close;
    stay();
    setAnchor(event.currentTarget);
  };
  const closeSoon = () => {
    stay();
    closeTimer.current = window.setTimeout(close, CLOSE_DELAY_MS);
  };

  return {
    anchorProps: {
      tabIndex: 0,
      onMouseEnter: open,
      onMouseLeave: closeSoon,
      onFocus: open,
      onBlur: close,
      'aria-describedby': anchor ? id : undefined,
    },
    popover: anchor
      ? createPortal(
          <div
            ref={popoverRef}
            id={id}
            role="tooltip"
            className="variant-detail-popover"
            style={pos ?? { top: 0, left: 0, visibility: 'hidden' }}
            onMouseEnter={stay}
            onMouseLeave={closeSoon}
          >
            {content}
          </div>,
          document.body,
        )
      : null,
  };
};
