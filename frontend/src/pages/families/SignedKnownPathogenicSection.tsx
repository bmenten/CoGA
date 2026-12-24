import React from 'react';

import type { SnapshotKnownPathogenic } from '../../lib/apiSchema.generated';
import {
  describeKnownPathogenic,
  knownPathogenicLeftOut,
  knownPathogenicNotChecked,
  knownPathogenicScope,
} from './knownPathogenicWording';
import RecordSectionBlock from './SignedRecordSectionBlock';
import type { SignedReport } from './signedReportRecord';

const CheckMade: React.FC<{ check: SnapshotKnownPathogenic }> = ({ check }) => (
  <>
    <p className="report-paragraph">
      Carried by an affected member, or by any member where none is affected. {knownPathogenicScope(check)}
      {check.variants.length ? '' : ' None named.'}
    </p>
    {check.variants.length ? (
      <ul className="report-signed-list">
        {check.variants.map((variant) => (
          <li key={`${variant.variant_id}:${variant.name}`}>
            <strong>{variant.name}</strong> ({variant.variant_id}) — {describeKnownPathogenic(variant)};{' '}
            {variant.reviewed ? 'reviewed' : <strong>not reviewed</strong>}
          </li>
        ))}
      </ul>
    ) : null}
    <p className="report-paragraph">
      {[knownPathogenicLeftOut(check), knownPathogenicNotChecked(check)].filter(Boolean).join(' ')}
    </p>
    {check.secondary_finding_not_known.length ? (
      <p className="report-paragraph">
        Not known whether on the ACMG SF list: {check.secondary_finding_not_known.join(', ')}.
      </p>
    ) : null}
  </>
);

const NOT_MADE: Record<Exclude<SnapshotKnownPathogenic['status'], 'checked'>, string> = {
  no_small_variants:
    'Not checked: the analysis held no small-variant call of an affected member, or of any member where none was affected.',
  no_clinvar_release: 'Not checked: CoGA held no ClinVar release for this assembly.',
};

/**
 * The small variants ClinVar calls (likely) pathogenic, as the sign-out of a rare-disease analysis
 * checked them (REQ-TRACE-016): what was read, what it named and how many it left out. The record of
 * any other application holds no such check.
 */
const SignedKnownPathogenicSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) =>
  record.knownPathogenic.state === 'absent' ? null : (
    <RecordSectionBlock
      title="ClinVar pathogenic variants"
      what="the check for ClinVar pathogenic variants"
      section={record.knownPathogenic}
      version={version}
    >
      {(check) =>
        check.status === 'checked' ? (
          <CheckMade check={check} />
        ) : (
          <p className="report-paragraph">{NOT_MADE[check.status]}</p>
        )
      }
    </RecordSectionBlock>
  );

export default SignedKnownPathogenicSection;
