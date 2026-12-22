// The review save every variant list shares: the cached lists show the review at once, the
// server's review replaces it, a failure rolls the lists back, and a list is searched again only
// when its search reads reviews or when someone else saved the review meanwhile.

import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { review, smallVariant } from '../../../test/variants';
import {
  buildOptimisticReview,
  hasReviewContent,
  updateSmallVariantPageReview,
  useVariantReviewMutation,
} from '../smallVariantReview';
import type {
  SmallVariant,
  SmallVariantPage,
  SmallVariantReviewSavePayload,
} from '../smallVariantTypes';

const apiMock = vi.hoisted(() => ({ put: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const KEY = ['family', 'FAM1', 'small-variants'];
const SUMMARY_KEY = ['family', 'FAM1', 'small-variant-review-summary', null];
const variant = smallVariant({ id: 'v1', chr: '1', start: 100, end: 100, type: 'SNV' });
const page = (v: SmallVariant): SmallVariantPage => ({ variants: [v], total: 1 }) as SmallVariantPage;
const payload: SmallVariantReviewSavePayload = { classification: 'VUS', tags: ['report'] };
const cachedReview = (client: QueryClient) => client.getQueryData<SmallVariantPage>(KEY)?.variants[0].review;

const setup = (readsReviews: boolean) => {
  const client = createTestQueryClient();
  client.setQueryData(KEY, page(variant));
  client.setQueryData(SUMMARY_KEY, { tag_counts: { report: 0 } });
  const onSaved = vi.fn();
  const onFailed = vi.fn();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const hook = renderHook(
    () =>
      useVariantReviewMutation<SmallVariant, SmallVariantPage, SmallVariantReviewSavePayload>({
        queryKey: KEY,
        summaryKey: SUMMARY_KEY.slice(0, 3),
        reviewPath: (v) => `/families/FAM1/small-variants/${v.id}/review`,
        projectId: 'p1',
        updatePage: updateSmallVariantPageReview,
        readsReviews: () => readsReviews,
        onSaved,
        onFailed,
      }),
    { wrapper },
  );
  return { client, hook, onSaved, onFailed, invalidate: vi.spyOn(client, 'invalidateQueries') };
};

describe('useVariantReviewMutation', () => {
  beforeEach(() => {
    apiMock.put.mockReset();
  });

  it('shows the review at once, then the server’s, and sends the loaded version', async () => {
    let resolve: (value: unknown) => void = () => undefined;
    apiMock.put.mockReturnValue(new Promise((r) => (resolve = r)));
    const { client, hook, onSaved } = setup(false);

    let pending: Promise<unknown> = Promise.resolve();
    act(() => {
      pending = hook.result.current.mutateAsync({ variant, payload });
    });
    await waitFor(() => expect(cachedReview(client)?.tags).toEqual(['report']));
    expect(cachedReview(client)?.classification).toBe('VUS');

    const saved = review({ variant_id: 'v1', tags: ['report'], classification: 'VUS', updated_at: 'T1' });
    await act(async () => {
      resolve({ data: saved });
      await pending;
    });
    expect(cachedReview(client)).toEqual(saved);
    expect(apiMock.put).toHaveBeenCalledWith(
      '/families/FAM1/small-variants/v1/review',
      { ...payload, expected_updated_at: null },
      { params: { project_id: 'p1' } },
    );
    expect(onSaved).toHaveBeenCalledOnce();
  });

  it('marks the family’s review summary stale after a save, and leaves it after a failed one', async () => {
    const stale = (client: QueryClient) => client.getQueryState(SUMMARY_KEY)?.isInvalidated;

    apiMock.put.mockResolvedValue({ data: review({ variant_id: 'v1', tags: ['report'] }) });
    const saved = setup(false);
    expect(stale(saved.client)).toBe(false);
    await act(async () => {
      await saved.hook.result.current.mutateAsync({ variant, payload });
    });
    expect(stale(saved.client)).toBe(true);

    apiMock.put.mockRejectedValue(new Error('down'));
    const failed = setup(false);
    await act(async () => {
      await expect(failed.hook.result.current.mutateAsync({ variant, payload })).rejects.toThrow('down');
    });
    expect(stale(failed.client)).toBe(false);
  });

  it('rolls the lists back when the save fails', async () => {
    apiMock.put.mockRejectedValue(new Error('down'));
    const { client, hook, onFailed, invalidate } = setup(true);

    await act(async () => {
      await expect(hook.result.current.mutateAsync({ variant, payload })).rejects.toThrow('down');
    });
    await waitFor(() => expect(onFailed).toHaveBeenCalledOnce());
    expect(cachedReview(client)).toBeNull();
    expect(invalidate).not.toHaveBeenCalled();
  });

  it('searches the list again after a review conflict', async () => {
    apiMock.put.mockRejectedValue({ response: { status: 409, data: { detail: { code: 'review_conflict' } } } });
    const { hook, invalidate } = setup(false);

    await act(async () => {
      await expect(hook.result.current.mutateAsync({ variant, payload })).rejects.toMatchObject({
        response: { status: 409 },
      });
    });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: KEY });
  });

  it('searches the active lists again only when the search reads reviews', async () => {
    apiMock.put.mockResolvedValue({ data: review({ variant_id: 'v1', tags: ['report'] }) });

    const reading = setup(true);
    await act(async () => {
      await reading.hook.result.current.mutateAsync({ variant, payload });
    });
    expect(reading.invalidate).toHaveBeenCalledWith({ queryKey: KEY, refetchType: 'active' });

    const notReading = setup(false);
    await act(async () => {
      await notReading.hook.result.current.mutateAsync({ variant, payload });
    });
    expect(notReading.invalidate).toHaveBeenCalledWith({ queryKey: KEY, refetchType: 'none' });
  });
});

describe('the review helpers', () => {
  it('names who classified while a save is on its way, until the save changes the class', () => {
    const classified = { classification: 'VUS - class 3', classified_by: 'analyst', classified_at: '2026-11-20T10:00:00Z' };
    const held = { ...variant, review: review({ variant_id: 'v1', ...classified }) };
    const by = (payload: Partial<Parameters<typeof buildOptimisticReview>[1]>) =>
      buildOptimisticReview(held, { tags: ['report'], classification: 'VUS - class 3', ...payload })?.classified_by;
    expect(by({ note: 'Seen again.' })).toBe('analyst');
    expect(by({ classification: 'Benign - class 1' })).toBeNull();
    expect(by({ classified_for: { condition: 'Synthetic disorder 1' } })).toBeNull();
  });

  const pair = review({ variant_id: 'v1', compound_het: { partner_variant_id: 'v2' } as never });

  it('keeps and counts a compound-het pair for a small variant, not for an SV', () => {
    expect(hasReviewContent(pair)).toBe(true);
    expect(hasReviewContent(pair, false)).toBe(false);
    const held = { ...variant, review: pair };
    expect(buildOptimisticReview(held, { tags: [] })?.compound_het).toBe(pair.compound_het);
    expect(buildOptimisticReview(held, { tags: [] }, false)).toBeNull();
  });
});
