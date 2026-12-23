import { onlineManager, QueryObserver } from '@tanstack/react-query';
import { renderHook } from '@testing-library/react';
import { AxiosError } from 'axios';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  APP_QUERY_GC_TIME_MS,
  APP_QUERY_STALE_TIME_MS,
  createAppQueryClient,
  shouldRetryQuery,
} from '../queryClient';
import { useUnsavedWork } from '../unsavedWork';

describe('createAppQueryClient', () => {
  it('installs cache and refetch defaults tuned for interactive navigation', () => {
    const client = createAppQueryClient();
    const defaults = client.getDefaultOptions();

    expect(defaults.queries?.staleTime).toBe(APP_QUERY_STALE_TIME_MS);
    expect(defaults.queries?.gcTime).toBe(APP_QUERY_GC_TIME_MS);
    expect(defaults.queries?.refetchOnWindowFocus).toBe(false);
    expect(defaults.queries?.retry).toBe(shouldRetryQuery);
    expect(defaults.mutations?.gcTime).toBe(APP_QUERY_GC_TIME_MS);
  });

  describe('when the browser is online again', () => {
    afterEach(() => onlineManager.setOnline(true));

    it.each([
      [false, 'reads the page again', 2],
      [true, 'leaves a page with unsaved work as it is', 1],
    ])('(unsaved work: %s) %s', async (unsaved, _does, reads) => {
      const { unmount: closeForm } = renderHook(() => useUnsavedWork(() => unsaved));
      const queryFn = vi.fn().mockResolvedValue('F1');
      const client = createAppQueryClient();
      client.mount();
      const stop = new QueryObserver(client, { queryKey: ['family'], queryFn, staleTime: 0 }).subscribe(() => undefined);
      await vi.waitFor(() => expect(client.getQueryData(['family'])).toBe('F1'));

      onlineManager.setOnline(false);
      onlineManager.setOnline(true);
      await new Promise((resolve) => setTimeout(resolve, 0));

      expect(queryFn).toHaveBeenCalledTimes(reads);
      stop();
      client.unmount();
      closeForm();
    });
  });
});

describe('shouldRetryQuery', () => {
  const answered = (status: number) =>
    new AxiosError('failed', 'ERR_BAD_RESPONSE', undefined, undefined, {
      status,
    } as AxiosError['response']);

  it.each([400, 404, 422, 429])('never retries a %i', (status) => {
    expect(shouldRetryQuery(0, answered(status))).toBe(false);
  });

  it.each([500, 502, 504])('retries a %i once', (status) => {
    expect(shouldRetryQuery(0, answered(status))).toBe(true);
    expect(shouldRetryQuery(1, answered(status))).toBe(false);
  });

  it('retries a network error once', () => {
    const networkError = new AxiosError('Network Error', 'ERR_NETWORK');
    expect(shouldRetryQuery(0, networkError)).toBe(true);
    expect(shouldRetryQuery(1, networkError)).toBe(false);
  });

  it('does not retry an error the page threw itself', () => {
    expect(shouldRetryQuery(0, new Error('unreadable location'))).toBe(false);
  });
});
