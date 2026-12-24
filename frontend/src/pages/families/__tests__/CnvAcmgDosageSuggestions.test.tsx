// Section 2 of the CNV ACMG (ClinGen) dialog, from ClinGen's dosage curation (REQ-CLASS-006, risk
// H3): what it suggests is named and never scored by itself, and finding nothing is said. The rows
// and their words are tested in lib/__tests__/cnvDosage.test.ts and cnvDosageNotes.test.ts.

import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { renderWithQueries } from '../../../test/renderWithQueries';
import { cnvDosage, cnvDosageRegion, structuralVariant } from '../../../test/variants';
import CnvAcmgClassificationModal from '../CnvAcmgClassificationModal';
import type { StructuralVariantReviewSavePayload } from '../structuralVariantSearch';

// The gene's conditions, which the dialog offers.
vi.mock('../../../lib/api', () => ({ default: { get: vi.fn(async () => ({ data: [] })) } }));

const renderDialog = (dosage: ReturnType<typeof cnvDosage>) => {
  const onSave = vi.fn<(payload: StructuralVariantReviewSavePayload) => Promise<void>>(async () => undefined);
  renderWithQueries(
    <CnvAcmgClassificationModal
      variant={structuralVariant({ id: 'DEL-1', chr: 'chr22', start: 1001, end: 2000, type: 'DEL', cnv_dosage: dosage })}
      onClose={vi.fn()}
      onSave={onSave}
    />,
  );
  return onSave;
};

const section2 = () => screen.getByText(/^Section 2/).closest('.acmg-criteria-section') as HTMLElement;

describe('section 2 of the CNV classification dialog', () => {
  it('names a known region and a gene of score 3, and scores neither until it is ticked', async () => {
    const onSave = renderDialog(
      cnvDosage({
        regions: [cnvDosageRegion('REGION_A')],
        genes: [{ gene: 'GENEX', established: ['loss'], part: 'whole', exons: [1, 2, 3], exon_count: 3 }],
      }),
    );

    const note =
      'Covers the whole region REGION_A (chr22:1001-2000, ClinGen HI 3). Contains GENEX (ClinGen HI 3, exons 1–3 of 3).';
    const box = screen.getByRole('checkbox', { name: /^2A:/ });
    const row = box.closest('.cnv-criterion-row') as HTMLElement;
    expect(document.querySelector('.cnv-suggestions')).toHaveTextContent(`2A (+1.00): ${note}`);
    expect(box).not.toBeChecked();
    expect(within(row).getByPlaceholderText('Note')).toHaveValue(note);
    expect(within(row).getByText('Check the call and its breakpoints before you tick it.')).toBeInTheDocument();
    expect(screen.getByText('0.00 pts')).toBeInTheDocument();
    // Something was found, so the dialog does not say that nothing was.
    expect(section2()).not.toHaveTextContent('ClinGen scores 3 for a loss overlaps this SV');

    await userEvent.click(box);
    expect(screen.getByText('+1.00 pts')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));
    expect(onSave.mock.calls[0]?.[0].cnv_acmg?.criteria.find(({ code }) => code === '2A')).toEqual({
      code: '2A',
      points: 1,
      accepted: true,
      evidence: note,
      pmids: [],
      auto_suggested: true,
    });
  });

  it('says that nothing was found, with what was read and when', () => {
    renderDialog(cnvDosage());
    expect(section2()).toHaveTextContent(
      'No region or gene ClinGen scores 3 for a loss overlaps this SV (clinical CNV knowledgebase clinical-cnv-kb, ' +
        'loaded 2026-11-01 09:00 UTC (release v2.1); ClinGen dosage file 2026-12-01).',
    );
  });
});
