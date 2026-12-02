import React from 'react';
import type { SignedRecordSection } from './signedReportRecord';

/**
 * A section of what the analysis looked at, in each of its states: not captured when it could
 * not be read, else as `children` renders it. Every section of signed_record_sections.py is shown
 * through this, so none drops out of the signed view without a trace.
 */
export default function RecordSectionBlock<T>({
  title,
  what,
  section,
  version,
  children,
}: {
  title: string;
  /** What the section holds, in the sentence that says it was not captured. */
  what: string;
  section: SignedRecordSection<T>;
  version: number;
  children: (value: T) => React.ReactNode;
}) {
  return (
    <section className="surface-card report-signed-checks">
      <h2 className="report-audit-heading">{title}</h2>
      {section.state === 'unavailable' ? (
        <p className="report-paragraph" role="note">
          Not captured: {what} could not be read when version {version} was signed ({section.reason}).
        </p>
      ) : (
        children(section.value)
      )}
    </section>
  );
}
