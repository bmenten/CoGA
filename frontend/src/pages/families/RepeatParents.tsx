import React from 'react';
import InfoTip from '../../components/InfoTip';
import type { ApiRepeatExpansionRow } from '../../lib/apiTypes';
import { REPEAT_PARENTAL_FIT_NOTE, repeatParentalFits, type RepeatParentRemark } from '../../lib/repeatParents';

/** What is said of a call's alleles and the parents, on one line, each with what it leaves open on hover or focus. */
export const RepeatParentRemarks: React.FC<{ remarks: RepeatParentRemark[] }> = ({ remarks }) => (
  <>
    {remarks.map(({ words, note }, index) => (
      <React.Fragment key={words}>
        {index ? ' · ' : null}
        {note ? (
          <InfoTip staticChild className="variant-card-term" label={note}>
            {words}
          </InfoTip>
        ) : (
          words
        )}
      </React.Fragment>
    ))}
  </>
);

/**
 * At how many loci each child's alleles fit the parents', in the page's header: a check on the repeat
 * file, without a verdict. The loci that do not fit are named on hover or focus. Nothing in a family
 * without a child and a parent to compare.
 */
export const RepeatParentalFitFact: React.FC<{ loci: ApiRepeatExpansionRow[]; samples: string[] }> = ({
  loci,
  samples,
}) => {
  const children = repeatParentalFits(
    loci.map((row) => ({ name: row.display_name, calls: Object.values(row.calls) })),
    samples,
  );
  if (!children.length) return null;
  return (
    <div className="family-workspace-stat">
      <span className="stat-label">Alleles fit the parents</span>
      <strong className="family-workspace-stat-value">
        {children.map(({ sample, fits, exceptions }, index) => (
          <React.Fragment key={sample}>
            {index ? ' · ' : null}
            <InfoTip staticChild className="variant-card-term" label={`${exceptions} ${REPEAT_PARENTAL_FIT_NOTE}`}>
              {children.length > 1 ? `${sample} ${fits}` : fits}
            </InfoTip>
          </React.Fragment>
        ))}
      </strong>
    </div>
  );
};
