import React from 'react';
import api from '../../lib/api';
import FamilyDetailPage from '../families/FamilyDetailPage';
import RawFileProvenanceTable from './RawFileProvenanceTable';
import type { FamilyInventoryDetailOut } from '../../lib/apiSchema.generated';
import type { ProjectOption } from './dataManagementTypes';
import {
  FAMILY_TRACK_ORDER,
  SAMPLE_TRACK_ORDER,
  SMALL_VARIANT_STATE_LABELS,
  TRACK_LABELS,
  normalizeProjectIds,
  phenotypeLabel,
  roleLabel,
  trackSourceLabel,
  trackSources,
} from './dataManagementTypes';
import { apiPath } from '../../lib/apiPath';
import { formatCount } from '../../lib/format';

interface DataInventoryDetailProps {
  selectedFamilyId: string;
  selectedFamily?: FamilyInventoryDetailOut;
  selectedFamilyLoading: boolean;
  selectedFamilyErrorMessage?: string | null;
  projects: ProjectOption[];
  familyProjectDrafts: Record<string, string[]>;
  busyKey: string | null;
  onRunAction: (
    key: string,
    confirmation: string,
    action: () => Promise<unknown>,
    successMessage: string,
  ) => void;
  onResetFamilyProjects: (familyId: string) => void;
  onSaveFamilyProjects: (familyId: string) => void;
  onToggleFamilyProject: (familyId: string, projectId: string) => void;
  onRequestDeleteFamily: () => void;
  onDownloadPedigree: (familyId: string) => void;
}

const DataInventoryDetail: React.FC<DataInventoryDetailProps> = ({
  selectedFamilyId,
  selectedFamily,
  selectedFamilyLoading,
  selectedFamilyErrorMessage,
  projects,
  familyProjectDrafts,
  busyKey,
  onRunAction,
  onResetFamilyProjects,
  onSaveFamilyProjects,
  onToggleFamilyProject,
  onRequestDeleteFamily,
  onDownloadPedigree,
}) => {
  if (selectedFamilyLoading) {
    return (
      <section className="surface-card admin-data-detail">
        <div className="page-state">
          <div className="space-y-2">
            <p className="page-kicker">Administration</p>
            <h2 className="page-state-title">Loading family detail</h2>
            <p className="page-state-copy">
              Preparing the workspace, track counts, and provenance for {selectedFamilyId}.
            </p>
          </div>
        </div>
      </section>
    );
  }

  if (!selectedFamily || selectedFamilyErrorMessage) {
    return (
      <section className="surface-card admin-data-detail">
        <div className="page-state">
          <div className="space-y-2">
            <p className="page-kicker">Administration</p>
            <h2 className="page-state-title">Could not load family detail</h2>
            <p className="page-state-copy">
              {selectedFamilyErrorMessage || 'The selected family detail could not be loaded.'}
            </p>
          </div>
        </div>
      </section>
    );
  }

  const normalizedDraftProjectIds = normalizeProjectIds(
    familyProjectDrafts[selectedFamily.family_id] ?? selectedFamily.projects,
  );
  const normalizedSavedProjectIds = normalizeProjectIds(selectedFamily.projects);
  // While an import may be changing the family's small variants the page shows that, not a
  // count: the total includes them too.
  const smallVariantStateLabel =
    selectedFamily.small_variants_state === 'counted'
      ? null
      : SMALL_VARIANT_STATE_LABELS[selectedFamily.small_variants_state];
  const hasProjectDraftChanges =
    normalizedDraftProjectIds.length !== normalizedSavedProjectIds.length ||
    normalizedDraftProjectIds.some((projectId, index) => projectId !== normalizedSavedProjectIds[index]);
  const assignedProjects = projects.filter((project) => normalizedDraftProjectIds.includes(project.id));
  const unassignedProjectCount = projects.length - assignedProjects.length;

  return (
    <section className="surface-card admin-data-detail">
      <div className="space-y-8">
        {/* Prominent destructive action at the very top of the overview. */}
        <div className="page-header admin-family-overview-header">
          <div className="space-y-2">
            <p className="page-kicker">Selected family</p>
            <h2 className="section-title">{selectedFamily.family_id}</h2>
            <p className="catalog-card-copy">
              Manage this family directly below: edit members and structure, review
              statistics and samples, and trace every imported source file.
            </p>
          </div>
          <div className="inline-actions">
            <button
              type="button"
              className="button-secondary"
              onClick={() => onDownloadPedigree(selectedFamily.family_id)}
            >
              Download PED
            </button>
            <button type="button" className="button-danger" onClick={onRequestDeleteFamily}>
              Delete entire family
            </button>
          </div>
        </div>

        {/* The family workspace itself: its Family members table is the one editor of the
            members, their relationships, affected and carrier status and HPO terms. */}
        <section className="admin-embedded-workspace">
          <FamilyDetailPage familyId={selectedFamily.family_id} embedded />
        </section>

        {/* Project access — displayed once, at the family level. */}
        <section className="surface-card-muted admin-project-access-card">
          <div className="page-header">
            <div className="space-y-2">
              <p className="page-kicker">Project access</p>
              <h3 className="section-title">Link family to projects</h3>
              <p className="catalog-card-copy">
                Project assignments here are inherited by every sample in the family and are
                shown once, at the family level.
              </p>
            </div>
            <div className="inline-actions">
              <span className={`badge-chip${hasProjectDraftChanges ? ' badge-chip--signature' : ''}`}>
                {hasProjectDraftChanges ? 'Unsaved changes' : 'Saved'}
              </span>
              <button
                type="button"
                className="button-secondary"
                disabled={!hasProjectDraftChanges}
                onClick={() => onResetFamilyProjects(selectedFamily.family_id)}
              >
                Reset draft
              </button>
              <button
                type="button"
                className="form-button"
                disabled={!hasProjectDraftChanges || busyKey === `family-projects:${selectedFamily.family_id}`}
                onClick={() => onSaveFamilyProjects(selectedFamily.family_id)}
              >
                {busyKey === `family-projects:${selectedFamily.family_id}`
                  ? 'Saving…'
                  : 'Save project access'}
              </button>
            </div>
          </div>

          {projects.length === 0 ? (
            <p className="section-copy">
              No projects are available yet. Create a project before linking this family.
            </p>
          ) : (
            <div className="admin-project-access-layout">
              <div className="admin-project-access-summary">
                <div className="admin-project-access-group">
                  <span className="admin-project-access-label">Assigned projects</span>
                  {assignedProjects.length ? (
                    <div className="admin-project-access-chip-list">
                      {assignedProjects.map((project) => (
                        <span key={project.id} className="badge-chip">
                          {project.name}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <p className="table-empty">This family is not linked to any project yet.</p>
                  )}
                </div>
                <div className="admin-project-access-metrics">
                  <span className="analysis-count">{assignedProjects.length} linked</span>
                  <span className="analysis-count">{unassignedProjectCount} available</span>
                </div>
              </div>

              <div className="admin-project-access-group">
                <span className="admin-project-access-label">Available projects</span>
                <div className="admin-project-matrix admin-project-matrix--editor">
                  {projects.map((project) => {
                    const checked = normalizedDraftProjectIds.includes(project.id);
                    return (
                      <label
                        key={project.id}
                        className={`admin-project-chip admin-project-chip--toggle${
                          checked ? ' admin-project-chip--selected' : ''
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => onToggleFamilyProject(selectedFamily.family_id, project.id)}
                        />
                        <span>{project.name}</span>
                      </label>
                    );
                  })}
                </div>
              </div>
            </div>
          )}
        </section>

        {/* Consolidated family statistics + sample management. */}
        <section className="space-y-4">
          <div className="page-header">
            <div className="space-y-2">
              <p className="page-kicker">Inventory</p>
              <h3 className="section-title">Family statistics &amp; sample management</h3>
              <p className="catalog-card-copy">
                Family-wide counts followed by a single per-sample table that combines sample
                metadata, sample-level track inventory, and deletion actions.
              </p>
            </div>
          </div>

          <div className="admin-data-summary surface-card-muted" aria-label="Family statistics">
            <div className="admin-data-summary-item">
              <span className="admin-data-summary-label">Samples</span>
              <strong className="admin-data-summary-value">
                {formatCount(selectedFamily.sample_count)}
              </strong>
            </div>
            <div className="admin-data-summary-item">
              <span className="admin-data-summary-label">Total records</span>
              <strong className="admin-data-summary-value">
                {smallVariantStateLabel ?? formatCount(selectedFamily.total_records)}
              </strong>
            </div>
            {FAMILY_TRACK_ORDER.map((trackType) => (
              <div key={trackType} className="admin-data-summary-item">
                <span className="admin-data-summary-label">{TRACK_LABELS[trackType]}</span>
                <strong className="admin-data-summary-value">
                  {trackType === 'small_variants' && smallVariantStateLabel
                    ? smallVariantStateLabel
                    : formatCount(selectedFamily.track_counts[trackType] ?? 0)}
                </strong>
              </div>
            ))}
          </div>

          <div className="data-table-shell overflow-x-auto">
            <table className="analysis-table admin-sample-table">
              <thead>
                <tr>
                  <th>Sample</th>
                  <th>Role</th>
                  <th>Sex</th>
                  <th>Status</th>
                  {SAMPLE_TRACK_ORDER.map((trackType) => (
                    <th key={trackType}>{TRACK_LABELS[trackType]}</th>
                  ))}
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {selectedFamily.samples.length === 0 ? (
                  <tr>
                    <td colSpan={5 + SAMPLE_TRACK_ORDER.length}>
                      <p className="table-empty">This family has no samples.</p>
                    </td>
                  </tr>
                ) : (
                  selectedFamily.samples.map((sample) => (
                    <tr key={sample.sample_id}>
                      <td className="admin-sample-id-cell">
                        <strong>{sample.sample_id}</strong>
                      </td>
                      <td>{roleLabel(sample.role)}</td>
                      <td>{sample.sex || '—'}</td>
                      <td className="admin-sample-context-cell">{phenotypeLabel(sample.affected)}</td>
                      {SAMPLE_TRACK_ORDER.map((trackType) => {
                        const count = sample.track_counts[trackType] ?? 0;
                        const actionKey = `sample-track:${sample.sample_id}:${trackType}`;
                        const trackLabel = TRACK_LABELS[trackType].toLowerCase();
                        // A track type several callers filled (a long-read sample's coverage
                        // from HiFiCNV, WisecondorX and QDNAseq) is deleted per caller too.
                        const sources = trackSources(sample.track_source_counts, trackType);
                        const perSource = sources.length > 1;
                        return (
                          <td key={trackType}>
                            <div className="admin-track-inline">
                              <span className="admin-track-inline-count">{formatCount(count)}</span>
                              <button
                                type="button"
                                className="button-secondary admin-track-inline-action"
                                disabled={count === 0 || busyKey === actionKey}
                                aria-label={
                                  perSource
                                    ? `Delete every caller's ${trackLabel} of ${sample.sample_id}`
                                    : `Delete ${trackLabel} of ${sample.sample_id}`
                                }
                                onClick={() =>
                                  onRunAction(
                                    actionKey,
                                    perSource
                                      ? `Delete ${trackLabel} from every caller (${sources
                                          .map(({ source }) => trackSourceLabel(source))
                                          .join(', ')}) for sample ${sample.sample_id}? This permanently removes every stored ${trackLabel} track for this sample.`
                                      : `Delete ${trackLabel} for sample ${sample.sample_id}? This permanently removes the stored ${trackLabel} track for this sample.`,
                                    () =>
                                      api.delete(apiPath`/admin/data/samples/${sample.sample_id}/${trackType}`, {
                                        params: { confirm: true },
                                      }),
                                    `Deleted ${trackLabel} for sample ${sample.sample_id}.`,
                                  )
                                }
                              >
                                {perSource ? 'Delete all' : 'Delete'}
                              </button>
                            </div>
                            {perSource && (
                              <ul className="admin-track-source-list" aria-label={`${TRACK_LABELS[trackType]} per caller`}>
                                {sources.map(({ source, count: sourceCount }) => {
                                  const sourceLabel = trackSourceLabel(source);
                                  const sourceKey = `${actionKey}:${source}`;
                                  return (
                                    <li key={source} className="admin-track-inline">
                                      <span className="admin-track-source-label">{sourceLabel}</span>
                                      <span className="admin-track-inline-count">{formatCount(sourceCount)}</span>
                                      <button
                                        type="button"
                                        className="button-secondary admin-track-inline-action"
                                        disabled={busyKey === actionKey || busyKey === sourceKey}
                                        aria-label={`Delete ${sourceLabel} ${trackLabel} of ${sample.sample_id}`}
                                        onClick={() =>
                                          onRunAction(
                                            sourceKey,
                                            `Delete the ${sourceLabel} ${trackLabel} for sample ${sample.sample_id}? This permanently removes the stored ${sourceLabel} ${trackLabel} track for this sample; the other callers' ${trackLabel} stay.`,
                                            () =>
                                              api.delete(
                                                apiPath`/admin/data/samples/${sample.sample_id}/${trackType}`,
                                                { params: { confirm: true, source } },
                                              ),
                                            `Deleted the ${sourceLabel} ${trackLabel} for sample ${sample.sample_id}.`,
                                          )
                                        }
                                      >
                                        Delete
                                      </button>
                                    </li>
                                  );
                                })}
                              </ul>
                            )}
                          </td>
                        );
                      })}
                      <td>
                        <button
                          type="button"
                          className="button-danger admin-sample-delete-action"
                          disabled={
                            busyKey === `sample:${selectedFamily.family_id}:${sample.sample_id}`
                          }
                          onClick={() =>
                            onRunAction(
                              `sample:${selectedFamily.family_id}:${sample.sample_id}`,
                              `Delete sample ${sample.sample_id}, all of its tracks, and remove it from family ${selectedFamily.family_id}? This permanently deletes every track and variant record for this sample.`,
                              () =>
                                api.delete(apiPath`/admin/samples/${sample.sample_id}`, {
                                  params: { confirm: true },
                                }),
                              `Deleted sample ${sample.sample_id} and removed it from ${selectedFamily.family_id}.`,
                            )
                          }
                        >
                          Delete sample
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* Raw data provenance: every source file used to import this family. */}
        <RawFileProvenanceTable familyId={selectedFamily.family_id} />
      </div>
    </section>
  );
};

export default DataInventoryDetail;
