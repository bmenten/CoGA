// The panel reads: one list for every picker, one panel for the page that edits or reports it.

import { QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, expect, it, vi, type Mock } from 'vitest';

import api from '../api';
import { usePanel, usePanels } from '../panels';
import { createTestQueryClient } from '../../test/createTestQueryClient';

vi.mock('../api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const wrapperFor = (client = createTestQueryClient()) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };

beforeEach(() => {
  (api.get as unknown as Mock).mockReset();
});

it('reads the list once for every picker that asks, and reads no genes or regions', async () => {
  (api.get as unknown as Mock).mockResolvedValue({ data: [{ id: 'p1', name: 'PanelA', gene_count: 3 }] });
  const wrapper = wrapperFor();

  const first = renderHook(() => usePanels(), { wrapper });
  const second = renderHook(() => usePanels(), { wrapper });

  await waitFor(() => expect(first.result.current.data).toHaveLength(1));
  await waitFor(() => expect(second.result.current.data).toHaveLength(1));
  expect((api.get as unknown as Mock).mock.calls).toEqual([['/panels']]);
});

it('reads one panel from its own path, and none while there is no id', async () => {
  (api.get as unknown as Mock).mockResolvedValue({ data: { id: 'p1', genes: ['BRCA1'], regions: [] } });
  const wrapper = wrapperFor();

  const idle = renderHook(() => usePanel(undefined), { wrapper });
  expect(idle.result.current.fetchStatus).toBe('idle');

  const panel = renderHook(() => usePanel('p1'), { wrapper });
  await waitFor(() => expect(panel.result.current.data?.genes).toEqual(['BRCA1']));
  expect((api.get as unknown as Mock).mock.calls).toEqual([['/panels/p1']]);
});
