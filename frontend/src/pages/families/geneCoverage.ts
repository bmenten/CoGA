import type { GeneCoverageCellOut, GeneCoverageLimitsOut } from '../../lib/apiSchema.generated';

/** The words for how well a gene was read, on the coverage page and in the signed record alike. */
export const GENE_COVERAGE_LABELS: Record<GeneCoverageCellOut['status'], string> = {
  assessed: 'assessed',
  partly: 'partly assessed',
  not_assessed: 'not assessed',
};

/** A gene's depth in a member: "lowest 14x, mean 21.5x, 80% of its exons measured". */
export const geneDepthWords = ({
  lowest,
  mean,
  measured_percent: measured,
}: Pick<GeneCoverageCellOut, 'lowest' | 'mean' | 'measured_percent'>): string => {
  if (lowest == null || mean == null) return 'no region measured';
  const depths = `lowest ${lowest}x, mean ${mean}x`;
  return measured < 100 ? `${depths}, ${measured}% of its exons measured` : depths;
};

/** The depths the genes are read against, each with the QC profile that set it. */
export const describeCoverageLimits = (limits: GeneCoverageLimitsOut): string => {
  const setBy = (profile: string | null) => (profile ? `set in QC profile ${profile}` : 'provisional');
  return (
    `Assessed: all of the gene's exons measured, every region at ${limits.assessed_from}x or more ` +
    `(${setBy(limits.assessed_profile)}). Not assessed: no region at ${limits.not_assessed_below}x or more ` +
    `(${setBy(limits.not_assessed_profile)}). Anything between is partly assessed: a negative result there, or in a ` +
    'gene that was not assessed, does not rule a variant out.'
  );
};
