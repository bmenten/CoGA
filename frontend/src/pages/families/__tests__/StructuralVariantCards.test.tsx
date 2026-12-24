import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type React from 'react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import StructuralVariantCards from '../StructuralVariantCards';
import type { SmallVariantReview } from '../smallVariantTypes';
import { ACMG_CLASSIFICATION_LABELS } from '../smallVariantTags';
import type { StructuralVariant } from '../structuralVariantSearch';
import api from '../../../lib/api';
import type { KnownCnvRegionOut, VariantPriorityOut } from '../../../lib/apiSchema.generated';
import { formatDate } from '../../../lib/format';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { svParentCall, svParentDepth, svParentOf } from '../../../test/svParents';
import { BUILT_IN_REVIEW_TAGS } from '../../../test/tagDefinitions';
import { genotype, review, structuralVariant, svGeneLocation, svGeneOverlap } from '../../../test/variants';
import reviewClassCases from './fixtures/review-class-cases.json';

vi.mock('../../../lib/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

type ApiConfig = { params?: { symbol?: string[] } };
type DiseaseLinks = { monarch?: unknown[]; inheritance?: unknown[]; dosage?: unknown };

// GET /genes/disease-links answers one entry per gene asked, with empty lists for a gene
// without a link, as the server does.
const mockDiseaseLinks = (links: Record<string, DiseaseLinks> = {}) => {
  (api.get as unknown as ReturnType<typeof vi.fn>).mockImplementation((url: string, config?: ApiConfig) =>
    url === '/genes/disease-links'
      ? Promise.resolve({
          data: (config?.params?.symbol ?? []).map((symbol) => ({
            symbol,
            monarch: links[symbol]?.monarch ?? [],
            omim: [],
            inheritance: links[symbol]?.inheritance ?? [],
            dosage: links[symbol]?.dosage ?? null,
            acmg_secondary_finding: { status: 'not_listed' },
          })),
        })
      : Promise.resolve({ data: {} }),
  );
};

const variant = structuralVariant({
  id: '2-160120294-160120688-DEL---',
  chr: '2',
  start: 160120294,
  end: 160120688,
  length: 394,
  type: 'DEL',
  source: 'sniffles',
  gene: 'ITGB6',
  gene_symbols: ['ITGB6'],
  genotypes: [],
});

const PROBAND = { sample_id: 'PROBAND', role: 'proband', sex: 'female', affected: true } as never;

// A ranked SV's priority, its phenotype match read from the gene a test names.
const PRIORITY: VariantPriorityOut = {
  combined_score: 0.5,
  variant_score: 0.4,
  pathogenicity_score: 0.5,
  frequency_score: 1,
  segregation_weight: 1,
  phenotype_score: 0.8,
  segregation_modes: [],
  incomplete_penetrance_gene: false,
  clinvar_low_penetrance: false,
  phenotype_gene: null,
  phenotype_matches: [],
  rank: 1,
};

const renderWithProviders = (ui: React.ReactElement, initialEntries?: string[]) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter initialEntries={initialEntries}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );

const renderCards = (
  props: Partial<React.ComponentProps<typeof StructuralVariantCards>> = {},
  initialEntries?: string[],
) =>
  renderWithProviders(
    <StructuralVariantCards
      familyId="F1"
      projectId="P1"
      linkSearch=""
      listedAnalysis={null}
      members={[]}
      variants={[variant]}
      tags={[]}
      {...props}
    />,
    initialEntries,
  );

const theCard = (container: HTMLElement) => container.querySelector('article') as HTMLElement;

// A section of the card's "More annotations & detail", which it opens, by its title.
const detailSection = async (card: HTMLElement, title: string) => {
  await userEvent.click(within(card).getByText('More annotations & detail'));
  return within(card).getByText(title, { selector: '.variant-card-section-title' }).closest(
    '.variant-card-section',
  ) as HTMLElement;
};

beforeEach(() => {
  vi.resetAllMocks();
  mockDiseaseLinks();
});

describe('StructuralVariantCards frequencies', () => {
  it('links its heading to the gnomAD SV browser over the call span', () => {
    renderCards({ speciesName: 'Homo sapiens', assemblyName: 'GRCh38' });
    const heading = screen.getByRole('link', { name: 'Frequencies' });
    // A region view, not a variant page: gnomAD has no id matching a caller's SV.
    expect(heading).toHaveAttribute(
      'href',
      'https://gnomad.broadinstitute.org/region/2-160120294-160120688?dataset=gnomad_sv_r4',
    );
    expect(heading).toHaveAttribute('target', '_blank');
    expect(heading).toHaveAttribute('rel', 'noreferrer');
  });

  it('keeps its heading plain text when the assembly has no gnomAD to point at', () => {
    renderCards({ speciesName: 'Homo sapiens', assemblyName: 'T2T-CHM13v2.0' });
    expect(screen.queryByRole('link', { name: 'Frequencies' })).not.toBeInTheDocument();
    // The column itself is still there.
    expect(screen.getByText('Frequencies')).toBeInTheDocument();
  });

  it('keeps its heading plain text when no assembly is known at all', () => {
    renderCards();
    expect(screen.queryByRole('link', { name: 'Frequencies' })).not.toBeInTheDocument();
    expect(screen.getByText('Frequencies')).toBeInTheDocument();
  });

  it('sums up the control and population frequencies; each population’s and the control support are in the detail', async () => {
    const { container } = renderCards({
      variants: [
        {
          ...variant,
          annotation_extra: {
            control_af: 0.002,
            population_af: 0.01,
            control_support: '3/120',
            population_frequencies: { Allele_Freq_ALL: 0.01, Allele_Freq_EUR: 0.02 },
            genotype_counts: { hom_ref: 118, het: 2 },
            query_id: 'Q17',
          },
        },
      ],
    });
    const card = theCard(container);
    const frequencies = within(card).getByText('Frequencies').closest('section') as HTMLElement;
    expect(Array.from(frequencies.querySelectorAll('dt')).map((dt) => dt.textContent)).toEqual([
      'Control',
      'Population',
    ]);
    // The control support, often a long line, is read in the detail.
    expect(frequencies).not.toHaveTextContent('3/120');

    const other = await detailSection(card, 'Other annotations');
    const rows = Array.from(other.querySelectorAll('.variant-card-detail-row')).map((row) => row.textContent);
    expect(rows).toEqual([
      'Allele Freq ALL0.0100',
      'Allele Freq EUR0.0200',
      'control support3/120',
      'genotype countshom ref 118 · het 2',
      'query idQ17',
    ]);
  });
});

describe('StructuralVariantCards in CoGA', () => {
  it('says how many other families in CoGA carry the SV, under its frequencies', () => {
    renderCards({ variants: [{ ...variant, sv_recurrence: { other_families: 1, other_samples: 2 } }] });
    const line = screen.getByText('In CoGA').closest('div');
    expect(line).toHaveTextContent('1 family · 2 samples');
    expect(line?.closest('section')).toHaveTextContent('Frequencies');
  });
});

describe('StructuralVariantCards Needlr annotation', () => {
  it('shows only what the annotation holds, in the detail, the HPO terms carrying the SV page back', async () => {
    const { container } = renderCards(
      {
        variants: [
          {
            ...variant,
            gene_pli: 0.98,
            annotation_extra: { gencc_moi: 'AR', omim_phenotype: 'Amelogenesis imperfecta', hpo_terms: 'HP:0001250;HP:0000707' },
          },
        ],
      },
      ['/families/F1/structural-variants?project_id=P1&type=DEL'],
    );
    const card = theCard(container);
    // Not a column of the card: its long lines are read in the detail.
    expect(Array.from(card.querySelectorAll('.variant-card-col-title')).map((title) => title.textContent)).toEqual([
      'Frequencies',
    ]);
    const column = await detailSection(card, 'Needlr annotation');
    // Headed by the genes the caller lists, which its facts are about.
    expect(Array.from(column.querySelectorAll('dt')).map((dt) => dt.textContent)).toEqual([
      'Genes',
      'pLI',
      'MOI',
      'OMIM',
      'HPO',
    ]);
    expect(column).toHaveTextContent('GenesITGB6');
    const link = within(column).getByRole('link', { name: /HP:0001250/ });
    const params = new URLSearchParams((link.getAttribute('href') ?? '').split('?')[1]);
    expect(params.getAll('term')).toEqual(['HP:0001250', 'HP:0000707']);
    expect(params.get('family_id')).toBe('F1');
    expect(params.get('from')).toBe('/families/F1/structural-variants?project_id=P1&type=DEL');
  });

  it('says so when the annotation holds none', async () => {
    const { container } = renderCards({ variants: [{ ...variant, gene_symbols: [] }] });
    const column = await detailSection(theCard(container), 'Needlr annotation');
    expect(column).toHaveTextContent('No Needlr annotation imported.');
  });
});

describe('StructuralVariantCards per caller', () => {
  it('shows one card per caller when two callers share an SV id', () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    renderCards({
      variants: [
        { ...variant, source: 'sniffles' },
        { ...variant, source: 'spectre' },
      ],
    });
    expect(screen.getAllByRole('article')).toHaveLength(2);
    expect(errors.mock.calls.flat().join(' ')).not.toMatch(/same key/);
    errors.mockRestore();
  });
});

// An SV card is built as a small variant's is: the caret and the gene with what the variant is
// in its heading, the gene's diseases and its inheritance and dosage under it, the variant column
// (unheaded) then genotypes and frequencies, the links in one order. An SV over
// several genes is headed by the first of the genes it overlaps as the backend ranks them, not by
// the first its annotation lists.
describe('StructuralVariantCards anatomy', () => {
  const HI3 = {
    source: 'clingen' as const,
    haploinsufficiency_score: 3,
    haploinsufficiency: 'Sufficient Evidence for Haploinsufficiency',
    triplosensitivity_score: null,
    triplosensitivity: null,
    gene_url: 'https://search.clinicalgenome.org/kb/genes/HGNC:1',
    report_url: 'https://search.clinicalgenome.org/kb/gene-dosage/HGNC:1',
  };
  const AR = { mode: 'AR' as const, label: 'Autosomal recessive', evidence: ['GenCC Definitive'] };
  // Its annotation names RBMS1 first (its own gene, which the CNV classification reads); the
  // backend ranks ITGB6 first of the genes it overlaps.
  const twoGenes: StructuralVariant = {
    ...variant,
    gene: 'RBMS1',
    gene_symbols: ['RBMS1', 'ITGB6'],
    gene_location: svGeneLocation('exonic', [
      svGeneOverlap('ITGB6', {
        exon_count: 16,
        exons: [4, 5],
        dosage: HI3,
        ranked_dosage_score: 3,
        inheritance: [AR],
        diseases: ['Amelogenesis imperfecta'],
        disease: 'any',
        pli: 0.95,
      }),
      svGeneOverlap('RBMS1', { exon_count: 13, exons: [1], pli: 0.2 }),
    ]),
    genotypes: [genotype({ sample: 'PROBAND', gt: '0/1', qual: 40, read_support: 12, filter: 'PASS' })],
    annotation_extra: { cytoband: '2q24.2', inheritance: 'de_novo', region_flags: ['Segdup'] },
  };

  it('reads as a small-variant card does', async () => {
    mockDiseaseLinks({
      ITGB6: {
        monarch: [
          {
            mondo_id: 'MONDO:1',
            disease_label: 'Amelogenesis imperfecta',
            causal: true,
            sources: ['omim'],
            monarch_url: 'https://monarchinitiative.org/MONDO:1',
          },
        ],
        inheritance: [{ mode: 'AR', label: 'Autosomal recessive', evidence: ['GenCC Definitive'] }],
        dosage: {
          source: 'clingen',
          haploinsufficiency_score: 3,
          haploinsufficiency: 'Sufficient Evidence for Haploinsufficiency',
          triplosensitivity_score: null,
          triplosensitivity: null,
          gene_url: 'https://search.clinicalgenome.org/kb/genes/HGNC:1',
          report_url: 'https://search.clinicalgenome.org/kb/gene-dosage/HGNC:1',
        },
      },
    });
    const { container } = renderCards({ members: [PROBAND], variants: [twoGenes] });
    const card = theCard(container);
    expect(card).toHaveClass('variant-card', 'finding-card');

    const heading = card.querySelector('.variant-card-headline') as HTMLElement;
    expect(within(heading).getByRole('button', { name: 'Collapse the card of ITGB6, RBMS1' })).toBeInTheDocument();
    // Both genes, in the ranking's order, each to its gene page; their exons in the gene overlap.
    expect(within(heading).getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
      '/genes?gene=ITGB6&family_id=F1&project_id=P1',
      '/genes?gene=RBMS1&family_id=F1&project_id=P1',
    ]);
    expect(heading).toHaveTextContent('ITGB6·RBMS1ExonicDEL394 bpde novo');
    expect(within(heading).getByText('Exonic')).toHaveClass('variant-card-chip--critical');

    // The first gene's diseases, inheritance and ClinGen dosage, from the page's one lookup, which
    // asks for each card's first gene only.
    expect(await within(card).findByRole('link', { name: 'Amelogenesis imperfecta' })).toBeInTheDocument();
    const curation = card.querySelector('.variant-card-gene-curation') as HTMLElement;
    expect(within(curation).getByText('Autosomal recessive')).toBeInTheDocument();
    expect(within(curation).getByRole('link', { name: 'HI 3 · sufficient' })).toBeInTheDocument();
    const lookups = (api.get as unknown as ReturnType<typeof vi.fn>).mock.calls.filter(
      ([url]) => url === '/genes/disease-links',
    );
    expect(lookups.map(([, config]) => (config as ApiConfig).params?.symbol)).toEqual([['ITGB6']]);

    const columns = Array.from(card.querySelectorAll('.variant-card-col')) as HTMLElement[];
    expect(columns[0]).toHaveAttribute('aria-label', 'Variant');
    expect(columns[0]).toHaveTextContent('Segdup');
    expect(columns[0]).toHaveTextContent('Locuschr2:160120294-160120688(2q24.2)');
    expect(columns[0]).toHaveTextContent('Callersniffles');
    // The gene the report and the ACMG (CNV) classification name it by is in its heading.
    expect(columns[0]).not.toHaveTextContent('Reported as');
    expect(Array.from(card.querySelectorAll('.variant-card-col-title')).map((title) => title.textContent)).toEqual([
      'Genotypes',
      'Frequencies',
    ]);
    const line = card.querySelector('.variant-card-gtline') as HTMLElement;
    expect(line).toHaveClass('variant-card-gtline--warn', 'is-proband');
    expect(line).toHaveTextContent('♀PROBANDprobandHet4012PASS');

    const nav = card.querySelector('.variant-card-footer .variant-card-nav') as HTMLElement;
    expect(within(nav).getAllByRole('link').map((link) => link.textContent)).toEqual([
      'IGV',
      'Chromosome view',
      'OMIM',
      'DECIPHER',
    ]);
    expect(within(nav).getByRole('link', { name: 'OMIM' })).toHaveAttribute(
      'href',
      'https://www.omim.org/search?search=ITGB6',
    );
    expect(within(nav).getByRole('link', { name: 'DECIPHER' })).toHaveAttribute(
      'href',
      'https://www.deciphergenomics.org/gene/ITGB6/overview/protein-genomic-info',
    );
  });

  it('sums up the genes of an SV over several, and lists them all, ranked, in a dialog', async () => {
    const { container } = renderCards({
      variants: [{ ...twoGenes, priority: { ...PRIORITY, phenotype_gene: 'RBMS1' } }],
    });
    const card = theCard(container);
    const summary = card.querySelector('.variant-card-gene-summary') as HTMLElement;
    // A loss: the genes ClinGen scores 3 for haploinsufficiency are named.
    expect(summary).toHaveTextContent('ClinGen HI 3ITGB6With a disease1pLI ≥ 0.91Ranked gene list');

    await userEvent.click(within(summary).getByRole('button', { name: 'Ranked gene list' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('heading', { name: '2 genes' })).toBeInTheDocument();
    expect(dialog).toHaveTextContent('those whose exons it overlaps before those it lies in an intron of');
    const rows = within(dialog).getAllByRole('row').slice(1);
    // Each gene's cells: rank, gene, its overlap and transcript, ClinGen, pLI, inheritance, diseases.
    const cells = (row: HTMLElement) => within(row).getAllByRole('cell').map((cell) => cell.textContent);
    expect(cells(rows[0])).toEqual([
      '1',
      'ITGB6',
      'exons 4–5 of 16TX_ITGB6 (MANE Select)',
      'ClinGenHI 3 · sufficient',
      '0.95',
      'Autosomal recessive',
      'Amelogenesis imperfecta',
    ]);
    expect(cells(rows[1])).toEqual(['2', 'RBMS1Best phenotype match', 'exon 1 of 13TX_RBMS1 (MANE Select)', '—', '0.20', '—', '—']);
    // ClinGen's chip opens its dosage curation, as on the card.
    expect(within(rows[0]).getByRole('link', { name: 'HI 3 · sufficient' })).toHaveAttribute(
      'href',
      'https://search.clinicalgenome.org/kb/gene-dosage/HGNC:1',
    );
    expect(within(rows[1]).getByRole('link', { name: 'RBMS1' })).toHaveAttribute(
      'href',
      '/genes?gene=RBMS1&family_id=F1&project_id=P1',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('names, for an SV that adds a copy, the genes it spans whole with TS 3 and those it breaks with HI 3', () => {
    const TS3 = { ...HI3, haploinsufficiency_score: null, triplosensitivity_score: 3 };
    const gain: StructuralVariant = {
      ...twoGenes,
      type: 'DUP',
      copy_change: 'gain',
      gene_location: svGeneLocation('exonic', [
        svGeneOverlap('RBMS1', {
          dosage: TS3,
          whole_transcript: true,
          ranked_dosage: 'triplosensitivity',
          ranked_dosage_score: 3,
          exons: [1],
        }),
        svGeneOverlap('ITGB6', { dosage: HI3, ranked_dosage: 'haploinsufficiency', ranked_dosage_score: 3, exons: [1] }),
        // TS 3, but only partly in the gain: read by its haploinsufficiency, of which it has none.
        svGeneOverlap('SMAD4', { dosage: TS3, ranked_dosage: 'haploinsufficiency', ranked_dosage_score: null, exons: [1] }),
      ]),
    };
    const { container } = renderCards({ variants: [gain] });
    expect(theCard(container).querySelector('.variant-card-gene-summary')).toHaveTextContent(
      'ClinGen TS 3, whole genesRBMS1ClinGen HI 3, at a breakpointITGB6With a disease0',
    );
  });

  it('sums up no genes for an SV in one gene', () => {
    const { container } = renderCards();
    expect(theCard(container).querySelector('.variant-card-gene-summary')).toBeNull();
    expect(theCard(container).querySelector('.variant-card-headline')).not.toHaveTextContent('genes');
    // Headed by the caller's gene, it says nothing more of it.
    expect(within(theCard(container)).queryByText('Reported as')).not.toBeInTheDocument();
  });

  it('lists the first gene’s every disease link, the Needlr annotation and the other annotations in its detail', async () => {
    const { container } = renderCards({ variants: [twoGenes] });
    const card = theCard(container);
    const needlr = await detailSection(card, 'Needlr annotation');
    const titles = Array.from(card.querySelectorAll('.variant-card-section-title')).map((title) => title.textContent);
    expect(titles).toEqual(['Gene–disease associations', 'Needlr annotation', 'Other annotations']);
    // The Needlr annotation names the genes its caller lists, which its facts are about: RBMS1
    // first, though the card is headed by ITGB6.
    expect(needlr).toHaveTextContent('GenesRBMS1, ITGB6');
  });

  it('heads an SV in no gene by its region, without gene lines or gene links', async () => {
    const { container } = renderCards({
      variants: [{ ...variant, gene: 'NEIGHBOUR', gene_symbols: ['NEIGHBOUR'], gene_location: svGeneLocation('intergenic') }],
    });
    const card = theCard(container);
    const heading = card.querySelector('.variant-card-headline') as HTMLElement;
    expect(heading).toHaveTextContent('chr2:160120294-160120688IntergenicDEL394 bp');
    expect(within(heading).queryByRole('link')).toBeNull();
    expect(card.querySelector('.variant-card-diseases')).toBeNull();
    // The caller's gene, which the report names it by, is the one gene the card names.
    expect(within(card).getByText('Reported as').nextElementSibling).toHaveTextContent('NEIGHBOUR (caller’s gene)');
    const nav = card.querySelector('.variant-card-nav') as HTMLElement;
    expect(within(nav).getAllByRole('link').map((link) => link.textContent)).toEqual(['IGV', 'Chromosome view']);
    expect(api.get).not.toHaveBeenCalled();
    const titles = async () => {
      await userEvent.click(within(card).getByText('More annotations & detail'));
      return Array.from(card.querySelectorAll('.variant-card-section-title')).map((title) => title.textContent);
    };
    expect(await titles()).toEqual(['Needlr annotation', 'Other annotations']);
  });

  // The owner's decision of 16 December 2026: an SV over more than two genes is named by its
  // region, as ISCN writes it, with how many genes; its genes are not listed and their exons not
  // counted, and only the summary of what they are stands under its heading.
  const manyGenes: StructuralVariant = {
    ...twoGenes,
    source: 'qdnaseq',
    iscn: 'seq[GRCh38] 2q24.2(160120294_160120688)x1',
    gene_location: svGeneLocation('exonic', [
      svGeneOverlap('ITGB6', { exon_count: 16, exons: [4, 5], dosage: HI3, ranked_dosage_score: 3 }),
      svGeneOverlap('RBMS1', { exon_count: 13, whole_transcript: true, exons: [1, 2] }),
      svGeneOverlap('SMAD4', { exon_count: 12, introns: [3] }),
    ]),
    genotypes: [genotype({ sample: 'EMB1', gt: './1', log2_ratio: -1.02 })],
  };

  it('heads an SV over more than two genes by its ISCN code and log2 ratio, and counts its genes', () => {
    const { container } = renderCards({ variants: [manyGenes] });
    const card = theCard(container);
    const heading = card.querySelector('.variant-card-headline') as HTMLElement;
    expect(heading).toHaveTextContent('seq[GRCh38]2q24.2(160120294_160120688)x1log2 −1.023 genesDEL394 bpde novo');
    expect(within(heading).getByText('seq[GRCh38]')).toHaveClass('sv-iscn-prefix');
    expect(within(heading).getByText('3 genes')).toHaveClass('variant-card-chip--critical');
    expect(within(heading).getByText('log2 −1.02')).toHaveAttribute('title', 'EMB1: log2 ratio −1.02');
    expect(within(heading).queryByRole('link')).toBeNull();
    expect(
      within(heading).getByRole('button', { name: 'Collapse the card of seq[GRCh38] 2q24.2(160120294_160120688)x1' }),
    ).toBeInTheDocument();
    // Under it the summary of its genes only: no gene's diseases, and none looked up.
    expect(card.querySelector('.variant-card-gene-summary')).toHaveTextContent('ClinGen HI 3ITGB6');
    expect(card.querySelector('.variant-card-gene-curation')).toBeNull();
    expect(api.get).not.toHaveBeenCalled();
    // Its genes are not listed, and the ISCN code holds its bands.
    const columns = Array.from(card.querySelectorAll('.variant-card-col')) as HTMLElement[];
    expect(columns[0]).not.toHaveTextContent('Gene overlap');
    expect(columns[0]).not.toHaveTextContent('ISCN');
    expect(columns[0]).toHaveTextContent('Locuschr2:160120294-160120688Caller');
  });

  it('names the ISCN code and its log2 ratio in its variant column where its heading names its gene', () => {
    const oneGene: StructuralVariant = {
      ...manyGenes,
      gene_location: svGeneLocation('exonic', [svGeneOverlap('ITGB6', { exon_count: 16, exons: [4, 5] })]),
    };
    const { container } = renderCards({ variants: [oneGene] });
    const card = theCard(container);
    const heading = card.querySelector('.variant-card-headline') as HTMLElement;
    expect(heading).toHaveTextContent('ITGB6Exonic · 2 of 16 exonsDEL394 bpde novo');
    expect(heading).not.toHaveTextContent('seq[GRCh38]');
    const columns = Array.from(card.querySelectorAll('.variant-card-col')) as HTMLElement[];
    expect(columns[0]).toHaveTextContent(
      'ISCNseq[GRCh38]2q24.2(160120294_160120688)x1log2 −1.02Locuschr2:160120294-160120688Gene overlapITGB6 exons 4–5 of 16',
    );
  });

  it('shows the log2 ratio beside the locus where the SV has no ISCN code', () => {
    const { container } = renderCards({
      variants: [{ ...manyGenes, iscn: null, gene_location: svGeneLocation('intronic', [svGeneOverlap('ITGB6', { exon_count: 16, introns: [4] })]) }],
    });
    const columns = Array.from(theCard(container).querySelectorAll('.variant-card-col')) as HTMLElement[];
    expect(columns[0]).toHaveTextContent('Locuschr2:160120294-160120688(2q24.2)log2 −1.02');
  });

  // A deletion or duplication over a known microdeletion or microduplication region names it,
  // with how much of it the SV covers: the whole region, or a part.
  const knownRegion = (label: string, covered: number, fields: Partial<KnownCnvRegionOut> = {}): KnownCnvRegionOut => ({
    id: `kb-${label}`,
    label,
    chr: '2',
    start: 160_000_001,
    end: 160_500_000,
    cytoband: '2q24.2',
    recurrent: false,
    hi_score: 3,
    ts_score: null,
    covered,
    ...fields,
  });

  it('names the variant on the other copy of its gene under the heading, linked to its list', () => {
    const { container } = renderCards({
      listedAnalysis: 'long_read_wgs',
      variants: [
        {
          ...variant,
          second_hit_genes: [
            {
              gene: 'ITGB6',
              small_variants: [
                {
                  variant_id: '2-160120400-C-T', chr: '2', start: 160120400, end: 160120400, hgvsc: 'NM_1.2:c.5C>T',
                  hgvsp: null, phase: 'unknown', phase_evidence: null,
                },
              ],
              structural_variants: [],
            },
          ],
        },
      ],
    });
    const line = within(theCard(container)).getByText('Second hit in ITGB6').parentElement as HTMLElement;
    expect(line).toHaveTextContent('Second hit in ITGB6c.5C>T Not resolved by reads or segregation');
    expect(within(line).getByRole('link')).toHaveAttribute(
      'href',
      '/families/F1/small-variants?locus=2%3A160120400-160120400&analysis=long_read_wgs&project_id=P1',
    );
  });

  it('names the known CNV regions its loss matches, each with how much of it the SV covers', () => {
    const regions = [
      knownRegion('REGION_WHOLE', 1, { recurrent: true, hi_score: null }),
      knownRegion('REGION_PART', 0.35),
      knownRegion('REGION_SLIVER', 0.004),
      knownRegion('REGION_FOURTH', 0.002),
    ];
    const { container } = renderCards({ variants: [{ ...variant, copy_change: 'loss', known_cnv_regions: regions }] });
    const line = within(theCard(container)).getByText('Known CNV regions').parentElement as HTMLElement;
    expect(line).toHaveTextContent(
      'Known CNV regionsREGION_WHOLE whole region · REGION_PART 35 % of the region · REGION_SLIVER < 1 % of the region+1 more',
    );
    const whole = within(line).getByRole('link', { name: 'REGION_WHOLE' });
    expect(whole).toHaveAttribute('href', '/cnv-details/kb-REGION_WHOLE');
    expect(whole).toHaveAttribute('title', 'ClinGen recurrent CNV region · chr2:160000001-160500000 (500.0 kb)');
    expect(within(line).getByRole('link', { name: 'REGION_PART' })).toHaveAttribute(
      'title',
      'ClinGen dosage-curated region · HI 3 · chr2:160000001-160500000 (500.0 kb)',
    );
    expect(within(line).getByText('whole region')).toHaveClass('variant-card-chip--critical');
    expect(within(line).getByText('35 % of the region')).toHaveClass('variant-card-chip--strong');
    expect(within(line).getByText('+1 more')).toHaveAttribute('title', 'REGION_FOURTH: < 1 % of the region');
  });

  it('names a region the knowledgebase holds twice once, at the larger share, its tooltip listing each', () => {
    const regions = [
      knownRegion('REGION_TWICE', 1, { recurrent: true, hi_score: null }),
      knownRegion('REGION_TWICE', 0.98, { id: 'kb-REGION_TWICE-curated', end: 160_510_000 }),
    ];
    const { container } = renderCards({ variants: [{ ...variant, copy_change: 'loss', known_cnv_regions: regions }] });
    const line = within(theCard(container)).getByText('Known CNV region').parentElement as HTMLElement;
    expect(line).toHaveTextContent('Known CNV regionREGION_TWICE whole region');
    expect(within(line).getByRole('link', { name: 'REGION_TWICE' })).toHaveAttribute(
      'title',
      'ClinGen recurrent CNV region · chr2:160000001-160500000 (500.0 kb)\n' +
        'ClinGen dosage-curated region · HI 3 · chr2:160000001-160510000 (510.0 kb)',
    );
  });

  it('says that the search kept it as a known CNV although it is common', () => {
    const loss = { ...variant, copy_change: 'loss' as const, known_cnv_regions: [knownRegion('REGION_WHOLE', 1)] };
    const kept = renderCards({ variants: [{ ...loss, kept_as_known_cnv: true }] });
    expect(within(theCard(kept.container)).getByText('Kept although common')).toHaveAttribute(
      'title',
      expect.stringContaining('covers at least half of a known CNV region'),
    );
    kept.unmount();
    const rare = renderCards({ variants: [loss] });
    expect(within(theCard(rare.container)).queryByText('Kept although common')).toBeNull();
  });

  it('says nothing of known regions where it matches none, and says so where none could be matched', () => {
    const none = renderCards({ variants: [{ ...variant, copy_change: 'loss', known_cnv_regions: [] }] });
    expect(within(theCard(none.container)).queryByText(/Known CNV region/)).toBeNull();
    none.unmount();
    // No knowledgebase for the assembly: not "none known".
    const unknown = renderCards({ variants: [{ ...variant, copy_change: 'loss', known_cnv_regions: null }] });
    expect(within(theCard(unknown.container)).getByText('Known CNV regions').nextElementSibling).toHaveTextContent(
      'No clinical CNV knowledgebase for this assembly',
    );
    unknown.unmount();
    // An SV that changes no copy is matched to no region.
    const inversion = renderCards({ variants: [{ ...variant, type: 'INV', copy_change: null, known_cnv_regions: null }] });
    expect(within(theCard(inversion.container)).queryByText(/Known CNV region/)).toBeNull();
  });

  it('shows its score alone, its breakdown on hover and in its detail', async () => {
    const { container } = renderCards({ variants: [{ ...variant, priority: PRIORITY }] });
    const card = theCard(container);
    const badge = within(card).getByText('0.50', { selector: '.variant-priority-score' });
    expect(badge.parentElement).toHaveTextContent('Priority0.50');
    expect(card.querySelector('.variant-card-priority')).toBeNull();

    await userEvent.hover(badge);
    expect(await screen.findByRole('tooltip')).toHaveTextContent('#1');
    await userEvent.unhover(badge);
    await waitFor(() => expect(screen.queryByRole('tooltip')).not.toBeInTheDocument());

    const section = await detailSection(card, 'Prioritisation');
    expect(section).toHaveTextContent('#1');
  });
});

// An analyst going through the list folds each card when done with it from the caret before its
// heading, as on the small-variant page; the fold touches no review.
describe('StructuralVariantCards fold', () => {
  it('folds a card to its heading, locus and caller, and opens it again', async () => {
    const onToggleReviewTag = vi.fn(async () => undefined);
    const { container } = renderCards({
      variants: [
        { ...variant, source: 'sniffles' },
        { ...variant, source: 'spectre' },
      ],
      onToggleReviewTag,
    });
    const [first, second] = Array.from(container.querySelectorAll('article')) as HTMLElement[];
    await userEvent.click(within(first).getByRole('button', { name: 'Collapse the card of ITGB6' }));
    expect(first).toHaveClass('variant-card--collapsed');
    expect(first.querySelector('.variant-card-cols')).toBeNull();
    expect(first.querySelector('.variant-card-footer')).toBeNull();
    // The locus and the caller tell it from the other caller's card of the same SV.
    expect(within(first).getByText('chr2:160120294-160120688 · sniffles')).toBeInTheDocument();
    expect(second.querySelector('.variant-card-cols')).not.toBeNull();

    await userEvent.click(within(first).getByRole('button', { name: 'Expand the card of ITGB6' }));
    expect(first.querySelector('.variant-card-cols')).not.toBeNull();
    expect(onToggleReviewTag).not.toHaveBeenCalled();
  });

  it('folds an excluded card to its heading and bar, and unfolds it on request', async () => {
    const onToggleReviewTag = vi.fn(async () => undefined);
    const excluded = { ...variant, review: review({ variant_id: variant.id, tags: ['excluded'] }) };
    const { container } = renderCards({ variants: [excluded], onToggleReviewTag });
    const card = theCard(container);
    expect(card).toHaveClass('variant-card--excluded');
    expect(within(card).getByRole('link', { name: 'ITGB6' })).toBeInTheDocument();
    expect(card.querySelector('.variant-card-cols')).toBeNull();

    await userEvent.click(within(card).getByRole('button', { name: /show the excluded card of ITGB6/i }));
    expect(card.querySelector('.variant-card-cols')).not.toBeNull();
    expect(within(card).getByRole('button', { name: 'Exclude' })).toHaveAttribute('aria-pressed', 'true');

    await userEvent.click(within(card).getByRole('button', { name: /undo the exclusion of ITGB6/i }));
    expect(onToggleReviewTag).toHaveBeenCalledWith(excluded, 'excluded');
  });
});

// The owner's decision of 2026-11-10: an SV card shows its review's class by the one rule of the
// family page (reviewClassChips), as a small-variant card does: once, in its heading, and in its
// tag row only as its own class tag. Text "VUS" beside the tag of class 4 shows *VUS - class 3*
// alone, not *Likely pathogenic - class 4* beside it.
describe('StructuralVariantCards review class', () => {
  const renderReview = (fields: Partial<SmallVariantReview>) =>
    renderCards({
      variants: [{ ...variant, review: review({ variant_id: variant.id, ...fields }) }],
      tags: BUILT_IN_REVIEW_TAGS,
      onToggleReviewTag: vi.fn(async () => undefined),
    });

  const classLabels = Object.values(ACMG_CLASSIFICATION_LABELS).map((label) => label.toLowerCase());
  // The classes a card shows: its heading's and its tag row's chips that read as a class, or as
  // the text shown.
  const classesOn = (card: HTMLElement, shown: string) =>
    Array.from(card.querySelectorAll('.variant-card-headtags .variant-card-chip, .variant-card-tag-row .variant-card-chip'))
      .map((chip) => chip.textContent ?? '')
      .filter((text) => classLabels.includes(text.toLowerCase()) || (shown !== '' && text === shown));

  it.each(reviewClassCases.cases)('shows the class the rule gives, in its heading, once: $why', ({ classification, tags, shown }) => {
    const { container } = renderReview({ classification, tags });
    const card = theCard(container);
    // Once in the heading; among the tags only as the class shown's own tag.
    expect([...new Set(classesOn(card, shown))]).toEqual(shown ? [shown] : []);
    const heading = card.querySelector('.variant-card-headtags');
    if (shown) {
      expect(within(heading as HTMLElement).getByText(shown)).toBeInTheDocument();
    } else {
      expect(heading).toBeNull();
    }
  });

  it('keeps a VUS tier and Secondary finding as tags beside the class word', () => {
    const { container } = renderReview({ classification: 'VUS', tags: ['acmg_vus_warm', 'secondary_finding'] });
    const card = theCard(container);
    const tagRow = card.querySelector('.variant-card-tag-row') as HTMLElement;
    expect(within(tagRow).getByText('VUS — warm')).toBeInTheDocument();
    expect(within(tagRow).getByText('Secondary finding')).toBeInTheDocument();
    expect(classesOn(card, 'VUS - class 3')).toEqual(['VUS - class 3']);
  });

  it('puts the tags and the note first under the heading, each with who wrote it and when', () => {
    const { container } = renderReview({
      tags: ['secondary_finding'],
      tag_metadata: { secondary_finding: { updated_by: 'supervisor', updated_at: '2026-11-21T10:00:00Z' } },
      note: 'Breakpoints checked in IGV.',
      note_updated_by: 'analyst',
      note_updated_at: '2026-11-22T11:00:00Z',
    });
    const card = theCard(container);
    const block = card.querySelector('.variant-card-review') as HTMLElement;
    expect(card.querySelector('.variant-card-head')?.nextElementSibling).toBe(block);
    expect(block.querySelector('.variant-card-review-tags')).toHaveTextContent(
      `Secondary findingsupervisor · ${formatDate('2026-11-21T10:00:00Z')}`,
    );
    expect(within(block).getByText('Breakpoints checked in IGV.')).toHaveTextContent(
      `Breakpoints checked in IGV. analyst · ${formatDate('2026-11-22T11:00:00Z')}`,
    );
  });

  it('shows no class tag but the class shown’s own in its tag row', () => {
    const { container } = renderReview({ classification: 'VUS', tags: ['acmg_class_4'] });
    const card = theCard(container);
    expect(card.querySelector('.variant-card-tag-row')).toBeNull();
    expect(classesOn(card, 'VUS - class 3')).toEqual(['VUS - class 3']);
  });
});

describe('StructuralVariantCards gene location', () => {
  const renderOne = (overrides: Partial<StructuralVariant>) => {
    const { container } = renderCards({ variants: [{ ...variant, ...overrides }] });
    const card = theCard(container);
    return {
      heading: card.querySelector('.variant-card-headline') as HTMLElement,
      overlap: (within(card).queryByText('Gene overlap')?.nextElementSibling ?? null) as HTMLElement | null,
    };
  };

  it('shows, for two genes, that it is exonic in its heading, and each gene with its exons and transcript', () => {
    const { heading, overlap } = renderOne({
      gene_location: svGeneLocation('exonic', [
        svGeneOverlap('ITGB6', { transcript_id: 'TXI', exon_count: 16, exons: [4, 5] }),
        svGeneOverlap('RBMS1', { transcript_id: 'TXR', mane_select: false, exon_count: 13, introns: [1] }),
      ]),
    });

    expect(within(heading).getByText('Exonic')).toHaveClass('variant-card-chip--critical');
    expect(overlap).toHaveTextContent('ITGB6 exons 4–5 of 16 · TXI (MANE Select)');
    expect(overlap).toHaveTextContent('RBMS1 intron 1 of 12 · TXR');
  });

  it('shows, for one gene, its exons of all it has, and a gene it spans whole without them', () => {
    const partly = renderOne({
      gene_location: svGeneLocation('exonic', [svGeneOverlap('ITGB6', { transcript_id: 'TXI', exon_count: 16, exons: [4, 5] })]),
    });
    expect(within(partly.heading).getByText('Exonic · 2 of 16 exons')).toHaveClass('variant-card-chip--critical');
    const whole = renderOne({
      gene_location: svGeneLocation('exonic', [
        svGeneOverlap('ITGB6', { transcript_id: 'TXW', exon_count: 3, exons: [1, 2, 3], whole_transcript: true }),
      ]),
    });
    expect(within(whole.heading).getByText('Whole gene')).toHaveClass('variant-card-chip--critical');
    expect(whole.overlap).toHaveTextContent('ITGB6 whole gene · TXW (MANE Select)');
  });

  it('heads an SV by the gene it overlaps', () => {
    const intronic = renderOne({
      gene: 'RBMS1',
      gene_location: svGeneLocation('intronic', [svGeneOverlap('RBMS1', { exon_count: 13, introns: [2] })]),
    });
    expect(within(intronic.heading).getByRole('link', { name: 'RBMS1' })).toBeInTheDocument();
    expect(within(intronic.heading).getByText('Intronic')).toBeInTheDocument();
  });

  it('calls an SV intergenic only where the transcripts say so', () => {
    const intergenic = renderOne({ gene: null, gene_location: svGeneLocation('intergenic') });
    expect(within(intergenic.heading).getByText('chr2:160120294-160120688')).toBeInTheDocument();
    expect(within(intergenic.heading).getByText('Intergenic')).toHaveClass('variant-card-chip--neutral');
    expect(intergenic.overlap).toBeNull();
  });

  it('says nothing about the genes where the assembly holds no transcripts', () => {
    const unknown = renderOne({ gene: null, gene_location: null });
    expect(within(unknown.heading).queryByText(/Intergenic/)).toBeNull();
    expect(within(unknown.heading).getByText('chr2:160120294-160120688')).toBeInTheDocument();
    expect(unknown.overlap).toBeNull();
    // There the card is headed by the gene its annotation names.
    const annotated = renderOne({ gene: 'ANNOTATED', gene_location: null });
    expect(within(annotated.heading).getByRole('link', { name: 'ANNOTATED' })).toBeInTheDocument();
  });
});

// What the parents' own calls show of an SV (VariantOut.sv_parents): a call gives the chip its reason,
// and without one the card says what is not known, so that an empty place never reads as de novo.
describe('StructuralVariantCards parents', () => {
  const NONE = 'No matching call in the parents. This does not show it is de novo.';
  const called = (fields: Partial<StructuralVariant> = {}): StructuralVariant => ({
    ...variant,
    source: 'wisecondorx',
    genotypes: [genotype({ sample: 'PROBAND', gt: './1' })],
    sv_parents: [svParentOf('mother', { call: svParentCall({ start: 100, end: 400 }) }), svParentOf('father')],
    annotation_extra: { inheritance: 'maternal' },
    ...fields,
  });

  it("names the parent's own call on the inheritance", () => {
    renderCards({ members: [PROBAND], variants: [called()] });
    expect(screen.getByText('maternal', { selector: '.variant-card-chip' })).toHaveAttribute(
      'title',
      'The mother has the same SV in her own WisecondorX calls: chr2:100-400 (91 % overlap). No matching call in the father.',
    );
    expect(screen.queryByText('Parents')).not.toBeInTheDocument();
  });

  it('says what a missing call leaves open, with the depth as a number and no chip', () => {
    const { container } = renderCards({
      members: [PROBAND],
      variants: [
        called({
          sv_parents: [
            svParentOf('mother', { depth: svParentDepth(0.02, 58) }),
            svParentOf('father', { depth: svParentDepth(null, 0) }),
          ],
          annotation_extra: {},
        }),
      ],
    });
    expect(
      screen.getByText(`${NONE} Depth in the parents (log2): mother +0.02 (58 bins), father not measured.`),
    ).toBeInTheDocument();
    expect(within(theCard(container)).queryByText(/^De novo$/i)).not.toBeInTheDocument();
  });

  it("says that an embryo's inheritance does not show where its aneuploidy arose", () => {
    const embryo = { sample_id: 'PROBAND', role: 'embryo', sex: 'female', affected: false } as never;
    renderCards({ members: [embryo], variants: [called()] });
    expect(screen.getByText('maternal', { selector: '.variant-card-chip' })).toHaveAttribute(
      'title',
      expect.stringMatching(/not where an aneuploidy of the embryo arose\.$/),
    );
  });

  it("says nothing of the parents of an SV whose parents' own calls are not read", () => {
    renderCards({ members: [PROBAND], variants: [called({ source: 'needlr', sv_parents: [], annotation_extra: {} })] });
    expect(screen.queryByText('Parents')).not.toBeInTheDocument();
  });
});
