import React from 'react';
import type { SnapshotMember } from '../../lib/apiSchema.generated';
import { joinWithAnd } from '../../lib/format';
import { tissueLabel } from '../../lib/sampleTissue';
import RecordSectionBlock from './SignedRecordSectionBlock';
import type { SignedReport } from './signedReportRecord';

const SEX_WORDS: Record<SnapshotMember['sex'], string> = { male: 'male', female: 'female', und: 'sex unknown' };
const STATUS_WORDS: Record<SnapshotMember['clinical_status'], string> = {
  affected: 'affected',
  unaffected: 'unaffected',
  unknown: 'affected status unknown',
};

/**
 * A member as the record froze it: "proband, female, affected, blood; same individual as
 * PROBAND_L and PROBAND_M". A tissue is named only where one was recorded.
 */
export const describeSignedMember = (member: SnapshotMember): string => {
  const traits = [member.role, SEX_WORDS[member.sex], STATUS_WORDS[member.clinical_status], tissueLabel(member.tissue)]
    .filter(Boolean)
    .join(', ');
  return member.same_individual_as.length
    ? `${traits}; same individual as ${joinWithAnd(member.same_individual_as)}`
    : traits;
};

/**
 * The members whose samples the analysis read when the version was signed: each one's role, sex,
 * affected status and tissue, and the other samples of its person. A person sampled in several
 * tissues is several members, so the record says which sample, of which tissue, each result is of.
 */
const SignedMembersSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => (
  <RecordSectionBlock title="Members" what="the members the analysis read" section={record.members} version={version}>
    {({ members }) =>
      members.length ? (
        <>
          <p className="report-paragraph">
            The members whose samples the analysis read when this version was signed, with the tissue each
            sample was taken from where one was recorded.
          </p>
          <ul className="report-signed-list">
            {members.map((member) => (
              <li key={member.sample_id}>
                <strong>{member.sample_id}</strong> — {describeSignedMember(member)}
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="report-paragraph">The analysis read no member’s sample.</p>
      )
    }
  </RecordSectionBlock>
);

export default SignedMembersSection;
