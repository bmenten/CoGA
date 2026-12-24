import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import EmbryoResultsCard from '../EmbryoResultsCard';
import { PgtAnalysisSection } from '../SignedPgtSection';
import type { SignedReport } from '../signedReportRecord';
import type { PgtAnalysisOut, PgtIndicationOut } from '../../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../../lib/apiTypes';
import { DONOR_SON_WARNING } from '../../../lib/embryoSegregation';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { indicationsAt } from '../../../test/familyIndication';
import { familyMember } from '../../../test/familyMember';
import { pgtAnalysis, pgtEmbryo } from '../../../test/pgtAnalysis';

// What the family page and the signed view say of the status an indication states of the embryos'
// egg donor (the owner's decision of 2026-12-22). An affected father, his son and his daughter.

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const EMBRYOS = [
  pgtEmbryo({ sample: 'EMB_SON', sex: 'male', qc_verdict: { status: 'warning', sides: [], findings: [] } }),
  pgtEmbryo({ sample: 'EMB_DAUGHTER', call: 'carrier', qc_verdict: { status: 'pass', sides: ['paternal'], findings: [] } }),
];
const analysisWith = (clear_donor: PgtIndicationOut['clear_donor']): PgtAnalysisOut =>
  pgtAnalysis(EMBRYOS, { inheritance_model: 'XLR', clear_donor });

const [INDICATION] = indicationsAt({ chr: 'X', start: 1_000, end: 2_000, label: 'GENE1', query: 'GENE1' }, 'XLR');
const FAMILY = {
  family_id: 'F1',
  members: [
    familyMember({ sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' }),
    ...EMBRYOS.map(({ sample }) => familyMember({ sample_id: sample, role: 'embryo', affected: false, sex: 'male' })),
  ],
  indications: [{ ...INDICATION, clear_donor: 'egg' }],
  metadata: {},
} as unknown as ApiFamilyRecord;

const renderCard = () =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>
        <EmbryoResultsCard family={FAMILY} readOnly />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe('what is said of a donor’s stated status', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
  });

  it('marks on the family page the son called on it, and no daughter', async () => {
    apiMock.get.mockResolvedValue({ data: analysisWith('egg') });
    renderCard();

    const row = async (sample: string) => (await screen.findByRole('rowheader', { name: sample })).closest('tr')!;
    expect(within(await row('EMB_SON')).getByRole('button', { name: DONOR_SON_WARNING })).toHaveTextContent('⚠ donor’s statement');
    expect(within(await row('EMB_DAUGHTER')).queryByText(/donor/)).not.toBeInTheDocument();
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
  });

  it('says on the family page that the calls do not read it where the mother is recorded', async () => {
    apiMock.get.mockResolvedValue({ data: analysisWith(null) });
    renderCard();

    expect(await screen.findByRole('note')).toHaveTextContent(
      'GENE1: “Egg donor: not a carrier” is not read: the embryos have a mother recorded, whose own statuses count.',
    );
    expect(screen.queryByText('⚠ donor’s statement')).not.toBeInTheDocument();
  });

  it('gives in the signed view the statement the calls read, and what rests on it', () => {
    const signed = (clear_donor: PgtIndicationOut['clear_donor']) => (
      <PgtAnalysisSection
        record={
          { pgtAnalysis: { state: 'recorded', value: analysisWith(clear_donor) }, indicationsConfirmed: true } as SignedReport
        }
        version={2}
        signedBy="lab-signer"
      />
    );
    const { container, rerender } = render(signed('egg'));
    expect(container).toHaveTextContent(
      'Inheritance model: XLR. Egg donor: not a carrier, as stated on the indication. Disease haplotype at the ROI:',
    );
    expect(container).toHaveTextContent(`EMB_SON (male): Unaffected. ${DONOR_SON_WARNING}`);
    expect(container).toHaveTextContent('EMB_DAUGHTER (female): Carrier. QC at the ROI');

    rerender(signed(null));
    expect(container).not.toHaveTextContent(/(egg|sperm) donor|donor’s statement/i);
  });
});
