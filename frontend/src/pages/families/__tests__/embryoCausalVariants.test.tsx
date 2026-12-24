import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import EmbryoResultsCard from '../EmbryoResultsCard';
import { PgtAnalysisSection } from '../SignedPgtSection';
import SignedQuestionSection from '../SignedQuestionSection';
import type { SignedReport } from '../signedReportRecord';
import type { CausalVariant, PgtAnalysisOut, PgtIndicationOut } from '../../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../../lib/apiTypes';
import { NO_GENOTYPE_NOTE } from '../../../lib/causalVariants';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { indicationsAt } from '../../../test/familyIndication';
import { familyMember } from '../../../test/familyMember';
import { pgtAnalysis, pgtEmbryo, pgtMember } from '../../../test/pgtAnalysis';
import { SIGNED_QUESTION } from '../../../test/signedAnalysisFixture';

// The causal variants of a carrier couple's indication beside its embryos' calls (REQ-PGT-016): the link to each
// embryo's reads there, the carrier tests the calls rest on, and that CoGA gives no genotype of an embryo at them.

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const FATHERS: CausalVariant = { chr: '7', pos: 1_500, ref: 'GTC', alt: 'G', name: 'c.10_11del', carried_by: 'father' };
const MOTHERS: CausalVariant = { chr: '7', pos: 1_900, ref: 'A', alt: 'T', name: null, carried_by: 'mother' };
const IN_WORDS: CausalVariant = { name: 'Deletion of exons 2 and 3', carried_by: 'mother' };

const analysisOf = (causal_variants: CausalVariant[], indication: Partial<PgtIndicationOut> = {}): PgtAnalysisOut =>
  pgtAnalysis([pgtEmbryo({ sample: 'EMB1' }), pgtEmbryo({ sample: 'EMB2', call: 'carrier' })], {
    inheritance_model: 'AR',
    causal_variants,
    carrier_tests_of: ['FATHER', 'MGF'],
    members: [
      pgtMember({
        sample: 'FATHER', role: 'father', parent_side: 'paternal', carrier_status: 'carrier', carrier_type: 'proven',
        carrier_test: { variants: [1], report: 'R-1' },
      }),
      pgtMember({ sample: 'MGF', role: 'relative', carrier_status: 'not_carrier' }),
    ],
    ...indication,
  });

const FAMILY = {
  family_id: 'F1',
  members: ['EMB1', 'EMB2'].map((sample_id) => familyMember({ sample_id, role: 'embryo', affected: false, sex: 'female' })),
  indications: indicationsAt({ chr: '7', start: 1_000, end: 2_000, label: 'GENE1', query: 'GENE1' }, 'AR'),
  metadata: {},
} as unknown as ApiFamilyRecord;

const renderCard = (analysis: PgtAnalysisOut) => {
  apiMock.get.mockResolvedValue({ data: analysis });
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>
        <EmbryoResultsCard family={FAMILY} readOnly />
      </MemoryRouter>
    </QueryClientProvider>,
  );
};
const row = async (name: string) => (await screen.findByRole('rowheader', { name })).closest('tr')!;

const renderSigned = (analysis: PgtAnalysisOut) =>
  render(
    <PgtAnalysisSection
      record={{ pgtAnalysis: { state: 'recorded', value: analysis }, indicationsConfirmed: true } as SignedReport}
      version={2}
      signedBy="lab-signer"
    />,
  ).container;

describe('an indication’s causal variants beside its embryos', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
  });

  it('opens each embryo’s own reads at each variant with a position, naming no allele in the link', async () => {
    renderCard(analysisOf([FATHERS, MOTHERS]));

    const links = within(await row('EMB2')).getAllByRole('link', { name: /^Open the reads of EMB2/ });
    expect(links.map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      ['Reads 1', '/families/F1/igv?locus=chr7%3A1500-1502&sample=EMB2&back_path=%2Ffamilies%2FF1'],
      ['Reads 2', '/families/F1/igv?locus=chr7%3A1900-1900&sample=EMB2&back_path=%2Ffamilies%2FF1'],
    ]);
    expect(within(await row('EMB1')).getAllByRole('link', { name: /^Open the reads of EMB1/ })).toHaveLength(2);
    expect(await row('Causal variants')).toHaveTextContent(
      `1. c.10_11del, 7:1,500 GTC>G, carried by the father2. 7:1,900 A>T, carried by the mother${NO_GENOTYPE_NOTE}`,
    );
  });

  it('warns of a variant outside the region the embryos are called at, on the live report and in the signed view', async () => {
    const outside = analysisOf([FATHERS, { ...MOTHERS, pos: 9_000 }], { causal_variants_outside: [2] });
    const warned = '2. 7:9,000 A>T (⚠ outside the region of interest), carried by the mother';
    renderCard(outside);
    const line = await row('Causal variants');
    expect(line).toHaveTextContent(warned);
    expect(line).toHaveTextContent('1. c.10_11del, 7:1,500 GTC>G, carried by the father');
    expect(renderSigned(outside)).toHaveTextContent(warned);
  });

  it('has no link to reads at a variant named in words, and says when none is recorded', async () => {
    renderCard(analysisOf([IN_WORDS]));
    expect(await row('Causal variants')).toHaveTextContent('Deletion of exons 2 and 3, carried by the mother');
    expect(screen.queryByRole('link', { name: /reads/i })).not.toBeInTheDocument();
  });

  it('lists the carrier tests the calls rest on, and marks what the sign-out waits for', async () => {
    renderCard(analysisOf([]));
    const tests = await row('Carrier tests');
    expect(tests).toHaveTextContent('FATHER: causal variant 1, report R-1');
    expect(within(tests).getByText('⚠ not recorded')).toHaveClass('segregation-warning');
    // The calls stand meanwhile.
    expect(within(await row('EMB2')).getAllByText('Carrier')[0]).toBeInTheDocument();
    expect(await row('Causal variants')).toHaveTextContent('not recorded');
  });

  it('has no line of tests where the calls rest on none', async () => {
    renderCard(analysisOf([FATHERS], { carrier_tests_of: [] }));
    await row('Causal variants');
    expect(screen.queryByRole('rowheader', { name: 'Carrier tests' })).not.toBeInTheDocument();
  });

  it('says of an indication beside it that its calls rest on none, also where no haplotype is told there', async () => {
    const analysis = analysisOf([]);
    const untold = { ...analysis.indications[0], position: 2, label: 'GENE2', disease_haplotype_resolved: false };
    renderCard({ ...analysis, indications: [...analysis.indications, { ...untold, carrier_tests_of: [] }] });
    expect(within(await row('Carrier tests')).getAllByRole('cell')[1]).toHaveTextContent(/^the calls rest on none$/);
  });

  it('gives in the signed view the variants, each member’s test and whose the calls rest on', () => {
    const signed = renderSigned(analysisOf([FATHERS, IN_WORDS]));
    expect(signed).toHaveTextContent(
      'FATHER (the embryos’ father, affected status not recorded, proven carrier, carrier test: causal variant 1, report R-1), MGF (relative, not a carrier). The calls rest on the carrier tests of FATHER and MGF.',
    );
    expect(signed).toHaveTextContent(
      `Causal variants: 1. c.10_11del, 7:1,500 GTC>G, carried by the father; 2. Deletion of exons 2 and 3, carried by the mother. ${NO_GENOTYPE_NOTE}`,
    );

    const unrecorded = renderSigned(analysisOf([], { carrier_tests_of: ['MGF'] }));
    expect(unrecorded).toHaveTextContent('The calls rest on the carrier test of MGF.');
    expect(unrecorded).toHaveTextContent(`Causal variant: not recorded. ${NO_GENOTYPE_NOTE}`);
  });

  it('gives them with the question the signed analysis was asked', () => {
    const { container } = render(
      <SignedQuestionSection
        record={{ clinicalQuestion: { state: 'recorded', value: SIGNED_QUESTION } } as SignedReport}
        version={2}
      />,
    );
    expect(container).toHaveTextContent(
      'AR; Causal variant: c.1521_1523del, 7:117,559,590 ATCT>A, carried by both parents; MOTHER proven carrier, carrier test: causal variant 1, report R-1001; PROBAND affected, index',
    );
  });
});
