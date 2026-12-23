import React from 'react';

import { auditTrailShownNotice, type ClinicalAuditTrail } from './clinicalAuditTrail';

/** The live report's clinical audit trail, as the page reads it a page at a time. */
const ReportAuditTrail: React.FC<{
  readOnly: boolean;
  failed: boolean;
  trail: ClinicalAuditTrail;
  query: {
    hasNextPage: boolean;
    isFetchingNextPage: boolean;
    isFetchNextPageError: boolean;
    fetchNextPage: () => Promise<unknown>;
  };
}> = ({ readOnly, failed, trail, query }) => {
  const shownNotice = auditTrailShownNotice(trail);
  return (
    <>
      {readOnly ? (
        // Said on screen and in print, so a reader's printout is not read as a report whose
        // trail holds no events.
        <section className="surface-card report-audit">
          <h2 className="report-audit-heading">Clinical audit trail</h2>
          <p className="report-paragraph report-audit-lead">
            Not shown: the audit trail is for analysts and administrators, and you have
            read-only access (reader) to this family&rsquo;s project.
          </p>
        </section>
      ) : failed ? (
        <section className="surface-card report-audit" role="alert">
          <h2 className="report-audit-heading">Clinical audit trail</h2>
          <p className="report-paragraph report-audit-lead">The audit trail could not be loaded.</p>
        </section>
      ) : trail.events.length ? (
        <section className="surface-card report-audit">
          <h2 className="report-audit-heading">Clinical audit trail</h2>
          <p className="report-paragraph report-audit-lead">
            An immutable record of who classified, tagged or annotated each variant, reviewed a
            compound-heterozygous pair, or changed the pedigree, the family&rsquo;s phenotypes or
            the case&rsquo;s status, assignee or reviewer, and when.
          </p>
          {shownNotice ? (
            // Printed with the list, as the notice at the top of the page is.
            <p className="report-paragraph report-incomplete-list">{shownNotice}</p>
          ) : null}
          <ul className="report-audit-list">
            {trail.events.map((event) => (
              <li key={event.id} className="report-audit-item">
                <span className="report-audit-time">
                  {event.created_at.replace('T', ' ').slice(0, 16)} UTC
                </span>
                <span className="report-audit-summary">
                  {event.variant_id ? <strong>{event.variant_id}</strong> : null}{' '}
                  {event.summary || event.action}
                </span>
                <span className="report-audit-actor">{event.actor}</span>
              </li>
            ))}
          </ul>
          {query.hasNextPage ? (
            <div className="inline-actions no-print">
              <button
                type="button"
                className="button-secondary"
                disabled={query.isFetchingNextPage}
                onClick={() => void query.fetchNextPage()}
              >
                {query.isFetchingNextPage ? 'Loading older events…' : 'Show older events'}
              </button>
              {query.isFetchNextPageError && !query.isFetchingNextPage ? (
                <span className="report-paragraph" role="alert">
                  The older events could not be loaded.
                </span>
              ) : null}
            </div>
          ) : null}
        </section>
      ) : null}
    </>
  );
};

export default ReportAuditTrail;
