import type { ApiFamilyMember } from '../../lib/apiTypes';
import {
  CLEAR_DONOR_LABELS,
  INHERITANCE_MODELS,
  indicationDraftProblem,
  takesClearDonor,
  type IndicationDraft,
  type IndicationMemberStatuses,
} from '../../lib/familyIndication';
import CarrierTestFields from './CarrierTestFields';
import CausalVariantFields from './CausalVariantFields';

const PGT_ROLE_LABELS: Record<NonNullable<IndicationMemberStatuses['pgt_role']>, string> = {
  affected_parent: 'Affected parent',
  index: 'Index',
};

export const CLEAR_DONOR_NOTE =
  'A donor is no member of the family. State one only from the donor’s own record: where the embryos have no parent recorded on that side, their calls then take that parent as free of this disorder. A recorded parent’s own status counts instead.';

/**
 * The form of one indication (`FamilyIndicationCard`): its label, region of interest and
 * inheritance model side by side, each named above its field, with the embryos' donor under a model
 * that takes one, its causal variants, then each member's statuses for its disorder, the carrier test
 * they rest on and role in its PGT analysis. A label left blank is the region's gene once saved.
 */
export default function IndicationEditForm({
  draft,
  members,
  hasEmbryos,
  busy,
  canSave,
  onChange,
  onSave,
  onCancel,
}: {
  draft: IndicationDraft;
  members: ApiFamilyMember[];
  hasEmbryos: boolean;
  busy: boolean;
  /** False while a confirmation the save needs is not given. */
  canSave: boolean;
  onChange: (draft: IndicationDraft) => void;
  onSave: () => void;
  onCancel: () => void;
}) {
  const setMember = (sampleId: string, change: Partial<IndicationMemberStatuses>) =>
    onChange({ ...draft, members: { ...draft.members, [sampleId]: { ...draft.members[sampleId], ...change } } });
  // A donor is the embryos'; one a package stated for a family without them is shown until it is cleared.
  const takesDonor = (hasEmbryos || draft.clearDonor !== '') && takesClearDonor(draft.inheritanceModel);
  const problem = indicationDraftProblem(draft);

  return (
    <>
      <div className="family-indication-fields">
        <label className="field-label">
          Label
          <input
            type="text"
            value={draft.label}
            onChange={(e) => onChange({ ...draft, label: e.target.value })}
            placeholder="The disorder; blank: the region's gene"
            disabled={busy}
            aria-label="Indication label"
          />
        </label>
        <label className="field-label">
          Region of interest
          <input
            type="text"
            value={draft.roiQuery}
            onChange={(e) => onChange({ ...draft, roiQuery: e.target.value })}
            placeholder="A gene, or chr17:43044295-43125482"
            disabled={busy}
            aria-label="Region of interest gene or locus"
          />
        </label>
        <label className="field-label">
          Inheritance model
          <select
            value={draft.inheritanceModel}
            onChange={(e) =>
              onChange({ ...draft, inheritanceModel: e.target.value as IndicationDraft['inheritanceModel'] })
            }
            disabled={busy}
            aria-label="Inheritance model"
          >
            <option value="">None</option>
            {INHERITANCE_MODELS.map((model) => (
              <option key={model} value={model}>
                {model}
              </option>
            ))}
          </select>
        </label>
        {takesDonor && (
          <label className="field-label">
            Egg or sperm donor
            <select
              value={draft.clearDonor}
              onChange={(e) => onChange({ ...draft, clearDonor: e.target.value as IndicationDraft['clearDonor'] })}
              disabled={busy}
              aria-label="Egg or sperm donor"
            >
              <option value="">Nothing stated</option>
              {Object.entries(CLEAR_DONOR_LABELS).map(([donor, label]) => (
                <option key={donor} value={donor}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {takesDonor && <p className="status-note">{CLEAR_DONOR_NOTE}</p>}
      <CausalVariantFields
        variants={draft.causalVariants}
        busy={busy}
        onChange={(causalVariants) => onChange({ ...draft, causalVariants })}
      />
      <span className="field-label">{"Each member's statuses for this indication's disorder"}</span>
      <div className="data-table-shell data-table-shell--fit">
        <table>
          <thead>
            <tr>
              <th>Member</th>
              <th>Clinical status</th>
              <th>Carrier status</th>
              <th>Carrier type</th>
              <th>Tested for</th>
              <th>Report number</th>
              <th>PGT role</th>
            </tr>
          </thead>
          <tbody>
            {members.map(({ sample_id: sampleId, role }) => {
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
                  <CarrierTestFields
                    sampleId={sampleId}
                    member={member}
                    variants={draft.causalVariants}
                    busy={busy}
                    onChange={(carrierTest) => setMember(sampleId, { carrier_test: carrierTest })}
                  />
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
      {problem && (
        <p className="status-note" role="note">
          {problem}
        </p>
      )}
      <div className="family-roi-edit">
        <button type="button" onClick={onSave} disabled={busy || !canSave || problem !== null}>
          Save
        </button>
        <button type="button" className="button-ghost" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </>
  );
}
