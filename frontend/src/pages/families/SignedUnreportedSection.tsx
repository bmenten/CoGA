import React from 'react';

import { plural } from '../../lib/countOf';
import RecordSectionBlock from './SignedRecordSectionBlock';
import type { SignedReport } from './signedReportRecord';

/**
 * The class 4 and 5 variants that did not hold the Report tag when the version was signed: the
 * outcome was chosen beside them (REQ-TRACE-031).
 */
const SignedUnreportedSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => (
  <RecordSectionBlock
    title="Class 4 and 5 variants not on the report"
    what="the class 4 and 5 variants that are not on the report"
    section={record.unreportedPathogenic}
    version={version}
  >
    {({ variants, one_partner_only: onePartnerOnly }) => (
      <>
        <p className="report-paragraph">
          The variants classified as class 4 or 5 without the Report tag when this version was signed
          {variants.length ? ':' : onePartnerOnly ? ': none listed.' : ': none.'}
        </p>
        {variants.length ? (
          <ul className="report-signed-list">
            {variants.map((variant) => (
              <li key={`${variant.kind}:${variant.variant_id}`}>
                <strong>{variant.name}</strong> — {variant.class_shown}
              </li>
            ))}
          </ul>
        ) : null}
        {onePartnerOnly ? (
          <p className="report-paragraph">
            Not listed: {plural(onePartnerOnly, 'variant')} that only one partner carries, not X-linked.
          </p>
        ) : null}
      </>
    )}
  </RecordSectionBlock>
);

export default SignedUnreportedSection;
