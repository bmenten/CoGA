import React from 'react';
import type {
  SnapshotIndication,
  SnapshotIndicationMember,
  SnapshotMemberPhenotype,
  SnapshotPhenotypeTerm,
} from '../../lib/apiSchema.generated';
import { describeCarrierTest, describeCausalVariants } from '../../lib/causalVariants';
import { CLEAR_DONOR_LABELS } from '../../lib/familyIndication';
import { joinWithAnd } from '../../lib/format';
import RecordSectionBlock from './SignedRecordSectionBlock';
import { describeRoiSpan } from './signedPgtWording';
import type { SignedReport } from './signedReportRecord';

const STATUS_WORDS: Record<SnapshotPhenotypeTerm['status'], string> = {
  present: '',
  absent: 'absent: ',
  unknown: 'not known: ',
};

/** A member's terms: "Seizure (HP:0001250); absent: Hypotonia (HP:0001252)". */
export const describeSignedPhenotype = ({ terms }: SnapshotMemberPhenotype): string =>
  (Object.keys(STATUS_WORDS) as SnapshotPhenotypeTerm['status'][])
    .map((status) => ({ status, held: terms.filter((term) => term.status === status) }))
    .filter(({ held }) => held.length)
    .map(({ status, held }) => STATUS_WORDS[status] + joinWithAnd(held.map((term) => `${term.label} (${term.hpo_id})`)))
    .join('; ');

const describeStatuses = (member: SnapshotIndicationMember): string | null => {
  const statuses = [
    member.clinical_status === 'unknown' ? null : member.clinical_status,
    member.carrier_status === 'carrier' ? `${member.carrier_type ? `${member.carrier_type} ` : ''}carrier` : null,
    member.carrier_status === 'not_carrier' ? 'not a carrier' : null,
    member.carrier_test ? `carrier test: ${describeCarrierTest(member.carrier_test)}` : null,
    member.pgt_role === 'index' ? 'index' : null,
    member.pgt_role === 'affected_parent' ? 'the affected parent' : null,
  ].filter(Boolean);
  return statuses.length ? `${member.sample_id} ${statuses.join(', ')}` : null;
};

/**
 * What an indication asks: "CFTR, 7:117,480,025–117,668,665; AR; Causal variant: c.10G>A; MOTHER proven
 * carrier, carrier test: causal variant 1, report R-1". A region that was not found on the family's assembly
 * says so, no causal variant recorded is left to the PGT results to say, and a member whose statuses are all
 * unknown is left out.
 */
export const describeSignedIndication = (indication: SnapshotIndication): string =>
  [
    indication.roi
      ? `${indication.roi.label}, ${describeRoiSpan(indication.roi)}`
      : indication.roi_query
        ? `${indication.roi_query}, not found on the assembly`
        : 'no region of interest',
    indication.inheritance_model ?? 'no inheritance model',
    ...(indication.clear_donor ? [CLEAR_DONOR_LABELS[indication.clear_donor]] : []),
    ...(indication.causal_variants.length ? [describeCausalVariants(indication.causal_variants)] : []),
    ...indication.members.map(describeStatuses).filter(Boolean),
  ].join('; ');

/**
 * What the analysis was asked, as the record froze it: the phenotype of the members it read, which
 * the ranking and the criteria PP4 and PS2 rest on, and what the family is analysed for.
 */
const SignedQuestionSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => (
  <RecordSectionBlock
    title="Phenotype and indications"
    what="the phenotype and the indications"
    section={record.clinicalQuestion}
    version={version}
  >
    {({ phenotypes, indications }) => (
      <>
        <p className="report-paragraph">
          {phenotypes.length
            ? 'The HPO terms of the members the analysis read, when this version was signed.'
            : 'No HPO term was recorded for a member the analysis read.'}
        </p>
        {phenotypes.length ? (
          <ul className="report-signed-list">
            {phenotypes.map((member) => (
              <li key={member.sample_id}>
                <strong>{member.sample_id}</strong> — {describeSignedPhenotype(member)}
              </li>
            ))}
          </ul>
        ) : null}
        <p className="report-paragraph">
          {indications.length ? 'What the family was analysed for.' : 'The family had no indication.'}
        </p>
        {indications.length ? (
          <ul className="report-signed-list">
            {indications.map((indication, index) => (
              <li key={`${indication.label}-${index}`}>
                <strong>{indication.label}</strong> — {describeSignedIndication(indication)}
              </li>
            ))}
          </ul>
        ) : null}
      </>
    )}
  </RecordSectionBlock>
);

export default SignedQuestionSection;
