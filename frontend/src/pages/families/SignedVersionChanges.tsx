import React, { useState } from 'react';

import type { ReportSnapshot } from '../../lib/apiSchema.generated';
import { useSignedVersion } from './reportSignoutQueries';
import { describePartChange, signedVersionChanges, type FindingChange } from './signedRecordComparison';

const CHANGE_WORDS: Record<FindingChange['change'], string> = {
  added: 'Added',
  removed: 'No longer in the record',
  changed: 'Changed',
};

const ChangeList: React.FC<{ from: ReportSnapshot; to: ReportSnapshot }> = ({ from, to }) => {
  const { outcome, findings, sections } = signedVersionChanges(from, to);
  return (
    <>
      {outcome ? (
        <p className="report-paragraph">
          <strong>{describePartChange(outcome)}</strong>
        </p>
      ) : null}
      {findings.length ? (
        <ul className="report-signed-list" aria-label="Changed findings">
          {findings.map(({ kind, key, change, name, shownClass, parts }) => (
            <li key={`${kind}:${key}`}>
              <strong>{CHANGE_WORDS[change]}:</strong> {name}
              {parts.length ? (
                <ul className="report-signed-list">
                  {parts.map((part) => (
                    <li key={part.part}>{describePartChange(part)}</li>
                  ))}
                </ul>
              ) : (
                ` — ${shownClass}`
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="report-paragraph">The reported findings and their reviews are the same in both versions.</p>
      )}
      <p className="report-paragraph">
        {sections ? `Also different: ${sections}.` : 'Nothing else of the report’s content differs.'}
      </p>
    </>
  );
};

/**
 * What this signed version holds otherwise than an earlier one of its analysis, from the two frozen
 * records alone (REQ-TRACE-028): the author of the EPD report reads what an amendment changed
 * without reading both. It is no part of the signed record, so it is not printed with it.
 */
const SignedVersionChanges: React.FC<{
  familyId: string;
  version: number;
  snapshot: ReportSnapshot;
  /** The versions of the same analysis signed before it, the last first; at least one. */
  earlier: number[];
}> = ({ familyId, version, snapshot, earlier }) => {
  const [since, setSince] = useState(earlier[0]);
  const { data, isError } = useSignedVersion(familyId, since);
  return (
    <section className="surface-card no-print" aria-label="Changes since an earlier version">
      <h2 className="report-audit-heading">What changed since signed version {since}</h2>
      {earlier.length > 1 ? (
        <label className="report-paragraph report-signed-changes-since">
          Compare version {version} with
          <select value={since} onChange={(event) => setSince(Number(event.target.value))}>
            {earlier.map((entry) => (
              <option key={entry} value={entry}>
                version {entry}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {data?.snapshot ? (
        <>
          {data.verified === false ? (
            <p className="report-signed-warning" role="alert">
              <strong>⚠ The stored record of version {since} does not match its content hash.</strong> It may have been
              changed after it was signed, so this comparison cannot be relied on.
            </p>
          ) : null}
          <ChangeList from={data.snapshot} to={snapshot} />
        </>
      ) : isError || data ? (
        <p className="report-paragraph" role="alert">
          Signed version {since} could not be read, so the two cannot be compared.
        </p>
      ) : (
        <p className="report-paragraph">Reading signed version {since}…</p>
      )}
    </section>
  );
};

export default SignedVersionChanges;
