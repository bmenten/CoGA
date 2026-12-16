import { useId, useLayoutEffect, useRef, useState, type ReactNode, type SyntheticEvent } from 'react';
import { createPortal } from 'react-dom';

const VIEWPORT_MARGIN = 8;
const GAP = 6;

type TriggerRect = { top: number; bottom: number; left: number };

/**
 * A variant's detail in a popover, shown at once on hover or focus of the element that takes
 * `anchorProps`, which makes it reachable by the keyboard too: a score's priority breakdown, a
 * ClinVar classification's review, a genotype's depths. It sits in document.body, fixed to the
 * viewport, so no scrolling table or card clips it, and it shows without the delay of a native
 * `title`.
 *
 * It sizes to its content (a tooltip cannot be scrolled): once rendered it is measured, then
 * clamped and flipped so it stays on screen, and it stays invisible until it is placed.
 */
export const useHoverPopover = (content: ReactNode) => {
  const [trigger, setTrigger] = useState<TriggerRect | null>(null);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const id = useId();

  useLayoutEffect(() => {
    if (!trigger || !popoverRef.current) return;
    const { offsetWidth: width, offsetHeight: height } = popoverRef.current;
    const left = Math.max(VIEWPORT_MARGIN, Math.min(trigger.left, window.innerWidth - width - VIEWPORT_MARGIN));
    // Below the anchor; above it where it would overrun the bottom edge.
    let top = trigger.bottom + GAP;
    if (top + height > window.innerHeight - VIEWPORT_MARGIN) {
      const above = trigger.top - height - GAP;
      top = above >= VIEWPORT_MARGIN ? above : Math.max(VIEWPORT_MARGIN, window.innerHeight - height - VIEWPORT_MARGIN);
    }
    setPos({ top, left });
  }, [trigger]);

  const open = (event: SyntheticEvent<HTMLElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    setTrigger({ top: rect.top, bottom: rect.bottom, left: rect.left });
  };
  const close = () => {
    setTrigger(null);
    setPos(null);
  };

  return {
    anchorProps: {
      tabIndex: 0,
      onMouseEnter: open,
      onMouseLeave: close,
      onFocus: open,
      onBlur: close,
      'aria-describedby': trigger ? id : undefined,
    },
    popover: trigger
      ? createPortal(
          <div
            ref={popoverRef}
            id={id}
            role="tooltip"
            className="variant-detail-popover"
            style={pos ?? { top: 0, left: 0, visibility: 'hidden' }}
          >
            {content}
          </div>,
          document.body,
        )
      : null,
  };
};
