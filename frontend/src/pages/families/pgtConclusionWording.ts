// What an analyst concludes of a PGT embryo (REQ-PGT-017, `pgt_conclusion_rules.py`), worded once for the
// embryo results of the family page and the live report, the sign-out dialog and the signed view. Which
// conclusion may follow which call is the server's rule: these are only its words.

import type {
  PgtConcludedIndicationOut,
  PgtCopyNumberOut,
  PgtEmbryoConclusionOut,
} from '../../lib/apiSchema.generated';
import { segregationStateLabel } from '../../lib/embryoSegregation';
import { formatUtcMinute, joinWithAnd } from '../../lib/format';
import { ONE_SIDE_LABELS } from '../../lib/pgtRelativeReadings';
import { copyNumberLimits } from './pgtCopyNumberWording';

export type ConcludedResult = PgtConcludedIndicationOut['result'];
export type ConcludedChromosomes = PgtEmbryoConclusionOut['chromosomes'];

export const RESULT_LABEL: Record<ConcludedResult, string> = {
  affected_or_at_risk: segregationStateLabel('affected_or_at_risk'),
  carrier: segregationStateLabel('carrier'),
  unaffected_non_carrier: segregationStateLabel('unaffected_non_carrier'),
  ...ONE_SIDE_LABELS,
  inconclusive: 'Inconclusive',
  no_result: 'No result',
};

export const CHROMOSOMES_LABEL: Record<ConcludedChromosomes, string> = {
  no_abnormality_seen: 'No abnormality seen',
  abnormal: 'Abnormal',
  not_assessable: 'Not assessable',
  mosaic_low: 'Suggestive of mosaicism, low range',
  mosaic_high: 'Suggestive of mosaicism, high range',
  not_requested: 'Not part of this request',
};

/** What a choice means, where its name does not say it. */
export const CHOICE_MEANING: Partial<Record<ConcludedResult | ConcludedChromosomes, string>> = {
  inconclusive: 'results, but no diagnosis',
  no_result: 'such as a failed amplification',
  mosaic_low: 'below 50% of the cells',
  mosaic_high: 'from 50% of the cells',
};

export const CONCLUSION_BESIDE_CALLS =
  'A conclusion stands beside CoGA’s calls and never changes them. The signed record holds both.';

/** What "No abnormality seen" does not say, whatever the limits of the embryo's calls. */
export const NO_ABNORMALITY_SEEN_NOTE =
  '“No abnormality seen”: the analyst saw no gain or loss of more than 10 Mb on the embryo’s tracks. It does not mean normal chromosomes, and a biopsy is not the whole embryo.';

/** That note with the limits CoGA called the gains and losses of these embryos with, and which of them it had
 * no such calls of; or that they could not be read. */
export const noAbnormalitySeenLimits = (
  copyNumber: PgtCopyNumberOut | { unavailable: string },
  samples: string[],
): string => {
  if ('unavailable' in copyNumber) return `${NO_ABNORMALITY_SEEN_NOTE} ${copyNumber.unavailable}`;
  const called = copyNumber.embryos.filter(({ sample, callers }) => samples.includes(sample) && callers.length);
  const without = samples.filter((sample) => !called.some((embryo) => embryo.sample === sample));
  return [
    NO_ABNORMALITY_SEEN_NOTE,
    ...(called.length ? [copyNumberLimits(called)] : []),
    ...(without.length ? [`CoGA had no copy-number calls of ${joinWithAnd(without)}.`] : []),
  ].join(' ');
};

/** What CoGA said of the embryo when it was concluded: "Uninformative; carrier or affected", "not called". */
const describeCall = ({ call, one_side: oneSide }: PgtConcludedIndicationOut): string =>
  [call ? segregationStateLabel(call) : 'not called', ...(oneSide ? [ONE_SIDE_LABELS[oneSide].toLowerCase()] : [])].join(
    '; ',
  );

/** A concluded result, with CoGA's call where the two differ: "Inconclusive (CoGA: Carrier)". One made of an
 * earlier result always names the call it was made beside, as that is CoGA's no more: "Unaffected (CoGA then:
 * Unaffected)". */
export const describeResult = (concluded: PgtConcludedIndicationOut, current: boolean): string =>
  current && concluded.result === concluded.call
    ? RESULT_LABEL[concluded.result]
    : `${RESULT_LABEL[concluded.result]} (CoGA${current ? '' : ' then'}: ${describeCall(concluded)})`;

/** The result at each indication, by its name where there are several. */
export const describeResults = ({ results, current }: PgtEmbryoConclusionOut): string[] =>
  results.map((concluded) =>
    results.length > 1
      ? `${concluded.label}: ${describeResult(concluded, current)}`
      : describeResult(concluded, current),
  );

/** "analyst, 2026-12-24 09:30 UTC" */
export const concludedBy = ({ updated_by: author, updated_at: at }: PgtEmbryoConclusionOut): string =>
  `${author}, ${formatUtcMinute(at)}`;

/** A whole conclusion on one line: "Carrier; chromosomes: Abnormal. “Trisomy 21.” (analyst, …)". */
export const describeConclusion = (conclusion: PgtEmbryoConclusionOut): string =>
  `${[...describeResults(conclusion), `chromosomes: ${CHROMOSOMES_LABEL[conclusion.chromosomes]}`].join('; ')}.${
    conclusion.note ? ` “${conclusion.note}”` : ''
  } (${concludedBy(conclusion)})`;
