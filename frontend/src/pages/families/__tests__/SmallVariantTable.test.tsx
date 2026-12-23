import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';
import SmallVariantTable from '../SmallVariantTable';
import type { SmallVariant, SmallVariantReview } from '../smallVariantTypes';
import { ACMG_CLASSIFICATION_LABELS } from '../smallVariantTags';
import { BUILT_IN_REVIEW_TAGS } from '../../../test/tagDefinitions';
import { compoundHetReview, niptClassification, review, smallVariant, svSecondHit } from '../../../test/variants';
import reviewClassCases from './fixtures/review-class-cases.json';

describe('SmallVariantTable', () => {
  it('keeps long allele values constrained while preserving the full value in the tooltip', () => {
    const longAlt = `A${'C'.repeat(120)}T`;

    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={[
            smallVariant({
              id: 'long-indel',
              chr: '1',
              start: 123,
              end: 123,
              type: 'INDEL',
              gene: 'GENE1',
              ref: 'G',
              alt: longAlt,
              impact: 'MODERATE',
              effect: 'frameshift_variant',
              genotypes: [],
            }),
          ]}
          members={[]}
          familyId="F1"
          projectId="P1"
          locationSearch=""
          tags={[]}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
        />
      </MemoryRouter>,
    );

    const allele = screen.getByTitle(longAlt);
    expect(allele).toHaveClass('variant-allele-value');
    expect(allele.textContent?.length).toBeLessThan(longAlt.length);
    expect(allele.closest('td')).toHaveClass('variant-allele-cell');
    expect(allele.closest('table')).toHaveClass('small-variant-table');
  });

  // The table shows the classification normalised, as the SV pages do, not as typed
  // ("likely pathogenic").
  it('shows a review classification as the SV pages show it, not as typed', () => {
    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={[
            smallVariant({
              id: 'classified',
              chr: '1',
              start: 123,
              end: 123,
              type: 'SNV',
              gene: 'GENE1',
              ref: 'G',
              alt: 'A',
              impact: 'MODERATE',
              effect: 'missense_variant',
              genotypes: [],
              review: review({ variant_id: 'classified', classification: ' likely pathogenic ' }),
            }),
          ]}
          members={[]}
          familyId="F1"
          projectId="P1"
          locationSearch=""
          tags={[]}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
        />
      </MemoryRouter>,
    );

    expect(screen.getByText('Likely pathogenic - class 4')).toHaveClass('table-chip--critical');
    expect(screen.queryByText(/likely pathogenic/)).not.toBeInTheDocument();
  });

  it('names under the effect the transcript the filters held on, when not the row’s own', () => {
    // The row's impact and effect are its MANE transcript's, a synonymous change;
    // HIGH or MODERATE impact kept it as a missense change on a second transcript.
    const row = smallVariant({
      id: '20-63000301-C-T',
      chr: '20',
      start: 63000301,
      end: 63000301,
      type: 'SNV',
      gene: 'SYN51C',
      ref: 'C',
      alt: 'T',
      impact: 'LOW',
      effect: 'synonymous_variant',
      genotypes: [],
    });
    const matched = {
      alt_allele: null,
      gene: 'SYN51C',
      transcript_id: 'ENST_SYN51C_2',
      impact: 'MODERATE',
      effect: 'missense_variant',
      hgvsc: null,
      hgvsp: null,
      lof: null,
      cadd_phred: null,
      revel: null,
      spliceai_max: null,
      sift: 'tolerated(0.5)',
      polyphen: null,
    };
    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={[
            { ...row, filter_transcript: matched },
            { ...row, id: '20-63000401-C-T', start: 63000401, end: 63000401, filter_transcript: null },
          ]}
          members={[]}
          familyId="F1"
          projectId="P1"
          locationSearch=""
          tags={[]}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
        />
      </MemoryRouter>,
    );

    const [note] = screen.getAllByText(/^Filters met on/);
    expect(note.closest('p')).toHaveTextContent(
      'Filters met on ENST_SYN51C_2: missense variant · SIFT tolerated (0.5)',
    );
    // In the effect cell, beside the row's own effect, which stays.
    expect(note.closest('td')).toHaveTextContent(/^synonymous_variant/);
    // The row whose own transcript met the filters says nothing.
    expect(screen.getAllByText(/^Filters met on/)).toHaveLength(1);
  });

  const rankedVariant = (id: string, gene: string, combined: number, variant: number, rank: number) =>
    smallVariant({
      id: id,
      chr: '1',
      start: 100,
      end: 100,
      type: 'SNV',
      gene,
      ref: 'A',
      alt: 'G',
      impact: 'HIGH',
      effect: 'stop_gained',
      genotypes: [],
      priority: {
        combined_score: combined,
        variant_score: variant,
        pathogenicity_score: 0.85,
        frequency_score: 1,
        segregation_weight: 1,
        phenotype_score: combined > variant / 2 ? 0.9 : null,
        segregation_modes: ['de_novo'],
        incomplete_penetrance_gene: false,
        clinvar_low_penetrance: false,
        phenotype_gene: gene,
        phenotype_matches: combined > variant / 2 ? [{ hpo_id: 'HP:0001250', label: 'Seizure' }] : [],
        rank,
      },
    });

  const renderRanked = (variants: SmallVariant[], rankedBy?: 'combined_score' | 'variant_score') =>
    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={variants}
          members={[]}
          familyId="F1"
          projectId="P1"
          locationSearch=""
          tags={[]}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
          rankedBy={rankedBy}
        />
      </MemoryRouter>,
    );

  const geneOrder = () =>
    screen
      .getAllByRole('link')
      .filter((el) => /^(TOPG|NOVG)$/.test((el.textContent || '').trim()))
      .map((el) => (el.textContent || '').trim());

  it('shows a Score column and lists prioritized variants in the ranking order', () => {
    // The server ranked TOPG first by the combined score: the page lists it first whatever
    // order the rows arrive in, with its combined score.
    renderRanked(
      [rankedVariant('novel', 'NOVG', 0.3, 0.6, 2), rankedVariant('top', 'TOPG', 0.92, 0.5, 1)],
      'combined_score',
    );

    expect(screen.getByText(/^Score/)).toBeInTheDocument();
    expect(geneOrder()).toEqual(['TOPG', 'NOVG']);
    expect(screen.getByText('0.92')).toBeInTheDocument();
    expect(screen.queryByText('0.60')).not.toBeInTheDocument();
  });

  it('lists a page ranked by the variant score in its order, showing the variant score', () => {
    // Ranked by the variant score the novel gene's variant leads, though its combined score is
    // lower: the column follows the rank and shows the score the rank follows.
    renderRanked(
      [rankedVariant('top', 'TOPG', 0.92, 0.5, 2), rankedVariant('novel', 'NOVG', 0.3, 0.6, 1)],
      'variant_score',
    );

    expect(geneOrder()).toEqual(['NOVG', 'TOPG']);
    expect(screen.getByText('0.60', { selector: '.variant-priority-score' })).toBeInTheDocument();
    expect(screen.getByText('0.50', { selector: '.variant-priority-score' })).toBeInTheDocument();
    expect(screen.queryByText('0.92')).not.toBeInTheDocument();
    expect(screen.getByText(/^Score/).closest('th')).toHaveAttribute(
      'title',
      expect.stringMatching(/^Variant score, which the ranking follows/),
    );
  });

  it('reveals the priority breakdown in a popover on score hover', async () => {
    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={[
            smallVariant({
              id: 'top',
              chr: '1',
              start: 100,
              end: 100,
              type: 'SNV',
              gene: 'TOPG',
              ref: 'A',
              alt: 'G',
              impact: 'HIGH',
              effect: 'stop_gained',
              genotypes: [],
              priority: {
                combined_score: 0.92,
                variant_score: 0.92,
                pathogenicity_score: 0.85,
                frequency_score: 1,
                segregation_weight: 1,
                phenotype_score: 0.9,
                segregation_modes: ['de_novo'],
                incomplete_penetrance_gene: false,
                clinvar_low_penetrance: false,
                phenotype_gene: 'TOPG',
                phenotype_matches: [{ hpo_id: 'HP:0001250', label: 'Seizure' }],
                rank: 1,
              },
            }),
          ]}
          members={[]}
          familyId="F1"
          projectId="P1"
          locationSearch=""
          tags={[]}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
        />
      </MemoryRouter>,
    );

    // No breakdown until hovered.
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
    await userEvent.hover(screen.getByText('0.92'));
    const tooltip = await screen.findByRole('tooltip');
    expect(tooltip).toHaveTextContent(/Priority 0.92/);
    expect(tooltip).toHaveTextContent(/Inheritance: de novo/i);
    expect(tooltip).toHaveTextContent(/Seizure/);
  });

  it('opens the IGV and chromosome-view links in a new tab so the filtered list survives', () => {
    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={[
            smallVariant({
              id: 'nav',
              chr: '1',
              start: 100,
              end: 100,
              type: 'SNV',
              gene: 'GENE1',
              ref: 'A',
              alt: 'G',
              impact: 'HIGH',
              effect: 'stop_gained',
              genotypes: [],
            }),
          ]}
          members={[]}
          familyId="F1"
          projectId="P1"
          locationSearch="?gene=GENE1"
          tags={[]}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
        />
      </MemoryRouter>,
    );

    const igv = screen.getByRole('link', { name: /open igv at chr1:100-100 \(opens in a new tab\)/i });
    expect(igv).toHaveAttribute('target', '_blank');
    expect(igv).toHaveAttribute('rel', 'noopener noreferrer');
    expect(igv).toHaveAttribute('href', expect.stringContaining('/families/F1/igv'));

    const view = screen.getByRole('link', {
      name: /open chromosome view around 1:100-100 \(opens in a new tab\)/i,
    });
    expect(view).toHaveAttribute('target', '_blank');
    expect(view).toHaveAttribute('rel', 'noopener noreferrer');
    expect(view).toHaveAttribute('href', expect.stringContaining('/families/F1/chromosome/1'));
  });

  it('writes the NIPT VAFs as the NIPT pages do: a percentage, a dash when missing', () => {
    const niptVariant = (id: string, observedVaf: number | null) => smallVariant({
      id: id,
      chr: '1',
      start: 100,
      end: 100,
      type: 'SNV',
      gene: 'GENE1',
      ref: 'A',
      alt: 'G',
      impact: 'HIGH',
      effect: 'stop_gained',
      genotypes: [],
      nipt: niptClassification({
        category: 7,
        category_label: 'Paternal, transmitted',
        maternal_state: 'hom_ref',
        fetal_inheritance: 'paternal',
        expected_vaf: 0.05,
        observed_vaf: observedVaf,
        confidence: 0.873,
        flags: [],
      }),
    });

    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={[niptVariant('seen', 0.123), niptVariant('unseen', null)]}
          members={[]}
          familyId="F1"
          projectId="P1"
          locationSearch=""
          tags={[]}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
        />
      </MemoryRouter>,
    );

    expect(screen.getByRole('columnheader', { name: 'NIPT' })).toBeInTheDocument();
    expect(screen.getByText('VAF 12.3% / 5.0% · conf 0.87')).toBeInTheDocument();
    expect(screen.getByText('VAF — / 5.0% · conf 0.87')).toBeInTheDocument();
  });
});

describe('SmallVariantTable SV second hit', () => {
  const renderWithHit = (props: { familyId?: string; projectId?: string }) =>
    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={[
            smallVariant({
              id: 'trnt1-var',
              chr: '3',
              start: 3129108,
              end: 3129108,
              type: 'SNV',
              gene: 'TRNT1',
              ref: 'C',
              alt: 'T',
              impact: 'MODERATE',
              effect: 'missense_variant',
              genotypes: [],
              sv_second_hit: svSecondHit({
                sv_count: 1,
                sv_types: ['DEL'],
                affected_zygosity: 'het',
                has_deletion: true,
                phase: 'trans',
                deletion_unmasked: true,
              }),
            }),
          ]}
          members={[]}
          locationSearch=""
          tags={[]}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
          {...props}
        />
      </MemoryRouter>,
    );

  it('links the badge to the family SV list over the span of the SVs', () => {
    renderWithHit({ familyId: 'F1', projectId: 'P1' });
    expect(screen.getByRole('link', { name: /also hit by a deletion/i })).toHaveAttribute(
      'href',
      '/families/F1/structural-variants?locus=1%3A5000-9000&project_id=P1',
    );
  });

  it('still shows the badge when there is no family to link to', () => {
    renderWithHit({});
    expect(screen.queryByRole('link', { name: /also hit by a deletion/i })).not.toBeInTheDocument();
    expect(screen.getByText(/SV: DEL/)).toBeInTheDocument();
  });
});

describe('SmallVariantTable one of two alleles', () => {
  it('labels, under its gene, only the variant the list gives the label', () => {
    const variant = (id: string, gene: string, fields: Partial<SmallVariant> = {}) =>
      smallVariant({ id, chr: '1', start: 100, end: 100, type: 'SNV', gene, genotypes: [], ...fields });
    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={[
            variant('labelled', 'GENE1', {
              one_of_two_alleles: {
                genes: [{ gene: 'GENE1', recessive: ['GenCC Definitive'], limited_dominant: [] }],
                second_small_variant: 'not_sought',
                svs_not_read: false,
              },
            }),
            variant('other', 'GENE2'),
          ]}
          members={[]}
          familyId="F1"
          locationSearch=""
          tags={[]}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
        />
      </MemoryRouter>,
    );

    const words = screen.getByText('One of two alleles (recessive disease)');
    const cell = words.closest('td') as HTMLElement;
    expect(within(cell).getByText('GENE1')).toBeInTheDocument();
    expect(within(cell).getByRole('link', { name: 'Look for a second variant' })).toHaveAttribute(
      'href',
      expect.stringContaining('/families/F1/small-variants?'),
    );
  });
});

// The owner's decision of 2026-11-10: the table shows a review's class by the one rule of the
// family page, once: text "VUS" beside the tag of class 4 shows VUS, "VUS" beside *Secondary
// finding* shows VUS beside that tag, and two class tags show one class.
describe('SmallVariantTable review class', () => {
  const renderReview = (fields: Partial<SmallVariantReview>) =>
    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={[
            smallVariant({
              id: '1-100-A-G',
              chr: '1',
              start: 100,
              end: 100,
              type: 'SNV',
              gene: 'GENE1',
              genotypes: [],
              review: review({ variant_id: '1-100-A-G', ...fields }),
            }),
          ]}
          members={[]}
          familyId="F1"
          locationSearch=""
          tags={BUILT_IN_REVIEW_TAGS}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
        />
      </MemoryRouter>,
    );

  const classLabels = Object.values(ACMG_CLASSIFICATION_LABELS).map((label) => label.toLowerCase());
  // The classes a cell shows: its chips that read as a class, or as the text shown.
  const classesIn = (cell: HTMLElement, shown: string) =>
    Array.from(cell.querySelectorAll('.table-chip'))
      .map((chip) => chip.textContent ?? '')
      .filter((text) => classLabels.includes(text.toLowerCase()) || (shown !== '' && text === shown));

  it.each(reviewClassCases.cases)('shows the class the rule gives, once: $why', ({ classification, tags, shown }) => {
    const { container } = renderReview({ classification, tags });
    const cell = container.querySelector('.variant-table-review') ?? container;
    expect(classesIn(cell as HTMLElement, shown)).toEqual(shown ? [shown] : []);
  });

  it('keeps a VUS tier and Secondary finding as tags beside the class word', () => {
    renderReview({ classification: 'VUS', tags: ['acmg_vus_warm', 'secondary_finding'] });
    expect(screen.getByText('VUS - class 3')).toHaveClass('table-chip--warning');
    expect(screen.getByText('VUS — warm')).toHaveClass('table-chip--tag');
    expect(screen.getByText('Secondary finding')).toHaveClass('table-chip--tag');
  });

  it('shows a compound-het pair review’s class by the same rule', () => {
    const { container } = renderReview({
      compound_het: compoundHetReview({
        group_id: 'g1',
        partner_variant_ids: ['1-200-C-T'],
        classification: 'VUS',
        tags: ['acmg_class_4', 'report'],
      }),
    });
    const pair = container.querySelector('.variant-table-review-group') as HTMLElement;
    expect(classesIn(pair, 'VUS - class 3')).toEqual(['VUS - class 3']);
    expect(pair).toHaveTextContent('Report');
  });
});

// The family list's server-side sort (listSort): the rows stay in the server's order, only the
// position has a sort control, none while the list is ranked, and no header says the sort orders
// only this page. Without it (the NIPT list) a header sorts the rows of the table alone.
describe('SmallVariantTable sorted on the server', () => {
  const variants = [
    smallVariant({ id: 'b', chr: '2', start: 5, end: 5, type: 'SNV', gene: 'AAA', impact: 'HIGH', genotypes: [] }),
    smallVariant({ id: 'a', chr: '1', start: 9, end: 9, type: 'SNV', gene: 'ZZZ', impact: 'LOW', genotypes: [] }),
  ];
  const renderTable = (props: Partial<React.ComponentProps<typeof SmallVariantTable>> = {}) =>
    render(
      <MemoryRouter>
        <SmallVariantTable
          variants={variants}
          members={[]}
          familyId="F1"
          projectId="P1"
          locationSearch=""
          tags={[]}
          onEditReview={vi.fn()}
          onAcmgClassify={vi.fn()}
          onToggleReviewTag={vi.fn(async () => undefined)}
          {...props}
        />
      </MemoryRouter>,
    );
  const sortableHeaders = () =>
    screen
      .getAllByRole('columnheader')
      .filter((header) => header.classList.contains('table-sortable'))
      .map((header) => header.textContent);
  const genes = () => screen.getAllByRole('row').slice(1).map((row) => row.textContent?.includes('AAA'));

  it('keeps the rows in the server’s order and asks it for the position sort', async () => {
    const onSort = vi.fn();
    renderTable({ listSort: { sort: { column: 'position', order: 'desc' }, onSort } });

    // Row b (chr2) before row a (chr1): as served, not sorted again here.
    expect(genes()).toEqual([true, false]);
    expect(sortableHeaders()).toEqual(['Chr ▼', 'Start ▼']);
    expect(screen.queryByTitle(/this page only/)).toBeNull();
    await userEvent.click(screen.getByText(/^Gene/));
    expect(onSort).not.toHaveBeenCalled();
    await userEvent.click(screen.getByText(/^Chr/));
    expect(onSort).toHaveBeenCalledWith('position');
  });

  it('offers no sort on a ranked list', () => {
    renderTable({
      variants: variants.map((variant, index) => ({
        ...variant,
        priority: {
          combined_score: 1 - index / 10,
          variant_score: 0.5,
          pathogenicity_score: 0.5,
          frequency_score: 1,
          segregation_weight: 1,
          phenotype_score: null,
          segregation_modes: [],
          phenotype_gene: null,
          phenotype_matches: [],
          rank: index + 1,
          incomplete_penetrance_gene: false,
          clinvar_low_penetrance: false,
        },
      })),
      listSort: { sort: null, onSort: vi.fn() },
    });
    expect(sortableHeaders()).toEqual([]);
  });

  it('sorts the rows of the table alone without it, and says so', async () => {
    renderTable();
    expect(genes()).toEqual([false, true]);
    expect(sortableHeaders()).toEqual(['Chr ▲', 'Start ▲', 'Gene ', 'Impact ']);
    expect(screen.getAllByTitle(/this page only/)).toHaveLength(4);
    await userEvent.click(screen.getByText(/^Chr/));
    expect(genes()).toEqual([true, false]);
  });
});
