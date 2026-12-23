import type { ApiRepeatInheritanceReading, ApiRepeatReviewReason, ApiRepeatStatus } from './apiTypes';
import type { RepeatCountUnitWarningOut } from './apiSchema.generated';
import { ONE_OF_TWO_ALLELES } from './oneOfTwoAlleles';

/**
 * A repeat status as the repeat page names it: on its chips, and in a count-unit warning. A
 * review says why, by the reason the API gives with it: a man's two chrX alleles do not read
 * "outside catalogued ranges".
 */
export const repeatStatusLabel = (status: ApiRepeatStatus, reviewReason?: ApiRepeatReviewReason | null): string => {
  switch (status) {
    case 'review':
      // A man's two different chrX alleles at a locus where he carries one.
      if (reviewReason === 'male_x_alleles') return 'Review: two chrX alleles in a male';
      // A count outside every catalogued range at a contraction locus: the catalog
      // cannot classify it, so it is surfaced rather than read as normal.
      return 'Review: outside catalogued ranges';
    case 'not_assessed':
      // A locus without thresholds: no catalogue row names the call's TRID, or the row
      // states none. Not read as normal, so an expansion there can be seen.
      // A count inside the benign range the row states there reads normal.
      return 'Not assessed';
    case 'intermediate':
      return 'Grey zone';
    case 'premutation':
      // FMR1 55-200: not affected, but the allele can expand to a full mutation in a child.
      return 'Premutation';
    case 'pathogenic':
      return 'Pathogenic';
    case 'unknown':
      return 'Unknown';
    default:
      return 'Normal';
  }
};

/** A repeat call as CoGA reads it: the repeat page's, the genome track's or the signed record's. */
export interface RepeatCallReading {
  status: ApiRepeatStatus;
  review_reason?: ApiRepeatReviewReason | null;
  inheritance_reading: ApiRepeatInheritanceReading | null;
}

/**
 * The status in whose colour a call is shown: its own, but the grey zone's amber for one of two
 * alleles at a recessive locus, which alone does not explain the disease.
 */
export const repeatColourStatus = ({
  status,
  inheritance_reading,
}: Pick<RepeatCallReading, 'status' | 'inheritance_reading'>): ApiRepeatStatus =>
  inheritance_reading === 'one_of_two' ? 'intermediate' : status;

/**
 * What a call's pathogenic alleles say at the locus's inheritance (repeat_inheritance_reading in
 * repeat_expansion_classifier.py), in the words shown beside its status everywhere.
 */
export const REPEAT_READING_LABEL: Record<ApiRepeatInheritanceReading, string> = {
  one_of_two: ONE_OF_TWO_ALLELES,
  biallelic: 'Both alleles',
  hemizygous: 'Hemizygous',
  heterozygous: 'Heterozygous (X-linked)',
  unresolved: 'Second allele not resolved',
};

/** What a reading that needs it leaves open: its hover, and a line on the report. */
export const REPEAT_READING_NOTE: Partial<Record<ApiRepeatInheritanceReading, string>> = {
  one_of_two:
    'This disease is recessive: one expansion alone does not explain it. A second hit on the other ' +
    'allele (another kind of variant, a deletion) is not looked for here.',
  unresolved:
    'CoGA cannot tell whether one or both alleles are expanded: the other allele has no count or ' +
    'length, is above the normal range, or is as long as an expanded one; or, at an X-linked locus, ' +
    'the recorded sex does not fit the alleles or is unknown.',
};

/** The notes on some calls' readings, each once and led by the words it explains: the report's, which prints. */
export const repeatReadingNotes = (readings: (ApiRepeatInheritanceReading | null)[]): string[] =>
  (Object.keys(REPEAT_READING_NOTE) as ApiRepeatInheritanceReading[])
    .filter((reading) => readings.includes(reading))
    .map((reading) => `${REPEAT_READING_LABEL[reading]}: ${REPEAT_READING_NOTE[reading]}`);

/**
 * A locus as one call: its status, and *one of two alleles* only where every pathogenic call at it
 * reads so. Any other pathogenic call keeps the locus red.
 */
export const repeatLocusCall = (
  locus: Pick<RepeatCallReading, 'status' | 'review_reason'>,
  calls: RepeatCallReading[],
): RepeatCallReading => {
  const pathogenic = calls.filter((call) => call.status === 'pathogenic');
  const oneOfTwo = pathogenic.length > 0 && pathogenic.every((call) => call.inheritance_reading === 'one_of_two');
  return {
    status: locus.status,
    review_reason: locus.review_reason,
    inheritance_reading: oneOfTwo ? 'one_of_two' : null,
  };
};

/**
 * QA's count correction at a locus in words (repeat_count_units.py, CLIN-57): "TRGT's count −1",
 * "TRGT's count +2"; null without one (0).
 */
export const describeCountOffset = (offset: number | null | undefined): string | null =>
  offset ? `TRGT’s count ${offset > 0 ? '+' : '−'}${Math.abs(offset)}` : null;

/**
 * An allele's or a call's counts as CoGA classifies them, with TRGT's own beside them where QA's
 * correction changed them: "17 / 40 (TRGT 18 / 41)"; "17 / 40" without a correction. A no-call
 * allele is left out of both; null when no allele has a count.
 */
export const formatCorrectedCounts = (
  counts: Array<number | null | undefined>,
  trgtCounts: Array<number | null | undefined>,
): string | null => {
  const shown = counts.filter((count): count is number => count != null);
  if (!shown.length) return null;
  const trgt = trgtCounts.filter((count): count is number => count != null);
  const corrected = trgt.length === shown.length && trgt.some((count, index) => count !== shown[index]);
  return corrected ? `${shown.join(' / ')} (TRGT ${trgt.join(' / ')})` : shown.join(' / ');
};

/** The mark of a count within a few repeats of a classification boundary, at every locus. */
export const COUNT_UNIT_MARK = 'Near a boundary';

/** Why the mark matters, said once for every count it marks at a locus. */
export const COUNT_UNITS_CAVEAT =
  "TRGT's count need not be the clinical repeat number the cut-offs count: it may differ from it by a few repeats.";

/**
 * One count near a boundary: "53 is within 3 repeats of 55 (Premutation)", or of the nearest
 * count on each side that reads another status, "11 is within 3 repeats of 10 (Normal) and
 * 12 (Pathogenic)". The backend finds them with the classifier (repeat_count_units.py).
 */
export const describeCountUnitWarning = (warning: RepeatCountUnitWarningOut): string => {
  const boundaries = warning.boundaries
    .map((boundary) => `${boundary.repeat_count} (${repeatStatusLabel(boundary.status)})`)
    .join(' and ');
  return `${warning.repeat_count} is within ${warning.margin} repeats of ${boundaries}`;
};

/**
 * The tooltip of a call's or a locus's mark: each count near a boundary, why, and what is
 * known of TRGT's count at the gene (FMR1, HTT, POLG).
 */
export const countUnitWarningText = (
  warnings: RepeatCountUnitWarningOut[],
  note?: string | null,
): string => {
  const counts = warnings.map(describeCountUnitWarning).join('; ');
  return [`${COUNT_UNIT_MARK}: ${counts}.`, COUNT_UNITS_CAVEAT, note ? `Known: ${note}` : null]
    .filter((part): part is string => Boolean(part))
    .join(' ');
};
