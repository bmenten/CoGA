// Auto-suggest ClinGen CNV evidence from what CoGA holds of the structural variant: the
// protein-coding genes it hits an exon of, by the assembly's transcripts, the gene constraint its
// caller names and the inheritance the parents' calls give it. A suggestion marks a criterion and
// says why; it scores nothing. The analyst ticks what holds and completes the rest in the modal.

import { plural } from '../countOf';
import { svKind } from '../svKind';
import { cnvCriterionMap } from './criteria';
import type { CnvKind, CnvSuggestion } from './types';

/** A protein-coding gene the SV overlaps on the assembly's transcripts; no `exons` where it lies in
 * an intron of the gene. */
export interface CnvOverlappedGene {
  gene: string;
  exons: number[];
}

export interface CnvVariantInput {
  type?: string | null;
  genePli?: number | null;
  /** The SV's inheritance, read from the parents' calls (``annotation_extra.inheritance``). */
  inheritance?: string | null;
  /**
   * How many protein-coding genes the SV hits an exon of, by the assembly's transcripts, as the
   * server counts them (`gene_count`); null where it could not read them for all of the SV, which
   * suggests neither gene content (section 1) nor gene count (section 3). The caller's own gene
   * list never stands in: it can name non-coding genes and the genes beside the SV.
   */
  geneCount: number | null;
  /** The genes it overlaps on those transcripts, in the order its card ranks them. */
  genes: readonly CnvOverlappedGene[];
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
    ? "Count every protein-coding gene wholly or partially within the event. CoGA's number is the genes it hits an exon of, by the assembly's transcripts, not the genes its caller lists."
    : 'Count only genes disrupted by a breakpoint — fully contained genes keep their copy number for inversions, translocations and insertions.';

// The genes a note names; the count beside it says how many there are.
const NAMED_GENES = 3;

const geneNames = (genes: readonly CnvOverlappedGene[]): string => {
  const named = genes.slice(0, NAMED_GENES).map(({ gene }) => gene).join(', ');
  return genes.length > NAMED_GENES ? `${named} and ${plural(genes.length - NAMED_GENES, 'more gene')}` : named;
};

type Suggest = (code: string, evidence: string, asks?: string) => void;

/**
 * The gene content (1A, 1B) and the gene count (section 3) of an SV, from the protein-coding
 * genes it overlaps on the assembly's transcripts. The count is the one the server serves
 * (`gene_count`): the genes it hits an exon of. 1B always asks more, as CoGA reads no other
 * functionally important element. An SV that lies in introns alone is within a gene but over no
 * coding element: 1A is marked with that question, and 1B's points are not suggested.
 * An inversion, translocation or insertion changes the copy number of no gene it spans, so only
 * the genes its breakpoints disrupt count and its tier is 3A whatever its span.
 */
const suggestGenes = (
  { type, genes }: CnvVariantInput,
  geneCount: number,
  kind: CnvKind,
  suggest: Suggest,
): void => {
  const overExons = genes.filter(({ exons }) => exons.length > 0);
  if (genes.length === 0) {
    suggest(
      '1B',
      "Overlaps no protein-coding gene, by the assembly's transcripts.",
      '1B also asks for no other known functionally important element, such as a regulatory region or a non-coding gene: CoGA reads none of those.',
    );
  } else if (overExons.length === 0) {
    suggest(
      '1A',
      `Lies in an intron of ${geneNames(genes)}, over no exon.`,
      '1A asks for a protein-coding or another known functionally important element: check whether the event affects the gene. If it holds none, 1B applies.',
    );
  } else {
    suggest('1A', `Overlaps an exon of ${geneNames(overExons)}.`);
  }
  const counted = `${plural(geneCount, 'protein-coding gene')} with an exon hit, by the assembly's transcripts.`;
  if (cnvGeneCountMode(type) === 'disrupted') {
    // A handful of genes at most, whatever the span. The note says why 3A stands beside a larger
    // one: a statement of the rule, not an instruction.
    suggest('3A', `${counted} Only the genes a breakpoint disrupts count for an inversion, translocation or insertion.`);
  } else {
    suggest(cnvGeneCountTier(kind, geneCount), counted);
  }
};

/**
 * The criteria to suggest for the SV scored as `kind`, by default the kind of its type, each
 * at the catalogue's points for it. The dialog asks for each kind on its own: the two kinds
 * tier section 3 differently and only a loss takes 2H from the pLI.
 *
 * Where the criterion asks more than CoGA reads, the suggestion says what (`asks`): 2H asks for
 * two predictors and the pLI is one, and a de novo SV (5A) scores by how specific the phenotype is
 * and by whether parentage is confirmed. An inherited SV suggests nothing in section 5: its row
 * (5B, 5C, 5D) depends on the carrier parent's phenotype and the patient's.
 */
export const evaluateCnv = (
  input: CnvVariantInput,
  kind: CnvKind = cnvKindForType(input.type),
): CnvSuggestion[] => {
  const map = cnvCriterionMap(kind);
  const out: CnvSuggestion[] = [];
  const suggest: Suggest = (code, evidence, asks) => {
    out.push({ code, points: map[code].defaultPoints, evidence, asks: asks ?? null });
  };

  if (input.geneCount !== null) suggestGenes(input, input.geneCount, kind, suggest);

  // The pLI is the caller's, and its gene can be one beside the SV: an SV CoGA placed over no
  // gene has no gene to call haploinsufficient. Where the genes could not be read, the pLI is all
  // there is, and 2H is marked on it.
  const overNoGene = input.geneCount !== null && input.genes.length === 0;
  const pli = input.genePli;
  if (kind === 'loss' && !overNoGene && typeof pli === 'number' && pli >= 0.9) {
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
