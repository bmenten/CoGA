import React from 'react';

import CoupleScreen from './CoupleScreen';
import RecordSectionBlock from './SignedRecordSectionBlock';
import type { SignedReport } from './signedReportRecord';

/**
 * What the two partners of a carrier screen carry together, as the record froze it: the screen of the
 * *Carrier couple* page, without links. The record of any other family has no such section.
 */
const SignedCoupleSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => {
  const section = record.carrierCouple;
  if (section.state === 'absent') return null;
  return (
    <RecordSectionBlock
      title="Carrier couple"
      what="what the partners carry together"
      section={section}
      version={version}
    >
      {(screen) => <CoupleScreen screen={screen} />}
    </RecordSectionBlock>
  );
};

export default SignedCoupleSection;
