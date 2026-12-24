import React from 'react';
import { useQuery } from '@tanstack/react-query';

import QueryFailure from '../../components/QueryFailure';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { SnapshotRequestedPanels, Unavailable } from '../../lib/apiSchema.generated';
import { familyQueryKey } from '../../lib/useFamilyRecord';
import RequestedPanelList from './RequestedPanelList';

/** The live report's section: the gene panels requested for the analysis it signs out, read against its
 * marked searches and its members' depth as the sign-out freezes them (REQ-DIAG-018). */
const ReportRequestedPanels: React.FC<{ familyId: string; analysis: string | null; projectId?: string }> = ({
  familyId,
  analysis,
  projectId,
}) => {
  const params = { analysis: analysis ?? undefined, project_id: projectId };
  const { data: found, isError, error, refetch } = useQuery<SnapshotRequestedPanels | Unavailable>({
    queryKey: familyQueryKey(familyId, 'requested-panels', params),
    // Read again each time the report opens: a panel edited since moves what it says.
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () => (await api.get(apiPath`/families/${familyId}/requested-panels`, { params })).data,
  });
  return (
    <section className="surface-card report-signed-checks" aria-label="Requested gene panels">
      <h2 className="report-audit-heading">Requested gene panels</h2>
      {isError ? (
        <QueryFailure what="the requested gene panels" error={error} onRetry={() => void refetch()} />
      ) : !found ? (
        <p className="report-paragraph">Loading…</p>
      ) : 'unavailable' in found ? (
        <p className="report-paragraph" role="note">
          {found.unavailable}
        </p>
      ) : (
        <RequestedPanelList found={found} />
      )}
    </section>
  );
};

export default ReportRequestedPanels;
