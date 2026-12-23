import { QueryClientProvider, useQuery } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { READ_ONLY_HINT } from '../../../lib/familyAccess';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { niptClassification, review as variantReview, smallVariant } from '../../../test/variants';
import NiptCandidateReviews, { describeCandidateReview } from '../NiptCandidateReviews';
import type { NiptDiagnosticCandidates, SmallVariantReview } from '../smallVariantTypes';

const apiMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const review = (fields: Partial<SmallVariantReview>) => variantReview({ variant_id: '7-100-A-G', ...fields });

const candidate = (id: string, start: number, saved: SmallVariantReview | null) => ({
  variant: smallVariant({
    id,
    chr: '7',
    start,
    end: start,
    type: 'SNV',
    gene: 'CFTR',
    review: saved,
    nipt: niptClassification({
      category: 3,
      category_label: 'De novo',
      maternal_state: 'hom_ref',
      fetal_inheritance: 'de_novo',
      expected_vaf: 0.05,
      confidence: 0.95,
    }),
  }),
  confidence: 'standard' as const,
  flags: [],
});

const candidates = (saved: SmallVariantReview | null = null) =>
  ({
    family_id: 'NIPTFAM1',
    criteria: { reference: 'R', effect_impacts: [] },
    capped: false,
    de_novo: [candidate('7-100-A-G', 100, saved)],
    paternal: [],
    maternal: [],
    recessive_genes: [],
    recessive_variants: [candidate('7-100-A-G', 100, saved), candidate('7-200-C-T', 200, null)],
  }) as unknown as NiptDiagnosticCandidates;

const Page = ({ served, readOnly }: { served: NiptDiagnosticCandidates; readOnly: boolean }) => {
  // The report page's own query of the candidates, which a save updates.
  const { data } = useQuery({
    queryKey: ['family', 'NIPTFAM1', 'nipt', 'diagnostic-candidates', null, null],
    queryFn: () => served,
  });
  return data ? (
    <NiptCandidateReviews
      familyId="NIPTFAM1"
      projectId={undefined}
      analysis="monogenic_nipt:ZW1"
      members={[]}
      readOnly={readOnly}
      data={data}
      scope="every variant."
    />
  ) : null;
};

const renderCandidates = async (served: NiptDiagnosticCandidates, readOnly = false) => {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>
        <Page served={served} readOnly={readOnly} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return screen.findByRole('region', { name: 'Diagnostic candidates' });
};

const assessments = (section: HTMLElement) =>
  within(section)
    .getAllByText(/^Assessment:/)
    .map((label) => label.parentElement?.textContent);

beforeEach(() => {
  apiMock.get.mockReset().mockResolvedValue({ data: [{ key: 'review', label: 'Review', group: 'collaboration' }] });
  apiMock.put.mockReset();
});

describe('describeCandidateReview', () => {
  it('names the class, then the other tags, or that there is a note only', () => {
    expect(describeCandidateReview(null, [])).toBeNull();
    expect(describeCandidateReview(review({}), [])).toBeNull();
    expect(describeCandidateReview(review({ note: 'Seen in IGV.' }), [])).toBe('a note');
    expect(
      describeCandidateReview(review({ classification: 'Likely pathogenic', tags: ['acmg_class_4', 'report'] }), []),
    ).toBe('Likely pathogenic - class 4 · report');
  });
});

describe('NiptCandidateReviews', () => {
  it('says of each candidate whether it was assessed, and saves a tag for the variant in every view', async () => {
    const saved = review({ tags: ['report'] });
    apiMock.put.mockResolvedValue({ data: saved });
    const section = await renderCandidates(candidates());
    expect(assessments(section)).toEqual(Array(3).fill('Assessment: not assessed yet'));

    fireEvent.click(within(section).getAllByRole('button', { name: 'Report' })[0]);

    await waitFor(() =>
      expect(assessments(section)).toEqual([
        'Assessment: report',
        'Assessment: report',
        'Assessment: not assessed yet',
      ]),
    );
    expect(apiMock.put).toHaveBeenCalledWith(
      '/families/NIPTFAM1/small-variants/7-100-A-G/review?analysis=monogenic_nipt%3AZW1',
      expect.objectContaining({ tags: ['report'] }),
    );
  });

  it('opens the review dialog of the candidate and saves what it holds', async () => {
    apiMock.put.mockResolvedValue({ data: review({ note: 'An artefact.' }) });
    const section = await renderCandidates(candidates());
    fireEvent.click(within(section).getAllByRole('button', { name: 'Assess' })[2]);
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'An artefact.' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /save/i }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(apiMock.put.mock.calls[0][0]).toContain('/small-variants/7-200-C-T/review');
    expect(assessments(section)[2]).toBe('Assessment: a note');
  });

  it('says why a save failed and keeps the candidate as it was', async () => {
    apiMock.put.mockRejectedValue({ response: { status: 500, data: { detail: 'The review could not be saved.' } } });
    const section = await renderCandidates(candidates());
    fireEvent.click(within(section).getAllByRole('button', { name: 'Exclude' })[0]);
    expect(await screen.findByRole('alert')).toHaveTextContent('The review could not be saved.');
    expect(assessments(section)[0]).toBe('Assessment: not assessed yet');
  });

  it('keeps what the review dialog holds when its save fails', async () => {
    apiMock.put.mockRejectedValue({ response: { status: 401, data: { detail: 'Could not validate credentials' } } });
    const section = await renderCandidates(candidates(review({ note: 'Seen in IGV.' })));
    fireEvent.click(within(section).getAllByRole('button', { name: 'Open the review' })[0]);
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'An artefact.' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /save/i }));

    expect(await within(dialog).findByText('Could not validate credentials')).toBeInTheDocument();
    expect(within(dialog).getByRole('textbox')).toHaveValue('An artefact.');
  });

  it('shows a reader the assessment, without a way to change it', async () => {
    const section = await renderCandidates(candidates(review({ tags: ['review'] })), true);
    await waitFor(() => expect(assessments(section)[0]).toBe('Assessment: Review'));
    const tag = within(section).getAllByRole('button', { name: 'Review' })[0];
    expect(tag).toBeDisabled();
    expect(tag).toHaveAttribute('title', READ_ONLY_HINT);
  });
});
