import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { SnapshotRepeatLocus } from '../../../lib/apiSchema.generated';
import type { ApiRepeatExpansionRow, ApiRepeatInheritanceReading } from '../../../lib/apiTypes';
import type { RepeatCallReading } from '../../../lib/repeatStatus';
import { SIGNED_REPEAT_EXPANSIONS } from '../../../test/signedAnalysisFixture';
import RepeatCallStatus from '../RepeatCallStatus';
import ReportedFindings, { reportedRepeatFinding, signedReportedFinding } from '../ReportedFindings';
import SignedRepeatLocus from '../SignedRepeatLocus';
import type { SignedFindingReview } from '../signedReportRecord';

// A pathogenic repeat call with what its alleles say at the locus's inheritance: one of two alleles at
// a recessive locus is amber, any other pathogenic call red, in the same words on the live report,
// the signed one and the signed record's list of every call (REQ-DIAG-004).

const ONE_OF_TWO = 'One of two alleles (recessive disease)';
const SECOND_HIT =
  'This disease is recessive: one expansion alone does not explain it. A second hit on the other allele (another kind of variant, a deletion) is not looked for here.';

const pathogenic = (inheritance_reading: ApiRepeatInheritanceReading | null): RepeatCallReading => ({
  status: 'pathogenic',
  inheritance_reading,
});

const chips = (container: HTMLElement) =>
  Array.from(container.querySelectorAll('.variant-card-chip')).map((chip) => [
    chip.textContent,
    /--(critical|warning)/.exec(chip.className)?.[1],
  ]);

describe('a pathogenic repeat call', () => {
  it.each([
    ['one_of_two', ONE_OF_TWO, 'warning'],
    ['biallelic', 'Both alleles', 'critical'],
    ['hemizygous', 'Hemizygous', 'critical'],
    ['heterozygous', 'Heterozygous (X-linked)', 'critical'],
    ['unresolved', 'Second allele not resolved', 'critical'],
  ] as const)('that reads %s says so beside its status', (reading, words, tone) => {
    const { container } = render(<RepeatCallStatus call={pathogenic(reading)} />);

    expect(container).toHaveTextContent(new RegExp(`^Pathogenic ${words.replace(/[()]/g, '\\$&')}$`));
    expect(chips(container)).toEqual([['Pathogenic', tone]]);
    // Never the word for a status CoGA does not give.
    expect(container).not.toHaveTextContent(/carrier/i);
  });

  it('without a reading, at a dominant locus, is red and says no more', () => {
    const { container } = render(<RepeatCallStatus call={pathogenic(null)} />);

    expect(container).toHaveTextContent(/^Pathogenic$/);
    expect(chips(container)).toEqual([['Pathogenic', 'critical']]);
  });

  it('says on hover or focus that one expansion does not explain the disease', () => {
    render(<RepeatCallStatus call={pathogenic('one_of_two')} />);

    fireEvent.focus(screen.getByText(ONE_OF_TWO));
    expect(screen.getByRole('tooltip')).toHaveTextContent(SECOND_HIT);
  });
});

// A mother's FXN call: 9 and 800 repeats.
const [HTT] = SIGNED_REPEAT_EXPANSIONS.loci;
const fxn = (readings: Record<string, ApiRepeatInheritanceReading>): SnapshotRepeatLocus => ({
  ...HTT,
  locus_id: 'FRDA_FXN',
  gene: 'FXN',
  disease: 'Friedreich ataxia',
  inheritance: 'AR',
  motif: 'AAG',
  thresholds: { ...HTT.thresholds, intermediate_min: 34, pathogenic_min: 56 },
  count_units: { count_offset: 0, reason: null, updated_by: null, updated_at: null },
  calls: Object.entries(readings).map(([sample, inheritance_reading]) => ({
    ...HTT.calls[0],
    sample,
    inheritance_reading,
    alleles: HTT.calls[0].alleles.map((allele, index) => ({
      ...allele,
      repeat_count: [9, 800][index],
      trgt_repeat_count: [9, 800][index],
      bp_length: null,
      length_range: null,
      support_reads: null,
      purity: null,
    })),
  })),
});

describe('a repeat locus of the signed record', () => {
  it('gives its inheritance, and each call’s status with its reading', () => {
    const { container } = render(<SignedRepeatLocus locus={fxn({ MOTHER: 'one_of_two' })} />);

    expect(container).toHaveTextContent(
      `FXN (FRDA_FXN), Friedreich ataxia: Pathogenic (inheritance AR; grey zone from 34, pathogenic from 56; motif AAG). MOTHER 0/1: 9, 800 repeats — Pathogenic ${ONE_OF_TWO}. Count correction: none (no QA record).`,
    );
    // The locus and the call, both amber.
    expect(chips(container)).toEqual([
      ['Pathogenic', 'warning'],
      ['Pathogenic', 'warning'],
    ]);
  });

  it('is red as soon as one call is more than one of two alleles', () => {
    const { container } = render(<SignedRepeatLocus locus={fxn({ MOTHER: 'one_of_two', PROBAND: 'biallelic' })} />);

    expect(container).toHaveTextContent(
      `MOTHER 0/1: 9, 800 repeats — Pathogenic ${ONE_OF_TWO}; PROBAND 0/1: 9, 800 repeats — Pathogenic Both alleles.`,
    );
    expect(chips(container)).toEqual([
      ['Pathogenic', 'critical'],
      ['Pathogenic', 'warning'],
      ['Pathogenic', 'critical'],
    ]);
  });

  it('without a call says its correction alone', () => {
    const { container } = render(<SignedRepeatLocus locus={{ ...HTT, status: 'normal', inheritance: null, calls: [] }} />);

    expect(container).toHaveTextContent(
      'HTT (HD_HTT), Huntington disease: Normal (grey zone from 27, pathogenic from 36; motif CAG). Count correction: none — Report 7 (qa-lead, 2026-10-15 09:00 UTC).',
    );
    expect(chips(container)).toEqual([]);
  });
});

describe('a repeat locus marked Report', () => {
  const locus = fxn({ MOTHER: 'one_of_two', PROBAND: 'unresolved' });

  const live = () =>
    reportedRepeatFinding(
      {
        locus_id: locus.locus_id,
        display_name: 'FXN',
        disease: locus.disease,
        review: { tags: ['report'] },
        calls: Object.fromEntries(locus.calls.map((call) => [call.sample, call])),
      } as unknown as ApiRepeatExpansionRow,
      ['PROBAND', 'MOTHER'],
    )!;
  const signed = () =>
    signedReportedFinding({
      kind: 'repeat',
      key: locus.locus_id,
      gene: 'FXN',
      disease: locus.disease,
      reported: true,
      tags: ['report'],
      classification: null,
      classificationLabel: null,
      note: null,
      reviewedBy: null,
      reviewedAt: null,
      drift: { status: 'unchanged', changes: [] },
      calls: ['PROBAND', 'MOTHER'].map((sample) => ({
        sample,
        call: '9 / 800',
        status: 'pathogenic',
        inheritanceReading: sample === 'MOTHER' ? 'one_of_two' : 'unresolved',
        parentRemarks: [],
      })),
    } satisfies SignedFindingReview)!;

  it.each([
    ['live', live],
    ['signed', signed],
  ])('says it on the %s report, and prints what each reading leaves open', (_report, finding) => {
    const { container } = render(<ReportedFindings findings={[finding()]} />);

    expect(within(container).getAllByRole('listitem').slice(1).map((call) => call.textContent)).toEqual([
      'PROBAND: 9 / 800 — Pathogenic Second allele not resolved',
      `MOTHER: 9 / 800 — Pathogenic ${ONE_OF_TWO}`,
    ]);
    expect(chips(container)).toEqual([
      ['Pathogenic', 'critical'],
      ['Pathogenic', 'warning'],
    ]);
    expect(screen.getByText(`${ONE_OF_TWO}: ${SECOND_HIT}`)).toBeInTheDocument();
    expect(screen.getByText(/^Second allele not resolved: CoGA cannot tell/)).toBeInTheDocument();
  });
});
