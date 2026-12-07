import { QueryClientProvider, focusManager, useQuery } from '@tanstack/react-query';
import { act, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '../../test/createTestQueryClient';
import { IDLE_POLL_MS, pollInterval, VISIBLE_TAB_POLLING } from '../polling';

describe('pollInterval', () => {
  it('is fast while active, idle otherwise, and off when asked', () => {
    expect(pollInterval(true, 5000)).toBe(5000);
    expect(pollInterval(false, 5000)).toBe(IDLE_POLL_MS);
    expect(pollInterval(false, 5000, false)).toBe(false);
  });
});

describe('a polled query', () => {
  const fetcher = vi.fn(async () => ({ active: false }));

  const Probe = ({ active }: { active: boolean }) => {
    useQuery({
      queryKey: ['poll-probe'],
      queryFn: fetcher,
      refetchInterval: pollInterval(active, 5000),
      ...VISIBLE_TAB_POLLING,
    });
    return null;
  };
  const mount = (active: boolean) =>
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <Probe active={active} />
      </QueryClientProvider>
    );

  beforeEach(() => {
    vi.useFakeTimers();
    fetcher.mockClear();
    focusManager.setFocused(true);
  });
  afterEach(() => {
    focusManager.setFocused(undefined);
    vi.useRealTimers();
  });

  it('polls every 5 s while active', async () => {
    mount(true);
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(fetcher).toHaveBeenCalledTimes(4);
  });

  it('polls only once in two minutes when idle', async () => {
    mount(false);
    await act(() => vi.advanceTimersByTimeAsync(IDLE_POLL_MS - 1000));
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('stops while the tab is hidden and refreshes at once when visible again', async () => {
    mount(true);
    await act(() => vi.advanceTimersByTimeAsync(0));
    focusManager.setFocused(false);
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => {
      focusManager.setFocused(true);
    });
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
});
