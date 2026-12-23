import React from 'react';

import type { UnansweredLociOut, UnansweredLocusOut } from '../../lib/apiSchema.generated';
import { joinWithAnd } from '../../lib/format';
import type { FindingKind } from './findingReview';

const WORDS: Record<FindingKind, { locus: string; loci: string; calls: string }> = {
  repeat: { locus: 'repeat locus', loci: 'repeat loci', calls: 'repeat calls' },
  paraphase: { locus: 'Paraphase region', loci: 'Paraphase regions', calls: 'Paraphase results' },
};

/** How many loci gave some member no answer. */
export const unansweredCount = ({ loci, weak_evidence_loci: weak }: UnansweredLociOut): number =>
  loci.length + weak.length;

/** Who has no answer at the locus, and why. */
const gapWords = ({ no_call: noCall, not_in_file: notInFile }: UnansweredLocusOut): string =>
  [
    ...(noCall.length ? [`${joinWithAnd(noCall)}: no call`] : []),
    ...(notInFile.length ? [`${joinWithAnd(notInFile)}: not in the file under a name CoGA knows`] : []),
  ].join('; ');

/** The loci, each named once, together with those the same members have no answer at. */
const LociByGap: React.FC<{ loci: UnansweredLocusOut[] }> = ({ loci }) => {
  const byGap = new Map<string, UnansweredLocusOut[]>();
  loci.forEach((locus) => {
    const words = gapWords(locus);
    byGap.set(words, [...(byGap.get(words) ?? []), locus]);
  });
  return (
    <ul className="report-signed-list">
      {[...byGap].map(([words, group]) => (
        <li key={words}>
          {words} —{' '}
          {group.map((locus, index) => (
            <React.Fragment key={locus.locus_id}>
              {index ? '; ' : ''}
              <strong>{locus.name}</strong> ({locus.disease})
            </React.Fragment>
          ))}
        </li>
      ))}
    </ul>
  );
};

/**
 * The repeat loci or Paraphase regions that gave no answer (REQ-DIAG-004, REQ-DIAG-005), so that
 * their absence is not read as a normal result: on their page, on the live report and in the
 * signed record. The repeat loci with less than moderate evidence are a number that opens to
 * their names. Null: the family has no call.
 */
const UnansweredLoci: React.FC<{ kind: FindingKind; unanswered: UnansweredLociOut | null }> = ({
  kind,
  unanswered,
}) => {
  const words = WORDS[kind];
  if (!unanswered) return <p className="report-paragraph">This family has no {words.calls}.</p>;
  const { loci, weak_evidence_loci: weak, without_calls: withoutCalls, targeted } = unanswered;
  const count = unansweredCount(unanswered);
  return (
    <div className="space-y-1" role="group" aria-label={`${words.loci} without an answer`}>
      {count ? (
        <>
          <p className="report-paragraph">
            <strong>
              No answer at {count} {count === 1 ? words.locus : words.loci}.
            </strong>{' '}
            This is not a normal result.
            {targeted
              ? ' This assay reads only its target regions deeply, so a locus outside them can have no call.'
              : ''}
          </p>
          {loci.length ? <LociByGap loci={loci} /> : null}
          {weak.length ? (
            <details className="report-paragraph">
              <summary>{weak.length} with less than moderate evidence that they cause disease</summary>
              <LociByGap loci={weak} />
            </details>
          ) : null}
        </>
      ) : (
        <p className="report-paragraph">
          Every {words.locus} of the catalogue gave an answer in each member with {words.calls}.
        </p>
      )}
      {withoutCalls.length ? (
        <p className="report-paragraph">
          {joinWithAnd(withoutCalls)} {withoutCalls.length === 1 ? 'has' : 'have'} no {words.calls}.
        </p>
      ) : null}
    </div>
  );
};

export default UnansweredLoci;
