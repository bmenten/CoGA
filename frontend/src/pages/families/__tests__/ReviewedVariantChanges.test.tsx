import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi, type Mock } from 'vitest';

import api from '../../../lib/api';
import type { ReviewedVariantChangeOut } from '../../../lib/apiSchema.generated';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { reviewedVariantChange as change } from '../../../test/reviewedVariantChange';
import ReviewedVariantChanges from '../ReviewedVariantChanges';

vi.mock('../../../lib/api', () => ({ default: { get: vi.fn() } }));

const get = api.get as unknown as Mock;

const show = (changes: ReviewedVariantChangeOut[], analysis?: string) => {
  get.mockResolvedValue({ data: changes });
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <ReviewedVariantChanges familyId="FAM 1" analysis={analysis} />
    </QueryClientProvider>,
  );
};

describe('ReviewedVariantChanges', () => {
  beforeEach(() => {
    get.mockReset();
  });

  it('names each reviewed variant an overwrite changed, what differs and the review it has', async () => {
    show([
      change({ tags: ['report', 'review'], note: 'Seen in the reads.' }),
      change({
        variant_id: '1-10000-20000-DEL---',
        modality: 'sv',
        status: 'gone',
        analysis: 'long_read_wgs',
        changes: ['sniffles: no longer called (was PROBAND 0/1)'],
        now_as: [{ variant_id: '1-10050-20010-DEL---', source: 'sniffles' }],
        class_shown: 'Likely pathogenic - class 4',
      }),
    ]);

    expect(await screen.findByText('⚠ An overwrite import changed the data of 2 reviewed variants')).toBeInTheDocument();
    expect(screen.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      '1-1000-A-G — clair3: PROBAND 0/1 → 1/1 (review: no class, 2 tags, a note; change recorded 2026-12-23 10:15 UTC)',
      '1-10000-20000-DEL--- (structural variant): not in the data now — sniffles: no longer called ' +
        '(was PROBAND 0/1). After the import that changed it, the same structural variant was called as ' +
        '1-10050-20010-DEL--- (sniffles) (review: long-read WGS, Likely pathogenic - class 4; change recorded 2026-12-23 10:15 UTC)',
    ]);
    expect(
      screen.getByText(/^The data now differs from the data before the first overwrite import that changed it since its review was saved\. Open/),
    ).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith('/families/FAM%201/reviewed-variant-changes');
  });

  it('asks for the reviews of one analysis', async () => {
    show([change({ analysis: 'short_read_wgs' })], 'short_read_wgs');

    expect(await screen.findByText('⚠ An overwrite import changed the data of 1 reviewed variant')).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith('/families/FAM%201/reviewed-variant-changes?analysis=short_read_wgs');
  });

  it('does not say that the data changed when a variant could not be compared', async () => {
    show([change({}), change({ variant_id: '1-2000-C-T', status: 'not_compared', changes: ['could not be compared'] })]);

    expect(
      await screen.findByText('⚠ An overwrite import changed, or may have changed, the data of 2 reviewed variants'),
    ).toBeInTheDocument();
    expect(screen.getByText(/since its review was saved, or could not be compared with it\. Open the variant/)).toBeInTheDocument();
  });

  it('shows nothing when no import changed a reviewed variant', async () => {
    const { container } = show([]);
    await waitFor(() => expect(get).toHaveBeenCalled());
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it('says so when the changes could not be loaded', async () => {
    get.mockRejectedValue(new Error('offline'));
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <ReviewedVariantChanges familyId="F1" />
      </QueryClientProvider>,
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded');
  });
});
