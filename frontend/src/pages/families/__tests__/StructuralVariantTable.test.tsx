// The structural-variant results table: the columns shown and their
// server-side sort (only the columns the server sorts by, none while ranked), how each value is written, the review cell's quick tags and chips, the genotypes,
// and the IGV / chromosome-view links, including the BND partner's.
import { familyMember } from '../../../test/familyMember';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import StructuralVariantTable, { formatStructuralLength } from '../StructuralVariantTable';
import { FamilyReadOnlyContext } from '../../../lib/familyAccess';
import type { StructuralVariant } from '../structuralVariantSearch';
import type { SmallVariantReview, SmallVariantTagDefinition } from '../smallVariantTypes';
import { ACMG_CLASSIFICATION_LABELS } from '../smallVariantTags';
import { svParentCall, svParentOf } from '../../../test/svParents';
import { BUILT_IN_REVIEW_TAGS, tagDefinition } from '../../../test/tagDefinitions';
import { genotype, review as reviewOf, structuralVariant, svGeneLocation, svGeneOverlap } from '../../../test/variants';
import reviewClassCases from './fixtures/review-class-cases.json';

const ALL_COLUMNS = {
  chr: true,
  start: true,
  end: true,
  length: true,
  type: true,
  source: true,
  gene: true,
  gene_location: true,
  second_hits: true,
  cytoband: true,
  inheritance: true,
  control_af: true,
  recurrence: true,
  phenotype: true,
  region_flags: true,
  qual: true,
  read_support: true,
  filter: true,
  remote_chr: true,
  remote_start: true,
  genotypes: true,
};

const TAGS: SmallVariantTagDefinition[] = [
  tagDefinition({ key: 'review', label: 'Review', group: 'collaboration', color: '#111111', sort_order: 1, scope: 'system', is_custom: false }),
  tagDefinition({ key: 'excluded', label: 'Excluded', group: 'collaboration', color: '#222222', sort_order: 2, scope: 'system', is_custom: false }),
  tagDefinition({ key: 'report', label: 'Report', group: 'collaboration', color: '#333333', sort_order: 3, scope: 'system', is_custom: false }),
  tagDefinition({ key: 'mosaic', label: 'Mosaic?', group: 'custom', color: '#7c3aed', sort_order: 10, scope: 'global', is_custom: true }),
  tagDefinition({ key: 'acmg_class_4', label: 'Likely pathogenic - class 4', group: 'classification', color: '#dc2626', sort_order: 20, scope: 'system', is_custom: false }),
];

const sv = (overrides: Partial<StructuralVariant> = {}): StructuralVariant =>
  structuralVariant({
    id: 'sv1',
    chr: '13',
    start: 32_315_000,
    end: 32_400_000,
    length: -85_000,
    type: 'DEL',
    source: 'sniffles',
    gene: 'BRCA2',
    genotypes: [
      genotype({ sample: 'CHILD', gt: '0/1', qual: 60, read_support: 12, filter: 'PASS' }),
      genotype({ sample: 'MOTHER', gt: '0/0', qual: 55, filter: 'PASS' }),
    ],
    ...overrides,
  });

const renderTable = (props: Partial<React.ComponentProps<typeof StructuralVariantTable>> = {}) => {
  const handlers = {
    onSort: vi.fn(),
    onEditReview: vi.fn(),
    onClassifyCnv: vi.fn(),
    onToggleReviewTag: vi.fn(async () => undefined),
  };
  const view = render(
    <MemoryRouter>
      <StructuralVariantTable
        familyId="F1"
        projectId="P1"
        linkSearch="?type=DEL"
        listedAnalysis={null}
        members={[
          familyMember({ sample_id: 'CHILD', role: 'proband', affected: true, sex: 'female' }),
          familyMember({ sample_id: 'MOTHER', role: 'mother', affected: false, sex: 'female' }),
        ]}
        variants={[sv()]}
        listSort={{ sort: null, onSort: handlers.onSort }}
        visible={ALL_COLUMNS}
        tags={TAGS}
        {...handlers}
        {...props}
      />
    </MemoryRouter>,
  );
  return { ...view, handlers };
};

const row = () => screen.getAllByRole('row')[1];

describe('the "In CoGA" column', () => {
  it('says which common SV the search kept as a known CNV', () => {
    renderTable({ variants: [sv({ kept_as_known_cnv: true, sv_recurrence: { other_families: 9, other_samples: 9 } })] });
    expect(within(row()).getByText('Kept: known CNV').closest('td')).toHaveTextContent('9 families · 9 samples');
  });

  it('says nothing for an SV that is rare enough', () => {
    renderTable();
    expect(within(row()).queryByText('Kept: known CNV')).toBeNull();
  });
});

describe('the "Second hits" column', () => {
  it('names the variants on the other copy, a dash where there is none, and says when they were not read', () => {
    const hit = {
      variant_id: '13-32316461-A-G', chr: '13', start: 32_316_461, end: 32_316_461, hgvsc: null, hgvsp: null,
      phase: 'trans' as const, phase_evidence: 'read' as const,
    };
    renderTable({
      listedAnalysis: 'long_read_wgs',
      variants: [
        sv({ id: 'one', second_hit_genes: [{ gene: 'BRCA2', small_variants: [hit], structural_variants: [] }] }),
        sv({ id: 'none', second_hit_genes: [] }),
        sv({ id: 'unread', second_hit_genes: null }),
      ],
    });
    const column = screen.getAllByRole('columnheader').findIndex((header) => header.textContent === 'Second hits');
    const cells = screen.getAllByRole('row').slice(1).map((line) => within(line).getAllByRole('cell')[column].textContent);
    expect(cells).toEqual(['Second hit in BRCA213-32316461-A-G In trans · read-backed', '—', 'not read']);
    expect(screen.getByRole('link', { name: '13-32316461-A-G' })).toHaveAttribute(
      'href',
      '/families/F1/small-variants?locus=13%3A32316461-32316461&analysis=long_read_wgs&project_id=P1',
    );
  });
});

describe('formatStructuralLength', () => {
  it.each([
    [150, '150 bp'],
    [-150, '-150 bp'],
    [1_000, '1000 bp'],
    [1_500, '1.5 kb'],
    [-85_000, '-85.0 kb'],
    [2_345_678, '2.3 Mb'],
    [null, '—'],
    [Number.NaN, '—'],
  ])('writes %s as %s', (length, expected) => {
    expect(formatStructuralLength(length)).toBe(expected);
  });

  it('writes lengths up to 1 kb in bp, as the report narrative does', () => {
    // From 100 bp on, one decimal of kb read a 150 bp SV as "0.1 kb".
    expect(formatStructuralLength(150)).not.toMatch(/kb/);
    expect(formatStructuralLength(999)).toBe('999 bp');
  });
});

describe('StructuralVariantTable', () => {
  it('shows the chosen columns, marks the sort, and sorts by the header clicked', () => {
    const { handlers } = renderTable({ visible: { ...ALL_COLUMNS, source: false, qual: false } });
    const headers = screen.getAllByRole('columnheader').map((header) => header.textContent);
    // Without a sort the list is in its own order: by position, ascending.
    expect(headers).toContain('Chr ▲');
    expect(headers).toContain('Start ▲');
    expect(headers).not.toContain('Source ');
    expect(headers).not.toContain('QUAL');

    fireEvent.click(screen.getByText(/^Length/));
    expect(handlers.onSort).toHaveBeenCalledWith('length');
    fireEvent.click(screen.getByText(/^Start/));
    expect(handlers.onSort).toHaveBeenCalledWith('position');
  });

  it('offers a sort on the columns the server sorts by alone', () => {
    renderTable();
    const sortable = screen
      .getAllByRole('columnheader')
      .filter((header) => header.classList.contains('table-sortable'))
      .map((header) => header.textContent?.replace(/[ ▲▼]+$/, ''));
    expect(sortable).toEqual(['Chr', 'Start', 'End', 'Length', 'Type', 'Source', 'Gene', 'Control AF']);
    // No header says the sort orders only this page.
    expect(screen.queryByTitle(/this page only/)).toBeNull();
  });

  it('offers no column sort on a ranked list, whose order is the ranking', () => {
    const { handlers } = renderTable({ hasPriority: true });
    const headers = screen.getAllByRole('columnheader');
    expect(headers[0].textContent).toMatch(/^Score/);
    expect(headers.filter((header) => header.classList.contains('table-sortable'))).toEqual([]);
    fireEvent.click(screen.getByText(/^Length/));
    expect(handlers.onSort).not.toHaveBeenCalled();
  });

  it('writes how many other families in CoGA carry the SV, a column it does not sort by', () => {
    const { handlers } = renderTable({ variants: [sv({ sv_recurrence: { other_families: 2, other_samples: 3 } })] });
    const header = screen.getByRole('columnheader', { name: /In CoGA/ });
    // The header says how a call of another family is matched.
    expect(header).toHaveAttribute('title', expect.stringContaining('80%'));
    expect(within(row()).getByText('2 families · 3 samples')).toBeInTheDocument();
    fireEvent.click(header);
    expect(handlers.onSort).not.toHaveBeenCalled();
  });

  it('marks a descending sort', () => {
    renderTable({ listSort: { sort: { column: 'length', order: 'desc' }, onSort: vi.fn() } });
    expect(screen.getByText('Length ▼')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Start' })).toBeInTheDocument();
  });

  it('writes each value, and a dash where there is none', () => {
    renderTable({
      variants: [
        sv({
          annotation_extra: {
            cytoband: '13q13.1',
            inheritance: 'de novo',
            control_af: 0.0004,
            omim_phenotype: 'Breast-ovarian cancer, familial, 2'.repeat(4),
            hpo_terms: 'HP:0003002, HP:0100615',
            region_flags: ['segdup'],
          },
          gene_pli: 0.9876,
        }),
      ],
    });
    const cells = within(row()).getAllByRole('cell').map((cell) => cell.textContent);
    expect(cells).toEqual(
      expect.arrayContaining(['13', '32315000', '32400000', '-85.0 kb', 'DEL', 'sniffles', 'BRCA2', '13q13.1', 'de novo', '4.0e-4']),
    );
    // A long phenotype is shortened, with the whole of it in the tooltip.
    const phenotype = within(row()).getByTitle('Breast-ovarian cancer, familial, 2'.repeat(4));
    expect(phenotype.textContent?.endsWith('…')).toBe(true);
    expect(within(row()).getByText('HPO HP:0003002, HP:0100615')).toBeInTheDocument();
    expect(within(row()).getByText('segdup, pLI 0.988')).toBeInTheDocument();
    // Per-sample metrics, and a dash for one the caller did not give.
    expect(within(row()).getByText('CHILD: 12')).toBeInTheDocument();
    expect(within(row()).getByText('MOTHER: —')).toBeInTheDocument();
  });

  it("says that no parent has a call of an SV, not that it is de novo", () => {
    renderTable({ variants: [sv({ source: 'hificnv', sv_parents: [svParentOf('mother'), svParentOf('father')] })] });
    expect(within(row()).getByText('no call in a parent').closest('td')).toHaveAttribute(
      'title',
      'No matching call in the parents. This does not show it is de novo.',
    );
  });

  it("shows a dash, with the father's call on hover, for a son's X that only his father carries", () => {
    renderTable({
      variants: [sv({ chr: 'X', source: 'hificnv', sv_parents: [svParentOf('mother'), svParentOf('father', { call: svParentCall() })] })],
    });
    expect(within(row()).queryByText('no call in a parent')).not.toBeInTheDocument();
    expect(within(row()).getByTitle(/^The father has the same SV .* No matching call in the mother\.$/)).toHaveTextContent('—');
  });

  it('writes a dash for what is missing', () => {
    renderTable({ variants: [sv({ source: undefined, gene: undefined, type: '', annotation_extra: undefined })] });
    const cells = within(row()).getAllByRole('cell').map((cell) => cell.textContent);
    // Type, source, gene, band, inheritance, control AF, phenotype, regions, remote chr and start.
    expect(cells.filter((text) => text === '—').length).toBeGreaterThanOrEqual(9);
  });

  it('toggles the quick tags, shows which are on, and leaves them off while a save is pending', () => {
    const { handlers, rerender } = renderTable({
      variants: [sv({ review: reviewOf({ variant_id: 'sv1', tags: ['review', 'report'] }) })],
    });
    const review = screen.getByRole('button', { name: 'Review' });
    const exclude = screen.getByRole('button', { name: 'Exclude' });
    const report = screen.getByRole('button', { name: 'Report' });
    // Not by the tint alone: the state is announced.
    expect(review).toHaveAttribute('aria-pressed', 'true');
    expect(exclude).toHaveAttribute('aria-pressed', 'false');
    expect(report).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(exclude);
    expect(handlers.onToggleReviewTag).toHaveBeenCalledWith(expect.objectContaining({ id: 'sv1' }), 'excluded');
    fireEvent.click(screen.getByRole('button', { name: 'ACMG (CNV)' }));
    expect(handlers.onClassifyCnv).toHaveBeenCalledWith(expect.objectContaining({ id: 'sv1' }));
    fireEvent.click(screen.getByRole('button', { name: 'More tags' }));
    expect(handlers.onEditReview).toHaveBeenCalledWith(expect.objectContaining({ id: 'sv1' }));

    rerender(
      <MemoryRouter>
        <StructuralVariantTable
          familyId="F1"
          linkSearch=""
          listedAnalysis={null}
          members={[]}
          variants={[sv()]}
          listSort={{ sort: null, onSort: vi.fn() }}
          visible={ALL_COLUMNS}
          tags={TAGS}
          reviewIsPending
          onToggleReviewTag={vi.fn(async () => undefined)}
        />
      </MemoryRouter>,
    );
    expect(screen.getByRole('button', { name: 'Review' })).toBeDisabled();
  });

  it('leaves the quick tags off for a reader in the family’s projects', () => {
    const onToggleReviewTag = vi.fn(async () => undefined);
    render(
      <FamilyReadOnlyContext.Provider value>
        <MemoryRouter>
          <StructuralVariantTable
            familyId="F1"
            linkSearch=""
            listedAnalysis={null}
            members={[]}
            variants={[sv({ review: reviewOf({ variant_id: 'sv1', tags: ['report'] }) })]}
            listSort={{ sort: null, onSort: vi.fn() }}
            visible={ALL_COLUMNS}
            tags={TAGS}
            onToggleReviewTag={onToggleReviewTag}
          />
        </MemoryRouter>
      </FamilyReadOnlyContext.Provider>,
    );
    for (const name of ['Review', 'Exclude', 'Report']) {
      const button = screen.getByRole('button', { name });
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute('title', expect.stringMatching(/you are a reader in this family/));
    }
    // What the review holds is still shown.
    expect(screen.getByRole('button', { name: 'Report' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Exclude' }));
    expect(onToggleReviewTag).not.toHaveBeenCalled();
  });

  it('greys out an excluded SV and shows its other tags, classification and note', () => {
    renderTable({
      variants: [
        sv({
          review: reviewOf({
            variant_id: 'sv1',
            tags: ['excluded', 'mosaic'],
            classification: 'VUS - class 3',
            note: 'Breakpoint in intron 10.',
          }),
        }),
      ],
    });
    expect(row()).toHaveClass('variant-table-row--excluded');
    // The quick tags are buttons, not chips; the custom tag is a chip.
    expect(within(row()).getByText('Mosaic?')).toHaveClass('table-chip--tag');
    expect(within(row()).queryByText('Excluded')).not.toBeInTheDocument();
    expect(within(row()).getByText('VUS - class 3')).toHaveClass('table-chip--warning');
    expect(within(row()).getByText('Breakpoint in intron 10.')).toBeInTheDocument();
  });

  it('shows a deleted tag the review still holds by its label, marked and dashed', () => {
    renderTable({
      variants: [sv({ review: reviewOf({ variant_id: 'sv1', tags: ['probe_x'] }) })],
      tags: [
        ...TAGS,
        tagDefinition({
          key: 'probe_x',
          label: 'Probe X',
          group: 'custom',
          color: '#336699',
          sort_order: 500,
          scope: 'global',
          is_custom: true,
          is_active: false,
        }),
      ],
    });
    const chip = within(row()).getByText('Probe X (deleted)');
    expect(chip).toHaveClass('table-chip--tag');
    expect(chip).toHaveStyle({ borderStyle: 'dashed' });
  });

  it('shows a classification once, as its tag when it is tagged', () => {
    renderTable({
      variants: [
        sv({
          review: reviewOf({
            variant_id: 'sv1',
            tags: ['acmg_class_4'],
            classification: 'Likely pathogenic - class 4',
          }),
        }),
      ],
    });
    expect(within(row()).getAllByText('Likely pathogenic - class 4')).toHaveLength(1);
  });

  it('marks the genotypes of the affected and the proband', () => {
    renderTable();
    const child = within(row()).getByText('CHILD').closest('.variant-table-genotype-item');
    const mother = within(row()).getByText('MOTHER').closest('.variant-table-genotype-item');
    expect(child).toHaveClass('variant-table-genotype-item--affected', 'variant-table-genotype-item--proband');
    expect(mother).not.toHaveClass('variant-table-genotype-item--affected');
    expect(child?.textContent).toContain('Het');
  });

  it('links IGV to the SV with its flank, and a BND partner to its own breakpoint', () => {
    renderTable({
      variants: [sv({ type: 'BND', start: 5_000, end: 5_000, length: 0, remote_chr: '7', remote_start: 1_500 })],
    });
    const igv = within(row()).getAllByRole('link', { name: /Open IGV at/ });
    expect(igv).toHaveLength(2);
    const [primary, partner] = igv.map((link) => new URL(link.getAttribute('href') ?? '', 'http://x'));
    expect(primary.searchParams.get('locus')).toBe('chr13:4000-6000');
    expect(primary.searchParams.get('project_id')).toBe('P1');
    expect(primary.searchParams.get('back_path')).toBe('/families/F1/structural-variants?type=DEL');
    // The partner gets the same 1 kb flank, clamped at the chromosome start.
    expect(partner.searchParams.get('locus')).toBe('chr7:500-2500');
    expect(within(row()).getByRole('link', { name: /Open chromosome view around 13:5000-5000/ })).toHaveAttribute(
      'href',
      '/families/F1/chromosome/13?start=0&end=55000&type=DEL&project_id=P1',
    );
  });

  it('has no partner link without a partner', () => {
    renderTable();
    expect(within(row()).getAllByRole('link', { name: /Open IGV at/ })).toHaveLength(1);
  });

  it('shows where each SV lies against the genes: one or two genes with their exons, more counted', () => {
    const geneA = { transcript_id: 'TXA', mane_select: true, exon_count: 27 };
    const geneB = { transcript_id: 'TXB', mane_select: false, exon_count: 4 };
    renderTable({
      variants: [
        sv({
          id: 'many',
          gene_location: svGeneLocation('exonic', [
            svGeneOverlap('GENEA', { ...geneA, exons: [3, 4, 5, 9] }),
            svGeneOverlap('GENEB', { ...geneB, introns: [2] }),
            svGeneOverlap('GENEC', { transcript_id: 'TXC', mane_select: false, exon_count: 6, exons: [1] }),
          ]),
        }),
        sv({
          id: 'two',
          gene_location: svGeneLocation('exonic', [
            svGeneOverlap('GENEA', { ...geneA, exons: [3, 4, 5, 9] }),
            svGeneOverlap('GENEB', { ...geneB, introns: [2] }),
          ]),
        }),
        sv({ id: 'one', gene_location: svGeneLocation('exonic', [svGeneOverlap('GENEA', { ...geneA, exons: [3, 4, 5, 9] })]) }),
        sv({
          id: 'whole',
          gene_location: svGeneLocation('exonic', [
            svGeneOverlap('GENEB', { ...geneB, exons: [1, 2, 3, 4], whole_transcript: true }),
          ]),
        }),
        sv({ id: 'intronic', gene_location: svGeneLocation('intronic', [svGeneOverlap('GENEA', { ...geneA, introns: [12] })]) }),
        sv({ id: 'intergenic', gene_location: svGeneLocation('intergenic') }),
        sv({ id: 'unknown', gene_location: null }),
      ],
    });
    const [, many, two, one, whole, intronic, intergenic, unknown] = screen.getAllByRole('row');
    // More than two genes are counted, not listed: their exons say little across genes.
    expect(within(many).getByText('3 genes')).toHaveClass('table-chip--critical');
    expect(within(many).queryAllByTitle(/^TX/)).toHaveLength(0);
    // Two genes are listed in the order the list ranks them, each with its exons or intron.
    expect(within(two).getByText('Exonic')).toHaveClass('table-chip--critical');
    const lines = within(two).getAllByTitle(/^TX/).map((line) => line.textContent);
    expect(lines).toEqual(['GENEA exons 3–5, 9 of 27', 'GENEB intron 2 of 3']);
    expect(within(two).getByTitle('TXA (MANE Select)')).toBeInTheDocument();
    // One gene: its exons of all it has; a gene spanned whole without its exons.
    expect(within(one).getByText('Exonic · 4 of 27 exons')).toHaveClass('table-chip--critical');
    expect(within(whole).getByText('Whole gene')).toHaveClass('table-chip--critical');
    expect(within(whole).getByTitle('TXB').textContent).toBe('GENEB whole gene');
    expect(within(intronic).getByText('Intronic')).toHaveClass('table-chip--strong');
    expect(within(intronic).getByTitle('TXA (MANE Select)').textContent).toBe('GENEA intron 12 of 26');
    expect(within(intergenic).getByText('Intergenic')).toHaveClass('table-chip--neutral');
    // Without transcripts nothing is said about the genes.
    expect(within(unknown).queryByText(/genic/)).toBeNull();
  });

  it('says so when nothing matches', () => {
    renderTable({ variants: [] });
    expect(screen.getByText('No structural variants match the current search.')).toBeInTheDocument();
  });

  it('keeps two callers of one SV as two rows, each with its own call', () => {
    // A per-sample upload's id names no caller, so a Sniffles and a Spectre call at the same
    // coordinates share it and come back as two rows. Keyed by the id alone, React warned of a
    // duplicate key and could drop or reuse a row on update.
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const sniffles = sv({ id: '13-32315000-32400000-DEL---', source: 'sniffles' });
    const spectre = sv({
      id: '13-32315000-32400000-DEL---',
      source: 'spectre',
      genotypes: [genotype({ sample: 'CHILD', gt: '1/1', filter: 'PASS' })],
    });
    const { rerender } = renderTable({ variants: [sniffles, spectre] });
    const rows = () => screen.getAllByRole('row').slice(1);
    const described = () =>
      rows().map((tableRow) => [
        within(tableRow).getByText(/^(sniffles|spectre)$/).textContent,
        within(tableRow).getByText('CHILD').closest('.variant-table-genotype-item')?.textContent,
      ]);
    expect(described()).toEqual([
      ['sniffles', 'CHILDHet'],
      ['spectre', 'CHILDHom'],
    ]);
    // Reordered: each row still shows its own caller's call.
    rerender(
      <MemoryRouter>
        <StructuralVariantTable
          familyId="F1"
          projectId="P1"
          linkSearch=""
          listedAnalysis={null}
          members={[familyMember({ sample_id: 'CHILD', role: 'proband', affected: true, sex: 'female' })]}
          variants={[spectre, sniffles]}
          listSort={{ sort: null, onSort: vi.fn() }}
          visible={ALL_COLUMNS}
          tags={TAGS}
          onEditReview={vi.fn()}
          onClassifyCnv={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
        />
      </MemoryRouter>,
    );
    expect(described()).toEqual([
      ['spectre', 'CHILDHom'],
      ['sniffles', 'CHILDHet'],
    ]);
    expect(errors.mock.calls.flat().join(' ')).not.toMatch(/same key/);
    errors.mockRestore();
  });
});

// The owner's decision of 2026-11-10: the SV table shows a review's class by the one rule of the
// family page (reviewClassChips), once. A VUS tier or *Secondary finding* beside the text hides
// no class, text "VUS" beside the tag of class 4 shows class 3, and of two class tags only the
// class shown is a chip.
describe('StructuralVariantTable review class', () => {
  const renderReview = (fields: Partial<SmallVariantReview>) =>
    renderTable({
      variants: [sv({ review: reviewOf({ variant_id: 'sv1', ...fields }) })],
      tags: BUILT_IN_REVIEW_TAGS,
    });

  const classLabels = Object.values(ACMG_CLASSIFICATION_LABELS).map((label) => label.toLowerCase());
  // The classes the review cell shows: its chips that read as a class, or as the text shown.
  const classesIn = (cell: HTMLElement, shown: string) =>
    Array.from(cell.querySelectorAll('.table-chip'))
      .map((chip) => chip.textContent ?? '')
      .filter((text) => classLabels.includes(text.toLowerCase()) || (shown !== '' && text === shown));

  it.each(reviewClassCases.cases)('shows the class the rule gives, once: $why', ({ classification, tags, shown }) => {
    const { container } = renderReview({ classification, tags });
    const cell = container.querySelector('.sv-review-cell') as HTMLElement;
    expect(classesIn(cell, shown)).toEqual(shown ? [shown] : []);
  });

  it('keeps a VUS tier and Secondary finding as tags beside the class word', () => {
    renderReview({ classification: 'VUS', tags: ['acmg_vus_warm', 'secondary_finding'] });
    expect(within(row()).getByText('VUS - class 3')).toHaveClass('table-chip--warning');
    expect(within(row()).getByText('VUS — warm')).toHaveClass('table-chip--tag');
    expect(within(row()).getByText('Secondary finding')).toHaveClass('table-chip--tag');
  });

  it('shows the class tag of the class shown as its chip, and no other class tag', () => {
    renderReview({ classification: 'VUS - class 3', tags: ['acmg_class_4', 'acmg_class_2'] });
    expect(within(row()).getByText('Likely pathogenic - class 4')).toHaveClass('table-chip--tag');
    expect(within(row()).queryByText('VUS - class 3')).not.toBeInTheDocument();
    expect(within(row()).queryByText('Likely benign - class 2')).not.toBeInTheDocument();
  });
});
