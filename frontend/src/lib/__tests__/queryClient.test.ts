import { AxiosError } from 'axios';
import { describe, expect, it } from 'vitest';

import {
  APP_QUERY_GC_TIME_MS,
  APP_QUERY_STALE_TIME_MS,
  createAppQueryClient,
  shouldRetryQuery,
} from '../queryClient';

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
