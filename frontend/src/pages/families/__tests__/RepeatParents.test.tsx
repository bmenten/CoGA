import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { RepeatAlleleParentOut, SnapshotRepeatLocus } from '../../../lib/apiSchema.generated';
import type { ApiRepeatExpansionRow } from '../../../lib/apiTypes';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { SIGNED_REPEAT_EXPANSIONS } from '../../../test/signedAnalysisFixture';
import FamilyRepeatExpansionsPage from '../FamilyRepeatExpansionsPage';
import ReportedFindings, { reportedRepeatFinding, signedReportedFinding } from '../ReportedFindings';
import { AnalysisSections } from '../SignedAnalysisSections';
import { parseSignedReport } from '../signedReportRecord';
import { COMPLETE_SNAPSHOT } from './fixtures/completeSnapshot';

// Which parent each repeat allele of a child fits, where the user reads it (REQ-DIAG-016): under the
// child's call, counted in the page's header, and on the report, live and signed. The words themselves
// are tested in lib/__tests__/repeatParents.test.ts, the column in RepeatAlleleEvidence.test.tsx.

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));
vi.mock('../../../lib/reference', () => ({
  useProjectSummaries: () => ({ data: [] }),
  useFamilyReference: () => ({ assemblyName: 'GRCh38', projectId: undefined, isLoading: false }),
  formatResolvedReferenceLabel: () => 'GRCh38',
}));

const from = (role: 'mother' | 'father', match: RepeatAlleleParentOut['match'], count: number) => ({
  role,
  match,
  repeat_count: count,
  bp_length: count * 3,
});

type Alleles = [count: number, parents: RepeatAlleleParentOut[]][];
type Child = { result: 'fits' | 'does_not_fit'; status?: 'normal' | 'pathogenic'; alleles: Alleles };

const repeatCall = (sample: string, role: string, { result, status = 'normal', alleles }: Child) => ({
  sample,
  role,
  status,
  inheritance_reading: null,
  parental_fit: role === 'proband' || role === 'sibling' ? { compared_with: ['mother', 'father'], result } : null,
  alleles: alleles.map(([repeat_count, parents], index) => ({
    repeat_count,
    trgt_repeat_count: repeat_count,
    bp_length: repeat_count * 3,
    status: index ? status : 'normal',
    motif_spans: [],
    parents,
  })),
});

const locus = (gene: string, calls: Record<string, Child>, extra: object = {}) => ({
  locus_id: gene,
  gene,
  display_name: gene,
  disease: `${gene} disease`,
  chr: '9',
  start: 100,
  end: 130,
  motif: 'GAA',
  status: Object.values(calls).some((call) => call.status === 'pathogenic') ? 'pathogenic' : 'normal',
  calls: Object.fromEntries(
    Object.entries(calls).map(([sample, call]) => [sample, repeatCall(sample, sample.toLowerCase(), call)]),
  ),
  ...extra,
});

const FITS: Child = { result: 'fits', alleles: [[9, [from('mother', 'fits', 9)]], [12, [from('father', 'fits', 12)]]] };
const CHANGED: Child = {
  result: 'fits',
  status: 'pathogenic',
  alleles: [[12, [from('father', 'fits', 12)]], [800, [from('mother', 'changed', 700)]]],
};
const MISFIT: Child = { result: 'does_not_fit', alleles: [[15, [from('father', 'fits', 15)]], [40, []]] };

const CHANGED_WORDS = '800: changed from the mother’s 700';
const CHANGED_NOTE = 'An expanded allele can change length when it is passed on. A difference of one repeat can also be the measurement.';
const MISFIT_WORDS = '40: in neither parent';

const open = async (loci: object[], members: string[]) => {
  const samples = members.map((sample) => ({ sample_id: sample, role: sample.toLowerCase(), sex: 'female' }));
  const served: Record<string, object> = {
    '/families/F1': { family_id: 'F1', requests: [], requested_panels: [], members: samples, projects: [] },
    '/families/F1/repeat-expansions': { samples, loci },
  };
  apiMock.get.mockImplementation((url: string) => Promise.resolve({ data: served[url] ?? [] }));
  renderFamilyRoute('/families/:familyId/repeat-expansions', '/families/F1/repeat-expansions', <FamilyRepeatExpansionsPage />);
  fireEvent.click(await screen.findByLabelText('Aberrant only'));
};

/** The words under the members' calls at a locus. */
const details = (gene: string) =>
  Array.from(screen.getByRole('article', { name: `${gene} repeat` }).querySelectorAll('.variant-card-gtline-detail')).map(
    (line) => line.textContent,
  );

const fact = () => screen.queryByText('Alleles fit the parents')?.parentElement;

const tipOf = (words: string) => {
  fireEvent.focus(screen.getByText(words));
  return screen.getByRole('tooltip').textContent;
};

describe('the repeat page of a child with a parent', () => {
  beforeEach(() => apiMock.get.mockReset());

  it('says under the child’s call what there is to say, and nothing where all alleles are normal and fit', async () => {
    await open(
      [locus('FXN', { PROBAND: CHANGED }), locus('HTT', { PROBAND: MISFIT }), locus('TBP', { PROBAND: FITS })],
      ['PROBAND', 'MOTHER'],
    );

    expect(details('FXN')).toEqual([CHANGED_WORDS]);
    expect(details('HTT')).toEqual([MISFIT_WORDS]);
    expect(details('TBP')).toEqual([]);
    // The status, and its colour, stay the call's.
    expect(screen.getByRole('article', { name: 'HTT repeat' }).querySelector('.variant-card-chip')).toBeNull();
    expect(screen.queryByText(/de novo/i)).toBeNull();
    // What it leaves open, by keyboard too.
    expect(screen.getByText(MISFIT_WORDS)).toHaveAttribute('tabindex', '0');
    expect(tipOf(MISFIT_WORDS)).toMatch(/a parent’s long allele that was not read, a new change, a sample mix-up/);
  });

  it('counts in its header the loci whose alleles fit, and names the others on focus', async () => {
    await open(
      [locus('FXN', { PROBAND: CHANGED }), locus('HTT', { PROBAND: MISFIT }), locus('TBP', { PROBAND: FITS })],
      ['PROBAND', 'MOTHER'],
    );

    expect(fact()).toHaveTextContent(/^Alleles fit the parents2 of 3 loci$/);
    expect(tipOf('2 of 3 loci')).toBe(
      'No fit: HTT. A check on the repeat file, not a verdict: short, common alleles often fit unrelated people by chance.',
    );
  });

  it('counts each child of a family apart', async () => {
    await open([locus('HTT', { PROBAND: MISFIT, SIBLING: FITS })], ['SIBLING', 'PROBAND']);

    expect(fact()).toHaveTextContent('PROBAND 0 of 1 loci · SIBLING 1 of 1 loci');
  });

  it('counts nothing in a family without a child and a parent to compare', async () => {
    await open([locus('HTT', { MOTHER: { ...FITS } })], ['MOTHER']);

    expect(fact()).toBeUndefined();
    expect(details('HTT')).toEqual([]);
  });
});

// The proband's FXN call in the record: 12 from the father and 800, his mother's 700 changed.
const [HTT] = SIGNED_REPEAT_EXPANSIONS.loci;
const signedLocus = (gene: string, { result, status = 'normal', alleles }: Child): SnapshotRepeatLocus => ({
  ...HTT,
  locus_id: gene,
  gene,
  status,
  calls: [
    {
      ...HTT.calls[0],
      status,
      parental_fit: { compared_with: ['mother', 'father'], result },
      alleles: alleles.map(([repeat_count, parents], index) => ({
        ...HTT.calls[0].alleles[index],
        repeat_count,
        trgt_repeat_count: repeat_count,
        bp_length: repeat_count * 3,
        length_range: null,
        support_reads: null,
        purity: null,
        status: index ? status : 'normal',
        parents,
      })),
    },
  ],
});

describe('the report of a child with a parent', () => {
  const live = () =>
    reportedRepeatFinding(
      locus('FXN', { PROBAND: CHANGED }, { review: { tags: ['report'] } }) as unknown as ApiRepeatExpansionRow,
      ['PROBAND'],
    )!;
  const signed = () => {
    const [review] = parseSignedReport({
      ...COMPLETE_SNAPSHOT,
      repeat_expansion_reviews: [
        {
          key: 'FXN', classification: null, classification_label: null, tags: ['report'], reported: true, note: null,
          reviewed_by: null, reviewed_at: null, drift: { status: 'unchanged', changes: [] },
          evidence_snapshot: { captured_at: '2026-10-15T09:00:00+00:00', evidence: signedLocus('FXN', CHANGED) },
        },
      ],
    }).findingReviews.reviews;
    return signedReportedFinding(review)!;
  };

  it.each([
    ['live', live],
    ['signed', signed],
  ])('says it beside the call on the %s report, and prints what it leaves open', (_report, finding) => {
    render(<ReportedFindings findings={[finding()]} />);

    expect(screen.getByText(/^PROBAND:/)).toHaveTextContent(`PROBAND: 12 / 800 — Pathogenic · ${CHANGED_WORDS}`);
    expect(screen.getByText(CHANGED_NOTE)).toBeInTheDocument();
  });

  it('shows the frozen reading with every call of the signed record, and the count of loci that fit', () => {
    const record = parseSignedReport({
      ...COMPLETE_SNAPSHOT,
      repeat_expansions: {
        ...SIGNED_REPEAT_EXPANSIONS,
        loci: [signedLocus('FXN', CHANGED), signedLocus('HTT', MISFIT), signedLocus('TBP', FITS)],
      },
    });
    render(<AnalysisSections record={record} version={1} signedBy="lab-signer" />);

    const section = screen.getByRole('heading', { name: 'Repeat expansions' }).closest('section') as HTMLElement;
    expect(section).toHaveTextContent(
      'The alleles of PROBAND fitted the parents’ at 2 of 3 loci. No fit: HTT. A check on the repeat file, not a verdict',
    );
    const [fxn, htt, tbp] = within(section).getAllByRole('listitem');
    expect(fxn).toHaveTextContent(`PROBAND 0/1: 12, 800 repeats — Pathogenic · ${CHANGED_WORDS}. Count correction`);
    expect(fxn).toHaveTextContent('Alleles: PROBAND 12: 36 bp, parent: father; 800: 2,400 bp, parent: mother.');
    expect(htt).toHaveTextContent(`PROBAND 0/1: 15, 40 repeats — Normal · ${MISFIT_WORDS}. Count correction`);
    expect(tbp).toHaveTextContent('PROBAND 0/1: 9, 12 repeats — Normal. Count correction');
    expect(within(section).getByText(CHANGED_NOTE)).toBeInTheDocument();
    expect(within(section).getByText(/^Alleles that do not fit the parents: /)).toBeInTheDocument();
  });

  it('says nothing of the parents in a record without a child to compare', () => {
    const record = parseSignedReport({ ...COMPLETE_SNAPSHOT, repeat_expansions: SIGNED_REPEAT_EXPANSIONS });
    render(<AnalysisSections record={record} version={1} signedBy="lab-signer" />);

    const section = screen.getByRole('heading', { name: 'Repeat expansions' }).closest('section') as HTMLElement;
    expect(section).not.toHaveTextContent(/parent/i);
  });
});
