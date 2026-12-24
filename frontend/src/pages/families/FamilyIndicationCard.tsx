import { useState } from 'react';
import { Link } from 'react-router';
import { useQueryClient } from '@tanstack/react-query';
import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import type { FamilyIndicationsUpdate } from '../../lib/apiSchema.generated';
import type { ApiFamilyIndication, ApiFamilyRecord } from '../../lib/apiTypes';
import { describeCausalVariants } from '../../lib/causalVariants';
import { getErrorMessage } from '../../lib/errorMessage';
import {
  CLEAR_DONOR_LABELS,
  MAX_INDICATIONS,
  describeIndicationStatuses,
  indicationDraft,
  indicationNames,
  indicationsWith,
  indicationsWithout,
  newIndicationDraft,
  type IndicationDraft,
} from '../../lib/familyIndication';
import { routePath } from '../../lib/routePath';
import { useUnsavedWork } from '../../lib/unsavedWork';
import { familyQueryKey } from '../../lib/useFamilyRecord';
import { formatRegion } from './familyDetailHelpers';
import IndicationEditForm from './IndicationEditForm';

type Status = { tone: 'success' | 'error'; message: string };

export const NEW_INDICATION_NOTE =
  'Every member starts unknown for this indication: set the statuses its disorder gives them. With more than one indication, none takes the members’ own statuses; indication 1’s may have come from the PED, so check them for its disorder too.';

/** What the administrator confirms when adding a second indication: indication 1 keeps its
 * statuses, which an import or a PED upload of one indication took from the members' own
 * (`family_indication_editor`, the owner's decision of 2026-12-21). */
export const firstIndicationConfirmation = (indication: ApiFamilyIndication) =>
  `Indication 1’s statuses are those of its disorder, ${indication.label}: ${describeIndicationStatuses(indication)}.`;

/** What the administrator confirms before an indication is removed: the save takes its region,
 * its model, its causal variants and its members' statuses and tests off the family, and the embryo calls
 * then no longer read it. */
export const indicationRemovalConfirmation = (indication: ApiFamilyIndication) =>
  `Remove indication ${indication.position}, ${indication.label}? Its region, its inheritance model, its causal variants and its members’ statuses and carrier tests go with it.`;

/**
 * What the family is analysed for: its indications (label, region of interest and inheritance
 * model, at most `MAX_INDICATIONS`), each region a link to the chromosome view and, in a PGT
 * family, to the ROI marker review of that indication; its causal variants on a line of their own,
 * and in a PGT family that none is recorded. An administrator edits them one at a time: the region,
 * the model and each member's statuses for its disorder, which the embryo calls and the haplotype
 * colours read, the causal variants and the carrier tests. Each save sends the family's whole list
 * (`PUT /families/{id}/indications`), each indication with the position it had.
 */
export default function FamilyIndicationCard({
  family,
  projectId,
  canEdit,
  hasEmbryos,
  onSaved,
}: {
  family: Pick<ApiFamilyRecord, 'family_id' | 'members' | 'indications' | 'indications_version'>;
  projectId: string | undefined;
  canEdit: boolean;
  hasEmbryos: boolean;
  /** Called after a save: the calls and colours read the indications' statuses. */
  onSaved: () => Promise<unknown>;
}) {
  const queryClient = useQueryClient();
  const { indications } = family;
  const [draft, setDraft] = useState<IndicationDraft | null>(null);
  // The draft as it was opened: another one now is an edit.
  const [opened, setOpened] = useState<IndicationDraft | null>(null);
  useUnsavedWork(() => draft !== null && draft !== opened);
  const [firstConfirmed, setFirstConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<Status | null>(null);
  const projectQuery = projectId ? `project_id=${encodeURIComponent(projectId)}` : '';

  /** Saves the family's whole list of indications (`body`), then says `done`. */
  const save = async (body: FamilyIndicationsUpdate, done: string) => {
    setBusy(true);
    setStatus(null);
    try {
      const response = await api.put(apiPath`/families/${family.family_id}/indications`, body);
      queryClient.setQueryData(familyQueryKey(family.family_id), response.data as ApiFamilyRecord);
      await Promise.all([queryClient.invalidateQueries({ queryKey: ['families'] }), onSaved()]);
      setDraft(null);
      setStatus({ tone: 'success', message: done });
    } catch (error) {
      setStatus({ tone: 'error', message: getErrorMessage(error, 'Failed to save the indication.') });
    } finally {
      setBusy(false);
    }
  };

  const remove = (indication: ApiFamilyIndication) => {
    if (!window.confirm(indicationRemovalConfirmation(indication))) return;
    void save(indicationsWithout(family, indication.position, projectId), `Indication ${indication.position} removed.`);
  };

  const edit = (next: IndicationDraft) => {
    setStatus(null);
    setFirstConfirmed(false);
    setOpened(next);
    setDraft(next);
  };

  // Adding a second indication: the save needs the confirmation of indication 1's statuses.
  const confirmsFirst = draft?.position === null && indications.length === 1;

  /** One indication on its line: its label, model and donor's status, its region's genes beside its coordinates
   * (each name once, `indicationNames`), for an administrator its edit and removal, and its marker
   * review. */
  const indicationLine = (indication: ApiFamilyIndication) => {
    const roi = indication.roi;
    const names = indicationNames(indication.label, roi);
    return (
      <>
        <span className="family-roi-link">
          {indications.length > 1 ? `${indication.position}. ` : ''}
          {names.label}
          {indication.inheritance_model && (
            <span className="family-roi-region">
              {names.label ? ' · ' : ''}
              {indication.inheritance_model}
              {indication.clear_donor ? ` · ${CLEAR_DONOR_LABELS[indication.clear_donor]}` : ''}
            </span>
          )}
        </span>
        {roi ? (
          <Link
            to={routePath`/families/${family.family_id}/chromosome/${roi.chr}?start=${Math.max(
              0,
              roi.start - 1_000_000,
            )}&end=${roi.end + 1_000_000}${raw(projectQuery ? `&${projectQuery}` : '')}`}
            className="family-roi-link"
            title={`Open ${roi.label} in chromosome view`}
          >
            {names.genes && (
              <>
                <span className="family-roi-genes">{names.genes}</span>{' '}
              </>
            )}
            {formatRegion(roi)}
          </Link>
        ) : (
          indication.roi_query && (
            <span className="family-workspace-card-subtitle">
              Region {indication.roi_query} not found on the assembly
            </span>
          )
        )}
        {canEdit && !draft && (
          <span className="inline-actions">
            <button
              type="button"
              className="button-ghost"
              aria-label={`Edit indication ${indication.position}`}
              onClick={() => edit(indicationDraft(family.members, indication))}
            >
              Edit
            </button>
            <button
              type="button"
              className="button-ghost"
              aria-label={`Remove indication ${indication.position}`}
              onClick={() => remove(indication)}
              disabled={busy}
            >
              Remove
            </button>
          </span>
        )}
        {/* Phased markers only exist for a PGT case, so the review link only appears where
            there is something to review. */}
        {roi && hasEmbryos && (
          <Link
            to={routePath`/families/${family.family_id}/roi-markers/${indication.position}${raw(projectQuery ? `?${projectQuery}` : '')}`}
            className="family-roi-link family-roi-markers-link"
            title="Review all phased markers across the ROI ± 1 Mb"
          >
            Review ROI markers →
          </Link>
        )}
        {(hasEmbryos || indication.causal_variants.length > 0) && (
          <span className="family-workspace-card-subtitle family-causal-variants">
            {describeCausalVariants(indication.causal_variants)}
            {indication.causal_variants_outside.length > 0 && (
              <strong>
                {' '}
                ⚠ Causal variant {indication.causal_variants_outside.join(' and ')} outside the region of interest:
                check the variant and the region.
              </strong>
            )}
          </span>
        )}
      </>
    );
  };

  return (
    <article className="surface-card-flat family-workspace-card family-workspace-card--roi">
      {/* One indication on the title's line, as a fact rather than a section; several each on a
          line of its own. */}
      <div className="family-workspace-card-head family-indication-list">
        <div className="family-roi-headline">
          <h2 className="section-title">{indications.length > 1 ? 'Indications' : 'Indication'}</h2>
          {indications.length === 1 ? (
            indicationLine(indications[0])
          ) : indications.length === 0 ? (
            <span className="family-workspace-card-subtitle">No indication set</span>
          ) : null}
        </div>
        {indications.length > 1 &&
          indications.map((indication) => (
            <div className="family-roi-headline" key={indication.position}>
              {indicationLine(indication)}
            </div>
          ))}
      </div>
      {canEdit && (
        <div className="family-roi-admin">
          {draft ? (
            <div className="family-indication-form">
              <h3 className="family-indication-form-title">
                {draft.position === null ? 'New indication' : `Edit indication ${draft.position}`}
              </h3>
              {draft.position === null && indications.length > 0 && (
                <p className="status-note">{NEW_INDICATION_NOTE}</p>
              )}
              {confirmsFirst && (
                <label className="analysis-checkbox">
                  <input
                    type="checkbox"
                    checked={firstConfirmed}
                    onChange={(e) => setFirstConfirmed(e.target.checked)}
                    disabled={busy}
                  />
                  {firstIndicationConfirmation(indications[0])}
                </label>
              )}
              <IndicationEditForm
                draft={draft}
                members={family.members}
                hasEmbryos={hasEmbryos}
                busy={busy}
                canSave={!confirmsFirst || firstConfirmed}
                onChange={setDraft}
                onSave={() =>
                  save(
                    { ...indicationsWith(family, draft, projectId), first_indication_confirmed: confirmsFirst && firstConfirmed },
                    'Indication saved.',
                  )
                }
                onCancel={() => setDraft(null)}
              />
            </div>
          ) : (
            indications.length < MAX_INDICATIONS && (
              <div className="family-roi-edit">
                <button
                  type="button"
                  className="button-ghost"
                  onClick={() => edit(newIndicationDraft(family.members, indications.length))}
                >
                  Add indication
                </button>
              </div>
            )
          )}
          {status && (
            <div className={`status-note ${status.tone === 'success' ? 'status-note--success' : 'status-note--error'}`}>
              {status.message}
            </div>
          )}
        </div>
      )}
    </article>
  );
}
