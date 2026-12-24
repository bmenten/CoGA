import React from 'react';

import type { SnapshotMarkedSearch } from '../../lib/apiSchema.generated';
import { formatUtcMinute } from '../../lib/format';
import {
  markedSearchChange,
  markedSearchCount,
  markedSearchLimits,
  markedSearchReadings,
  markedSearchWords,
} from './markedSearches';

const KIND_WORDS: Record<SnapshotMarkedSearch['kind'], string> = {
  small_variants: 'small variants',
  structural_variants: 'structural variants',
};

/**
 * One marked search, the same on the variant pages, the live report and in a signed version
 * (REQ-TRACE-032): its filters, what it returned when it was marked, and whether the family
 * changed since. `actions` are the live lists' own.
 */
const MarkedSearchEntry: React.FC<{ search: SnapshotMarkedSearch; actions?: React.ReactNode }> = ({ search, actions }) => {
  const change = markedSearchChange(search);
  return (
    <li>
      <strong>{search.name}</strong> ({KIND_WORDS[search.kind]}){actions}
      <br />
      {markedSearchWords(search).join(' · ')}
      <br />
      Returned {markedSearchCount(search)}
      {search.variants ? '; CoGA does not know which were looked at.' : '.'}
      {markedSearchLimits(search).map((limit) => ` ${limit}`)}
      {change ? (
        <>
          {' '}
          <strong>{change}</strong>
        </>
      ) : null}
      <br />
      <span className="report-drift-meta">
        Marked by {search.marked_by}, {formatUtcMinute(search.marked_at)} · {markedSearchReadings(search)}
      </span>
    </li>
  );
};

export default MarkedSearchEntry;
