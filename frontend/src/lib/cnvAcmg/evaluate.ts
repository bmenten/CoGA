// Auto-suggest ClinGen CNV evidence from the structural variant's available data.
// Conservative by design: it fires only on signals the SV payload reliably carries
// (gene overlap, gene constraint, the inheritance the parents' calls give it), and ticks a
// criterion only where that signal is all the criterion asks for. The analyst confirms and
// completes the rest in the modal.

import { svKind } from '../svKind';
import { cnvCriterionMap } from './criteria';
import type { CnvKind, CnvSuggestion } from './types';

export interface CnvVariantInput {
  type?: string | null;
  gene?: string | null;
  genePli?: number | null;
  /** The SV's inheritance, read from the parents' calls (``annotation_extra.inheritance``). */
  inheritance?: string | null;
  /** Number of protein-coding genes the event overlaps (for section-3 scoring). */
  geneCount?: number | null;
}

// Section-3 gene-count tiers (ClinGen): losses 0–24 / 25–34 / 35+; gains use the
// higher 0–34 / 35–49 / 50+ thresholds. The tier's points are the catalogue's.
export const cnvGeneCountTier = (kind: CnvKind, count: number): '3A' | '3B' | '3C' => {
  const [lower, upper] = kind === 'gain' ? [35, 50] : [25, 35];
  if (count >= upper) return '3C';
  return count >= lower ? '3B' : '3A';
};

// An SV's type is read without its subtypes (`svKind`): DEL:ME is DEL and DUP:TANDEM is DUP,
// as the server reads it (sv_copy_change.sv_kind): matched by its exact type, a tandem
// duplication would open on the loss criteria, with 2H marked in a constrained gene.
// A CNV names no direction in its type, and reads as a loss here: the dialog opens it on the
// copy change the server reads from its carriers' copy numbers (`VariantOut.copy_change`).
const GAIN_TYPES = new Set(['DUP', 'GAIN', 'CNV_GAIN', 'INS']);

export const cnvKindForType = (type?: string | null): CnvKind =>
  GAIN_TYPES.has(svKind(type)) ? 'gain' : 'loss';

// Section-3 gene counting differs by event class: a deletion changes the copy
// number of every gene it spans (count all wholly/partially included genes),
// whereas inversions, translocations/breakends and insertions only alter genes
// their breakpoints disrupt (count only disrupted genes).
const DISRUPTION_ONLY_TYPES = new Set(['INV', 'BND', 'TRA', 'INS']);

export type CnvGeneCountMode = 'all' | 'disrupted';

export const cnvGeneCountMode = (type?: string | null): CnvGeneCountMode =>
  DISRUPTION_ONLY_TYPES.has(svKind(type)) ? 'disrupted' : 'all';

export const cnvGeneCountHint = (type?: string | null): string =>
  cnvGeneCountMode(type) === 'all'
    ? 'Count every protein-coding gene wholly or partially within the event.'
    : 'Count only genes disrupted by a breakpoint — fully contained genes keep their copy number for inversions, translocations and insertions.';

/**
 * The criteria to suggest for the SV scored as `kind`, by default the kind of its type, each
 * at the catalogue's points for it. The dialog asks for each kind on its own: the two kinds
 * tier section 3 differently and only a loss takes 2H from the pLI.
 *
 * A suggestion opens ticked where what CoGA reads is all the criterion asks: the gene content
 * (1A, 1B) and the gene count (section 3; an event that disrupts genes only at its breakpoints
 * is in the lowest tier). It is marked and noted but left unticked where the
 * evaluator must add what CoGA does not hold (`asks`): 2H asks for two predictors and the pLI
 * is one, and a de novo SV (5A) scores by how specific the phenotype is and by whether
 * parentage is confirmed. An inherited SV suggests nothing in section 5: its row (5B, 5C, 5D)
 * depends on the carrier parent's phenotype and the patient's.
 */
export const evaluateCnv = (
  input: CnvVariantInput,
  kind: CnvKind = cnvKindForType(input.type),
): CnvSuggestion[] => {
  const map = cnvCriterionMap(kind);
  const out: CnvSuggestion[] = [];
  const suggest = (code: string, evidence: string, asks: string | null = null) =>
    out.push({ code, points: map[code].defaultPoints, evidence, asks });
  const hasGene = Boolean(input.gene && input.gene.trim());

  const geneCount =
    typeof input.geneCount === 'number' && Number.isFinite(input.geneCount) ? input.geneCount : null;
  if (hasGene || (geneCount ?? 0) > 0) {
    suggest('1A', `Overlaps ${input.gene || 'a protein-coding gene'}.`);
    if (geneCount !== null) {
      const genes = `${geneCount} overlapped protein-coding gene${geneCount === 1 ? '' : 's'}`;
      if (cnvGeneCountMode(input.type) === 'all') {
        // Copy-number events (DEL/DUP): the overlapped protein-coding gene count is
        // the ClinGen section-3 count, so auto-score the tier.
        suggest(cnvGeneCountTier(kind, geneCount), `${genes}.`);
      } else {
        // Inversions/translocations/insertions: only the genes a breakpoint disrupts count,
        // a handful at most whatever the overlap, so the tier is 3A. The note says why 3A
        // stands beside a larger overlap: a statement of the rule, not an instruction.
        suggest(
          '3A',
          `${genes}. Only the genes a breakpoint disrupts count for an inversion, translocation or insertion.`,
        );
      }
    }
  } else if (geneCount === 0) {
    suggest('1B', 'No protein-coding gene overlap detected.');
  }

  const pli = input.genePli;
  if (kind === 'loss' && typeof pli === 'number' && pli >= 0.9) {
    suggest(
      '2H',
      `Constrained gene (pLI ${pli.toFixed(3)}).`,
      'The pLI is one haploinsufficiency predictor: 2H asks for two or more.',
    );
  }

  const inheritance = (input.inheritance || '').toLowerCase();
  if (inheritance.includes('de') && inheritance.includes('novo')) {
    suggest(
      '5A',
      "De novo by the parents' calls.",
      'Score as the row of 4A to 4D that fits the phenotype, confirmed or assumed.',
    );
  }

  return out;
};
