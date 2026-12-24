import React from 'react';
import InfoTip from '../../components/InfoTip';
import type { ApiRepeatInheritanceReading, ApiRepeatStatus } from '../../lib/apiTypes';
import type { RepeatParentRemark } from '../../lib/repeatParents';
import {
  REPEAT_READING_LABEL,
  REPEAT_READING_NOTE,
  repeatColourStatus,
  repeatStatusLabel,
  type RepeatCallReading,
} from '../../lib/repeatStatus';
import { StatusChip, type GenotypeTone } from './FamilyGenotypeGrid';
import { RepeatParentRemarks } from './RepeatParents';

/**
 * A repeat call's status in its colour, with what its alleles say at the locus's inheritance
 * beside it: the same on the repeat page and on the report, live and signed.
 */

// Each status's tone. A review call has a tone of its own, never another status's.
export const REPEAT_STATUS_TONE: Record<ApiRepeatStatus, GenotypeTone> = {
  normal: 'ref',
  intermediate: 'warn',
  premutation: 'warn',
  pathogenic: 'alert',
  not_assessed: 'info',
  review: 'review',
  unknown: 'na',
};

/** A call's tone: that of the status it is coloured as. */
export const repeatCallTone = (call: RepeatCallReading): GenotypeTone => REPEAT_STATUS_TONE[repeatColourStatus(call)];

/** A call's or a locus's status as a chip in its tone; a normal one is plain text. */
export const RepeatStatusChip: React.FC<{ call: RepeatCallReading }> = ({ call }) => {
  const label = repeatStatusLabel(call.status, call.review_reason);
  return call.status === 'normal' ? <>{label}</> : <StatusChip tone={repeatCallTone(call)}>{label}</StatusChip>;
};

/** A reading's words, with what it leaves open on hover or focus. */
export const RepeatReadingWords: React.FC<{ reading: ApiRepeatInheritanceReading }> = ({ reading }) => {
  const note = REPEAT_READING_NOTE[reading];
  const words = REPEAT_READING_LABEL[reading];
  return note ? (
    <InfoTip staticChild className="variant-card-term" label={note}>
      {words}
    </InfoTip>
  ) : (
    <span>{words}</span>
  );
};

/** A call's or a locus's status, with its reading's words beside it and, on a report, what is said of a child's alleles and the parents. */
const RepeatCallStatus: React.FC<{ call: RepeatCallReading; remarks?: RepeatParentRemark[] }> = ({
  call,
  remarks = [],
}) => (
  <>
    <RepeatStatusChip call={call} />
    {call.inheritance_reading ? (
      <>
        {' '}
        <RepeatReadingWords reading={call.inheritance_reading} />
      </>
    ) : null}
    {remarks.length ? (
      <>
        {' · '}
        <RepeatParentRemarks remarks={remarks} />
      </>
    ) : null}
  </>
);

export default RepeatCallStatus;
