import React from 'react';

import MarkedSearchEntry from './MarkedSearchEntry';
import RecordSectionBlock from './SignedRecordSectionBlock';
import type { SignedReport } from './signedReportRecord';

/** The searches marked for the analysis, as they read when the version was signed (REQ-TRACE-032). */
const SignedSearchesSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => (
  <RecordSectionBlock
    title="Marked searches"
    what="the searches marked for the analysis"
    section={record.markedSearches}
    version={version}
  >
    {({ searches }) =>
      searches.length ? (
        <ul className="report-signed-list">
          {searches.map((search) => (
            <MarkedSearchEntry key={`${search.marked_at}:${search.name}`} search={search} />
          ))}
        </ul>
      ) : (
        <p className="report-paragraph">No search was marked for this analysis.</p>
      )
    }
  </RecordSectionBlock>
);

export default SignedSearchesSection;
