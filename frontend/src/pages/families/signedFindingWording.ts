// The findings a record names by kind (REQ-TRACE-015 to REQ-TRACE-017), worded alike in the signed
// view and the sign-out's dialogs: what a finding is called, how the calls its review rests on moved,
// and why its review is not finished.

import type { SnapshotUnreviewedFinding } from '../../lib/apiSchema.generated';
import { segregationStateLabel, type HaplotypeRiskState } from '../../lib/embryoSegregation';
import { cniptTargetLabel } from './cniptResult';
import { describeKnownPathogenic } from './knownPathogenicWording';
import { describeConclusion } from './pgtConclusionWording';

export const FINDING_NOUN: Record<SnapshotUnreviewedFinding['kind'], string> = {
  small_variant: 'small variant',
  structural_variant: 'structural variant',
  repeat: 'repeat locus',
  paraphase: 'Paraphase region',
  nipt_candidate: 'NIPT diagnostic candidate',
  cnipt_target: 'conventional NIPT target',
  uniparental_disomy: 'region of one parent’s alleles',
  pgt_embryo: 'embryo',
};

/** Why the review of a finding is not finished (`unfinished_reviews.py`), in the words of its line. */
const UNFINISHED_WORDS: Record<SnapshotUnreviewedFinding['reasons'][number], string> = {
  clinvar_pathogenic: 'not reviewed',
  clinvar_not_checked: 'not checked for ClinVar pathogenic variants',
  no_review: 'not reviewed',
  unreadable: 'the calls could not be read',
  result_changed: 'its assessment was made of an earlier result',
  to_review: 'still tagged Review',
  awaiting_validation: 'sent for validation, without an outcome',
  validation_not_confirmed: 'on the report, although its validation did not confirm it',
  to_confirm: 'to confirm by another method',
  no_conclusion: 'no conclusion',
  concluded_without_call: 'concluded where CoGA made no call',
};

export const FINDING_DRIFT_WORDS: Record<string, string> = {
  changed: 'its calls changed since the review',
  not_found: 'the family holds no call there any more',
  no_snapshot: 'the review froze no calls',
  unverifiable: 'the calls could not be read',
};

/** What a finding is known by: a repeat locus or a Paraphase region by its gene, a conventional
 * NIPT's target by its label, a variant by its ID beside the gene. */
const unreviewedName = ({ kind, gene }: SnapshotUnreviewedFinding, key: string): string => {
  if (kind === 'cnipt_target') return cniptTargetLabel(key);
  if (kind === 'repeat' || kind === 'paraphase') return gene || key;
  return [gene, key].filter(Boolean).join(' ');
};

/**
 * A PGT embryo the signer has to look at: "E1 (embryo): CoGA's combined call: Unaffected; no conclusion";
 * with a conclusion, what was concluded, why and by whom.
 */
const describeEmbryo = ({ key, status, reasons, conclusion }: SnapshotUnreviewedFinding): string => {
  const why = reasons.map((reason) =>
    reason === 'result_changed' ? 'its conclusion was made of an earlier result' : UNFINISHED_WORDS[reason],
  );
  const call = status ? segregationStateLabel(status as HaplotypeRiskState) : 'not called';
  return [
    `${key} (${FINDING_NOUN.pgt_embryo}): CoGA’s combined call: ${call}`,
    ...why,
    ...(conclusion ? [describeConclusion(conclusion)] : []),
  ].join('; ');
};

/**
 * A finding whose review was not finished, in words: "HTT (repeat locus): PROBAND pathogenic; not
 * reviewed"; a ClinVar pathogenic variant with what the check found of it, by allele where it holds
 * several; a kind whose calls could not be read (no key) says so.
 */
export const describeUnreviewedFinding = (finding: SnapshotUnreviewedFinding): string => {
  if (finding.kind === 'pgt_embryo') return describeEmbryo(finding);
  const noun = FINDING_NOUN[finding.kind];
  if (finding.reasons.includes('clinvar_not_checked')) {
    return `The small variants could not be checked for ClinVar pathogenic ones${
      finding.status === 'no_clinvar_release' ? ': CoGA holds no ClinVar release for this assembly' : ''
    }`;
  }
  if (finding.key === null) return `The ${noun} calls could not be read`;
  const known = finding.known_pathogenic.map((variant, _index, all) =>
    all.length > 1 ? `${variant.name}: ${describeKnownPathogenic(variant)}` : describeKnownPathogenic(variant),
  );
  const calls = finding.samples
    .map(
      (sample) =>
        `${sample.sample ?? 'a sample'} ${(sample.status ?? 'status not recorded').replace(/_/g, ' ')}${
          sample.near_boundary ? ' (near a boundary)' : ''
        }`,
    )
    .join(', ');
  return `${unreviewedName(finding, finding.key)} (${noun}): ${[calls, ...known, ...finding.reasons.map((reason) => UNFINISHED_WORDS[reason])].filter(Boolean).join('; ')}`;
};
