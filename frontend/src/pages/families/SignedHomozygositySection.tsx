import React from 'react';

import type { FamilyHomozygosityOut } from '../../lib/apiSchema.generated';
import HomozygosityReading from './HomozygosityReading';
import RecordSectionBlock from './SignedRecordSectionBlock';
import type { SignedRecordSection } from './signedReportRecord';

/** The homozygous stretches and the parental origin as the record froze them (REQ-QC-012). */
const SignedHomozygositySection: React.FC<{
  section: SignedRecordSection<FamilyHomozygosityOut>;
  version: number;
}> = ({ section, version }) => (
  <RecordSectionBlock
    title="Homozygous stretches and parental origin"
    what="the homozygous stretches and the parental origin"
    section={section}
    version={version}
  >
    {(reading) => <HomozygosityReading reading={reading} />}
  </RecordSectionBlock>
);

export default SignedHomozygositySection;
