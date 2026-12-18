import { useState } from 'react';
import { Link } from 'react-router';
import { useQueryClient } from '@tanstack/react-query';
import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import type { FamilyIndicationsUpdate } from '../../lib/apiSchema.generated';
import type { ApiFamilyRecord } from '../../lib/apiTypes';
import { getErrorMessage } from '../../lib/errorMessage';
import {
  INHERITANCE_MODELS,
  firstIndication,
  indicationDraft,
  indicationUpdate,
  type IndicationDraft,
  type IndicationMemberStatuses,
} from '../../lib/familyIndication';
import { routePath } from '../../lib/routePath';
import { familyQueryKey } from '../../lib/useFamilyRecord';
import { formatRegion } from './familyDetailHelpers';

type Status = { tone: 'success' | 'error'; message: string };

const PGT_ROLE_LABELS: Record<NonNullable<IndicationMemberStatuses['pgt_role']>, string> = {
  affected_parent: 'Affected parent',
  index: 'Index',
};

/**
 * What the family is analysed for: its indication (label, region of interest and inheritance
 * model), with the region as the link to the chromosome view and, in a PGT family, to the ROI
 * marker review. An administrator edits it: the region, the model and each member's statuses
 * for its disorder, which the embryo calls and the haplotype colours read
 * (`PUT /families/{id}/indications`).
 */
export default function FamilyIndicationCard({
  family,
  projectId,
  canEdit,
  hasEmbryos,
  onSaved,
}: {
  family: ApiFamilyRecord;
  projectId: string | undefined;
  canEdit: boolean;
  hasEmbryos: boolean;
  /** Called after a save: the calls and colours read the indication's statuses. */
  onSaved: () => Promise<unknown>;
}) {
  const queryClient = useQueryClient();
  const indication = firstIndication(family);
  const roi = indication?.roi ?? null;
  const [draft, setDraft] = useState<IndicationDraft | null>(null);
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

  const setMember = (sampleId: string, change: Partial<IndicationMemberStatuses>) =>
    setDraft((current) =>
      current
        ? { ...current, members: { ...current.members, [sampleId]: { ...current.members[sampleId], ...change } } }
        : current,
    );

  return (
    <article className="surface-card-flat family-workspace-card family-workspace-card--roi">
      <div className="family-workspace-card-head">
        <div className="family-roi-headline">
          <h2 className="section-title">Indication</h2>
          {indication ? (
            <span className="family-roi-link">
              {indication.label}
              {indication.inheritance_model && (
                <span className="family-roi-region"> · {indication.inheritance_model}</span>
              )}
            </span>
          ) : (
            <span className="family-workspace-card-subtitle">No indication set</span>
          )}
          {roi ? (
            <Link
              to={routePath`/families/${family.family_id}/chromosome/${roi.chr}?start=${Math.max(
                0,
                roi.start - 1_000_000,
              )}&end=${roi.end + 1_000_000}${raw(projectQuery ? `&${projectQuery}` : '')}`}
              className="family-roi-link"
              title={`Open ${roi.label} in chromosome view`}
            >
              {formatRegion(roi)}
            </Link>
          ) : (
            indication?.roi_query && (
              <span className="family-workspace-card-subtitle">
                Region {indication.roi_query} not found on the assembly
              </span>
            )
          )}
          {/* Phased markers only exist for a PGT case, so the review link only appears where
              there is something to review. */}
          {indication && roi && hasEmbryos && (
            <Link
              to={routePath`/families/${family.family_id}/roi-markers/${indication.position}${raw(projectQuery ? `?${projectQuery}` : '')}`}
              className="family-roi-link family-roi-markers-link"
              title="Review all phased markers across the ROI ± 1 Mb"
            >
              Review ROI markers →
            </Link>
          )}
        </div>
      </div>
      {canEdit && (
        <div className="family-roi-admin">
          {draft ? (
            <>
              <div className="family-roi-edit">
                <input
                  type="text"
                  value={draft.label}
                  onChange={(e) => setDraft({ ...draft, label: e.target.value })}
                  placeholder="Label (e.g. the disorder)"
                  disabled={busy}
                  aria-label="Indication label"
                />
                <input
                  type="text"
                  value={draft.roiQuery}
                  onChange={(e) => setDraft({ ...draft, roiQuery: e.target.value })}
                  placeholder="Gene or locus (e.g. BRCA1)"
                  disabled={busy}
                  aria-label="Region of interest gene or locus"
                />
                <select
                  value={draft.inheritanceModel}
                  onChange={(e) =>
                    setDraft({ ...draft, inheritanceModel: e.target.value as IndicationDraft['inheritanceModel'] })
                  }
                  disabled={busy}
                  aria-label="Inheritance model"
                >
                  <option value="">No inheritance model</option>
                  {INHERITANCE_MODELS.map((model) => (
                    <option key={model} value={model}>
                      {model}
                    </option>
                  ))}
                </select>
              </div>
              <div className="data-table-shell data-table-shell--fit">
                <table>
                  <thead>
                    <tr>
                      <th>Member</th>
                      <th>Clinical status</th>
                      <th>Carrier status</th>
                      <th>Carrier type</th>
                      <th>PGT role</th>
                    </tr>
                  </thead>
                  <tbody>
                    {family.members.map(({ sample_id: sampleId, role }) => {
                      const member = draft.members[sampleId];
                      return (
                        <tr key={sampleId}>
                          <td>
                            {sampleId} <span className="table-subtle">{role}</span>
                          </td>
                          <td>
                            <select
                              value={member.clinical_status}
                              onChange={(e) =>
                                setMember(sampleId, {
                                  clinical_status: e.target.value as IndicationMemberStatuses['clinical_status'],
                                })
                              }
                              disabled={busy}
                              aria-label={`${sampleId} clinical status`}
                            >
                              <option value="unknown">Unknown</option>
                              <option value="unaffected">Unaffected</option>
                              <option value="affected">Affected</option>
                            </select>
                          </td>
                          <td>
                            <select
                              value={member.carrier_status}
                              onChange={(e) =>
                                setMember(sampleId, {
                                  carrier_status: e.target.value as IndicationMemberStatuses['carrier_status'],
                                })
                              }
                              disabled={busy}
                              aria-label={`${sampleId} carrier status`}
                            >
                              <option value="unknown">Unknown</option>
                              <option value="not_carrier">Not a carrier</option>
                              <option value="carrier">Carrier</option>
                            </select>
                          </td>
                          <td>
                            <select
                              value={member.carrier_type ?? ''}
                              onChange={(e) =>
                                setMember(sampleId, {
                                  carrier_type: (e.target.value || null) as IndicationMemberStatuses['carrier_type'],
                                })
                              }
                              disabled={busy || member.carrier_status !== 'carrier'}
                              aria-label={`${sampleId} carrier type`}
                            >
                              <option value="">—</option>
                              <option value="obligate">Obligate</option>
                              <option value="proven">Proven</option>
                              <option value="reported">Reported</option>
                              <option value="inferred">Inferred</option>
                            </select>
                          </td>
                          <td>
                            <select
                              value={member.pgt_role ?? ''}
                              onChange={(e) =>
                                setMember(sampleId, {
                                  pgt_role: (e.target.value || null) as IndicationMemberStatuses['pgt_role'],
                                })
                              }
                              disabled={busy}
                              aria-label={`${sampleId} PGT role`}
                            >
                              <option value="">—</option>
                              {Object.entries(PGT_ROLE_LABELS).map(([value, label]) => (
                                <option key={value} value={value}>
                                  {label}
                                </option>
                              ))}
                            </select>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <div className="family-roi-edit">
                <button
                  type="button"
                  onClick={() => save(indicationUpdate(draft, projectId), 'Indication saved.')}
                  disabled={busy}
                >
                  Save
                </button>
                <button type="button" className="button-ghost" onClick={() => setDraft(null)} disabled={busy}>
                  Cancel
                </button>
              </div>
            </>
          ) : (
            <div className="family-roi-edit">
              <button
                type="button"
                className="button-ghost"
                onClick={() => {
                  setStatus(null);
                  setDraft(indicationDraft(family.members, indication));
                }}
              >
                {indication ? 'Edit indication' : 'Add indication'}
              </button>
              {indication && (
                <button
                  type="button"
                  className="button-ghost"
                  onClick={() => save({ indications: [], project_id: projectId ?? null }, 'Indication removed.')}
                  disabled={busy}
                >
                  Remove
                </button>
              )}
            </div>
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
