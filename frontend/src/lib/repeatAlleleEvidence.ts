// What a repeat count rests on, as TRGT gives it, worded once for the repeat card's allele
// evidence and the signed record. None of it changes a call's status.

const present = (part: string | null): part is string => part !== null;

/** An allele's length in bases with the range TRGT gives it: "120 bp (117–126)"; null without a length. */
export const alleleLength = (allele: {
  bp_length?: number | null;
  length_range?: string | null;
}): string | null => {
  if (allele.bp_length == null) return null;
  const range = allele.length_range?.replace('-', '–');
  return `${allele.bp_length.toLocaleString('en-US')} bp${range ? ` (${range})` : ''}`;
};

/** A purity or methylation of 0 to 1 in per cent: "98 %"; null where TRGT gives none. */
export const alleleFraction = (value: number | null | undefined): string | null =>
  value == null ? null : `${Math.round(value * 100)} %`;

/** All of it on one line, without what TRGT does not give: "120 bp (117–126), 12 reads, purity 98 %". */
export const describeAlleleEvidence = (allele: {
  bp_length: number | null;
  length_range: string | null;
  support_reads: number | null;
  purity: number | null;
  methylation: number | null;
}): string => {
  const purity = alleleFraction(allele.purity);
  const methylation = alleleFraction(allele.methylation);
  return [
    alleleLength(allele),
    allele.support_reads === null
      ? null
      : `${allele.support_reads} ${allele.support_reads === 1 ? 'read' : 'reads'}`,
    purity && `purity ${purity}`,
    methylation && `methylation ${methylation}`,
  ]
    .filter(present)
    .join(', ');
};
