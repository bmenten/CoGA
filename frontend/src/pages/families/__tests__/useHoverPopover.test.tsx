import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useHoverPopover } from '../useHoverPopover';

function Anchored() {
  const { anchorProps, popover } = useHoverPopover(<p>Depth (DP) 30</p>);
  return (
    <>
      <span data-testid="anchor" {...anchorProps}>
        0.50
      </span>
      {popover}
    </>
  );
}

const anchor = () => screen.getByTestId('anchor');
const tooltip = () => screen.queryByRole('tooltip');

// As WCAG 1.4.13 asks of content on hover or focus: dismissible, hoverable, and it stays by its
// anchor.
describe('useHoverPopover', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('describes its anchor while it shows, on hover and on focus', () => {
    render(<Anchored />);
    expect(tooltip()).toBeNull();
    fireEvent.mouseEnter(anchor());
    expect(anchor()).toHaveAttribute('aria-describedby', tooltip()?.id);
    fireEvent.mouseLeave(anchor());
    act(() => vi.runAllTimers());
    expect(tooltip()).toBeNull();
    expect(anchor()).not.toHaveAttribute('aria-describedby');

    fireEvent.focus(anchor());
    expect(tooltip()).toHaveTextContent('Depth (DP) 30');
    fireEvent.blur(anchor());
    expect(tooltip()).toBeNull();
  });

  it('closes on Escape, wherever the focus is', () => {
    render(<Anchored />);
    fireEvent.mouseEnter(anchor());
    expect(tooltip()).not.toBeNull();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(tooltip()).toBeNull();
  });

  it('stays open while the pointer moves onto it, and closes once the pointer leaves it', () => {
    render(<Anchored />);
    fireEvent.mouseEnter(anchor());
    fireEvent.mouseLeave(anchor());
    // Across the gap onto the popover, before the close delay ends.
    act(() => vi.advanceTimersByTime(100));
    fireEvent.mouseEnter(tooltip() as HTMLElement);
    act(() => vi.runAllTimers());
    expect(tooltip()).not.toBeNull();

    fireEvent.mouseLeave(tooltip() as HTMLElement);
    act(() => vi.runAllTimers());
    expect(tooltip()).toBeNull();
  });

  it('shows one at a time: opening another closes the one shown at once', () => {
    function Two() {
      const first = useHoverPopover(<p>first</p>);
      const second = useHoverPopover(<p>second</p>);
      return (
        <>
          <span {...first.anchorProps}>0.54</span>
          <span {...second.anchorProps}>0.49</span>
          {first.popover}
          {second.popover}
        </>
      );
    }
    render(<Two />);
    fireEvent.mouseEnter(screen.getByText('0.54'));
    fireEvent.mouseLeave(screen.getByText('0.54'));
    fireEvent.mouseEnter(screen.getByText('0.49'));
    expect(screen.getAllByRole('tooltip').map((shown) => shown.textContent)).toEqual(['second']);
  });

  it('follows its anchor as the page scrolls', () => {
    render(<Anchored />);
    const rect = (top: number) => ({ top, bottom: top + 16, left: 40, right: 80, width: 40, height: 16, x: 40, y: top });
    const at = vi.spyOn(anchor(), 'getBoundingClientRect').mockReturnValue(rect(100) as DOMRect);
    fireEvent.mouseEnter(anchor());
    expect(tooltip()).toHaveStyle({ top: '122px', left: '40px' });

    at.mockReturnValue(rect(60) as DOMRect);
    fireEvent.scroll(window);
    expect(tooltip()).toHaveStyle({ top: '82px', left: '40px' });
  });
});
