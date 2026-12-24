import React from 'react';
import type { SnapshotRepeatLocus } from '../../lib/apiSchema.generated';
import { repeatParentRemarks } from '../../lib/repeatParents';
import { repeatLocusCall } from '../../lib/repeatStatus';
import RepeatCallStatus, { RepeatStatusChip } from './RepeatCallStatus';
import {
  describeCountUnits,
  describeRepeatCallMarks,
  describeRepeatLocusEvidence,
  describeRepeatSizes,
  describeRepeatThresholds,
} from './signedRepeatWording';

/**
 * A repeat locus of the signed record, as the signed view lists it: its inheritance and thresholds,
 * each sample's call with its status, what its alleles say at that inheritance and a child's of the
 * parents, QA's count correction and what each count rested on. "FXN (FRDA_FXN), Friedreich ataxia: Pathogenic
 * (inheritance AR; grey zone from 34, pathogenic from 56; motif AAG). MOTHER 1/2: 9, 800 repeats —
 * Pathogenic One of two alleles (recessive disease). Count correction: none (no QA record)."
 */
const SignedRepeatLocus: React.FC<{ locus: SnapshotRepeatLocus }> = ({ locus }) => {
  const evidence = describeRepeatLocusEvidence(locus);
  return (
    <li>
      <strong>
        {locus.gene ?? locus.locus_id}
        {locus.locus_id !== locus.gene ? ` (${locus.locus_id})` : ''}
      </strong>
      {locus.disease ? `, ${locus.disease}` : ''}: <RepeatStatusChip call={repeatLocusCall(locus, locus.calls)} /> (
      {locus.inheritance ? `inheritance ${locus.inheritance}; ` : ''}
      {describeRepeatThresholds(locus)}
      {locus.motif ? `; motif ${locus.motif}` : ''}).{' '}
      {locus.calls.map((call, index) => (
        <React.Fragment key={call.sample}>
          {index ? '; ' : ''}
          {describeRepeatSizes(call)} — <RepeatCallStatus call={call} remarks={repeatParentRemarks(call)} />
          {describeRepeatCallMarks(call)}
        </React.Fragment>
      ))}
      {locus.calls.length ? '. ' : ''}Count correction: {describeCountUnits(locus.count_units)}.
      {evidence ? ` Alleles: ${evidence}` : null}
    </li>
  );
};

export default SignedRepeatLocus;
