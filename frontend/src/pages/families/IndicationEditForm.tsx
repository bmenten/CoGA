import type { ApiFamilyMember } from '../../lib/apiTypes';
import { INHERITANCE_MODELS, type IndicationDraft, type IndicationMemberStatuses } from '../../lib/familyIndication';

const PGT_ROLE_LABELS: Record<NonNullable<IndicationMemberStatuses['pgt_role']>, string> = {
  affected_parent: 'Affected parent',
  index: 'Index',
};

/**
 * The form of one indication (`FamilyIndicationCard`): its label, region of interest and
 * inheritance model, and each member's statuses for its disorder and role in its PGT analysis.
 */
export default function IndicationEditForm({
  draft,
  members,
  busy,
  onChange,
  onSave,
  onCancel,
}: {
  draft: IndicationDraft;
  members: ApiFamilyMember[];
  busy: boolean;
  onChange: (draft: IndicationDraft) => void;
  onSave: () => void;
  onCancel: () => void;
}) {
  const setMember = (sampleId: string, change: Partial<IndicationMemberStatuses>) =>
    onChange({ ...draft, members: { ...draft.members, [sampleId]: { ...draft.members[sampleId], ...change } } });

  return (
    <>
      <div className="family-roi-edit">
        <input
          type="text"
          value={draft.label}
          onChange={(e) => onChange({ ...draft, label: e.target.value })}
          placeholder="Label (e.g. the disorder)"
          disabled={busy}
          aria-label="Indication label"
        />
        <input
          type="text"
          value={draft.roiQuery}
          onChange={(e) => onChange({ ...draft, roiQuery: e.target.value })}
          placeholder="Gene or locus (e.g. BRCA1)"
          disabled={busy}
          aria-label="Region of interest gene or locus"
        />
        <select
          value={draft.inheritanceModel}
          onChange={(e) => onChange({ ...draft, inheritanceModel: e.target.value as IndicationDraft['inheritanceModel'] })}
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
        <button type="button" onClick={onSave} disabled={busy}>
          Save
        </button>
        <button type="button" className="button-ghost" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </>
  );
}
