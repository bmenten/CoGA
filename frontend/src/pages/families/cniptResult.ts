/**
 * The conventional NIPT's result as the cNIPT page shows it (`GET /families/{id}/cnipt`,
 * backend `cnipt_result.py`): its labels, tones and the order its targets are read in.
 */

import type {
  CniptAssessmentOut,
  CniptFindingOut,
  CniptSampleResultOut,
  CniptTargetOut,
} from '../../lib/apiSchema.generated';
import { holdsAnalysis } from '../../lib/familyAnalyses';
import { formatUtcMinute } from '../../lib/format';
import { describeKnownCnvRegions } from './signedVariantDescriptions';

/** The analysis type of a conventional NIPT, among a family's analysis types (`familyAnalysisTypes`). */
export const CONVENTIONAL_NIPT_ANALYSIS_TYPE = 'conventional_nipt';

/** Whether a family holds a conventional NIPT (it may hold a monogenic NIPT beside it). */
export const isConventionalNipt = (metadata: unknown): boolean =>
  holdsAnalysis(metadata, CONVENTIONAL_NIPT_ANALYSIS_TYPE);

export type CniptVerdict = CniptTargetOut['verdict'];

export const CNIPT_VERDICT_LABEL: Record<CniptVerdict, string> = {
  high_risk: 'High risk',
  inconclusive: 'Inconclusive',
  low_risk: 'Low risk',
  no_result: 'No result',
  not_assessed: 'Not assessed',
};

/** A verdict as a signed record holds it, in the page's words; one this view does not know as it is. */
export const cniptVerdictLabel = (verdict: string | null): string =>
  verdict === null ? 'not in the record' : (CNIPT_VERDICT_LABEL[verdict as CniptVerdict] ?? verdict);

/** One verdict looks the same wherever it is shown: the shared chip tones. */
export const CNIPT_VERDICT_CHIP: Record<CniptVerdict, string> = {
  high_risk: 'table-chip table-chip--critical',
  inconclusive: 'table-chip table-chip--warning',
  low_risk: 'table-chip table-chip--success',
  no_result: 'table-chip table-chip--neutral',
  not_assessed: 'table-chip table-chip--neutral',
};

export type CniptAssessment = CniptAssessmentOut['assessment'];

/** What an analyst can say of a target's automatic result, in the order the dialog offers it. */
export const CNIPT_ASSESSMENT_LABEL: Record<CniptAssessment, string> = {
  agreed: 'Agreed with the result',
  maternal_or_mosaic: 'Maternal or mosaic signal',
  technical_artifact: 'Technical artefact',
  repeat_needed: 'Repeat or new sample needed',
};

/** The verdicts the sign-out asks an assessment of (backend `unfinished_reviews.ASSESSED_CNIPT_VERDICTS`). */
const ASSESSED_VERDICTS: readonly CniptVerdict[] = ['high_risk', 'inconclusive', 'no_result'];

/**
 * The analyst's assessment of a target in one line, with its note, its author and whether the
 * target's result has become another one since; "none" for a target that asks for one, null for
 * any other. A plasma without any result asks for none: it holds the sign-out as a whole.
 */
export const describeCniptAssessment = (
  sample: Pick<CniptSampleResultOut, 'status'>,
  { verdict, assessment }: CniptTargetOut,
): string | null => {
  if (!assessment) return sample.status === 'result' && ASSESSED_VERDICTS.includes(verdict) ? 'none' : null;
  const made = [
    `${assessment.updated_by}, ${formatUtcMinute(assessment.updated_at)}`,
    assessment.current ? null : `made of an earlier result: ${CNIPT_VERDICT_LABEL[assessment.assessed_verdict].toLowerCase()}`,
  ].filter(Boolean);
  return `${CNIPT_ASSESSMENT_LABEL[assessment.assessment]}${assessment.note ? `: ${assessment.note}` : ''} (${made.join('; ')})`;
};

/** The targets a result reads first: chromosomes 21, 18 and 13, the sex chromosomes, segmental CNVs. */
export const HEADLINE_TARGETS = ['21', '18', '13', 'sex_chromosomes', 'segmental'] as const;

export const cniptTargetLabel = (target: string): string => {
  if (target === 'sex_chromosomes') return 'Sex chromosomes';
  if (target === 'segmental') return 'Segmental CNVs';
  if (target === '21' || target === '18' || target === '13') return `Chromosome ${target} (T${target})`;
  return `Chromosome ${target}`;
};

/**
 * What the intended purpose claims (TF-01 §3.7): the trisomies 21, 18 and 13 and the
 * sex-chromosome aneuploidies. The result says it of each target (`claimed`); the other autosomes
 * and the segmental CNVs are shown outside the validated claim.
 */
export const CNIPT_CLAIM_NOTE =
  'The validated claim covers trisomies 21, 18 and 13 and the sex-chromosome aneuploidies. The other autosomes and the segmental CNVs are shown outside it: screen them as findings outside the claim.';

/**
 * A segmental finding's genes in one line: how many it overlaps, by name those ClinGen scores 3 for
 * its change (haploinsufficiency for a loss, triplosensitivity for a gain) or that there is none,
 * and how many ClinGen's dosage file was not read for. Null where the assembly holds no genes, and
 * for an aneuploidy, which its chromosome names.
 */
export const describeCniptGenes = ({
  genes,
  direction,
}: Pick<CniptFindingOut, 'genes' | 'direction'>): string | null => {
  if (!genes) return null;
  const { count, dosage_sensitive: sensitive, dosage_unread: unread } = genes;
  const score = `ClinGen ${direction === 'loss' ? 'HI' : 'TS'} 3`;
  const parts = [count === 1 ? '1 gene' : `${count} genes`];
  if (sensitive.length) parts.push(`${score}: ${sensitive.join(', ')}`);
  else if (unread < count) parts.push(`none with ${score}`);
  if (unread) parts.push(`ClinGen dosage not read${unread < count ? ` for ${unread}` : ''}`);
  return parts.join(', ');
};

/** What a segmental finding overlaps, in words: its genes and the known CNV regions it matches;
 * nothing for an aneuploidy. */
export const describeCniptFindingContents = (finding: CniptFindingOut): string[] =>
  finding.kind === 'chromosome'
    ? []
    : [
        describeCniptGenes(finding) ?? 'Genes: none read, the assembly has no gene reference',
        describeKnownCnvRegions(finding.known_cnv_regions),
      ];

/** What a target outside the claim adds to its label. */
export const OUTSIDE_CLAIM = 'outside the validated claim';

/**
 * The targets a result lists one by one (the headline targets in their order, then every other
 * autosome that is not low risk or that an analyst assessed), and the other autosomes, each low
 * risk, that it only counts.
 */
export const orderCniptTargets = (
  targets: readonly CniptTargetOut[],
): { listed: CniptTargetOut[]; lowRisk: CniptTargetOut[] } => {
  const byTarget = new Map(targets.map((target) => [target.target, target]));
  const headline = HEADLINE_TARGETS.map((key) => byTarget.get(key)).filter(
    (target): target is CniptTargetOut => target !== undefined,
  );
  const shown = new Set<string>(HEADLINE_TARGETS);
  const others = targets.filter((target) => !shown.has(target.target));
  const isLowRisk = (target: CniptTargetOut) => target.verdict === 'low_risk' && !target.assessment;
  return {
    listed: [...headline, ...others.filter((target) => !isLowRisk(target))],
    lowRisk: others.filter(isLowRisk),
  };
};

/** A fraction (0–1) as a percentage. */
export const percent = (fraction: number | null | undefined, digits = 1): string =>
  fraction == null ? 'n/a' : `${(fraction * 100).toFixed(digits)}%`;

/**
 * A bound's value in its unit: a fraction as a percentage, with the decimals (up to two) its value
 * holds, and one at least below 10 % (4.0 %, 99 %, 99.5 %); the rest as it is.
 */
export const boundValue = (value: number | null | undefined, unit: string): string => {
  if (value == null) return '—';
  if (unit === 'fraction') {
    const held = [0, 1].find((digits) => Math.abs(Number((value * 100).toFixed(digits)) - value * 100) < 1e-9) ?? 2;
    return percent(value, value < 0.1 ? Math.max(1, held) : held);
  }
  return `${Number(value.toPrecision(4))}${unit === 'Mb' ? ' Mb' : unit === '× FF' ? ' × FF' : ''}`;
};
