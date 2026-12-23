import React from 'react';

import type { ApiClassificationDrift } from '../../lib/apiTypes';
import { describeClassificationDrift, describeStructuralDrift } from './liveReportGeneContext';
import { splitNotedDrift } from './signedDriftWording';

/** The evidence-drift banners of the live report: a classification whose evidence moved since it was made. */
const ReportDrift: React.FC<{
  failed: boolean;
  drift: ApiClassificationDrift | undefined;
}> = ({ failed, drift }) => {
  // The small variants' drift and the structural variants' / CNVs' drift, in one banner; a
  // ClinVar review status or stars that moved on the same classification apart, as the
  // sign-out does not count it.
  const { counted: small, noted } = splitNotedDrift(drift?.drifted ?? []);
  const structural = drift?.structural?.drifted ?? [];
  const count = (drift?.drifted_count ?? 0) + (drift?.structural?.drifted_count ?? 0);
  return (
    <>
      {failed ? (
        <section className="surface-card report-drift" role="alert">
          <p className="report-drift-title">⚠ Evidence drift could not be checked</p>
          <p className="report-paragraph report-drift-lead">
            Whether the annotation behind a reported classification has changed since it was made
            is not known. Sign-out checks it again.
          </p>
        </section>
      ) : drift && count > 0 ? (
        <section className="surface-card report-drift" role="alert">
          <p className="report-drift-title">
            ⚠ {count} classification{count === 1 ? '' : 's'}{' '}
            {count === 1 ? 'has' : 'have'} evidence changes since being made
          </p>
          <p className="report-paragraph report-drift-lead">
            The evidence behind the following classification
            {count === 1 ? '' : 's'} has changed since it was recorded. Re-review before
            sign-out.
          </p>
          <ul className="report-drift-list">
            {small.map((item) => (
              <li key={item.variant_id}>
                <strong>{item.variant_id}</strong> — {describeClassificationDrift(item)}
                {item.classified_by ? (
                  <span className="report-drift-meta"> (classified by {item.classified_by})</span>
                ) : null}
              </li>
            ))}
            {structural.map((item) => (
              <li key={`sv:${item.variant_id}`}>
                <strong>{item.variant_id}</strong> (structural variant) —{' '}
                {describeStructuralDrift(item)}
                {item.classified_by ? (
                  <span className="report-drift-meta"> (classified by {item.classified_by})</span>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {noted.length ? (
        <section className="surface-card">
          <p className="report-paragraph">
            Noted, not counted at sign-out: the review status or the stars of the same ClinVar
            classification changed since it was made.
          </p>
          <ul className="report-drift-list">
            {noted.map((item) => (
              <li key={item.variant_id}>
                <strong>{item.variant_id}</strong> — {describeClassificationDrift(item)}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </>
  );
};

export default ReportDrift;
