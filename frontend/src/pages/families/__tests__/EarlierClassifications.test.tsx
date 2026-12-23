import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import { formatDate } from '../../../lib/format';
import { earlierClassification, earlierClassifications } from '../../../test/earlierClassifications';
import { review, smallVariant } from '../../../test/variants';
import EarlierClassifications from '../EarlierClassifications';
import SmallVariantReviewDialog from '../SmallVariantReviewDialog';
import { renderWithQueries } from '../../../test/renderWithQueries';
import type { SmallVariantReviewSavePayload } from '../smallVariantTypes';

// The gene's conditions, which the dialog offers: none unless a test gives them.
vi.mock('../../../lib/api', () => ({ default: { get: vi.fn(async () => ({ data: [] })) } }));

const LP = 'Likely pathogenic - class 4';
const VUS = 'VUS - class 3';

const show = (earlier: Parameters<typeof EarlierClassifications>[0]['earlier']) =>
  render(
    <MemoryRouter>
      <EarlierClassifications earlier={earlier} open />
    </MemoryRouter>,
  );

describe('EarlierClassifications', () => {
  it('lists each other review with its class, points, family, date, criteria and note', () => {
    show(
      earlierClassifications(
        earlierClassification({
          family_id: 'FAM 2',
          analysis: 'long_read_wgs',
          point_total: 7,
          classified_for: { condition: 'Synthetic disorder 1', condition_id: 'MONDO:0000001', inheritance: 'AR' },
          criteria: [
            { code: 'PS3', strength: 'strong', accepted: true, note: 'Reduced current.', pmids: ['12345678'] },
            { code: 'PM1', strength: 'moderate', accepted: true, evidence: null, auto_suggested: false },
          ],
          note: 'Functional assay.',
        }),
        earlierClassification({ family_id: 'FAM3' }),
        earlierClassification({ family_id: 'FAM4', classification: VUS }),
      ),
    );

    const summary = screen.getByText('Classified before in CoGA').closest('summary')!;
    expect(within(summary).getByText(`${LP} × 2`)).toBeInTheDocument();
    expect(within(summary).getByText(VUS)).toBeInTheDocument();

    const [first, second] = screen.getAllByRole('listitem');
    expect(first).toHaveTextContent('7 points');
    expect(first).toHaveTextContent('PS3 Strong, PM1 Moderate');
    expect(first).toHaveTextContent('Functional assay.');
    expect(first).toHaveTextContent('For Synthetic disorder 1 (MONDO:0000001), autosomal recessive');
    expect(first).toHaveTextContent('PS3: Reduced current. PMID 12345678');
    expect(first).not.toHaveTextContent('PM1:');
    expect(first).toHaveTextContent('long-read WGS');
    expect(first).toHaveTextContent(`${formatDate('2026-11-05T09:00:00Z')} · not signed`);
    expect(within(first).getByRole('link', { name: 'FAM 2' })).toHaveAttribute(
      'href',
      '/families/FAM%202?project_id=project-2',
    );
    expect(second).not.toHaveTextContent('points');
  });

  it('says which signed version holds the class, and when the class changed since', () => {
    const signedAt = '2026-11-06T09:00:00Z';
    show(
      earlierClassifications(
        earlierClassification({ signed: { version: 2, signed_out_at: signedAt, classification: LP } }),
        earlierClassification({
          family_id: 'FAM3',
          signed: { version: 1, signed_out_at: signedAt, classification: VUS },
        }),
      ),
    );
    const [asSigned, changed] = screen.getAllByRole('listitem');
    expect(asSigned).toHaveTextContent(`· signed v2, ${formatDate(signedAt)}`);
    expect(changed).toHaveTextContent(`· changed since signed v1, ${formatDate(signedAt)} as ${VUS}`);
  });

  it('counts the reviews it does not list, and is nothing for a variant with none', () => {
    const { container, unmount } = show({
      classes: [{ classification: LP, reviews: 14 }],
      reviews: [earlierClassification()],
    });
    expect(container).toHaveTextContent('The newest 1 of 14 reviews.');
    unmount();
    expect(show(null).container).toBeEmptyDOMElement();
  });
});

describe('the reason for a class that differs', () => {
  const open = (held: string | null = null) => {
    const onSave = vi.fn<(payload: SmallVariantReviewSavePayload) => Promise<void>>(async () => undefined);
    renderWithQueries(
      <MemoryRouter>
        <SmallVariantReviewDialog
          members={[]}
          variant={smallVariant({
            id: '1-100-A-G',
            chr: '1',
            start: 100,
            end: 100,
            type: 'SNV',
            review: held ? review({ variant_id: '1-100-A-G', classification: held }) : null,
            earlier_classifications: earlierClassifications(earlierClassification()),
          })}
          tags={[]}
          onClose={vi.fn()}
          onSave={onSave}
        />
      </MemoryRouter>,
    );
    return onSave;
  };
  const reason = () => screen.queryByLabelText(/Why does it differ/);
  const choose = (label: string) => userEvent.click(screen.getByRole('checkbox', { name: label }));

  it('is asked when the chosen class is not the one the other reviews give, and is saved with it', async () => {
    const onSave = open();
    expect(reason()).toBeNull();
    await choose(LP);
    expect(reason()).toBeNull();
    await choose(VUS);
    await userEvent.type(reason()!, ' New population data. ');
    await userEvent.click(screen.getByRole('button', { name: /save review/i }));
    expect(onSave.mock.calls[0][0]).toMatchObject({
      classification: VUS,
      class_difference_reason: 'New population data.',
    });
  });

  it('is not required', async () => {
    const onSave = open();
    await choose(VUS);
    await userEvent.click(screen.getByRole('button', { name: /save review/i }));
    expect(onSave.mock.calls[0][0].class_difference_reason).toBeUndefined();
    expect(onSave.mock.calls[0][0].classification).toBe(VUS);
  });

  it('is not asked of the class the review shows already', () => {
    open(VUS);
    expect(reason()).toBeNull();
  });
});
