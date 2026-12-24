import React from 'react';

import RequestedPanelList from './RequestedPanelList';
import RecordSectionBlock from './SignedRecordSectionBlock';
import type { SignedReport } from './signedReportRecord';

/** The gene panels requested for the analysis and what was read of each when the version was signed
 * (REQ-DIAG-018). The record of a NIPT or a PGT holds no such section. */
const SignedRequestedPanelsSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) =>
  record.requestedPanels.state === 'absent' ? null : (
    <RecordSectionBlock
      title="Requested gene panels"
      what="the gene panels requested for the analysis"
      section={record.requestedPanels}
      version={version}
    >
      {(found) => <RequestedPanelList found={found} />}
    </RecordSectionBlock>
  );

export default SignedRequestedPanelsSection;
