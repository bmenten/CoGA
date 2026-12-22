import React from 'react';
import { Link } from 'react-router';

import type { SignoutQueueItemOut } from '../../lib/apiSchema.generated';
import { analysisName, analysisQuery, analysisTypeOf } from '../../lib/familyAnalyses';
import { formatUtcMinute } from '../../lib/format';
import { raw, routePath } from '../../lib/routePath';
import { useSignoutQueue } from '../../lib/signoutQueue';
import QueryFailure from '../../components/QueryFailure';

/** The live report that signs the analysis out: the NIPT report for a monogenic NIPT. */
const reportPath = ({ family_id, analysis_type }: SignoutQueueItemOut): string =>
  analysisTypeOf(analysis_type) === 'monogenic_nipt'
    ? routePath`/families/${family_id}/nipt/report${raw(analysisQuery(analysis_type))}`
    : routePath`/families/${family_id}/report?${raw(
        new URLSearchParams({ view: 'live', ...(analysis_type ? { analysis: analysis_type } : {}) }).toString(),
      )}`;

const QueueTable: React.FC<{ title: string; empty: string; returned: boolean; items: SignoutQueueItemOut[] }> = ({
  title,
  empty,
  returned,
  items,
}) => (
  <section className="surface-card space-y-3" aria-label={title}>
    <h3 className="report-subheading">
      {title} ({items.length})
    </h3>
    {items.length ? (
      <div className="data-table-shell">
        <table className="analysis-table">
          <thead>
            <tr>
              <th>Family</th>
              <th>Analysis</th>
              <th>Submitted</th>
              <th>Changed since</th>
              <th>{returned ? 'Sent back' : 'To acknowledge, as submitted'}</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={`${item.family_id}-${item.analysis_type ?? ''}`}>
                <td>
                  <Link to={reportPath(item)}>{item.family_id}</Link>
                </td>
                <td>{item.analysis_type ? analysisName(item.analysis_type) : 'Whole family'}</td>
                <td>
                  {formatUtcMinute(item.submitted_at)} by {item.submitted_by}
                </td>
                <td>{item.changed_at ? `⚠ ${formatUtcMinute(item.changed_at)}` : 'No'}</td>
                <td>
                  {item.returned_at
                    ? `${formatUtcMinute(item.returned_at)} by ${item.returned_by}: ${item.return_reason}`
                    : item.concerns.map((concern) => <div key={concern.gate}>{concern.message}</div>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    ) : (
      <p className="report-paragraph">{empty}</p>
    )}
  </section>
);

/**
 * The analyses handed over for sign-out in the user's projects: those that wait for a supervisor,
 * and those sent back to who submitted them. The list decides nothing: each analysis is signed
 * out, or sent back, on its own report.
 */
const SignoutQueuePage: React.FC = () => {
  const queue = useSignoutQueue();
  const items = queue.data?.items ?? [];
  return (
    <div className="page-shell space-y-5">
      <section className="surface-card page-top-card">
        <div className="space-y-1">
          <p className="page-kicker">Signed records</p>
          <h2 className="catalog-card-title">Sign-out queue</h2>
          <p className="catalog-card-copy">
            The analyses submitted for sign-out, the longest waiting first. An analysis that was not submitted is not
            listed, and can be signed out from its report all the same.
          </p>
        </div>
      </section>
      {queue.isError ? (
        <QueryFailure what="the sign-out queue" error={queue.error} onRetry={() => void queue.refetch()} />
      ) : null}
      {queue.isLoading ? (
        <section className="surface-card">
          <p className="report-paragraph">Reading the queue…</p>
        </section>
      ) : null}
      {queue.data ? (
        <>
          <QueueTable
            title="Waiting for sign-out"
            empty="No analysis waits for sign-out."
            returned={false}
            items={items.filter((item) => item.returned_at === null)}
          />
          <QueueTable
            title="Sent back"
            empty="No analysis was sent back."
            returned
            items={items.filter((item) => item.returned_at !== null)}
          />
        </>
      ) : null}
    </div>
  );
};

export default SignoutQueuePage;
