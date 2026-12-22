import React, { useState } from 'react';
import type { FamilyCatalogRowOut } from '../lib/apiSchema.generated';
import { getErrorMessage } from '../lib/errorMessage';
import { analysisName } from '../lib/familyAnalyses';
import type { FamilyCatalogPage } from '../lib/familyCatalog';
import { FAMILY_PURPOSE_LABELS } from '../lib/familyPurpose';
import { formatShortDate } from '../lib/format';
import { formatUserRef } from '../lib/users';
import FamilyStatusBadge from './FamilyStatusBadge';
import VizTooltip from './visualizations/VizTooltip';

/** Previous and Next through a paged family list, with the rows in view; none for one page. */
export const FamilyCatalogPager: React.FC<{ catalog: FamilyCatalogPage }> = ({ catalog }) => {
  const { data, page, setPage, isFetching } = catalog;
  if (!data || data.total <= data.page_size) return null;
  const first = (page - 1) * data.page_size + 1;
  const last = Math.min(page * data.page_size, data.total);
  return (
    <div className="family-catalog-pager">
      <button
        type="button"
        className="button-secondary"
        disabled={page <= 1 || isFetching}
        onClick={() => setPage(page - 1)}
      >
        Previous
      </button>
      <span className="table-subtle">
        {first}–{last} of {data.total.toLocaleString()}
      </span>
      <button
        type="button"
        className="button-secondary"
        disabled={last >= data.total || isFetching}
        onClick={() => setPage(page + 1)}
      >
        Next
      </button>
    </div>
  );
};

/** A family's analyses, each with its request number and latest signed version, and whether its import completed. */
const FamilyAnalyses: React.FC<{ family: FamilyCatalogRowOut }> = ({ family }) => (
  <>
    {family.analyses.map(({ analysis, request_id, signed_version, signed_at }) => (
      <div key={analysis ?? ''}>
        {analysis === null ? 'No analysis named' : analysisName(analysis)}{' '}
        <span className="table-subtle">
          {request_id === null ? '' : `request ${request_id}, `}
          {signed_version === null ? 'not signed' : `signed v${signed_version}, ${formatShortDate(signed_at)}`}
        </span>
      </div>
    ))}
    {family.import_incomplete && <span className="badge-chip badge-chip--danger">Import incomplete</span>}
  </>
);

interface FamilyCatalogTableProps {
  catalog: FamilyCatalogPage;
  renderFamilyName: (familyId: string) => React.ReactNode;
  /** Adds a Projects column naming each family's projects (the search results). */
  projectNames?: ReadonlyMap<string, string>;
  emptyMessage: string;
}

/** One page of the family catalogue: a row per family, and the pager under it. */
const FamilyCatalogTable: React.FC<FamilyCatalogTableProps> = ({
  catalog,
  renderFamilyName,
  projectNames,
  emptyMessage,
}) => {
  const [sampleTooltip, setSampleTooltip] = useState<{ ids: string[]; x: number; y: number } | null>(
    null,
  );
  const { data, isLoading, error } = catalog;

  if (isLoading) return <p className="table-empty">Loading families…</p>;
  if (error) return <p className="table-empty">{getErrorMessage(error, 'The families could not be loaded.')}</p>;
  if (!data || data.items.length === 0) return <p className="table-empty">{emptyMessage}</p>;

  const showSamples = (family: FamilyCatalogRowOut) => (event: React.MouseEvent) => {
    if (family.sample_ids.length > 0) {
      setSampleTooltip({ ids: family.sample_ids, x: event.clientX, y: event.clientY });
    }
  };

  return (
    <div className="family-catalog-detail overflow-x-auto">
      <table className="analysis-table family-catalog-nested">
        <colgroup>
          <col className="family-catalog-family-column" />
          {projectNames && <col className="family-catalog-projects-column" />}
          <col className="family-catalog-samples-column" />
          <col className="family-catalog-analyses-column" />
          <col className="family-catalog-status-column" />
          <col className="family-catalog-assigned-column" />
          <col className="family-catalog-reviewed-column" />
          <col className="family-catalog-added-column" />
        </colgroup>
        <thead>
          <tr>
            <th>Family ID</th>
            {projectNames && <th>Projects</th>}
            <th>Samples</th>
            <th>Analyses</th>
            <th>Status</th>
            <th>Assigned to</th>
            <th>Reviewed by</th>
            <th>Date added</th>
          </tr>
        </thead>
        <tbody>
          {data.items.map((family) => (
            <tr key={family.family_id}>
              <td className="family-catalog-family-cell">
                {renderFamilyName(family.family_id)}
                {family.purpose !== 'patient' && (
                  <span className="badge-chip">{FAMILY_PURPOSE_LABELS[family.purpose]}</span>
                )}
              </td>
              {projectNames && (
                <td className="family-catalog-projects-cell">
                  {family.project_ids.map((projectId) => projectNames.get(projectId) ?? projectId).join(', ') ||
                    'No project'}
                </td>
              )}
              <td className="family-catalog-samples-cell">
                <span
                  className="family-catalog-sample-count"
                  onMouseEnter={showSamples(family)}
                  onMouseMove={showSamples(family)}
                  onMouseLeave={() => setSampleTooltip(null)}
                >
                  {family.sample_ids.length}
                </span>
              </td>
              <td>
                <FamilyAnalyses family={family} />
              </td>
              <td className="family-catalog-status-cell">
                <FamilyStatusBadge status={family.status} />
              </td>
              <td className="family-catalog-assigned-cell">{formatUserRef(family.assigned_to)}</td>
              <td className="family-catalog-reviewed-cell">{formatUserRef(family.reviewed_by)}</td>
              <td className="family-catalog-added-cell" title="Date added to the system">
                {formatShortDate(family.created_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <FamilyCatalogPager catalog={catalog} />
      {sampleTooltip && (
        <VizTooltip x={sampleTooltip.x} y={sampleTooltip.y}>
          {sampleTooltip.ids.join(', ')}
        </VizTooltip>
      )}
    </div>
  );
};

export default FamilyCatalogTable;
