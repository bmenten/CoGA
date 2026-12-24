// The one query of the family's PGT analysis, whose answer the family page and the haplotype tracks show.
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '../../test/createTestQueryClient';
import { indicationsAt } from '../../test/familyIndication';
import { familyMember } from '../../test/familyMember';
import { pgtAnalysis, pgtEmbryo } from '../../test/pgtAnalysis';
import { familyQueryKey } from '../useFamilyRecord';

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../api', () => ({ default: apiMock }));

import { RELATIVES_UNREAD_POLL_MS, usePgtAnalysis, type PgtFamily } from '../usePgtAnalysis';

const ROI = { query: 'GENE1', label: 'GENE1', chr: '1', start: 1_000, end: 2_000 };
const FAMILY: PgtFamily = {
  family_id: 'F/1',
  members: [familyMember({ sample_id: 'EMB1', role: 'embryo', affected: false, sex: 'female' })],
  indications: indicationsAt(ROI, 'AD'),
  relationships: [],
  metadata: {},
};
const answerOf = (call: 'carrier' | 'uninformative') => ({ data: pgtAnalysis([pgtEmbryo({ sample: 'EMB1', call })]) });

const renderAnalysis = (family: PgtFamily | undefined, enabled = true) => {
  const client = createTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const view = renderHook((props: { family: PgtFamily | undefined }) => usePgtAnalysis(props.family, enabled), {
    wrapper,
    initialProps: { family },
  });
  return { ...view, client };
};

beforeEach(() => {
  apiMock.get.mockReset();
});
afterEach(() => {
  vi.useRealTimers();
});

it('asks for the analysis on the encoded path of the family', async () => {
  apiMock.get.mockResolvedValue(answerOf('carrier'));
  const { result } = renderAnalysis(FAMILY);
  await waitFor(() => expect(result.current.analysis?.indications[0].embryos[0].call).toBe('carrier'));
  expect(apiMock.get).toHaveBeenCalledWith('/families/F%2F1/pgt-analysis');
});

it('asks for nothing while disabled or without a family', async () => {
  renderAnalysis(FAMILY, false);
  renderAnalysis(undefined);
  await act(async () => new Promise((resolve) => setTimeout(resolve, 10)));
  expect(apiMock.get).not.toHaveBeenCalled();
});

it.each<[string, Partial<PgtFamily>]>([
  ['an indication', { indications: indicationsAt(ROI, 'AR') }],
  ["a member's sex", { members: [{ ...FAMILY.members[0], sex: 'male' }] }],
  ['a package import', { metadata: { package_imports: { pgt: { imported_at: '2026-12-01T09:00:00+00:00' } } } }],
  ["a parent's phase correction", {
    metadata: {
      haplotype_phase_corrections: [
        { parent: 'FATHER1', side: 'father', chr: '1', position: 400, end: 450, children_switching: 4, children: 5 },
      ],
    },
  }],
])('asks again, and shows no answer of the family as it was, when %s changes', async (_what, change) => {
  apiMock.get.mockResolvedValueOnce(answerOf('carrier'));
  const { result, rerender } = renderAnalysis(FAMILY);
  await waitFor(() => expect(result.current.analysis).toBeDefined());

  apiMock.get.mockResolvedValueOnce(answerOf('uninformative'));
  rerender({ family: { ...FAMILY, ...change } });
  expect(result.current.analysis).toBeUndefined();
  await waitFor(() => expect(result.current.analysis?.indications[0].embryos[0].call).toBe('uninformative'));
});

// A save that puts the family back as it was finds the answer of that state in the cache, which may have
// been asked for again after the save before it: cleared, it is not shown.
it("asks again when the family's data is cleared, and shows the cleared answer no more, also where that fails", async () => {
  apiMock.get.mockResolvedValueOnce(answerOf('carrier'));
  const { result, client } = renderAnalysis(FAMILY);
  await waitFor(() => expect(result.current.analysis).toBeDefined());

  let fail: (error: Error) => void = () => undefined;
  apiMock.get.mockReturnValueOnce(new Promise((_resolve, reject) => (fail = reject)));
  act(() => void client.invalidateQueries({ queryKey: familyQueryKey('F/1') }));
  await waitFor(() => expect(result.current).toMatchObject({ analysis: undefined, isLoading: true, isError: false }));
  act(() => fail(new Error('HTTP 500')));
  await waitFor(() => expect(result.current).toMatchObject({ analysis: undefined, isLoading: false, isError: true }));

  apiMock.get.mockResolvedValueOnce(answerOf('uninformative'));
  await act(async () => void (await result.current.refetch()));
  await waitFor(() => expect(result.current.analysis?.indications[0].embryos[0].call).toBe('uninformative'));
  expect(result.current.isError).toBe(false);
});

// After a save the server reads such a relative in the background: the answer made before may give another call.
it('asks again while a relative of unknown degree is not read yet, showing the answer meanwhile, and then no more', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  apiMock.get.mockResolvedValueOnce({
    data: pgtAnalysis([pgtEmbryo({ sample: 'EMB1', call: 'carrier' })], {}, { relatives_unread: true }),
  });
  const { result } = renderAnalysis(FAMILY);
  await waitFor(() => expect(result.current.analysis?.relatives_unread).toBe(true));

  let answer: (served: unknown) => void = () => undefined;
  apiMock.get.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
  await act(async () => void (await vi.advanceTimersByTimeAsync(RELATIVES_UNREAD_POLL_MS)));
  expect(apiMock.get).toHaveBeenCalledTimes(2);
  expect(result.current).toMatchObject({ analysis: { relatives_unread: true }, isLoading: false });
  act(() => answer(answerOf('uninformative')));
  await waitFor(() => expect(result.current.analysis?.indications[0].embryos[0].call).toBe('uninformative'));

  await act(async () => void (await vi.advanceTimersByTimeAsync(3 * RELATIVES_UNREAD_POLL_MS)));
  expect(apiMock.get).toHaveBeenCalledTimes(2);
});

// A colleague may conclude on an embryo while this browser holds the answer.
it('asks again when a page opens, showing the answer it holds meanwhile', async () => {
  apiMock.get.mockResolvedValueOnce(answerOf('carrier'));
  const { result, unmount, client } = renderAnalysis(FAMILY);
  await waitFor(() => expect(result.current.analysis).toBeDefined());
  unmount();

  apiMock.get.mockResolvedValueOnce(answerOf('uninformative'));
  const { result: reopened } = renderHook(() => usePgtAnalysis(FAMILY), {
    wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
  expect(reopened.current).toMatchObject({ analysis: { combined: [{ call: 'carrier' }] }, isLoading: false });
  await waitFor(() => expect(reopened.current.analysis?.combined[0].call).toBe('uninformative'));
});

it('keeps the answer to a save over one still on its way, which was made before it', async () => {
  apiMock.get.mockResolvedValueOnce(answerOf('carrier'));
  const { result } = renderAnalysis(FAMILY);
  await waitFor(() => expect(result.current.analysis).toBeDefined());

  let answer: (served: unknown) => void = () => undefined;
  apiMock.get.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
  act(() => void result.current.refetch());
  await act(async () => result.current.replace(answerOf('uninformative').data));
  await waitFor(() => expect(result.current.analysis?.combined[0].call).toBe('uninformative'));
  await act(async () => {
    answer(answerOf('carrier'));
    // The hook hears of a new answer a tick later.
    await new Promise((resolve) => setTimeout(resolve, 10));
  });
  expect(result.current.analysis?.combined[0].call).toBe('uninformative');
});
