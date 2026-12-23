import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type {
  ApiFamilyMember,
  ApiRepeatExpansionAllele,
  ApiRepeatExpansionRow,
  ApiRepeatExpansionSampleCall,
} from '../../../lib/apiTypes';
import RepeatAlleleEvidence from '../RepeatAlleleEvidence';

const allele = (fields: Partial<ApiRepeatExpansionAllele>): ApiRepeatExpansionAllele =>
  ({ status: 'normal', motif_counts: [], motif_spans: [], ...fields }) as ApiRepeatExpansionAllele;

const row = (alleles: Record<string, ApiRepeatExpansionAllele[]>): ApiRepeatExpansionRow =>
  ({
    display_name: 'HTT',
    calls: Object.fromEntries(
      Object.entries(alleles).map(([sample, calls]) => [
        sample,
        { sample, alleles: calls } as unknown as ApiRepeatExpansionSampleCall,
      ]),
    ),
  }) as unknown as ApiRepeatExpansionRow;

const MEMBERS = [{ sample_id: 'PROBAND' }, { sample_id: 'MOTHER' }] as ApiFamilyMember[];

const openEvidence = (locus: ApiRepeatExpansionRow) => {
  render(<RepeatAlleleEvidence row={locus} members={MEMBERS} />);
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  const fold = screen.getByText('Allele evidence').closest('details') as HTMLDetailsElement;
  fold.open = true;
  fireEvent(fold, new Event('toggle'));
  return screen.getByRole('table', { name: 'Allele evidence of HTT' });
};

const cells = (table: HTMLElement) =>
  within(table)
    .getAllByRole('row')
    .slice(1)
    .map((line) => within(line).getAllByRole('cell').slice(0, 6).map((cell) => cell.textContent));

describe('RepeatAlleleEvidence', () => {
  it('shows what each count rests on, and a dash for what TRGT does not give', () => {
    const table = openEvidence(
      row({
        PROBAND: [
          allele({ repeat_count: 17, trgt_repeat_count: 18, bp_length: 54 }),
          allele({
            repeat_count: 1000,
            trgt_repeat_count: 1000,
            bp_length: 3000,
            length_range: '2900-3150',
            support_reads: 4,
            purity: 0.984,
            methylation: 0,
          }),
        ],
      }),
    );
    expect(cells(table)).toEqual([
      ['17 (TRGT 18)', '—', '54 bp', '—', '—', '—'],
      ['1000', '—', '3,000 bp (2900–3150)', '4', '98 %', '0 %'],
    ]);
    // A member without a call at the locus has no row.
    expect(within(table).getAllByRole('rowheader').map((cell) => cell.textContent)).toEqual(['PROBAND']);
    expect(screen.getByText(/none of these values changes the status/)).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Motif colours' })).not.toBeInTheDocument();
  });

  it('gives each allele of a child the parent it fits', () => {
    const locus = row({
      PROBAND: [
        allele({ repeat_count: 15, bp_length: 45, parents: [{ role: 'father', match: 'fits', repeat_count: 15, bp_length: 45 }] }),
        allele({ repeat_count: 40, bp_length: 120, parents: [] }),
      ],
      MOTHER: [allele({ repeat_count: 17, bp_length: 51, parents: null })],
    });
    locus.calls.PROBAND.parental_fit = { compared_with: ['mother', 'father'], result: 'does_not_fit' };

    const table = openEvidence(locus);
    expect(within(table).getAllByRole('columnheader').map((heading) => heading.textContent).slice(0, 3)).toEqual([
      'Sample',
      'Repeats',
      'Parent',
    ]);
    expect(cells(table).map(([count, parent]) => [count, parent])).toEqual([
      ['15', 'father'],
      ['40', 'neither'],
      ['17', '—'],
    ]);
  });

  it('draws where each motif lies, a motif in the same colour in every allele', () => {
    openEvidence(
      row({
        PROBAND: [
          allele({
            bp_length: 130,
            motif_spans: [
              { motif: 'CAG', start: 0, end: 120 },
              { motif: 'CAA', start: 120, end: 126 },
            ],
          }),
        ],
        // Here CAA comes first and is the longest: it keeps the colour the locus gives it.
        MOTHER: [
          allele({
            bp_length: 60,
            motif_spans: [
              { motif: 'CAA', start: 0, end: 30 },
              { motif: 'CAG', start: 30, end: 42 },
              { motif: 'CCG', start: 42, end: 51 },
              { motif: 'CCT', start: 51, end: 54 },
              { motif: 'GTT', start: 54, end: 60 },
            ],
          }),
        ],
      }),
    );
    const [proband, mother] = screen.getAllByRole('img');
    // Its last four bases match no motif: the bar runs over the allele's length.
    expect(proband).toHaveAccessibleName('Motifs by position: CAG 1–120, CAA 121–126');
    expect(proband).toHaveAttribute('viewBox', '0 0 130 1');
    const classes = (bar: HTMLElement) =>
      Array.from(bar.querySelectorAll('rect')).map((rect) => rect.getAttribute('class'));
    expect(classes(proband)).toEqual(['repeat-motif--1', 'repeat-motif--2']);
    expect(classes(mother)).toEqual([
      'repeat-motif--2',
      'repeat-motif--1',
      'repeat-motif--3',
      'repeat-motif--other',
      'repeat-motif--other',
    ]);
    // The colours in order; the motifs that share one are named together.
    const legend = screen.getByRole('list', { name: 'Motif colours' });
    expect(within(legend).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'CAG',
      'CAA',
      'CCG',
      'GTT, CCT',
    ]);
  });
});
