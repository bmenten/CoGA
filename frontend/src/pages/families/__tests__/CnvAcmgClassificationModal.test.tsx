// CNV ACMG (ClinGen 2019) classification modal — REQ-CLASS-006 / REQ-UI-003 (risk H3).
// Decision support, not an autoclassifier: criteria are overridable, the kind
// (loss/gain) drives the applicable criteria, the classification recomputes from
// the selections, and Save emits a payload reflecting them.

import { fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { CNV_GAIN_CRITERIA, CNV_LOSS_CRITERIA, type CnvCriterionDef } from '../../../lib/cnvAcmg';
import CnvAcmgClassificationModal from '../CnvAcmgClassificationModal';
import { FamilyReadOnlyContext } from '../../../lib/familyAccess';
import type { StructuralVariant, StructuralVariantReviewSavePayload } from '../structuralVariantSearch';
import { MemoryRouter } from 'react-router';
import { earlierClassification, earlierClassifications } from '../../../test/earlierClassifications';
import { renderWithQueries } from '../../../test/renderWithQueries';
import { svParentDepth, svParentOf } from '../../../test/svParents';
import { cnvDosage, review, structuralVariant, svGeneLocation, svGeneOverlap } from '../../../test/variants';

// The gene's conditions, which the dialog offers: none unless a test gives them.
vi.mock('../../../lib/api', () => ({ default: { get: vi.fn(async () => ({ data: [] })) } }));

// The protein-coding genes an SV overlaps by the assembly's transcripts, as the SV page serves
// them (`gene_location`), each over an exon, with the server's count of them (`gene_count`): what
// the suggestions read. The caller's own list (`gene_symbols`) is never read for them.
const overExons = (...genes: string[]): Partial<StructuralVariant> => ({
  gene_count: genes.length,
  gene_location: svGeneLocation(
    'exonic',
    genes.map((gene) => svGeneOverlap(gene, { exons: [1], exon_count: 3 })),
  ),
});
const overGenes = (count: number): Partial<StructuralVariant> =>
  overExons(...Array.from({ length: count }, (_value, index) => `GENE${index + 1}`));

const variant: StructuralVariant = structuralVariant({
  id: 'DEL-1-1000-2000000',
  chr: 'chr1',
  start: 1000,
  end: 2000000,
  length: 1999000,
  type: 'DEL',
  gene: 'GENEX',
  ...overExons('GENEX'),
  cnv_dosage: cnvDosage(),
  genotypes: [],
});

const noop = vi.fn(async () => undefined);

// A 30-gene deletion in a constrained gene. As a loss, 25–34 genes are 3B (+0.45), marked and
// unticked as every row that carries points is, and the pLI marks 2H, which asks for two
// predictors. As a gain, 30 genes are 3A (0) and 2H is not suggested.
const CONSTRAINED_GENE_NOTE = 'Hits an exon of GENE1 (pLI 0.990).';
const TWO_PREDICTORS_ASKED = 'The pLI is one haploinsufficiency predictor: 2H asks for two or more.';
const THIRTY_GENES = "30 protein-coding genes with an exon hit, by the assembly's transcripts.";
const FORTY_GENES = "40 protein-coding genes with an exon hit, by the assembly's transcripts.";
const constrained = cnvDosage({ constrained_genes: [{ gene: 'GENE1', pli: 0.99 }] });
const constrainedDeletion: StructuralVariant = { ...variant, ...overGenes(30), cnv_dosage: constrained };

const criterionBox = (code: string) => screen.getByRole('checkbox', { name: new RegExp(`^${code}:`) });
const criterionRow = (code: string) => criterionBox(code).closest('.cnv-criterion-row') as HTMLElement;
// What CoGA suggests without scoring it, named above the sections.
const suggested = () =>
  screen
    .queryAllByRole('listitem')
    .filter((item) => item.closest('.cnv-suggestions'))
    .map((item) => item.textContent);

type SavedCnvScoring = NonNullable<StructuralVariantReviewSavePayload['cnv_acmg']>;

// What the server makes of a saved scoring (cnv_acmg_points, from which the dialog's tables
// are generated): each criterion of the kind once, its points kept within the criterion's
// range, the accepted ones summed to two decimals.
const serverRescoring = (scoring: SavedCnvScoring, catalogue: CnvCriterionDef[]) => {
  const byCode = new Map(catalogue.map((def) => [def.code, def]));
  const total = scoring.criteria
    .filter((criterion) => criterion.accepted)
    .reduce((sum, criterion) => {
      const def = byCode.get(criterion.code);
      return def ? sum + Math.max(def.minPoints, Math.min(def.maxPoints, criterion.points)) : sum;
    }, 0);
  return {
    codes: scoring.criteria.map((criterion) => criterion.code),
    outOfRange: scoring.criteria
      .filter((criterion) => {
        const def = byCode.get(criterion.code);
        return !def || criterion.points < def.minPoints || criterion.points > def.maxPoints;
      })
      .map((criterion) => `${criterion.code} ${criterion.points}`),
    pointTotal: Math.round(total * 100) / 100,
  };
};

describe('CnvAcmgClassificationModal', () => {
  it('renders the ClinGen decision-support header and confirm-before-use disclaimer', () => {
    renderWithQueries(<CnvAcmgClassificationModal variant={variant} onClose={vi.fn()} onSave={noop} />);

    expect(screen.getByText(/ClinGen CNV classification/i)).toBeInTheDocument();
    expect(screen.getByText(/Confirm every criterion before clinical use/i)).toBeInTheDocument();
  });

  it('names the caller’s gene in its title, marked as such where another gene heads the card', () => {
    const { unmount } = renderWithQueries(<CnvAcmgClassificationModal variant={variant} onClose={vi.fn()} onSave={noop} />);
    // On an assembly without transcripts the card is headed by the caller's gene too.
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(/· GENEX$/);
    unmount();
    const ranked = { ...variant, gene_location: svGeneLocation('exonic', [svGeneOverlap('GENEY', { exons: [1] })]) };
    renderWithQueries(<CnvAcmgClassificationModal variant={ranked} onClose={vi.fn()} onSave={noop} />);
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('· GENEX (caller’s gene)');
  });

  it('defaults the kind to loss for a deletion and lets it be switched to gain', async () => {
    renderWithQueries(<CnvAcmgClassificationModal variant={variant} onClose={vi.fn()} onSave={noop} />);

    const select = screen.getByRole('combobox', { name: 'CNV type' }) as HTMLSelectElement;
    expect(select.value).toBe('loss');

    await userEvent.selectOptions(select, 'gain');
    expect(select.value).toBe('gain');
  });

  it('opens a tandem duplication on gain, without the loss criterion 2H', () => {
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{ ...variant, id: 'DUP-1', type: 'DUP:TANDEM', cnv_dosage: cnvDosage({ change: 'gain' }) }}
        onClose={vi.fn()}
        onSave={noop}
      />,
    );

    expect((screen.getByRole('combobox', { name: 'CNV type' }) as HTMLSelectElement).value).toBe('gain');
    // 2H of a loss (haploinsufficiency predictors) is not suggested: the gain's own 2H is
    // unmarked, without the constrained-gene note and without what the loss's 2H asks.
    expect(criterionBox('2H')).not.toBeChecked();
    expect(within(criterionRow('2H')).queryByLabelText('Auto-suggested')).not.toBeInTheDocument();
    expect(within(criterionRow('2H')).getByPlaceholderText('Note')).toHaveValue('');
    expect(screen.queryByText(TWO_PREDICTORS_ASKED)).not.toBeInTheDocument();
  });

  it('opens a CNV on the copy change the server reads from its copy numbers', () => {
    // A CNV names no direction in its type: three copies in its carrier are a gain, and a loss's
    // 2H is not suggested for it.
    const cnv = { ...variant, id: 'CNV-1', type: 'CNV', cnv_dosage: constrained };
    const { unmount } = renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{ ...cnv, copy_change: 'gain', cnv_dosage: cnvDosage({ change: 'gain' }) }}
        onClose={vi.fn()}
        onSave={noop}
      />,
    );
    expect((screen.getByRole('combobox', { name: 'CNV type' }) as HTMLSelectElement).value).toBe('gain');
    expect(within(criterionRow('2H')).getByPlaceholderText('Note')).toHaveValue('');
    unmount();

    renderWithQueries(<CnvAcmgClassificationModal variant={{ ...cnv, copy_change: 'loss' }} onClose={vi.fn()} onSave={noop} />);
    expect((screen.getByRole('combobox', { name: 'CNV type' }) as HTMLSelectElement).value).toBe('loss');
    expect(within(criterionRow('2H')).getByPlaceholderText('Note')).toHaveValue(CONSTRAINED_GENE_NOTE);
  });

  it('opens a saved classification on the kind it was scored as, whatever the copy change', () => {
    const saved = review({ variant_id: 'CNV-2', cnv_acmg: { kind: 'loss', criteria: [] } });
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{ ...variant, id: 'CNV-2', type: 'CNV', copy_change: 'gain', review: saved }}
        onClose={vi.fn()}
        onSave={noop}
      />,
    );
    expect((screen.getByRole('combobox', { name: 'CNV type' }) as HTMLSelectElement).value).toBe('loss');
  });

  it("scores a deletion switched to gain with the gain's own suggestions", async () => {
    let saved: StructuralVariantReviewSavePayload | undefined;
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={constrainedDeletion}
        onClose={vi.fn()}
        onSave={async (payload) => {
          saved = payload;
        }}
      />,
    );
    // As a loss: 1A ticked, its 3B and 2H marked with their notes but not ticked, and both named
    // on top of the dialog, which opens at 0.00 whatever CoGA read.
    expect(criterionBox('1A')).toBeChecked();
    expect(criterionBox('3B')).not.toBeChecked();
    expect(within(criterionRow('3B')).getByPlaceholderText('Note')).toHaveValue(THIRTY_GENES);
    expect(suggested()).toEqual([`2H (+0.15): ${CONSTRAINED_GENE_NOTE}`, `3B (+0.45): ${THIRTY_GENES}`]);
    expect(criterionBox('2H')).not.toBeChecked();
    expect(within(criterionRow('2H')).getByLabelText('Auto-suggested')).toBeInTheDocument();
    expect(within(criterionRow('2H')).getByPlaceholderText('Note')).toHaveValue(CONSTRAINED_GENE_NOTE);
    // What 2H asks beyond the pLI stands under its row, and under no other.
    expect(within(criterionRow('2H')).getByText(TWO_PREDICTORS_ASKED)).toBeInTheDocument();
    expect(screen.getAllByText(TWO_PREDICTORS_ASKED)).toHaveLength(1);
    expect(screen.getByText('0.00 pts')).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'CNV type' }), 'gain');

    // As a gain: the 30 genes are 3A, and neither the loss's 3B nor its 2H and note come along.
    expect(criterionBox('3A')).toBeChecked();
    expect(within(criterionRow('3A')).getByPlaceholderText('Note')).toHaveValue(THIRTY_GENES);
    expect(suggested()).toEqual([]);
    expect(criterionBox('3B')).not.toBeChecked();
    expect(criterionBox('2H')).not.toBeChecked();
    expect(within(criterionRow('2H')).queryByLabelText('Auto-suggested')).not.toBeInTheDocument();
    expect(within(criterionRow('2H')).getByPlaceholderText('Note')).toHaveValue('');
    expect(screen.queryByText(TWO_PREDICTORS_ASKED)).not.toBeInTheDocument();
    expect(screen.getByText('0.00 pts')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));

    const scoring = saved?.cnv_acmg as SavedCnvScoring;
    expect(scoring.kind).toBe('gain');
    const sent = Object.fromEntries(scoring.criteria.map((criterion) => [criterion.code, criterion]));
    expect(sent['3A']).toEqual({
      code: '3A',
      points: 0,
      accepted: true,
      evidence: THIRTY_GENES,
      pmids: [],
      auto_suggested: true,
    });
    expect(sent['3B']).toEqual({ code: '3B', points: 0.45, accepted: false, evidence: undefined, pmids: [], auto_suggested: false });
    expect(sent['2H']).toEqual({ code: '2H', points: 0, accepted: false, evidence: undefined, pmids: [], auto_suggested: false });
    expect(scoring.point_total).toBe(0);
    expect(scoring.classification).toBe('VUS - class 3');
    expect(saved?.classification).toBe('VUS - class 3');
    // The server keeps every value sent and recomputes the same total.
    expect(serverRescoring(scoring, CNV_GAIN_CRITERIA)).toEqual({
      codes: CNV_GAIN_CRITERIA.map((def) => def.code),
      outOfRange: [],
      pointTotal: 0,
    });
  });

  it("scores a duplication switched to loss with the loss's own suggestions", async () => {
    let saved: StructuralVariantReviewSavePayload | undefined;
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{
          ...constrainedDeletion,
          id: 'DUP-1',
          type: 'DUP',
          ...overGenes(40),
          cnv_dosage: cnvDosage({ change: 'gain' }),
        }}
        onClose={vi.fn()}
        onSave={async (payload) => {
          saved = payload;
        }}
      />,
    );
    // As a gain, 40 genes are 3B (35–49): marked, not ticked, and named on top.
    expect(criterionBox('3B')).not.toBeChecked();
    expect(suggested()).toEqual([`3B (+0.45): ${FORTY_GENES}`]);
    expect(screen.getByText('0.00 pts')).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'CNV type' }), 'loss');

    // As a loss, 40 genes are 3C (35 or more), which alone would be Likely pathogenic: it is not
    // ticked, so the dialog still stands at 0.00. CoGA reads the SV as a gain, so section 2 suggests
    // nothing for a loss, and says so.
    expect(criterionBox('3C')).not.toBeChecked();
    expect(criterionBox('3B')).not.toBeChecked();
    expect(criterionBox('2H')).not.toBeChecked();
    expect(suggested()).toEqual([`3C (+0.90): ${FORTY_GENES}`]);
    expect(within(criterionRow('2H')).getByPlaceholderText('Note')).toHaveValue('');
    expect(
      screen.getByText('CoGA reads this SV as a gain: it suggests nothing in this section for a loss.'),
    ).toBeInTheDocument();
    expect(screen.getByText('0.00 pts')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));

    const scoring = saved?.cnv_acmg as SavedCnvScoring;
    expect(scoring.kind).toBe('loss');
    expect(scoring.criteria.filter((criterion) => criterion.accepted).map((criterion) => criterion.code)).toEqual([
      '1A',
    ]);
    // A marked row is saved unticked, with CoGA's note and as auto-suggested, so the audit trail
    // and the signed view show what CoGA suggested and the evaluator did not take.
    expect(scoring.criteria.find((criterion) => criterion.code === '3C')).toEqual({
      code: '3C',
      points: 0.9,
      accepted: false,
      evidence: FORTY_GENES,
      pmids: [],
      auto_suggested: true,
    });
    expect(scoring.point_total).toBe(0);
    expect(scoring.classification).toBe('VUS - class 3');
    expect(serverRescoring(scoring, CNV_LOSS_CRITERIA)).toEqual({
      codes: CNV_LOSS_CRITERIA.map((def) => def.code),
      outOfRange: [],
      pointTotal: 0,
    });
  });

  it('keeps what was changed by hand in the kind it was changed in', async () => {
    let saved: StructuralVariantReviewSavePayload | undefined;
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={constrainedDeletion}
        onClose={vi.fn()}
        onSave={async (payload) => {
          saved = payload;
        }}
      />,
    );
    // On loss: tick the suggested 3B and 2H, and score 4A with a note.
    await userEvent.click(criterionBox('3B'));
    await userEvent.click(criterionBox('2H'));
    await userEvent.click(criterionBox('4A'));
    fireEvent.change(within(criterionRow('4A')).getByRole('spinbutton'), { target: { value: '0.45' } });
    fireEvent.change(within(criterionRow('4A')).getByPlaceholderText('Note'), {
      target: { value: 'Reported de novo case.' },
    });

    // On gain, none of it: 4A unticked at 0 without the note, and the gain's own 2H unticked.
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'CNV type' }), 'gain');
    expect(criterionBox('4A')).not.toBeChecked();
    expect(within(criterionRow('4A')).getByRole('spinbutton')).toHaveValue(0);
    expect(within(criterionRow('4A')).getByPlaceholderText('Note')).toHaveValue('');
    expect(criterionBox('2H')).not.toBeChecked();
    // A change on gain stays on gain.
    await userEvent.click(criterionBox('5A'));

    // Back on loss, the loss's changes are as they were left, and the gain's 5A is not there.
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'CNV type' }), 'loss');
    expect(criterionBox('3B')).toBeChecked();
    expect(criterionBox('2H')).toBeChecked();
    expect(criterionBox('4A')).toBeChecked();
    expect(within(criterionRow('4A')).getByRole('spinbutton')).toHaveValue(0.45);
    expect(within(criterionRow('4A')).getByPlaceholderText('Note')).toHaveValue('Reported de novo case.');
    expect(criterionBox('5A')).not.toBeChecked();

    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));

    const scoring = saved?.cnv_acmg as SavedCnvScoring;
    expect(scoring.kind).toBe('loss');
    const sent = Object.fromEntries(scoring.criteria.map((criterion) => [criterion.code, criterion]));
    // The dialog lists a suggestion the evaluator took as ticked.
    expect(suggested()).toEqual([`2H (+0.15): ${CONSTRAINED_GENE_NOTE} Ticked.`, `3B (+0.45): ${THIRTY_GENES} Ticked.`]);
    // A ticked 2H is saved with what CoGA read, not with what the criterion asks beyond it.
    expect(sent['2H']).toEqual({
      code: '2H',
      accepted: true,
      points: 0.15,
      evidence: CONSTRAINED_GENE_NOTE,
      pmids: [],
      auto_suggested: true,
    });
    expect(JSON.stringify(saved)).not.toContain('asks for two');
    expect(sent['4A']).toMatchObject({ accepted: true, points: 0.45, evidence: 'Reported de novo case.' });
    expect(sent['5A']).toMatchObject({ accepted: false });
    // 1A (0) + 2H (+0.15) + 3B (+0.45) + 4A (+0.45).
    expect(scoring.point_total).toBe(1.05);
    expect(scoring.classification).toBe('Pathogenic - class 5');
    expect(serverRescoring(scoring, CNV_LOSS_CRITERIA).pointTotal).toBe(1.05);
  });

  it('ticks no row that carries points, and names every suggestion on top', async () => {
    // The owner's decision: a new classification opens at 0.00 (VUS), with what CoGA suggests
    // named above the sections, so that no suggestion is overlooked and no class is saved that
    // nobody chose. Only 1A and the gene-count tier of no points open ticked.
    let saved: StructuralVariantReviewSavePayload | undefined;
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{ ...constrainedDeletion, annotation_extra: { inheritance: 'de_novo' } }}
        onClose={vi.fn()}
        onSave={async (payload) => {
          saved = payload;
        }}
      />,
    );

    expect(screen.getByText('Suggested by CoGA, not scored until you tick it:')).toBeInTheDocument();
    expect(suggested()).toEqual([
      `2H (+0.15): ${CONSTRAINED_GENE_NOTE}`,
      `3B (+0.45): ${THIRTY_GENES}`,
      "5A: De novo by the parents' calls.",
    ]);
    expect(screen.getByText('0.00 pts')).toBeInTheDocument();
    const ticked = (screen.getAllByRole('checkbox') as HTMLInputElement[]).filter((box) => box.checked);
    expect(ticked.map((box) => box.getAttribute('aria-label'))).toEqual(['1A: ' + CNV_LOSS_CRITERIA[0].name]);

    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));
    expect(saved?.cnv_acmg?.point_total).toBe(0);
    expect(saved?.classification).toBe('VUS - class 3');
  });

  it("counts the genes of the assembly's transcripts, never the caller's gene list", async () => {
    // The caller lists 40 genes, non-coding and neighbouring ones among them; the SV hits an exon
    // of 5. The gene count is 3A (0–24), not the 3C (+0.90) the caller's list would give.
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{
          ...variant,
          ...overGenes(5),
          gene_symbols: Array.from({ length: 40 }, (_value, index) => `LISTED${index + 1}`),
        }}
        onClose={vi.fn()}
        onSave={noop}
      />,
    );

    expect(criterionBox('3A')).toBeChecked();
    expect(within(criterionRow('3A')).getByPlaceholderText('Note')).toHaveValue(
      "5 protein-coding genes with an exon hit, by the assembly's transcripts.",
    );
    expect(within(criterionRow('1A')).getByPlaceholderText('Note')).toHaveValue(
      'Overlaps an exon of GENE1, GENE2, GENE3 and 2 more genes.',
    );
    expect(suggested()).toEqual([]);
    expect(screen.getByText('0.00 pts')).toBeInTheDocument();
  });

  it('suggests no gene content and no gene count where the genes could not be read, and says so', () => {
    // The caller's list says nothing about which protein-coding genes the SV hits, so CoGA
    // suggests neither; silence would read as "no gene".
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{ ...variant, gene_count: null, gene_location: null, gene_symbols: ['GENEX'] }}
        onClose={vi.fn()}
        onSave={noop}
      />,
    );

    expect(
      screen.getByText(/CoGA could not read which protein-coding genes this SV hits.*count the genes yourself/s),
    ).toBeInTheDocument();
    ['1A', '1B', '3A', '3B', '3C'].forEach((code) => {
      expect(criterionBox(code)).not.toBeChecked();
      expect(within(criterionRow(code)).queryByLabelText('Auto-suggested')).not.toBeInTheDocument();
      expect(within(criterionRow(code)).getByPlaceholderText('Note')).toHaveValue('');
    });
  });

  it('names a suggestion of no points that a saved classification does not hold', async () => {
    // Saved as 1B when no gene was read over the SV; CoGA now places it over an exon of GENEX. The
    // classification reopens as saved, with 1B ticked, and the list says what CoGA reads now.
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{
          ...variant,
          review: review({
            variant_id: variant.id,
            cnv_acmg: {
              kind: 'loss',
              criteria: CNV_LOSS_CRITERIA.map((def) => ({
                code: def.code,
                points: def.defaultPoints,
                accepted: ['1B', '3A'].includes(def.code),
                evidence: null,
                pmids: [],
                auto_suggested: false,
              })),
              point_total: -0.6,
              classification: 'VUS - class 3',
            },
          }),
        }}
        onClose={vi.fn()}
        onSave={noop}
      />,
    );

    expect(criterionBox('1B')).toBeChecked();
    expect(criterionBox('1A')).not.toBeChecked();
    // 3A is ticked, as CoGA suggests: nothing to name.
    expect(suggested()).toEqual(['1A: Overlaps an exon of GENEX.']);

    await userEvent.click(criterionBox('1B'));
    await userEvent.click(criterionBox('1A'));
    expect(suggested()).toEqual([]);
  });

  it('marks a de novo SV on 5A without ticking it, and suggests nothing for an inherited one', () => {
    const withInheritance = (inheritance: string) => ({ ...variant, annotation_extra: { inheritance } });
    const { unmount } = renderWithQueries(
      <CnvAcmgClassificationModal variant={withInheritance('de_novo')} onClose={vi.fn()} onSave={noop} />,
    );
    // Its points depend on the phenotype and on whether parentage is confirmed: the row opens at 0.
    expect(criterionBox('5A')).not.toBeChecked();
    expect(within(criterionRow('5A')).getByLabelText('Auto-suggested')).toBeInTheDocument();
    expect(within(criterionRow('5A')).getByRole('spinbutton')).toHaveValue(0);
    expect(within(criterionRow('5A')).getByPlaceholderText('Note')).toHaveValue("De novo by the parents' calls.");
    expect(
      within(criterionRow('5A')).getByText('Score as the row of 4A to 4D that fits the phenotype, confirmed or assumed.'),
    ).toBeInTheDocument();
    expect(screen.getByText('0.00 pts')).toBeInTheDocument();
    unmount();

    renderWithQueries(<CnvAcmgClassificationModal variant={withInheritance('maternal')} onClose={vi.fn()} onSave={noop} />);
    ['5A', '5B', '5C', '5D', '5E', '5F', '5G', '5H'].forEach((code) => {
      expect(criterionBox(code)).not.toBeChecked();
      expect(within(criterionRow(code)).queryByLabelText('Auto-suggested')).not.toBeInTheDocument();
      expect(within(criterionRow(code)).getByPlaceholderText('Note')).toHaveValue('');
    });
  });

  it('shows what the parents show beside section 5, and ticks nothing on it', () => {
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{
          ...variant,
          source: 'hificnv',
          sv_parents: [
            svParentOf('mother', { depth: svParentDepth(-0.6, 40) }),
            svParentOf('father', { depth: svParentDepth(0.01, 40) }),
          ],
        }}
        onClose={vi.fn()}
        onSave={noop}
      />,
    );
    expect(
      screen.getByText(
        'No matching call in the parents. This does not show it is de novo. ' +
          'Depth in the parents (log2): mother −0.60 (40 bins), father +0.01 (40 bins).',
      ),
    ).toHaveClass('cnv-section-hint');
    ['5A', '5B', '5C', '5D', '5E', '5F', '5G', '5H'].forEach((code) => {
      expect(criterionBox(code)).not.toBeChecked();
      expect(within(criterionRow(code)).queryByLabelText('Auto-suggested')).not.toBeInTheDocument();
    });
  });

  it('does not save criteria that pass the maximum they share', async () => {
    const onSave = vi.fn(async () => undefined);
    renderWithQueries(<CnvAcmgClassificationModal variant={variant} onClose={vi.fn()} onSave={onSave} />);
    const points = (code: string) => within(criterionRow(code)).getByRole('spinbutton');
    const save = screen.getByRole('button', { name: /save classification/i });
    // The section says what its criteria share.
    expect(screen.getByText('4A–4C count at most +0.90 together.')).toBeInTheDocument();

    // Two de novo rows of 0.45 each are the maximum, and can be saved.
    await userEvent.click(criterionBox('4A'));
    fireEvent.change(points('4A'), { target: { value: '0.45' } });
    await userEvent.click(criterionBox('4B'));
    fireEvent.change(points('4B'), { target: { value: '0.45' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(save).toBeEnabled();

    // A third row passes it: the dialog says so beside Save, which names the reason, and does
    // not save.
    await userEvent.click(criterionBox('4C'));
    fireEvent.change(points('4C'), { target: { value: '0.15' } });
    const reason = '4A–4C count at most +0.90 together: lower their points or untick one before you save.';
    expect(screen.getByRole('alert')).toHaveTextContent(reason);
    expect(save).toBeDisabled();
    // The button names the reason itself, as it does for a reader.
    expect(save).toHaveAccessibleDescription(reason);
    fireEvent.click(save);
    expect(onSave).not.toHaveBeenCalled();

    // Unticked, the row counts for nothing.
    await userEvent.click(criterionBox('4C'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(save).toBeEnabled();
    expect(save).not.toHaveAttribute('title');
  });

  it('does not save two rows of which one applies', async () => {
    let saved: StructuralVariantReviewSavePayload | undefined;
    const onSave = vi.fn(async (payload: StructuralVariantReviewSavePayload) => {
      saved = payload;
    });
    // A 30-gene deletion opens with 1A ticked and the 3B of its gene count marked only.
    renderWithQueries(<CnvAcmgClassificationModal variant={{ ...variant, ...overGenes(30) }} onClose={vi.fn()} onSave={onSave} />);
    const save = screen.getByRole('button', { name: /save classification/i });
    // Each section says of which of its rows one applies.
    expect(screen.getByText('Only one of 1A and 1B applies.')).toBeInTheDocument();
    expect(screen.getByText('Only one of 3A–3C applies.')).toBeInTheDocument();
    expect(screen.getByText('Only one of 4F–4H applies.')).toBeInTheDocument();
    expect(criterionBox('1A')).toBeChecked();
    expect(criterionBox('3B')).not.toBeChecked();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(save).toBeEnabled();

    // The evaluator ticks the marked 3B and then 3C beside it: +1.35 and Pathogenic, where the
    // gene count gives +0.90. The dialog says so beside Save, which names the reason, and does
    // not save; it unticks neither row itself.
    await userEvent.click(criterionBox('3B'));
    await userEvent.click(criterionBox('3C'));
    expect(screen.getByText('+1.35 pts')).toBeInTheDocument();
    const oneTier = 'Only one of 3A–3C applies: leave one ticked before you save.';
    expect(screen.getByRole('alert')).toHaveTextContent(oneTier);
    expect(save).toBeDisabled();
    expect(save).toHaveAccessibleDescription(oneTier);
    fireEvent.click(save);
    expect(onSave).not.toHaveBeenCalled();
    expect(criterionBox('3B')).toBeChecked();
    expect(criterionBox('3C')).toBeChecked();

    // Unticking one of the two clears it.
    await userEvent.click(criterionBox('3B'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(save).toBeEnabled();
    expect(save).not.toHaveAttribute('title');

    // Both answers of section 1, and two segregation tiers (4F with 4G is the 0.45 the tables
    // print for the segregations, and still two tiers of one count): each is named.
    await userEvent.click(criterionBox('1B'));
    const oneAnswer = 'Only one of 1A and 1B applies: leave one ticked before you save.';
    expect(screen.getByRole('alert')).toHaveTextContent(oneAnswer);
    await userEvent.click(criterionBox('4F'));
    expect(screen.getByRole('alert')).toHaveTextContent(oneAnswer);
    await userEvent.click(criterionBox('4G'));
    const both = `${oneAnswer} Only one of 4F–4H applies: leave one ticked before you save.`;
    expect(screen.getByRole('alert')).toHaveTextContent(both);
    expect(save).toBeDisabled();
    expect(save).toHaveAccessibleDescription(both);

    // One row left of each group: the save goes out with those rows accepted.
    await userEvent.click(criterionBox('1A'));
    await userEvent.click(criterionBox('4F'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await userEvent.click(save);
    expect(onSave).toHaveBeenCalledTimes(1);
    const accepted = (saved?.cnv_acmg?.criteria ?? []).filter((criterion) => criterion.accepted);
    expect(accepted.map((criterion) => criterion.code)).toEqual(['1B', '3C', '4G']);
    expect(saved?.cnv_acmg?.point_total).toBe(0.6);
  });

  it('does not save two rows of which one applies of a gain either', async () => {
    const onSave = vi.fn(async () => undefined);
    // A 40-gene duplication opens as a gain with the 3B of its gene count (35–49) marked.
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{ ...variant, type: 'DUP', ...overGenes(40) }}
        onClose={vi.fn()}
        onSave={onSave}
      />,
    );
    expect(screen.getByRole('combobox', { name: 'CNV type' })).toHaveValue('gain');
    const save = screen.getByRole('button', { name: /save classification/i });
    expect(save).toBeEnabled();

    await userEvent.click(criterionBox('3B'));
    await userEvent.click(criterionBox('3A'));
    const reason = 'Only one of 3A–3C applies: leave one ticked before you save.';
    expect(screen.getByRole('alert')).toHaveTextContent(reason);
    expect(save).toBeDisabled();
    expect(save).toHaveAccessibleDescription(reason);
    fireEvent.click(save);
    expect(onSave).not.toHaveBeenCalled();

    // The loss's rows are its own set: nothing there is broken by what was ticked as a gain.
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'CNV type' }), 'loss');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(save).toBeEnabled();
  });

  it('replaces the review’s ACMG class tags with the class it saves, keeping its other tags', async () => {
    // A class tag outranks a class label in the class a review shows: kept beside the CNV class,
    // acmg_class_5 would show class 5 for a CNV this dialog classifies otherwise.
    let saved: StructuralVariantReviewSavePayload | undefined;
    const onSave = vi.fn(async (payload: StructuralVariantReviewSavePayload) => {
      saved = payload;
    });
    const held = {
      ...variant,
      review: { ...(variant.review ?? {}), tags: ['acmg_class_5', 'acmg_vus_hot', 'report', 'secondary_finding'], note: null },
    } as StructuralVariant;
    renderWithQueries(<CnvAcmgClassificationModal variant={held} onClose={vi.fn()} onSave={onSave} />);

    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));

    expect(onSave).toHaveBeenCalledTimes(1);
    expect(saved?.tags).toEqual(['acmg_vus_hot', 'report', 'secondary_finding']);
    expect(saved?.classification).toBe(saved?.cnv_acmg?.classification);
  });

  it('lets a criterion be overridden and reflects it in the saved payload', async () => {
    let saved: StructuralVariantReviewSavePayload | undefined;
    const onSave = vi.fn(async (payload: StructuralVariantReviewSavePayload) => {
      saved = payload;
    });
    renderWithQueries(<CnvAcmgClassificationModal variant={variant} onClose={vi.fn()} onSave={onSave} />);

    const checkboxes = screen.getAllByRole('checkbox') as HTMLInputElement[];
    expect(checkboxes.length).toBeGreaterThan(0);
    const target = checkboxes[0];
    const before = target.checked;
    await userEvent.click(target);
    expect(target.checked).toBe(!before); // criteria are overridable

    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));

    expect(onSave).toHaveBeenCalledTimes(1);
    expect(saved).toBeDefined();
    const acmg = saved?.cnv_acmg;
    expect(acmg?.kind).toBe('loss');
    expect(typeof acmg?.point_total).toBe('number');
    expect((acmg?.criteria ?? []).length).toBeGreaterThan(0);
    // The top-level classification mirrors the recomputed CNV classification.
    expect(saved?.classification).toBe(acmg?.classification);
  });

  it('saves the condition the class is for and the publications an accepted criterion rests on', async () => {
    const onSave = vi.fn<(payload: StructuralVariantReviewSavePayload) => Promise<void>>(async () => undefined);
    renderWithQueries(<CnvAcmgClassificationModal variant={variant} onClose={vi.fn()} onSave={onSave} />);
    // Publications are asked of a criterion once it is accepted.
    expect(screen.queryByRole('textbox', { name: 'Publications for 2A' })).toBeNull();
    fireEvent.click(criterionBox('2A'));
    await userEvent.type(screen.getByRole('textbox', { name: 'Publications for 2A' }), 'PMID: 12345678');
    await userEvent.type(screen.getByRole('combobox', { name: /^Condition/ }), 'Synthetic deletion syndrome');
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Inheritance' }), 'AD');
    await userEvent.click(screen.getByRole('button', { name: 'Save classification' }));

    const payload = onSave.mock.calls[0][0];
    expect(payload.classified_for).toEqual({
      condition: 'Synthetic deletion syndrome',
      condition_id: null,
      inheritance: 'AD',
    });
    expect(payload.cnv_acmg?.criteria.filter((criterion) => criterion.pmids.length)).toEqual([
      expect.objectContaining({ code: '2A', accepted: true, pmids: ['12345678'] }),
    ]);
  });

  it('names the caller of the row it was opened on, whose evidence the save freezes', async () => {
    const saves: StructuralVariantReviewSavePayload[] = [];
    const onSave = vi.fn(async (payload: StructuralVariantReviewSavePayload) => {
      saves.push(payload);
    });
    // Two callers' rows of one SV share its id; each dialog names its own row's caller, in its
    // header too, so the two dialogs do not look the same.
    const { unmount } = renderWithQueries(
      <CnvAcmgClassificationModal variant={{ ...variant, source: 'needlr' }} onClose={vi.fn()} onSave={onSave} />,
    );
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(/· GENEX · needlr call$/);
    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));
    unmount();
    renderWithQueries(
      <CnvAcmgClassificationModal variant={{ ...variant, source: 'sniffles' }} onClose={vi.fn()} onSave={onSave} />,
    );
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(/· GENEX · sniffles call$/);
    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));

    expect(saves.map((payload) => payload.source)).toEqual(['needlr', 'sniffles']);
  });

  it('names no caller for a row without one, so the server takes the SV\'s one row', async () => {
    let saved: StructuralVariantReviewSavePayload | undefined;
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={variant}
        onClose={vi.fn()}
        onSave={async (payload) => {
          saved = payload;
        }}
      />,
    );
    // Its header names no caller either.
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(/· GENEX$/);
    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));
    expect(saved?.source).toBeNull();
  });

  it('records the points as they are typed, key by key', async () => {
    let saved: StructuralVariantReviewSavePayload | undefined;
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={variant}
        onClose={vi.fn()}
        onSave={async (payload) => {
          saved = payload;
        }}
      />,
    );
    const points = (code: string) => within(criterionRow(code)).getByRole('spinbutton');
    const type = async (code: string, text: string) => {
      await userEvent.clear(points(code));
      await userEvent.type(points(code), text);
    };

    // 2C-1 takes +0.45 to +1.00. A field that put every key in range would turn the "0" of
    // 0.60 into 0.45 and record 0.456.
    await type('2C-1', '0.60');
    expect(points('2C-1')).toHaveValue(0.6);
    // A lone minus sign is not a value yet: 5A (−0.30 to +0.45) and 4D (−0.30 to 0) keep it.
    await type('5A', '-0.30');
    await type('4D', '-0.15');
    await type('4C', '0.10');
    // More than two decimals are read to two; a value outside the range is put in it.
    await type('2D-4', '0.985');
    await type('2C-2', '3');
    // An emptied field keeps the value it had, also when it is emptied key by key: the "0" that
    // 0.9 and 0.3 pass on the way is not the evaluator's value (2C-1 would record +0.45, 4M 0).
    await userEvent.clear(points('4E'));
    await userEvent.click(points('2D-2'));
    await userEvent.keyboard('{End}{Backspace}{Backspace}{Backspace}');
    expect(points('2D-2')).toHaveValue(null);
    await userEvent.click(points('4M'));
    await userEvent.keyboard('{End}{Backspace}{Backspace}{Backspace}');
    await userEvent.tab();

    // On leaving, each field shows what was recorded.
    expect(points('5A')).toHaveValue(-0.3);
    expect(points('4D')).toHaveValue(-0.15);
    expect(points('4C')).toHaveValue(0.1);
    expect(points('2D-4')).toHaveValue(0.98);
    expect(points('2C-2')).toHaveValue(0.45);
    expect(points('4E')).toHaveValue(0.1);
    expect(points('2D-2')).toHaveValue(0.9);
    expect(points('4M')).toHaveValue(0.3);

    await userEvent.click(criterionBox('2D-4'));
    await userEvent.click(criterionBox('5A'));
    // 1A (0) + 3A (0) + 2D-4 (+0.98) + 5A (−0.30): the total is the sum of what the rows show.
    expect(screen.getByText('+0.68 pts')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /save classification/i }));
    const scoring = saved?.cnv_acmg as SavedCnvScoring;
    const sent = Object.fromEntries(scoring.criteria.map((criterion) => [criterion.code, criterion.points]));
    expect([sent['2C-1'], sent['5A'], sent['4D'], sent['4C'], sent['2D-4'], sent['2C-2'], sent['4E']]).toEqual([
      0.6, -0.3, -0.15, 0.1, 0.98, 0.45, 0.1,
    ]);
    expect([sent['2D-2'], sent['4M']]).toEqual([0.9, 0.3]);
    expect(scoring.point_total).toBe(0.68);
    expect(serverRescoring(scoring, CNV_LOSS_CRITERIA)).toMatchObject({ outOfRange: [], pointTotal: 0.68 });
  });

  it('shows a kind its own points after a switch, whatever was typed in the other', async () => {
    renderWithQueries(<CnvAcmgClassificationModal variant={variant} onClose={vi.fn()} onSave={noop} />);
    const points = (code: string) => within(criterionRow(code)).getByRole('spinbutton');
    // Typed and not left: the loss's 4E holds +0.25, the gain's its own default.
    fireEvent.change(points('4E'), { target: { value: '0.25' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'CNV type' }), { target: { value: 'gain' } });
    expect(points('4E')).toHaveValue(0.1);
    fireEvent.change(screen.getByRole('combobox', { name: 'CNV type' }), { target: { value: 'loss' } });
    expect(points('4E')).toHaveValue(0.25);
  });

  it('writes the criteria ranges and the point total in one format, to two decimals', () => {
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{
          ...variant,
          review: review({
            variant_id: variant.id,
            cnv_acmg: {
              kind: 'loss',
              criteria: [{ code: '2C-1', points: 0.9, accepted: true, pmids: [], auto_suggested: false }],
            },
          }),
        }}
        onClose={vi.fn()}
        onSave={noop}
      />,
    );

    // The saved 2C-1 (0.90) plus the suggested 1A and 3A (0 each): the scale bar's total.
    expect(screen.getByText('+0.90 pts')).toBeInTheDocument();
    // Each criterion's allowed range, on its points field, carries the same two decimals.
    expect(screen.getByTitle('fixed +1.00')).toBeInTheDocument(); // 2A
    expect(screen.getByTitle('fixed -0.60')).toBeInTheDocument(); // 1B
    expect(screen.getByTitle('allowed +0.45 … +0.90')).toBeInTheDocument(); // 2D-2
    expect(screen.getAllByTitle('fixed 0.00').length).toBeGreaterThan(0); // 1A, 2B, 2G, 3A, 5F
  });

  it('warns before an unreadable stored CNV classification is overwritten', () => {
    renderWithQueries(
      <CnvAcmgClassificationModal
        variant={{
          ...variant,
          review: review({
            variant_id: variant.id,
            cnv_acmg: null,
            acmg_unreadable: true,
          }),
        }}
        onClose={vi.fn()}
        onSave={noop}
      />,
    );

    expect(screen.getByRole('alert')).toHaveTextContent(
      /The CNV classification stored for this variant could not be read.*Saving replaces it/,
    );
  });

  it('asks before a backdrop click discards changed criteria', () => {
    const onClose = vi.fn();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { container } = renderWithQueries(
      <CnvAcmgClassificationModal variant={variant} onClose={onClose} onSave={noop} />,
    );
    expect(screen.getByRole('dialog', { name: /DEL · chr1/ })).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole('checkbox')[0]);
    const backdrop = container.querySelector('.modal-backdrop') as HTMLElement;
    fireEvent.mouseDown(backdrop);
    fireEvent.click(backdrop);
    fireEvent.keyDown(document, { key: 'Escape' });

    expect(confirm).toHaveBeenCalledTimes(2);
    expect(onClose).not.toHaveBeenCalled();
    confirm.mockRestore();
  });

  it('closes an untouched dialog on Escape', () => {
    const onClose = vi.fn();
    renderWithQueries(<CnvAcmgClassificationModal variant={variant} onClose={onClose} onSave={noop} />);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('calls onClose from Cancel', async () => {
    const onClose = vi.fn();
    renderWithQueries(<CnvAcmgClassificationModal variant={variant} onClose={onClose} onSave={noop} />);

    await userEvent.click(screen.getByRole('button', { name: /^cancel$/i }));
    expect(onClose).toHaveBeenCalled();
  });
});

// A reader in the family's projects sees the scoring but cannot save it.
describe('CnvAcmgClassificationModal for a reader', () => {
  it('does not save a reader’s classification and says why', () => {
    const onSave = vi.fn(async () => undefined);
    renderWithQueries(
      <FamilyReadOnlyContext.Provider value>
        <CnvAcmgClassificationModal variant={variant} onClose={vi.fn()} onSave={onSave} />
      </FamilyReadOnlyContext.Provider>,
    );
    const save = screen.getByRole('button', { name: /save classification/i });
    expect(save).toBeDisabled();
    fireEvent.click(save);
    expect(onSave).not.toHaveBeenCalled();
    expect(screen.getByRole('note')).toHaveTextContent(/you are a reader in this family/);
  });

  it('shows how other reviews classify the SV and asks why a class differs, without requiring it', async () => {
    const onSave = vi.fn<(payload: StructuralVariantReviewSavePayload) => Promise<void>>(async () => undefined);
    const seen: StructuralVariant = {
      ...variant,
      earlier_classifications: earlierClassifications(
        earlierClassification({
          classification: 'Pathogenic - class 5',
          point_total: 1,
          cnv_criteria: [{ code: '2A', points: 1, accepted: true, auto_suggested: false }],
          sv_call: { type: 'DEL', chr: '1', start: 2000, end: 1990000 },
        }),
      ),
    };
    renderWithQueries(
      <MemoryRouter>
        <CnvAcmgClassificationModal variant={seen} onClose={vi.fn()} onSave={onSave} />
      </MemoryRouter>,
    );

    expect(screen.getByText('DEL 1:2,000-1,990,000')).toBeInTheDocument();
    expect(screen.getByText('2A +1.00')).toBeInTheDocument();
    // No criterion of the other review is taken over.
    expect(criterionBox('2A')).not.toBeChecked();

    await userEvent.type(screen.getByRole('textbox', { name: /Why does it differ\?/ }), 'Half of the region only.');
    await userEvent.click(screen.getByRole('button', { name: 'Save classification' }));
    expect(onSave.mock.calls[0][0].class_difference_reason).toBe('Half of the region only.');
    // No condition was named: none is saved.
    expect(onSave.mock.calls[0][0].classified_for).toBeNull();

    // The other review's class: nothing to explain.
    await userEvent.click(criterionBox('2A'));
    expect(screen.queryByRole('textbox', { name: /Why does it differ\?/ })).not.toBeInTheDocument();
  });
});
