import React, { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import { raw, routePath } from '../../lib/routePath';
import type { ApiFamilyRecord, ApiUserRef } from '../../lib/apiTypes';
import type { FamilyMetadataUpdate, FamilyStatusOut } from '../../lib/apiSchema.generated';
import QueryFailure from '../../components/QueryFailure';
import { FAMILY_PURPOSE_LABELS, FAMILY_PURPOSES, type FamilyPurpose } from '../../lib/familyPurpose';
import { formatUserRef } from '../../lib/users';
import { NOT_ASSIGNABLE_HINT, NOT_ASSIGNABLE_MARK, READ_ONLY_HINT } from '../../lib/familyAccess';
import { getErrorMessage, type ApiErrorLike } from '../../lib/errorMessage';
import { Link } from 'react-router';
import type { FamilyDataPresence } from './familyDataPresence';
import FamilyRequestedPanels from './FamilyRequestedPanels';
import FamilyRequestNumbers from './FamilyRequestNumbers';
import { familyQueryKey, useFamilyRecord } from '../../lib/useFamilyRecord';

const PURPOSE_HINT =
  'Only a patient family counts in a recurrence and in the Variant Explorer; a control, an EQA or a training family does not.';

/** The one field of the case a pick saves. */
type CasePatch = Omit<FamilyMetadataUpdate, 'case_version'>;

/**
 * The case's fields, in the top card of every family page: what the family is in CoGA for, its
 * status, who it is assigned to and who reviewed it, each saved as it is picked, and the request
 * number and the requested gene panels of each of its analyses (`FamilyRequestNumbers`,
 * `FamilyRequestedPanels`). A reader in the family's projects changes nothing: the server refuses it,
 * and the controls say so. A save names the version of the case it was made from (`case_version`), and
 * one made from a case a colleague has changed since is refused: the pickers then show the case as it
 * is, with the server's message.
 */
const FamilyCaseControls: React.FC<{ familyId: string }> = ({ familyId }) => {
  const queryClient = useQueryClient();
  // The family record every family page reads under this key.
  const { data: family } = useFamilyRecord(familyId);
  const readOnly = Boolean(family?.read_only);
  // Nothing is picked before the record is read: a save names the version of the case it holds.
  const locked = !family || readOnly;

  // The pickers show the family record, and the value being saved in the picker it was picked in.
  // When a save ends, whatever its outcome, they show the record as it is read then.
  const [saving, setSaving] = useState<CasePatch | null>(null);
  const shown = {
    purpose: family?.purpose,
    status_key: family?.status?.key,
    assigned_to: family?.assigned_to?.id,
    reviewed_by: family?.reviewed_by?.id,
    ...saving,
  };
  const busy = saving !== null;
  const statusKey = shown.status_key ?? '';
  const assignedToId = shown.assigned_to ?? '';
  const reviewedById = shown.reviewed_by ?? '';
  const [metadataStatus, setMetadataStatus] = useState<{
    tone: 'success' | 'error';
    message: string;
  } | null>(null);

  // The active status catalogue powers the status picker: a small, app-wide lookup, cached by a
  // stable key and shared across family pages.
  const {
    data: familyStatusOptions = [],
    isError: statusesFailed,
    refetch: refetchStatuses,
  } = useQuery<FamilyStatusOut[]>({
    queryKey: ['family-statuses'],
    queryFn: async () => (await api.get('/family-statuses')).data as FamilyStatusOut[],
    // On every family page's header now: an answer that is no list reads as an empty one rather
    // than taking the page down.
    select: (statuses) => (Array.isArray(statuses) ? statuses : []),
  });

  // The assignee and reviewer pickers offer the family's own list: the active analysts of its
  // projects and the active administrators, never a reader.
  const {
    data: assignableUsers = [],
    isError: usersFailed,
    isSuccess: usersListed,
    refetch: refetchUsers,
  } = useQuery<ApiUserRef[]>({
    queryKey: ['family', familyId, 'assignable-users'],
    enabled: Boolean(familyId),
    queryFn: async () => (await api.get(apiPath`/families/${familyId}/assignable-users`)).data as ApiUserRef[],
    select: (users) => (Array.isArray(users) ? users : []),
  });
  // A stored assignee or reviewer the list no longer holds (a reader now, say) stays shown,
  // marked, until it is changed. Only once the list has loaded: a list that failed says nothing
  // about who is on it.
  const notAssignable = (userId: string) =>
    usersListed && Boolean(userId) && !assignableUsers.some((candidate) => candidate.id === userId);

  // A message is about the family it was shown on. It stays when the stored values change under
  // it: a refused save's message is read beside the case as it is.
  useEffect(() => {
    setMetadataStatus(null);
  }, [familyId]);

  // Each picker auto-saves the single field it changed (the backend applies a partial update).
  const saveMetadata = async (patch: CasePatch) => {
    if (!family) return;
    setSaving(patch);
    setMetadataStatus(null);
    try {
      const update: FamilyMetadataUpdate = { ...patch, case_version: family.case_version };
      const response = await api.put(apiPath`/families/${familyId}/metadata`, update);
      queryClient.setQueryData(familyQueryKey(familyId), response.data as ApiFamilyRecord);
      // The dashboard's nested table is fed by the project catalog (['projects']), while the
      // unassigned-families table uses ['families']: refresh both. The change is an event on the
      // family's clinical audit trail, which the report page lists.
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['families'] }),
        queryClient.invalidateQueries({ queryKey: ['projects'] }),
        queryClient.invalidateQueries({ queryKey: familyQueryKey(familyId, 'clinical-audit') }),
      ]);
    } catch (error) {
      setMetadataStatus({
        tone: 'error',
        message: getErrorMessage(error, 'Failed to update the family status.'),
      });
      // A save made from a case a colleague has changed since (409): the record is read again,
      // so that the pickers show the case as it is. The record alone (`exact`), not the tracks
      // and variants kept under the family's key.
      if ((error as ApiErrorLike).response?.status === 409) {
        await queryClient.invalidateQueries({ queryKey: familyQueryKey(familyId), exact: true });
      }
    } finally {
      setSaving(null);
    }
  };

  return (
    <>
      <div className="family-workspace-meta-row">
        <div className="family-workspace-meta-field">
          <span className="stat-label">Purpose</span>
          <select
            className="family-workspace-select"
            aria-label="Family purpose"
            value={shown.purpose ?? 'patient'}
            onChange={(event) => saveMetadata({ purpose: event.target.value as FamilyPurpose })}
            disabled={locked || busy}
            title={readOnly ? READ_ONLY_HINT : PURPOSE_HINT}
          >
            {FAMILY_PURPOSES.map((purpose) => (
              <option key={purpose} value={purpose}>
                {FAMILY_PURPOSE_LABELS[purpose]}
              </option>
            ))}
          </select>
        </div>
        <div className="family-workspace-meta-field">
          <span className="stat-label">Status</span>
          <select
            className="family-workspace-select"
            aria-label="Family status"
            value={statusKey}
            onChange={(event) => saveMetadata({ status_key: event.target.value || null })}
            disabled={locked || busy || statusesFailed}
            title={readOnly ? READ_ONLY_HINT : undefined}
          >
            <option value="">No status</option>
            {familyStatusOptions.map((option) => (
              <option key={option.key} value={option.key}>
                {option.label}
              </option>
            ))}
            {/* The current status stays shown when its list failed: it read "No
                status" on a reviewed case. */}
            {statusKey && !familyStatusOptions.some((option) => option.key === statusKey) ? (
              <option value={statusKey}>
                {family?.status?.key === statusKey ? family?.status.label : statusKey}
              </option>
            ) : null}
          </select>
        </div>
        <div className="family-workspace-meta-field">
          <span className="stat-label">Assigned to</span>
          <select
            className="family-workspace-select"
            aria-label="Assigned to"
            value={assignedToId}
            onChange={(event) => saveMetadata({ assigned_to: event.target.value || null })}
            disabled={locked || busy || usersFailed}
            title={readOnly ? READ_ONLY_HINT : notAssignable(assignedToId) ? NOT_ASSIGNABLE_HINT : undefined}
          >
            <option value="">Unassigned</option>
            {assignableUsers.map((candidate) => (
              <option key={candidate.id} value={candidate.id}>
                {formatUserRef(candidate)}
              </option>
            ))}
            {assignedToId && !assignableUsers.some((candidate) => candidate.id === assignedToId) ? (
              <option value={assignedToId}>
                {family?.assigned_to?.id === assignedToId ? formatUserRef(family?.assigned_to) : assignedToId}
                {notAssignable(assignedToId) ? NOT_ASSIGNABLE_MARK : ''}
              </option>
            ) : null}
          </select>
        </div>
        <div className="family-workspace-meta-field">
          <span className="stat-label">Reviewed by</span>
          <select
            className="family-workspace-select"
            aria-label="Reviewed by"
            value={reviewedById}
            onChange={(event) => saveMetadata({ reviewed_by: event.target.value || null })}
            disabled={locked || busy || usersFailed}
            title={readOnly ? READ_ONLY_HINT : notAssignable(reviewedById) ? NOT_ASSIGNABLE_HINT : undefined}
          >
            <option value="">Not reviewed</option>
            {assignableUsers.map((candidate) => (
              <option key={candidate.id} value={candidate.id}>
                {formatUserRef(candidate)}
              </option>
            ))}
            {reviewedById && !assignableUsers.some((candidate) => candidate.id === reviewedById) ? (
              <option value={reviewedById}>
                {family?.reviewed_by?.id === reviewedById ? formatUserRef(family?.reviewed_by) : reviewedById}
                {notAssignable(reviewedById) ? NOT_ASSIGNABLE_MARK : ''}
              </option>
            ) : null}
          </select>
        </div>
        {family ? (
          <>
            <FamilyRequestNumbers familyId={familyId} family={family} />
            <FamilyRequestedPanels familyId={familyId} family={family} />
          </>
        ) : null}
        {(busy || metadataStatus) && (
          <span
            className={`family-workspace-metadata-status${
              metadataStatus?.tone === 'error' ? ' family-workspace-metadata-status--error' : ''
            }`}
            role="status"
          >
            {busy ? 'Saving…' : metadataStatus?.message}
          </span>
        )}
      </div>
      {statusesFailed || usersFailed ? (
        <QueryFailure
          what={statusesFailed && usersFailed ? 'the status and user lists' : statusesFailed ? 'the status list' : 'the user list'}
          onRetry={() => {
            if (statusesFailed) void refetchStatuses();
            if (usersFailed) void refetchUsers();
          }}
          consequence="The current values are shown, and cannot be changed until it loads."
        />
      ) : null}
    </>
  );
};

/**
 * The family-level functions, at the right of the title on every family page rather than among the
 * analyses: the sample-integrity QC of the members and the report drawn from the analyses. Each
 * appears once its data is known to exist: Sample QC reads the small-variant genotypes; the report
 * lists every kind of finding that can be marked Report, repeat loci, Paraphase regions and mtDNA
 * variants included.
 */
export type FamilyCaseActionKey = 'qc' | 'report' | 'nipt-report';

export const FamilyCaseActions: React.FC<{
  familyId: string;
  projectId?: string | null;
  presence: FamilyDataPresence;
  /** The page this is: its link is marked, and shown whatever the checks find. */
  current?: string;
  /** A monogenic NIPT family: its NIPT report beside the family's report. */
  isMonogenicNipt?: boolean;
  /** The NIPT report's query string, carried from the NIPT page (its panel and gene). */
  niptReportSearch?: string;
}> = ({ familyId, projectId, presence, current, isMonogenicNipt = false, niptReportSearch }) => {
  const projectSuffix = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
  const actions = [
    { key: 'qc', label: 'Sample QC', available: presence.hasGenotypes, to: routePath`/families/${familyId}/qc` },
    {
      key: 'report',
      label: 'Report',
      available: presence.hasAnyVariantData,
      to: routePath`/families/${familyId}/report${raw(projectSuffix)}`,
    },
    {
      key: 'nipt-report',
      label: 'NIPT report',
      available: isMonogenicNipt,
      to: routePath`/families/${familyId}/nipt/report${raw(niptReportSearch ?? projectSuffix)}`,
    },
  ].filter((action) => action.available || action.key === current);
  return actions.length ? (
    <div className="family-workspace-actions" role="group" aria-label="Family actions">
      {actions.map((action) => (
        <Link
          key={action.key}
          to={action.to}
          className="family-module-link hover:no-underline"
          aria-current={action.key === current ? 'page' : undefined}
        >
          {action.label}
        </Link>
      ))}
    </div>
  ) : null;
};

export default FamilyCaseControls;
