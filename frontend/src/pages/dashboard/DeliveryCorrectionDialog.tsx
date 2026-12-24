import React, { useId, useMemo, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { ImportDeliveryOut, ImportDeliveryRevisedOut } from '../../lib/apiSchema.generated';
import { getErrorMessage } from '../../lib/errorMessage';
import ModalDialog from '../../components/ModalDialog';
import PregnancyFactsFields from '../../components/PregnancyFactsFields';
import QueryFailure from '../../components/QueryFailure';
import { analysisTypeLabel } from './analysisTypes';
import {
  CLEAR_DONOR_LABELS,
  INHERITANCE_MODELS,
  MAX_INDICATIONS,
  takesClearDonor,
  type ClearDonor,
} from '../../lib/familyIndication';
import { FAMILY_PURPOSE_LABELS, FAMILY_PURPOSES, type FamilyPurpose } from '../../lib/familyPurpose';
import { isGestationalAge } from '../../lib/pregnancyFacts';
import { TISSUE_OPTIONS } from '../../lib/sampleTissue';
import { History, PackageJson, ProposedFiles, Select, usePackage } from './DeliveryPackageFiles';
import {
  ANALYSIS_TYPE_VALUES,
  CARRIER_STATUSES,
  CARRIER_TYPES,
  CLINICAL_STATUSES,
  CorrectionForm,
  MemberTextField,
  PackageDocument,
  ROLES,
  changesBetween,
  newIndication,
  newMember,
  packageJson,
  packagePregnancyFacts,
  parsePackage,
  strangersIn,
  toForm,
  withoutMember,
  withoutName,
} from './deliveryCorrectionModel';

// The members an indication lists, each a checkbox on the member's row.
const INDICATION_LISTS = [
  ['affected_parents', 'Affected parent'],
  ['indexes', 'Index'],
] as const;

interface DeliveryCorrectionDialogProps {
  delivery: ImportDeliveryOut;
  onCancel: () => void;
  onSaved: (result: ImportDeliveryRevisedOut) => void;
}

/** Corrects a delivered package before its approval (docs/data-import.md, "Correcting a
 * delivery"): what the laboratory knows and the pipeline did not, or what it got wrong. Each save
 * is a revision with its reason; the delivery is checked again at once. The pipeline's own fields
 * and the sample IDs are not offered: a wrong one is a refused delivery. A sample the package's
 * files name and no member is can be added as a member; the package of a folder added by hand,
 * which CoGA made, takes any member and is also edited as JSON. */
const DeliveryCorrectionDialog: React.FC<DeliveryCorrectionDialogProps> = ({
  delivery,
  onCancel,
  onSaved,
}) => {
  const headingId = useId();
  const packageQuery = usePackage(delivery.id);
  const pkg = (packageQuery.data?.package ?? null) as PackageDocument | null;
  // Known from the delivery while its package loads.
  const byHand = (packageQuery.data?.origin ?? delivery.origin) === 'manual';
  const [form, setForm] = useState<CorrectionForm | null>(null);
  const [jsonText, setJsonText] = useState<string | null>(null);
  const [newMemberId, setNewMemberId] = useState('');
  const [reason, setReason] = useState('');
  const current = form ?? (pkg ? toForm(pkg) : null);
  const changes = useMemo(
    () => (pkg && current ? changesBetween(pkg, current) : []),
    [pkg, current]
  );
  const usedBy = pkg?.pipeline_used_pedigree ?? [];
  const memberIds = (current?.members ?? []).map((member) => member.sample_id);
  const asChecked = new Set(packageQuery.data?.members_as_checked ?? []);
  const offered = (packageQuery.data?.addable_members ?? []).filter(
    (sampleId) => !memberIds.includes(sampleId)
  );
  const removable = (sampleId: string) => byHand || !asChecked.has(sampleId);
  const edited = jsonText === null ? null : parsePackage(jsonText);
  const jsonChanged =
    jsonText !== null && pkg !== null && jsonText !== packageJson(pkg);
  const newId = newMemberId.trim();

  const saveMutation = useMutation({
    mutationFn: async () =>
      (
        await api.post(
          apiPath`/family-imports/deliveries/${delivery.id}/revisions`,
          {
            revision: packageQuery.data?.revision ?? 0,
            reason: reason.trim(),
            ...(edited && 'package' in edited
              ? { package: edited.package }
              : { changes }),
          }
        )
      ).data as ImportDeliveryRevisedOut,
    onSuccess: onSaved,
  });

  const update = (change: (draft: CorrectionForm) => void) => {
    if (!current) return;
    const draft: CorrectionForm = structuredClone(current);
    change(draft);
    setForm(draft);
  };
  const toggleIn = (list: string[], id: string) =>
    list.includes(id) ? list.filter((item) => item !== id) : [...list, id];
  const addMember = (sampleId: string) =>
    update((draft) => {
      draft.members.push(newMember(sampleId));
    });
  const canSave =
    !saveMutation.isPending &&
    reason.trim().length > 0 &&
    (jsonText !== null
      ? jsonChanged && edited !== null && 'package' in edited
      : changes.length > 0 &&
        isGestationalAge(current?.pregnancy_facts.gestational_age ?? null));

  return (
    <ModalDialog
      onClose={() => {
        if (!saveMutation.isPending) onCancel();
      }}
      labelledBy={headingId}
      className="modal-surface surface-card delivery-correction-modal"
      closeOnBackdrop={false}
      isDirty={() =>
        changes.length > 0 || jsonChanged || reason.trim().length > 0
      }
    >
      <div className="space-y-2">
        <p className="page-kicker">Correct the package</p>
        <h2 id={headingId} className="section-title">
          Correct {delivery.folder_name}
        </h2>
        {byHand ? (
          <p className="text-sm">
            CoGA made this package from the folder, which was added by hand:
            correct it here, members added and removed too, or edit it as JSON.
            Each correction is kept with its reason, on the audit trail, and the
            delivery is checked again at once. The family ID, the assembly and
            the files stay as CoGA read them; CoGA writes nothing in the folder.
          </p>
        ) : (
          <p className="text-sm">
            The pipeline&apos;s file stays as it is: each correction is kept
            beside it with its reason, on the audit trail, and the delivery is
            checked again at once. The run, the assembly, the family and sample
            IDs and the files are the pipeline&apos;s: a wrong one is a refused
            delivery. A sample the package&apos;s files name and no member is
            can be added as a member.
          </p>
        )}
      </div>

      {packageQuery.isError ? (
        <QueryFailure what="the package" error={packageQuery.error} />
      ) : null}
      {packageQuery.isLoading ? (
        <p className="table-subtle">Loading the package…</p>
      ) : null}
      {packageQuery.data && !pkg ? (
        <p className="status-note status-note--error">
          CoGA could not read this delivery&apos;s package: correct it in the
          package, which makes a new delivery.
        </p>
      ) : null}

      {pkg && current && jsonText !== null ? (
        <>
          <label className="field-label">
            The package as JSON
            <textarea
              className="delivery-package-json"
              value={jsonText}
              onChange={(event) => setJsonText(event.target.value)}
              rows={24}
              spellCheck={false}
            />
          </label>
          {edited && 'error' in edited ? (
            <p className="status-note status-note--error">{edited.error}</p>
          ) : null}
          <div className="inline-actions">
            <button
              type="button"
              className="button-secondary"
              onClick={() => setJsonText(null)}
            >
              Back to the form
            </button>
          </div>
        </>
      ) : null}

      {pkg && current && jsonText === null ? (
        <>
          {packageQuery.data?.proposed.length ? (
            <p className="status-note">
              CoGA proposed the {packageQuery.data.proposed.join(' and ')} from
              the folder: check them.
            </p>
          ) : null}
          <ProposedFiles paths={packageQuery.data?.proposed_files ?? []} />

          <div className="delivery-correction-grid">
            <label className="field-label">
              Project
              <input
                value={current.project}
                onChange={(event) =>
                  update((draft) => {
                    draft.project = event.target.value;
                  })
                }
              />
            </label>
            <div className="field-label">
              Analysis
              <Select
                label="Analysis"
                value={current.analysis_type}
                options={ANALYSIS_TYPE_VALUES}
                name={analysisTypeLabel}
                blank="Not set"
                onChange={(value) =>
                  update((draft) => {
                    draft.analysis_type = value;
                  })
                }
              />
            </div>
            {/* A monogenic or a conventional NIPT names the pregnancy it is of, and may state facts of
                it; no other does. */}
            {current.analysis_type === 'monogenic_nipt' ||
            current.analysis_type === 'conventional_nipt' ||
            current.pregnancy_id ||
            packagePregnancyFacts(current.pregnancy_facts) ? (
              <>
                <label className="field-label">
                  Pregnancy
                  <input
                    value={current.pregnancy_id}
                    placeholder="The laboratory's ID of the pregnancy"
                    onChange={(event) =>
                      update((draft) => {
                        draft.pregnancy_id = event.target.value;
                      })
                    }
                  />
                </label>
                <PregnancyFactsFields
                  facts={current.pregnancy_facts}
                  onChange={(facts) =>
                    update((draft) => {
                      draft.pregnancy_facts = facts;
                    })
                  }
                />
              </>
            ) : null}
            <div className="field-label">
              Purpose
              <Select
                label="Purpose"
                value={current.purpose}
                options={FAMILY_PURPOSES}
                name={(purpose) => FAMILY_PURPOSE_LABELS[purpose as FamilyPurpose]}
                blank="Not set"
                onChange={(value) =>
                  update((draft) => {
                    draft.purpose = value;
                  })
                }
              />
            </div>
          </div>

          <h3 className="eyebrow-label">Indications</h3>
          {current.indications.map((indication, position) => {
            const name = `indication ${position + 1}`;
            return (
              <div key={indication.key} className="delivery-correction-grid">
                <label className="field-label">
                  Region of interest ({name})
                  <input
                    value={indication.roi}
                    placeholder="A gene or chr7:1000-2000"
                    onChange={(event) =>
                      update((draft) => {
                        draft.indications[position].roi = event.target.value;
                      })
                    }
                  />
                </label>
                <div className="field-label">
                  Inheritance model ({name})
                  <Select
                    label={`Inheritance model (${name})`}
                    value={indication.inheritance_model}
                    options={INHERITANCE_MODELS}
                    blank="Not set"
                    onChange={(value) =>
                      update((draft) => {
                        draft.indications[position].inheritance_model = value;
                      })
                    }
                  />
                </div>
                {/* Stated under a model that takes one; shown under another until it is cleared. */}
                {(current.analysis_type === 'pgt' &&
                  takesClearDonor(indication.inheritance_model)) ||
                indication.clear_donor ? (
                  <div className="field-label">
                    Egg or sperm donor ({name})
                    <Select
                      label={`Egg or sperm donor (${name})`}
                      value={indication.clear_donor}
                      options={Object.keys(CLEAR_DONOR_LABELS)}
                      name={(donor) => CLEAR_DONOR_LABELS[donor as ClearDonor]}
                      blank="Nothing stated"
                      onChange={(value) =>
                        update((draft) => {
                          draft.indications[position].clear_donor = value;
                        })
                      }
                    />
                  </div>
                ) : null}
                <div className="space-y-1 text-sm">
                  {indication.label ? <div>{indication.label}</div> : null}
                  {strangersIn(indication, pkg, current).map((id) => (
                    <div key={id}>
                      It names <span className="font-mono">{id}</span>, who is no
                      member.{' '}
                      <button
                        type="button"
                        className="button-secondary"
                        aria-label={`Remove ${id} from ${name}`}
                        onClick={() =>
                          update((draft) => {
                            draft.indications[position] = withoutName(
                              draft.indications[position],
                              id
                            );
                          })
                        }
                      >
                        Remove {id}
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    className="button-secondary"
                    onClick={() =>
                      update((draft) => {
                        draft.indications.splice(position, 1);
                      })
                    }
                  >
                    Remove {name}
                  </button>
                </div>
              </div>
            );
          })}
          <div className="inline-actions">
            <button
              type="button"
              className="button-secondary"
              disabled={current.indications.length >= MAX_INDICATIONS}
              onClick={() =>
                update((draft) => {
                  draft.indications.push(newIndication(draft.indications));
                })
              }
            >
              Add an indication
            </button>
          </div>

          <h3 className="eyebrow-label">Members</h3>
          {usedBy.length ? (
            <p className="text-sm">
              The pipeline computed {usedBy.join(', ')} with the sex and parents
              below: a change to them, or a member added with parents or
              removed, needs attention while those datasets are in the import.
            </p>
          ) : null}
          <div className="data-table-shell overflow-x-auto">
            <table className="analysis-table">
              <thead>
                <tr>
                  <th>Sample</th>
                  <th>Sex</th>
                  <th>Tissue</th>
                  <th>Father</th>
                  <th>Mother</th>
                  <th>Related to</th>
                  <th>Role</th>
                  <th>Status</th>
                  <th>Carrier</th>
                  <th>HPO present</th>
                  <th>HPO absent</th>
                  {current.indications.map((_, position) => (
                    <th key={position}>Indication {position + 1}</th>
                  ))}
                  <th>
                    <span className="sr-only">Remove</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {current.members.map((member, index) => {
                  const id = member.sample_id;
                  const others = memberIds.filter((other) => other !== id);
                  const set = (name: MemberTextField) => (value: string) =>
                    update((draft) => {
                      draft.members[index][name] = value;
                    });
                  return (
                    <tr key={id}>
                      <td className="font-mono">
                        {id}
                        {asChecked.has(id) ? null : (
                          <div className="table-subtle">added in CoGA</div>
                        )}
                      </td>
                      <td>
                        <Select
                          label={`Sex of ${id}`}
                          value={member.sex}
                          options={['male', 'female', 'unknown']}
                          onChange={set('sex')}
                        />
                      </td>
                      <td>
                        <Select
                          label={`Tissue of ${id}`}
                          value={member.tissue}
                          options={TISSUE_OPTIONS}
                          blank="—"
                          onChange={set('tissue')}
                        />
                      </td>
                      <td>
                        <Select
                          label={`Father of ${id}`}
                          value={member.father}
                          options={others}
                          verbatim
                          blank="—"
                          onChange={set('father')}
                        />
                      </td>
                      <td>
                        <Select
                          label={`Mother of ${id}`}
                          value={member.mother}
                          options={others}
                          verbatim
                          blank="—"
                          onChange={set('mother')}
                        />
                      </td>
                      <td>
                        {member.related_to.length > 1 ? (
                          <span className="font-mono">
                            {member.related_to.join(', ')}
                          </span>
                        ) : (
                          <Select
                            label={`Member ${id} is related to`}
                            value={member.related_to[0] ?? ''}
                            options={others}
                            verbatim
                            blank="—"
                            onChange={(value) =>
                              update((draft) => {
                                draft.members[index].related_to = value
                                  ? [value]
                                  : [];
                              })
                            }
                          />
                        )}
                      </td>
                      <td>
                        <Select
                          label={`Role of ${id}`}
                          value={member.role}
                          options={ROLES}
                          blank="—"
                          onChange={set('role')}
                        />
                      </td>
                      <td>
                        <Select
                          label={`Clinical status of ${id}`}
                          value={member.clinical_status}
                          options={CLINICAL_STATUSES}
                          blank="—"
                          onChange={set('clinical_status')}
                        />
                      </td>
                      <td>
                        <Select
                          label={`Carrier status of ${id}`}
                          value={member.carrier_status}
                          options={CARRIER_STATUSES}
                          blank="—"
                          onChange={set('carrier_status')}
                        />
                        <Select
                          label={`Carrier type of ${id}`}
                          value={member.carrier_type}
                          options={CARRIER_TYPES}
                          blank="—"
                          onChange={set('carrier_type')}
                        />
                      </td>
                      <td>
                        <input
                          aria-label={`HPO terms present in ${id}`}
                          value={member.hpo_present}
                          placeholder="HP:0001250"
                          onChange={(event) =>
                            set('hpo_present')(event.target.value)
                          }
                        />
                      </td>
                      <td>
                        <input
                          aria-label={`HPO terms absent in ${id}`}
                          value={member.hpo_absent}
                          onChange={(event) =>
                            set('hpo_absent')(event.target.value)
                          }
                        />
                      </td>
                      {current.indications.map((indication, position) => (
                        <td key={position}>
                          {INDICATION_LISTS.map(([list, label]) => (
                            <label
                              key={list}
                              className="inline-flex items-center gap-1 text-xs"
                            >
                              <input
                                type="checkbox"
                                aria-label={`${label} of indication ${position + 1}: ${id}`}
                                checked={indication[list].includes(id)}
                                onChange={() =>
                                  update((draft) => {
                                    const edited = draft.indications[position];
                                    edited[list] = toggleIn(edited[list], id);
                                  })
                                }
                              />
                              {label}
                            </label>
                          ))}
                        </td>
                      ))}
                      <td>
                        {removable(id) ? (
                          <button
                            type="button"
                            className="button-secondary"
                            aria-label={`Remove ${id}`}
                            onClick={() => setForm(withoutMember(current, id))}
                          >
                            Remove
                          </button>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {byHand || offered.length ? (
            <div className="space-y-1">
              <div className="inline-actions">
                <label className="field-label">
                  Add a member
                  {byHand ? (
                    <input
                      value={newMemberId}
                      list={`${headingId}-offered`}
                      placeholder="Sample ID"
                      onChange={(event) => setNewMemberId(event.target.value)}
                    />
                  ) : (
                    <select
                      value={newMemberId}
                      onChange={(event) => setNewMemberId(event.target.value)}
                    >
                      <option value="">Select a sample…</option>
                      {offered.map((sampleId) => (
                        <option key={sampleId} value={sampleId}>
                          {sampleId}
                        </option>
                      ))}
                    </select>
                  )}
                </label>
                {byHand ? (
                  <datalist id={`${headingId}-offered`}>
                    {offered.map((sampleId) => (
                      <option key={sampleId} value={sampleId} />
                    ))}
                  </datalist>
                ) : null}
                <button
                  type="button"
                  className="button-secondary"
                  disabled={!newId || memberIds.includes(newId)}
                  onClick={() => {
                    addMember(newId);
                    setNewMemberId('');
                  }}
                >
                  Add
                </button>
              </div>
              <p className="table-subtle">
                {offered.length
                  ? `The package's files name ${offered.join(', ')}, which no member is: add it to import its data, such as an affected relative read for segregation or a PGT index. `
                  : ''}
                Give the member&apos;s sex, role and status, and how it is
                related: its parents, or the member it is related to by an
                unknown degree (a PGT index: the affected parent, or the parent
                on whose side it is).
              </p>
            </div>
          ) : null}

          <h3 className="eyebrow-label">Datasets</h3>
          <ul className="space-y-1 text-sm">
            {Object.keys(current.enabled).map((name) => (
              <li key={name}>
                <label className="inline-flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={current.enabled[name]}
                    onChange={(event) =>
                      update((draft) => {
                        draft.enabled[name] = event.target.checked;
                      })
                    }
                  />
                  <span className="font-mono">{name}</span> in the import
                  {usedBy.includes(name) ? (
                    <span className="table-subtle">
                      {' '}
                      (computed with the pedigree)
                    </span>
                  ) : null}
                </label>
              </li>
            ))}
          </ul>

          <PackageJson
            pkg={pkg}
            onEdit={
              byHand && changes.length === 0
                ? () => setJsonText(packageJson(pkg))
                : undefined
            }
          />
        </>
      ) : null}

      {pkg && current ? (
        <>
          {packageQuery.data?.revisions.length ? (
            <History revisions={packageQuery.data.revisions} />
          ) : null}

          <label className="field-label">
            Reason for the correction
            <textarea
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              rows={2}
            />
          </label>
          <p className="table-subtle">
            {jsonText !== null
              ? jsonChanged
                ? 'The package as JSON is edited: CoGA works out what changed when you save.'
                : 'Nothing changed yet.'
              : changes.length === 0
                ? 'Nothing changed yet.'
                : `${changes.length} field(s) changed: ${changes.map((change) => change.path.join('.')).join(', ')}.`}
          </p>
          {saveMutation.isError ? (
            <p className="status-note status-note--error">
              {getErrorMessage(
                saveMutation.error,
                'The correction could not be saved.'
              )}
            </p>
          ) : null}
        </>
      ) : null}

      <div className="inline-actions modal-actions">
        <button
          type="button"
          className="button-secondary"
          onClick={onCancel}
          disabled={saveMutation.isPending}
        >
          Cancel
        </button>
        <button
          type="button"
          className="form-button"
          disabled={!canSave}
          onClick={() => saveMutation.mutate()}
        >
          {saveMutation.isPending ? 'Saving…' : 'Save the correction'}
        </button>
      </div>
    </ModalDialog>
  );
};

export default DeliveryCorrectionDialog;
