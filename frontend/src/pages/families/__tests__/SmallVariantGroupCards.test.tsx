import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SmallVariantGroupCards from '../SmallVariantGroupCards';
import type {
  CompoundHetPair,
  FamilyMember,
  NiptRecessiveGene,
  SmallVariant,
  SmallVariantCarrierGene,
  SmallVariantCompoundHetGene,
  SmallVariantResultGroup,
} from '../smallVariantTypes';
import {
  ACMG_CLASSIFICATION_LABELS,
} from '../smallVariantTags';
import api from '../../../lib/api';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { BUILT_IN_REVIEW_TAGS } from '../../../test/tagDefinitions';
import {
  compoundHetGene,
  compoundHetPair,
  compoundHetReview,
  compoundHetSv,
  genotype,
  smallVariant,
} from '../../../test/variants';
import reviewClassCases from './fixtures/review-class-cases.json';

vi.mock('../../../lib/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

type ApiConfig = { params?: { symbol?: string[] } };

// GET /genes/disease-links answers one entry per gene asked; TRNT1 has a causal Monarch link.
const mockApi = () => {
  (api.get as unknown as ReturnType<typeof vi.fn>).mockImplementation((url: string, config?: ApiConfig) =>
    url === '/genes/disease-links'
      ? Promise.resolve({
          data: (config?.params?.symbol ?? []).map((symbol) => ({
            symbol,
            monarch:
              symbol === 'TRNT1'
                ? [
                    {
                      mondo_id: 'MONDO:0014000',
                      disease_label: 'Sideroblastic anemia with immunodeficiency',
                      causal: true,
                      sources: ['omim'],
                      monarch_url: 'https://monarchinitiative.org/MONDO:0014000',
                    },
                  ]
                : [],
            omim: [],
            inheritance: [],
            dosage: null,
            acmg_secondary_finding: { status: 'not_listed' },
          })),
        })
      : Promise.resolve({ data: {} }),
  );
};

const variant = (id: string, gt: string, start: number, fields: Partial<SmallVariant> = {}): SmallVariant =>
  smallVariant({
    id: id,
    chr: '3',
    start,
    end: start,
    type: 'SNV',
    gene: 'TRNT1',
    ref: 'A',
    alt: 'G',
    impact: 'MODERATE',
    effect: 'missense_variant',
    genotypes: [genotype({ sample: 'PROBAND', gt })],
    ...fields,
  });

const TRIO = [
  { sample_id: 'PROBAND', role: 'proband', affected: true } as FamilyMember,
  { sample_id: 'FATHER1', role: 'father', affected: false } as FamilyMember,
  { sample_id: 'MOTHER', role: 'mother', affected: false } as FamilyMember,
];

const renderGroups = (
  groups: SmallVariantResultGroup[],
  { members = TRIO, memberView = 'cards' }: { members?: FamilyMember[]; memberView?: 'cards' | 'table' } = {},
) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>
        <SmallVariantGroupCards
          groups={groups}
          memberView={memberView}
          members={members}
          familyId="F1"
          projectId="P1"
          locationSearch=""
          tags={BUILT_IN_REVIEW_TAGS}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn()}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );

const V1 = variant('v1', '0|1', 3129108, { hgvsc: 'NM_182916.3:c.497T>C', hgvsp: 'NP_886552.3:p.Leu166Ser' });
const V2 = variant('v2', '1|0', 3139593, { hgvsc: 'NM_182916.3:c.1246A>G', hgvsp: 'NP_886552.3:p.Lys416Glu' });

// TRNT1 with one pair, v1 from the father and v2 from the mother.
const renderPair = (
  pair: Partial<CompoundHetPair>,
  { gene = {}, memberView = 'cards' }: { gene?: Partial<SmallVariantCompoundHetGene>; memberView?: 'cards' | 'table' } = {},
) =>
  renderGroups(
    [
      compoundHetGene({
        group_key: 'compound-het-gene:gene:trnt1',
        gene: 'TRNT1',
        variants: [V1, V2],
        pairs: [compoundHetPair(['v1', 'v2'], pair)],
        inherited_from: { v1: 'FATHER1', v2: 'MOTHER' },
        ...gene,
      }),
    ],
    { memberView },
  );

const theGene = (name = 'TRNT1') => screen.getByRole('article', { name: `Compound het gene ${name}` });
const pairLine = () => document.querySelector('.variant-group-pair') as HTMLElement;

beforeEach(() => {
  vi.resetAllMocks();
  mockApi();
});

describe('SmallVariantGroupCards pair phasing', () => {
  it('marks a read-backed trans pair', () => {
    renderPair({ phase: 'trans', phase_evidence: 'read' });
    expect(within(pairLine()).getByText('In trans · read-backed')).toBeInTheDocument();
  });

  it('marks a pair the parents place in trans as such, not as read-backed', () => {
    renderPair({ phase: 'trans', phase_evidence: 'segregation' });
    expect(within(pairLine()).getByText('In trans · by segregation')).toBeInTheDocument();
    expect(within(pairLine()).queryByText(/read-backed/)).not.toBeInTheDocument();
  });

  it('does not claim evidence it was not given', () => {
    renderPair({ phase: 'trans' });
    expect(within(pairLine()).getByText('In trans')).toBeInTheDocument();
  });

  it('says so plainly when neither the reads nor the family resolved the pair', () => {
    renderPair({ phase: 'unknown' });
    expect(within(pairLine()).getByText('Not resolved by reads or segregation')).toBeInTheDocument();
  });

  it('keeps the curator phase separate from what the reads say', () => {
    renderPair({
      phase: 'trans',
      phase_evidence: 'read',
      review: compoundHetReview({ group_id: 'G1', partner_variant_ids: ['v2'], phase_status: 'likely_cis' }),
    });
    // The reviewer's own call stands apart and is not overwritten.
    expect(within(pairLine()).getByText('Recorded phase: Likely cis')).toBeInTheDocument();
    expect(within(pairLine()).getByText('In trans · read-backed')).toBeInTheDocument();
  });

  it('shows a pair without a review as its phase alone', () => {
    renderPair({ phase: 'trans', phase_evidence: 'segregation' });
    expect(within(pairLine()).queryByText(/Recorded phase/)).not.toBeInTheDocument();
  });
});

describe('SmallVariantGroupCards pair with a structural variant', () => {
  const renderSvPairs = (
    gene: Partial<SmallVariantCompoundHetGene>,
    memberView: 'cards' | 'table' = 'cards',
  ) =>
    renderGroups(
      [compoundHetGene({ group_key: 'compound-het-gene:gene:trnt1', gene: 'TRNT1', variants: [V2], ...gene })],
      { memberView },
    );
  const pairNames = () =>
    Array.from(document.querySelectorAll('.variant-group-pair')).map((line) =>
      Array.from(line.children).map((part) => part.textContent),
    );
  const IN_TRANS = { variant_id: 'v2', phase: 'trans', phase_evidence: 'segregation' } as const;

  it('lists the SV under the variant with a link to it, and the pair with its phase', () => {
    renderSvPairs({
      svs: [compoundHetSv({ inherited_from: 'FATHER1', population_af: 0.0002, other_families: 2, pairs: [IN_TRANS] })],
      inherited_from: { v2: 'MOTHER' },
    });

    const gene = theGene();
    expect(['1 variant', '1 SV', '1 pair'].map((chip) => within(gene).getByText(chip).textContent)).toHaveLength(3);
    expect(pairNames()).toEqual([['Variant 1 + deletion of exons 3–5 of 8', 'In trans · by segregation']]);
    expect(gene).toHaveTextContent('FATHER1 (father) gave the deletion of exons 3–5 of 8');
    expect(gene).toHaveTextContent('MOTHER (mother) gave variant 1');
    const link = within(gene).getByRole('link', { name: 'DEL chr3:3,135,000-3,138,000' });
    expect(link).toHaveAttribute('href', '/families/F1/structural-variants?locus=3%3A3135000-3138000&project_id=P1');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link.parentElement).toHaveTextContent('population AF 2.0e-4 · 2 other families in CoGA · sniffles');
  });

  it('says that the phase of a pair is not resolved, and what is not known of its SV', () => {
    renderSvPairs({
      svs: [compoundHetSv({ other_families: null, pairs: [{ ...IN_TRANS, phase: 'unknown', phase_evidence: null }] })],
    });

    expect(pairNames()).toEqual([['Variant 1 + deletion of exons 3–5 of 8', 'Not resolved by reads or segregation']]);
    expect(screen.getByText('Parent not traced').parentElement).toHaveTextContent(
      'variant 1 and the deletion of exons 3–5 of 8',
    );
    expect(theGene()).toHaveTextContent('no population AF · other families not counted');
  });

  it('says that a homozygous variant inside the deletion is on the only copy', () => {
    renderSvPairs({ svs: [compoundHetSv({ pairs: [{ ...IN_TRANS, phase_evidence: 'only_copy' }] })] });
    expect(pairNames()).toEqual([
      ['Variant 1 + deletion of exons 3–5 of 8', 'Only copy: the other copy is deleted'],
    ]);
  });

  it('tells the SVs of a gene apart, beside its pairs of two variants, over a table too', () => {
    const inversion = compoundHetSv({
      sv_id: 'inv',
      sv_type: 'INV',
      copy_change: null,
      overlap: { ...compoundHetSv().overlap, exons: [] },
      pairs: [IN_TRANS],
    });
    const whole = compoundHetSv({ overlap: { ...compoundHetSv().overlap, whole_transcript: true }, pairs: [IN_TRANS] });
    renderSvPairs(
      { variants: [V1, V2], pairs: [compoundHetPair(['v1', 'v2'])], svs: [whole, inversion] },
      'table',
    );

    expect(within(theGene()).getByText('3 pairs')).toBeInTheDocument();
    expect(pairNames().map(([name]) => name)).toEqual([
      'c.497T>C · p.Leu166Ser + c.1246A>G · p.Lys416Glu',
      'c.1246A>G · p.Lys416Glu + deletion of the whole gene (SV 1)',
      'c.1246A>G · p.Lys416Glu + inversion in introns 2–5 of 7 (SV 2)',
    ]);
    expect(within(theGene()).getByText('SV 2 of 2')).toBeInTheDocument();
  });
});

// The gene is one frame headed like a single card, with each of its variants as the full card
// the single-variant list shows.
describe('SmallVariantGroupCards compound-het gene', () => {
  it('heads the gene as a single card does, linked to the gene explorer', () => {
    renderPair({ phase: 'trans', phase_evidence: 'segregation' });
    const gene = theGene();
    const link = within(gene).getByRole('link', { name: 'TRNT1' });
    expect(link).toHaveClass('variant-card-gene');
    expect(link).toHaveAttribute('href', '/genes?gene=TRNT1&family_id=F1&project_id=P1');
    expect(within(gene).getByText('Compound het')).toBeInTheDocument();
    expect(within(gene).getByText('2 variants')).toBeInTheDocument();
    expect(within(gene).getByText('1 pair')).toBeInTheDocument();
    // No button that would review the first variant alone under the pair's name.
    expect(within(gene).queryByRole('button', { name: /Review pair/ })).not.toBeInTheDocument();
  });

  it('shows each variant as its full card, headed by its place and change alone', () => {
    renderPair({ phase: 'trans', phase_evidence: 'segregation' });
    const cards = Array.from(theGene().querySelectorAll('article.small-variant-card')) as HTMLElement[];
    expect(cards).toHaveLength(2);
    const [first, second] = cards;
    expect(within(first).getByText('Variant 1 of 2')).toBeInTheDocument();
    expect(within(first).getByText('c.497T>C · p.Leu166Ser')).toBeInTheDocument();
    expect(within(second).getByText('Variant 2 of 2')).toBeInTheDocument();
    for (const card of cards) {
      // Which parent a variant came from is on the gene's lines and in the card's genotypes,
      // not again in its heading.
      expect(card.querySelector('.variant-card-headline .variant-group-person')).toBeNull();
      expect(within(card).getByText('Genotypes')).toBeInTheDocument();
      expect(within(card).getByText('Frequencies')).toBeInTheDocument();
      expect(within(card).getByText('In silico')).toBeInTheDocument();
      expect(within(card).getByRole('button', { name: 'ACMG classify' })).toBeInTheDocument();
      expect(within(card).getByRole('button', { name: 'Tags & notes' })).toBeInTheDocument();
      expect(within(card).getByText('More annotations & detail')).toBeInTheDocument();
    }
  });

  it('names the gene and its diseases once, for the gene', async () => {
    renderPair({ phase: 'trans', phase_evidence: 'segregation' });
    const gene = theGene();
    expect(await within(gene).findByText('Sideroblastic anemia with immunodeficiency')).toBeInTheDocument();
    expect(within(gene).getAllByText('Sideroblastic anemia with immunodeficiency')).toHaveLength(1);
  });

  // Two variants from the father and three from the mother: one gene of five variants and the
  // six pairs of a paternal with a maternal one, not six results repeating them.
  it('lists five variants once, by the parent each came from, with their six pairs', () => {
    const paternal = ['f1', 'f2'];
    const maternal = ['m1', 'm2', 'm3'];
    const ids = ['f1', 'm1', 'f2', 'm2', 'm3'];
    renderGroups([
      compoundHetGene({
        group_key: 'compound-het-gene:gene:trnt1',
        gene: 'TRNT1',
        variants: ids.map((id, index) => variant(id, '0/1', 3_100_000 + 1_000 * index)),
        pairs: paternal.flatMap((f) =>
          maternal.map((m) => {
            const pair = [f, m].sort((a, b) => ids.indexOf(a) - ids.indexOf(b)) as [string, string];
            return compoundHetPair(pair, { phase: 'trans', phase_evidence: 'segregation' });
          }),
        ),
        inherited_from: Object.fromEntries([
          ...paternal.map((id) => [id, 'FATHER1']),
          ...maternal.map((id) => [id, 'MOTHER']),
        ]),
      }),
    ]);
    const gene = theGene();
    expect(within(gene).getByText('5 variants')).toBeInTheDocument();
    expect(within(gene).getByText('6 pairs')).toBeInTheDocument();
    expect(gene.querySelectorAll('article.small-variant-card')).toHaveLength(5);
    const lines = Array.from(gene.querySelectorAll('.variant-group-summary .variant-compound-het-summary-row')).map(
      (row) => row.textContent,
    );
    expect(lines).toEqual(['PaternalFATHER1 (father) gave variants 1 and 3', 'MaternalMOTHER (mother) gave variants 2, 4 and 5']);
    expect(Array.from(gene.querySelectorAll('.variant-group-pair-name')).map((name) => name.textContent)).toEqual([
      'Variants 1 + 2',
      'Variants 1 + 4',
      'Variants 1 + 5',
      'Variants 2 + 3',
      'Variants 3 + 4',
      'Variants 3 + 5',
    ]);
  });

  it('lists the variants no parent was traced for apart', () => {
    renderPair({ phase: 'trans', phase_evidence: 'read' }, { gene: { inherited_from: {} } });
    const gene = theGene();
    const lines = Array.from(gene.querySelectorAll('.variant-group-summary .variant-compound-het-summary-row')).map(
      (row) => row.textContent,
    );
    expect(lines).toEqual(['Parent not tracedvariants 1 and 2']);
    expect(within(gene).queryByText('Paternal')).not.toBeInTheDocument();
  });

  it('folds one card of the gene to its heading, leaving the other open', async () => {
    renderPair({ phase: 'trans' });
    const gene = theGene();
    await userEvent.click(within(gene).getByRole('button', { name: 'Collapse the card of variant 1 of 2 in TRNT1' }));
    const [first, second] = Array.from(gene.querySelectorAll('article.small-variant-card')) as HTMLElement[];
    expect(first).toHaveClass('variant-card--collapsed');
    expect(within(first).getByText('c.497T>C · p.Leu166Ser')).toBeInTheDocument();
    expect(within(first).queryByText('Genotypes')).not.toBeInTheDocument();
    expect(second).not.toHaveClass('variant-card--collapsed');
  });

  it('folds the gene to its heading and the changes of its variants, and opens it again', async () => {
    renderPair({ phase: 'trans', phase_evidence: 'read' });
    const gene = theGene();
    await userEvent.click(within(gene).getByRole('button', { name: 'Collapse the card of the compound het gene TRNT1' }));
    expect(gene).toHaveClass('variant-card--collapsed');
    expect(gene.querySelector('.variant-card-body')).toBeNull();
    expect(within(gene).getByText(/c\.497T>C · p\.Leu166Ser\s+\+\s+c\.1246A>G · p\.Lys416Glu/)).toBeInTheDocument();
    await userEvent.click(within(gene).getByRole('button', { name: 'Expand the card of the compound het gene TRNT1' }));
    expect(gene.querySelector('.variant-card-body')).not.toBeNull();
  });

  it('lists the gene as table rows in the table view, naming the variants by their change', () => {
    renderPair({ phase: 'trans', phase_evidence: 'segregation' }, { memberView: 'table' });
    const gene = theGene();
    expect(within(gene).getByRole('table')).toBeInTheDocument();
    expect(gene.querySelectorAll('article.small-variant-card')).toHaveLength(0);
    expect(within(pairLine()).getByText('c.497T>C · p.Leu166Ser + c.1246A>G · p.Lys416Glu')).toBeInTheDocument();
    expect(within(gene).getByText('FATHER1 (father) gave c.497T>C · p.Leu166Ser')).toBeInTheDocument();
  });
});

// A pair's review shows the pair's class by the one rule of the family page, once: text "VUS"
// beside the tag of class 4 shows one class, not the text beside every class tag.
describe('SmallVariantGroupCards pair review class', () => {
  const classLabels = Object.values(ACMG_CLASSIFICATION_LABELS).map((label) => label.toLowerCase());
  const classesShown = (shown: string) =>
    [
      ...new Set(
        Array.from(pairLine().querySelectorAll('.variant-card-chip'))
          .map((chip) => chip.textContent ?? '')
          .filter((text) => classLabels.includes(text.toLowerCase()) || (shown !== '' && text === shown)),
      ),
    ];

  it.each(reviewClassCases.cases)('shows the class the rule gives, once: $why', ({ classification, tags, shown }) => {
    renderPair({ review: compoundHetReview({ group_id: 'g1', classification, tags }) });
    expect(classesShown(shown)).toEqual(shown ? [shown] : []);
  });
});

const COUPLE = [
  { sample_id: 'WOMAN', role: 'mother', affected: false } as FamilyMember,
  { sample_id: 'MAN', role: 'father', affected: false } as FamilyMember,
];

const coupleVariant = (id: string, gene: string, start: number, woman: string, man: string, hgvsc: string) =>
  smallVariant({
    id: id,
    chr: '7',
    start,
    end: start,
    type: 'SNV',
    gene,
    ref: 'A',
    alt: 'G',
    impact: 'HIGH',
    effect: 'frameshift_variant',
    hgvsc,
    genotypes: [genotype({ sample: 'WOMAN', gt: woman }), genotype({ sample: 'MAN', gt: man })],
  });

const carrierGene = (fields: Partial<SmallVariantCarrierGene> & Pick<SmallVariantCarrierGene, 'variants'>) =>
  ({
    group_type: 'carrier_gene',
    group_key: 'carrier-gene:gene:CFTR',
    gene: 'CFTR',
    gene_id: null,
    partners: [],
    both_partners_carry: true,
    x_linked: false,
    ...fields,
  }) satisfies SmallVariantCarrierGene;

// An expanded carrier screen lists each gene the couple is at risk in, with every variant either
// partner carries there: two, three or more.
describe('SmallVariantGroupCards carrier genes', () => {
  const cftr = () =>
    carrierGene({
      variants: [
        coupleVariant('c1', 'CFTR', 117_500_000, '0/1', '0/0', 'NM_000492.4:c.1521_1523del'),
        coupleVariant('c2', 'CFTR', 117_550_000, '0/0', '0/1', 'NM_000492.4:c.3846G>A'),
        coupleVariant('c3', 'CFTR', 117_600_000, '0/1', '0/0', 'NM_000492.4:c.1624G>T'),
      ],
      partners: [
        { samples: ['WOMAN'], variant_ids: ['c1', 'c3'] },
        { samples: ['MAN'], variant_ids: ['c2'] },
      ],
    });

  it('lists a gene with its three variants, each as its full card', () => {
    renderGroups([cftr()], { members: COUPLE });
    const gene = screen.getByRole('article', { name: 'Carrier gene CFTR' });
    expect(within(gene).getByText('Carrier gene')).toBeInTheDocument();
    expect(within(gene).getByText('3 variants')).toBeInTheDocument();
    expect(within(gene).getByText('Both partners')).toBeInTheDocument();
    expect(within(gene).queryByText('X-linked')).not.toBeInTheDocument();
    expect(within(gene).queryByRole('button', { name: 'Review pair' })).not.toBeInTheDocument();

    const cards = Array.from(gene.querySelectorAll('article.small-variant-card')) as HTMLElement[];
    expect(cards.map((card) => within(card).getByText(/^Variant \d of 3$/).textContent)).toEqual([
      'Variant 1 of 3',
      'Variant 2 of 3',
      'Variant 3 of 3',
    ]);
    // Who carries a variant is on the gene's lines and in the card's genotypes, not in its heading.
    for (const card of cards) {
      expect(card.querySelector('.variant-card-headline .variant-group-person')).toBeNull();
    }
  });

  it('says what each partner carries in the gene, as plain lines', () => {
    renderGroups([cftr()], { members: COUPLE });
    const gene = screen.getByRole('article', { name: 'Carrier gene CFTR' });
    expect(within(gene).getByRole('link', { name: 'CFTR' })).toHaveClass('variant-card-gene');
    // No heading and no box of their own: the cards below are boxed already.
    expect(within(gene).queryByText('Couple')).not.toBeInTheDocument();
    expect(gene.querySelector('.variant-card-review-panel')).toBeNull();
    const panel = gene.querySelector('.variant-group-lines') as HTMLElement;
    // That both partners carry a variant is the heading's chip, not a sentence.
    expect(within(panel).queryByText(/Both partners carry/)).not.toBeInTheDocument();
    expect(panel.querySelector('.variant-card-review-note')).toBeNull();
    const rows = Array.from(panel.querySelectorAll('.variant-compound-het-summary-row')).map((row) => row.textContent);
    expect(rows).toEqual(['WOMAN (mother)carries variants 1 and 3', 'MAN (father)carries variant 2']);
  });

  it('names the variants by their change in the table view', () => {
    renderGroups([cftr()], { members: COUPLE, memberView: 'table' });
    const panel = document.querySelector('.variant-group-lines') as HTMLElement;
    expect(within(panel).getByText('carries c.1521_1523del and c.1624G>T')).toBeInTheDocument();
    expect(within(panel).getByText('carries c.3846G>A')).toBeInTheDocument();
  });

  it('marks an X-linked gene one partner alone carries in, and says the other carries none', () => {
    renderGroups(
      [
        carrierGene({
          group_key: 'carrier-gene:gene:DMD',
          gene: 'DMD',
          both_partners_carry: false,
          x_linked: true,
          variants: [coupleVariant('d1', 'DMD', 31_000_000, '0/1', '0/0', 'NM_004006.3:c.10G>T')],
          partners: [
            { samples: ['WOMAN'], variant_ids: ['d1'] },
            { samples: ['MAN'], variant_ids: [] },
          ],
        }),
      ],
      { members: COUPLE },
    );
    const gene = screen.getByRole('article', { name: 'Carrier gene DMD' });
    expect(within(gene).getByText('1 variant')).toBeInTheDocument();
    expect(within(gene).getByText('X-linked')).toBeInTheDocument();
    expect(within(gene).queryByText('Both partners')).not.toBeInTheDocument();
    expect(
      within(gene).getByText("On chrX outside the pseudo-autosomal regions: one partner's variant is a finding on its own."),
    ).toBeInTheDocument();
    expect(within(gene).getByText('carries no variant in DMD')).toBeInTheDocument();
  });

  it('folds a gene to its heading and the changes of its variants', async () => {
    renderGroups([cftr()], { members: COUPLE });
    const gene = screen.getByRole('article', { name: 'Carrier gene CFTR' });
    await userEvent.click(within(gene).getByRole('button', { name: 'Collapse the card of the carrier gene CFTR' }));
    expect(gene).toHaveClass('variant-card--collapsed');
    expect(gene.querySelectorAll('article.small-variant-card')).toHaveLength(0);
    expect(within(gene).getByText(/c\.1521_1523del\s+\+\s+c\.3846G>A\s+\+\s+c\.1624G>T/)).toBeInTheDocument();
  });
});

const recessiveGene = (fields: Partial<NiptRecessiveGene> & Pick<NiptRecessiveGene, 'variants'>) =>
  ({
    group_type: 'nipt_recessive_gene',
    group_key: 'nipt-recessive-gene:ENSG0A',
    gene: 'GENEA',
    gene_id: 'ENSG0A',
    maternal: [],
    paternal: [],
    risk: null,
    maternal_variant_id: null,
    paternal_variant_id: null,
    risk_uses_prior: false,
    status: 'undetermined',
    carrier_probability: null,
    unaffected_probability: null,
    mode: 'autosomal',
    ...fields,
  }) satisfies NiptRecessiveGene;

const PREGNANCY = [
  { sample_id: 'CFDNA1', role: 'mother', affected: false } as FamilyMember,
  { sample_id: 'FATHER1', role: 'father', affected: false } as FamilyMember,
];

// The monogenic NIPT's recessive view lists each gene in which both parents carry a variant, and
// the X-linked genes read by the fetal sex, with which of the variants the fetus inherited.
describe('SmallVariantGroupCards recessive genes of the monogenic NIPT', () => {
  const pair = () =>
    recessiveGene({
      variants: [
        coupleVariant('m1', 'GENEA', 117_500_000, '0/1', '0/0', 'NM_000001.1:c.10G>T'),
        coupleVariant('p1', 'GENEA', 117_550_000, '0/0', '0/1', 'NM_000001.1:c.20C>T'),
      ],
      maternal: [{ variant_id: 'm1', inherited_probability: 0.45, category: 2, note: null }],
      paternal: [{ variant_id: 'p1', inherited_probability: 0.01, category: 8, note: null }],
      maternal_variant_id: 'm1',
      paternal_variant_id: 'p1',
      risk: 0.006,
      carrier_probability: 0.45,
      unaffected_probability: 0.544,
      status: 'carrier_or_unaffected',
    });

  it('names the pair the status rests on among more alleles, by their change in the table view', () => {
    const three = pair();
    three.variants.push(coupleVariant('m2', 'GENEA', 117_600_000, '0/1', '0/0', 'NM_000001.1:c.30A>G'));
    three.maternal.push({ variant_id: 'm2', inherited_probability: 0.1, category: 2, note: null });
    renderGroups([three], { members: PREGNANCY, memberView: 'table' });
    const panel = screen.getByRole('article', { name: 'Recessive gene GENEA' }).querySelector('.variant-group-lines') as HTMLElement;
    expect(
      within(panel).getByText(/^The status rests on maternal .*c\.10G>T.*, paternal .*c\.20C>T.*\.$/),
    ).toBeInTheDocument();
  });

  it('says which of the two variants the fetus inherited, and what each parent carries', () => {
    renderGroups([pair()], { members: PREGNANCY });
    const gene = screen.getByRole('article', { name: 'Recessive gene GENEA' });
    expect(within(gene).getByText('Recessive gene')).toBeInTheDocument();
    expect(within(gene).getByText('Both parents')).toBeInTheDocument();
    expect(within(gene).queryByText('X-linked')).not.toBeInTheDocument();
    expect(within(gene).getByText('Not affected (carrier status undetermined)')).toBeInTheDocument();
    const panel = gene.querySelector('.variant-group-lines') as HTMLElement;
    expect(within(panel).queryByText(/Both parents carry/)).not.toBeInTheDocument();
    expect(within(panel).getByText('Not both inherited: one variant surely not, the other not told')).toBeInTheDocument();
    expect(within(panel).getByText('affected 0.6%, carrier 45.0%, unaffected 54.4%')).toBeInTheDocument();
    // The pair the status rests on, as the report and the signed record name it.
    expect(within(panel).getByText('The status rests on maternal variant 1, paternal variant 2.')).toBeInTheDocument();
    const rows = Array.from(panel.querySelectorAll('.variant-compound-het-summary-row')).map((row) => row.textContent);
    expect(rows).toEqual([
      'Mother (plasma)carries variant 1 (category 2), inherited 45.0%',
      'Fathercarries variant 2 (category 8), inherited 1.0%',
    ]);
    const cards = Array.from(gene.querySelectorAll('article.small-variant-card')) as HTMLElement[];
    expect(cards).toHaveLength(2);
    for (const card of cards) {
      expect(card.querySelector('.variant-card-headline .variant-group-person')).toBeNull();
    }
  });

  it('reads a son\'s X-linked gene off his mother\'s variant alone', () => {
    renderGroups(
      [
        recessiveGene({
          gene: 'DMD',
          group_key: 'nipt-recessive-gene:DMD',
          mode: 'x_linked_son',
          variants: [coupleVariant('x1', 'DMD', 31_000_000, '0/1', '0/0', 'NM_004006.3:c.10G>T')],
          maternal: [{ variant_id: 'x1', inherited_probability: 0.95, category: 4, note: null }],
          maternal_variant_id: 'x1',
          risk: 0.95,
          carrier_probability: 0,
          unaffected_probability: 0.05,
          status: 'affected',
        }),
      ],
      { members: PREGNANCY },
    );
    const gene = screen.getByRole('article', { name: 'Recessive gene DMD' });
    expect(within(gene).getByText('X-linked')).toBeInTheDocument();
    expect(within(gene).queryByText('Both parents')).not.toBeInTheDocument();
    expect(within(gene).getByText("Inherited his mother's variant: affected")).toBeInTheDocument();
    expect(within(gene).getByText('affected 95.0%, unaffected 5.0%')).toBeInTheDocument();
    expect(within(gene).getByText("a son does not inherit his father's X")).toBeInTheDocument();
  });

  it('tells nothing of an X-linked gene of a fetus whose sex is not known', () => {
    renderGroups(
      [
        recessiveGene({
          gene: 'DMD',
          group_key: 'nipt-recessive-gene:DMD',
          mode: 'x_linked_sex_unknown',
          variants: [coupleVariant('x1', 'DMD', 31_000_000, '0/1', '0/0', 'NM_004006.3:c.10G>T')],
          maternal: [{ variant_id: 'x1', inherited_probability: null, category: null, note: 'fetal sex not known' }],
        }),
      ],
      { members: PREGNANCY },
    );
    const gene = screen.getByRole('article', { name: 'Recessive gene DMD' });
    expect(within(gene).getByText('Undetermined')).toBeInTheDocument();
    // Said once, in the gene's basis: no probability and no pair.
    expect(within(gene).getAllByText(/fetal sex is not known/)).toHaveLength(1);
    expect(within(gene).getByText('Not told whether the fetus is affected')).toBeInTheDocument();
    expect(within(gene).queryByText(/The status rests on/)).not.toBeInTheDocument();
    expect(within(gene).getByText(/carries variant 1, inherited not told/)).toBeInTheDocument();
    expect(within(gene).getByText('carries no variant in DMD')).toBeInTheDocument();
  });
});
