import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import EmbryoResultsCard from '../EmbryoResultsCard';
import { PgtAnalysisSection } from '../SignedPgtSection';
import type { SignedReport } from '../signedReportRecord';
import type { PgtAnalysisOut, PgtIndicationOut } from '../../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../../lib/apiTypes';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { indicationsAt } from '../../../test/familyIndication';
import { familyMember } from '../../../test/familyMember';
import { pgtAnalysis, pgtEmbryo } from '../../../test/pgtAnalysis';

// Disease haplotypes read from tested relatives: those of a carrier couple of a recessive disorder, and that of a
// dominant one whose affected grandparent was not sequenced. What the family page and the signed view show of whom
// each was read from, of an embryo of whom one side alone tells something, and of relatives who contradict each
// other. Synthetic.

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const READ_FROM_MGF: PgtIndicationOut['disease_haplotypes'] = [
  {
    origin: 'maternal',
    homolog: '0',
    kind: 'recessive-maternal',
    read_from: [{ sample: 'MGF', status: 'not_carrier', homologs: ['1'], recombinations: [] }],
  },
];
const PASS = { status: 'pass' as const, sides: ['maternal' as const], findings: [] };
const ONE_SIDE: PgtAnalysisOut = pgtAnalysis(
  [
    pgtEmbryo({ sample: 'EMB1', call: 'uninformative', undecided_sides: ['paternal'], one_side: 'not_affected_carrier_unknown', qc_verdict: PASS }),
    pgtEmbryo({ sample: 'EMB2', call: 'uninformative', undecided_sides: ['paternal'], one_side: 'carrier_or_affected', qc_verdict: PASS }),
    pgtEmbryo({ sample: 'EMB3', call: 'uninformative', undecided_sides: ['paternal'], qc_verdict: PASS }),
  ],
  { inheritance_model: 'AR', disease_haplotypes: READ_FROM_MGF },
);
const CONTRADICTING: PgtAnalysisOut = pgtAnalysis(
  [pgtEmbryo({ sample: 'EMB1', call: 'uninformative', undecided_sides: ['paternal', 'maternal'], qc_verdict: PASS })],
  {
    inheritance_model: 'AR',
    disease_haplotype_resolved: false,
    disease_haplotypes: [],
    contradictions: [
      {
        side: 'maternal',
        members: [
          { sample: 'AUNT', status: 'not_carrier', homologs: ['0'], recombinations: [] },
          { sample: 'MGF', status: 'not_carrier', homologs: ['1'], recombinations: [] },
        ],
      },
    ],
  },
);
const WHO_CONTRADICTS =
  "The recorded statuses and the haplotypes on the mother's side contradict each other: AUNT is not a carrier and has M1; MGF is not a carrier and has M2. No embryo is called.";

const FAMILY = {
  family_id: 'F1',
  members: ['EMB1', 'EMB2', 'EMB3'].map((sample_id) =>
    familyMember({ sample_id, role: 'embryo', affected: false, sex: 'female' }),
  ),
  indications: indicationsAt({ chr: '7', start: 1_000, end: 2_000, label: 'GENE1', query: 'GENE1' }, 'AR'),
  metadata: {},
} as unknown as ApiFamilyRecord;

/** A dominant disorder read from the healthy grandmother: the affected grandfather was not sequenced. */
const HEALTHY_GRANDMOTHER: PgtAnalysisOut = pgtAnalysis([pgtEmbryo({ sample: 'EMB1', qc_verdict: PASS })], {
  disease_haplotypes: [
    {
      origin: 'paternal',
      homolog: '1',
      kind: 'dominant',
      read_from: [
        { sample: 'FATHER', status: 'affected', homologs: ['0', '1'], recombinations: [] },
        { sample: 'PGF', status: 'affected', homologs: [], recombinations: [] },
        { sample: 'PGM', status: 'not_carrier', homologs: ['0'], recombinations: [] },
      ],
    },
  ],
});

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

const renderSigned = (analysis: PgtAnalysisOut) =>
  render(
    <PgtAnalysisSection
      record={{ pgtAnalysis: { state: 'recorded', value: analysis }, indicationsConfirmed: true } as SignedReport}
      version={2}
      signedBy="lab-signer"
    />,
  ).container;

describe('a disease haplotype read from tested relatives', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
  });

  it('gives on the family page the haplotype with whom it was read from, and what one side tells of an embryo', async () => {
    renderCard(ONE_SIDE);

    const row = async (name: string) => (await screen.findByRole('rowheader', { name })).closest('tr')!;
    const [emb1, emb2, emb3] = [await row('EMB1'), await row('EMB2'), await row('EMB3')];
    // The call and its badge stay what they are: the line stands beside them.
    for (const embryo of [emb1, emb2, emb3]) {
      expect(within(embryo).getAllByText('Uninformative')[0]).toHaveClass('segregation-badge--uninformative');
    }
    expect(within(emb1).getByText('Not affected, carrier status unknown')).toBeInTheDocument();
    expect(within(emb2).getByText('Carrier or affected')).toBeInTheDocument();
    expect(within(emb3).queryByText(/carrier/i)).not.toBeInTheDocument();
    expect(await row('Disease haplotype')).toHaveTextContent(
      'M1 (recessive, the mother’s side): MGF is not a carrier and has M2',
    );
    // What would help is the reason the embryo is not called.
    expect(within(emb1).getByRole('button', { name: /The father's disease haplotype is not told/ })).toBeInTheDocument();
  });

  it('gives the same in the signed view', () => {
    const signed = renderSigned(ONE_SIDE);

    expect(signed).toHaveTextContent(
      'Disease haplotype at the ROI: M1 (recessive, the mother’s side): MGF is not a carrier and has M2.',
    );
    expect(signed).toHaveTextContent(
      "EMB1 (female): Uninformative. Not affected, carrier status unknown. This embryo has the mother's haplotype without the disease",
    );
    expect(signed).toHaveTextContent(
      "EMB2 (female): Uninformative. Carrier or affected. This embryo has the mother's disease haplotype",
    );
    expect(signed).toHaveTextContent('EMB3 (female): Uninformative. A disease haplotype was resolved');
  });

  it('names on both the healthy grandparent a dominant haplotype was read from, and the affected one', async () => {
    const found = 'P2 (dominant): FATHER is affected and has P1 and P2; PGF is affected; PGM is not a carrier and has P1';
    renderCard(HEALTHY_GRANDMOTHER);
    expect((await screen.findByRole('rowheader', { name: 'Disease haplotype' })).closest('tr')).toHaveTextContent(found);

    expect(renderSigned(HEALTHY_GRANDMOTHER)).toHaveTextContent(`Disease haplotype at the ROI: ${found}.`);
  });

  it('names on both the relatives who contradict each other', async () => {
    renderCard(CONTRADICTING);
    expect(await screen.findByRole('note')).toHaveTextContent(`GENE1: ${WHO_CONTRADICTS}`);

    expect(renderSigned(CONTRADICTING)).toHaveTextContent(WHO_CONTRADICTS);
  });
});
