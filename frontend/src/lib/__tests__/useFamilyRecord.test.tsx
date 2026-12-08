import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import React from 'react';
import { describe, expect, it, vi } from 'vitest';

import api from '../api';
import { familyQueryKey, familyTrackKey, useFamilyRecord } from '../useFamilyRecord';

vi.mock('../api', () => ({ default: { get: vi.fn() } }));

const apiGet = vi.mocked(api.get);

const wrapperFor = (client: QueryClient) => {
  const Wrapper = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return Wrapper;
};

describe('useFamilyRecord', () => {
  it('reads the record on an encoded path and keeps it under the family key', async () => {
    const client = new QueryClient();
    apiGet.mockResolvedValue({ data: { family_id: 'FAM/1' } });

    const { result } = renderHook(() => useFamilyRecord('FAM/1'), { wrapper: wrapperFor(client) });

    await waitFor(() => expect(result.current.data).toEqual({ family_id: 'FAM/1' }));
    expect(apiGet).toHaveBeenCalledWith('/families/FAM%2F1');
    expect(client.getQueryData(familyQueryKey('FAM/1'))).toEqual({ family_id: 'FAM/1' });
  });

  it('requests nothing without an id, or when asked to read the cache only', () => {
    apiGet.mockClear();
    const client = new QueryClient();

    renderHook(() => useFamilyRecord(undefined), { wrapper: wrapperFor(client) });
    renderHook(() => useFamilyRecord('F1', { enabled: false }), { wrapper: wrapperFor(client) });

    expect(apiGet).not.toHaveBeenCalled();
  });
});

describe('familyTrackKey', () => {
  it('is cleared by invalidating its family, and only that family', async () => {
    const client = new QueryClient();
    const keys = {
      record: familyQueryKey('F1'),
      track: familyTrackKey('F1', 'genome-sv', '/bed/S1/sv'),
      otherFamily: familyTrackKey('F2', 'genome-sv', '/bed/S2/sv'),
    };
    for (const key of Object.values(keys)) client.setQueryData(key, 'cached');

    await client.invalidateQueries({ queryKey: familyQueryKey('F1') });

    expect(client.getQueryState(keys.record)?.isInvalidated).toBe(true);
    expect(client.getQueryState(keys.track)?.isInvalidated).toBe(true);
    expect(client.getQueryState(keys.otherFamily)?.isInvalidated).toBe(false);
  });
});
