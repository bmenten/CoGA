import React, { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router';
import Pedigree from '../../components/visualizations/Pedigree';
import api from '../../lib/api';
import PedUploadForm from './PedUploadForm';
import { isAdmin } from '../../lib/auth';
import { getErrorMessage } from '../../lib/errorMessage';
import { useProjectSummaries } from '../../lib/reference';
import { useUnsavedWork } from '../../lib/unsavedWork';
import { MONOGENIC_NIPT_ANALYSIS_TYPE } from '../families/niptClassification';
import type { PedUploadResult } from '../../lib/apiSchema.generated';
import {
  CarrierType,
  DraftCouple,
  DraftMember,
  Sex,
  createDraftCouple,
  createDraftMember,
  pedPreviewFor,
  pedigreeMembersFor,
  pedigreeRelationshipsFor,
  pedigreeRowsFor,
  pregnancyIdErrors,
  rolePreviewFor,
  validateManualFamily,
} from './familyIntakeDraft';

type IntakeMode = 'manual' | 'upload';

const FamilyIntakePanel: React.FC = () => {
  const userIsAdmin = isAdmin();
  const [mode, setMode] = useState<IntakeMode>('manual');
  const [pedFile, setPedFile] = useState<File | null>(null);
  const [pedRoiQuery, setPedRoiQuery] = useState('');
  const [pedInheritanceModel, setPedInheritanceModel] = useState('');
  const [pedObligateCarriers, setPedObligateCarriers] = useState('');
  const [pedProvenCarriers, setPedProvenCarriers] = useState('');
  const [selectedProjectId, setSelectedProjectId] = useState('');
  const [familyId, setFamilyId] = useState('');
  const [monogenicNipt, setMonogenicNipt] = useState(false);
  // The pregnancy a monogenic NIPT family's analysis is of: a family may hold several pregnancies,
  // each pregnancy's NIPT an analysis of its own (backend ped_service, the owner's decision of
  // 2026-11-21).
  const [pregnancyId, setPregnancyId] = useState('');
  const [members, setMembers] = useState<DraftMember[]>([
    createDraftMember({ isProband: true, affected: true }),
  ]);
  const [couples, setCouples] = useState<DraftCouple[]>([]);
  const [status, setStatus] = useState('');
  const [statusTone, setStatusTone] = useState<'success' | 'error'>('success');
  const [loading, setLoading] = useState(false);
  const {
    data: projectCatalog,
    isLoading: projectsLoading,
    error: projectsError,
  } = useProjectSummaries();
  // A family is added to a project by an analyst of it or an admin: the projects where the
  // user is a reader are not offered.
  const projectOptions = useMemo(
    () => (projectCatalog ?? []).filter((project) => !project.read_only),
    [projectCatalog],
  );
  useUnsavedWork(
    () => pedFile !== null || familyId.trim() !== '' || members.some((member) => member.sampleId.trim() !== ''),
  );
  const readerOnly = (projectCatalog ?? []).length > 0 && projectOptions.length === 0;

  useEffect(() => {
    if (!userIsAdmin && mode === 'upload') {
      setMode('manual');
    }
  }, [mode, userIsAdmin]);

  useEffect(() => {
    if (projectOptions.length === 0) {
      setSelectedProjectId('');
      return;
    }
    setSelectedProjectId((current) =>
      current && projectOptions.some((project) => project.id === current)
        ? current
        : projectOptions[0].id
    );
  }, [projectOptions]);

  const selectedProject = useMemo(
    () => projectOptions.find((project) => project.id === selectedProjectId),
    [projectOptions, selectedProjectId]
  );

  const validateProjectSelection = (): string | null => {
    if (projectsLoading) {
      return 'Projects are still loading.';
    }
    if (projectsError) {
      return 'Project list could not be loaded.';
    }
    if (projectOptions.length === 0) {
      return 'No accessible projects are available.';
    }
    if (!selectedProjectId) {
      return 'Select a project for this family.';
    }
    return null;
  };

  const addMember = (kind: 'proband' | 'father' | 'mother' | 'child' | 'relative') => {
    setMembers((currentMembers) => {
      const defaultFather = currentMembers.find(
        (member) => member.sampleId.trim() && member.sex === 'male'
      )?.sampleId;
      const defaultMother = currentMembers.find(
        (member) => member.sampleId.trim() && member.sex === 'female'
      )?.sampleId;

      const nextMember =
        kind === 'father'
          ? createDraftMember({ sex: 'male' })
          : kind === 'mother'
            ? createDraftMember({ sex: 'female' })
            : kind === 'proband'
              ? createDraftMember({ isProband: true, affected: true })
              : kind === 'child'
                ? createDraftMember({
                    fatherId: defaultFather ?? '',
                    motherId: defaultMother ?? '',
                  })
                : createDraftMember();

      const nextMembers = [...currentMembers, nextMember];
      if (nextMember.isProband) {
        return nextMembers.map((member) =>
          member.localId === nextMember.localId ? member : { ...member, isProband: false }
        );
      }
      return nextMembers;
    });
  };

  const updateMember = (memberLocalId: string, patch: Partial<DraftMember>) => {
    setMembers((currentMembers) => {
      const currentMember = currentMembers.find((member) => member.localId === memberLocalId);
      if (!currentMember) {
        return currentMembers;
      }

      const nextSampleId = patch.sampleId ?? currentMember.sampleId;
      return currentMembers.map((member) => {
        if (member.localId === memberLocalId) {
          return { ...member, ...patch };
        }

        const updatedMember = { ...member };
        if (patch.isProband) {
          updatedMember.isProband = false;
        }
        if (
          patch.sampleId !== undefined &&
          currentMember.sampleId &&
          nextSampleId !== currentMember.sampleId
        ) {
          if (updatedMember.fatherId === currentMember.sampleId) {
            updatedMember.fatherId = nextSampleId;
          }
          if (updatedMember.motherId === currentMember.sampleId) {
            updatedMember.motherId = nextSampleId;
          }
        }
        return updatedMember;
      });
    });

    if (patch.sampleId !== undefined) {
      setCouples((currentCouples) =>
        currentCouples.map((couple) => {
          const currentMember = members.find((member) => member.localId === memberLocalId);
          if (!currentMember?.sampleId) {
            return couple;
          }
          return {
            ...couple,
            partnerAId:
              couple.partnerAId === currentMember.sampleId ? patch.sampleId ?? '' : couple.partnerAId,
            partnerBId:
              couple.partnerBId === currentMember.sampleId ? patch.sampleId ?? '' : couple.partnerBId,
          };
        })
      );
    }
  };

  const removeMember = (memberLocalId: string) => {
    const removedMember = members.find((member) => member.localId === memberLocalId);
    setMembers((currentMembers) => {
      const remaining = currentMembers.filter((member) => member.localId !== memberLocalId);
      if (!removedMember) {
        return currentMembers;
      }

      const cleaned = remaining.map((member) => ({
        ...member,
        fatherId: member.fatherId === removedMember.sampleId ? '' : member.fatherId,
        motherId: member.motherId === removedMember.sampleId ? '' : member.motherId,
      }));

      if (cleaned.length === 0) {
        return [createDraftMember({ isProband: true, affected: true })];
      }

      if (!cleaned.some((member) => member.isProband)) {
        return cleaned.map((member, index) => ({
          ...member,
          isProband: index === 0,
        }));
      }

      return cleaned;
    });
    if (removedMember?.sampleId) {
      setCouples((currentCouples) =>
        currentCouples.filter(
          (couple) =>
            couple.partnerAId !== removedMember.sampleId && couple.partnerBId !== removedMember.sampleId
        )
      );
    }
  };

  const addCouple = () => {
    const namedMembers = members.filter((member) => member.sampleId.trim());
    const defaultMale = namedMembers.find((member) => member.sex === 'male')?.sampleId.trim() ?? '';
    const defaultFemale = namedMembers.find((member) => member.sex === 'female')?.sampleId.trim() ?? '';
    const [firstMember, secondMember] = namedMembers;
    setCouples((currentCouples) => [
      ...currentCouples,
      createDraftCouple({
        partnerAId: defaultMale || firstMember?.sampleId.trim() || '',
        partnerBId: defaultFemale || secondMember?.sampleId.trim() || '',
      }),
    ]);
  };

  const updateCouple = (coupleLocalId: string, patch: Partial<DraftCouple>) => {
    setCouples((currentCouples) =>
      currentCouples.map((couple) =>
        couple.localId === coupleLocalId ? { ...couple, ...patch } : couple
      )
    );
  };

  const removeCouple = (coupleLocalId: string) => {
    setCouples((currentCouples) =>
      currentCouples.filter((couple) => couple.localId !== coupleLocalId)
    );
  };

  // Saves a family with `run(false)`. When it already exists (409), an admin is asked before
  // it is replaced with `run(true)`; anyone else is told to ask one. Says what happened, and
  // resets the form after a family was saved.
  const submitFamily = async (
    run: (overwrite: boolean) => Promise<{ data: PedUploadResult }>,
    messages: {
      createdVerb: string;
      noFamily: string;
      failed: string;
      cancelled: string;
      reset: () => void;
    }
  ) => {
    const reportSaved = (response: { data: PedUploadResult }, verb: string) => {
      const result = response.data.families[0];
      if (!result) {
        setStatusTone('error');
        setStatus(messages.noFamily);
        return;
      }
      setStatusTone('success');
      setStatus(
        `${verb} ${result.family_id} with ${result.samples.length} sample(s) in ${selectedProject?.name ?? 'the selected project'}.`
      );
      messages.reset();
    };

    setStatus('');
    setLoading(true);
    try {
      reportSaved(await run(false), messages.createdVerb);
    } catch (err: unknown) {
      if ((err as { response?: { status?: number } })?.response?.status === 409) {
        if (!userIsAdmin) {
          setStatusTone('error');
          setStatus('Family already exists; ask an admin to update or replace it.');
          return;
        }
        const overwrite = window.confirm(
          'This family already exists. Do you want to overwrite the existing family and samples?'
        );
        if (overwrite) {
          try {
            reportSaved(await run(true), 'Replaced');
          } catch (overwriteError: unknown) {
            setStatusTone('error');
            setStatus(getErrorMessage(overwriteError, messages.failed));
          }
        } else {
          setStatusTone('error');
          setStatus(messages.cancelled);
        }
      } else {
        setStatusTone('error');
        setStatus(getErrorMessage(err, messages.failed));
      }
    } finally {
      setLoading(false);
    }
  };

  const submitPedUpload = async () => {
    if (!userIsAdmin) {
      setStatusTone('error');
      setStatus('Only admins can upload PED files.');
      return;
    }
    const projectError = validateProjectSelection();
    if (projectError) {
      setStatusTone('error');
      setStatus(projectError);
      return;
    }
    if (!pedFile) {
      setStatusTone('error');
      setStatus('Select a PED file first.');
      return;
    }

    const formData = new FormData();
    formData.append('file', pedFile);
    if (pedRoiQuery.trim()) {
      formData.append('roi_query', pedRoiQuery.trim());
    }
    if (pedInheritanceModel) {
      formData.append('inheritance_model', pedInheritanceModel);
    }
    if (pedObligateCarriers.trim()) {
      formData.append('obligate_carriers', pedObligateCarriers.trim());
    }
    if (pedProvenCarriers.trim()) {
      formData.append('proven_carriers', pedProvenCarriers.trim());
    }

    const runUpload = async (overwrite: boolean) => {
      const params = new URLSearchParams({ project_id: selectedProjectId });
      if (overwrite) {
        params.set('overwrite', 'true');
      }
      const url = `/ped/upload?${params.toString()}`;
      return api.post<PedUploadResult>(url, formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
    };

    await submitFamily(runUpload, {
      createdVerb: 'Imported',
      noFamily:
        'No families were parsed from the PED file. Check that each row has at least six space-separated columns.',
      failed: 'PED upload failed.',
      cancelled: 'PED upload cancelled.',
      reset: () => {
        setPedFile(null);
        setPedRoiQuery('');
        setPedInheritanceModel('');
        setPedObligateCarriers('');
        setPedProvenCarriers('');
      },
    });
  };

  const submitManualFamily = async () => {
    const projectError = validateProjectSelection();
    if (projectError) {
      setStatusTone('error');
      setStatus(projectError);
      return;
    }
    const errors = [
      ...validateManualFamily(familyId, members, couples),
      ...(monogenicNipt ? pregnancyIdErrors(pregnancyId) : []),
    ];
    if (errors.length > 0) {
      setStatusTone('error');
      setStatus(errors[0]);
      return;
    }

    const payload = {
      family_id: familyId.trim(),
      project_id: selectedProjectId,
      // Monogenic NIPT families hold the monogenic NIPT of the pregnancy given, by its key, so the
      // workspace surfaces the NIPT tab and resolve_nipt_trio can find the cfDNA sample (see
      // docs/monogenic-nipt.md).
      ...(monogenicNipt
        ? { metadata: { analyses: [`${MONOGENIC_NIPT_ANALYSIS_TYPE}:${pregnancyId.trim()}`] } }
        : {}),
      members: members.map((member) => ({
        sample_id: member.sampleId.trim(),
        father_id: member.fatherId.trim() || null,
        mother_id: member.motherId.trim() || null,
        sex: member.sex,
        clinical_status: member.affected ? 'affected' : 'unaffected',
        is_proband: member.isProband,
        carrier_status: member.carrierStatus ? 'carrier' : 'not_carrier',
        carrier_type: member.carrierStatus ? member.carrierType : null,
        ...(member.isCfdna ? { metadata: { assays: ['nipt_cfdna'] } } : {}),
      })),
      couples: couples
        .filter((couple) => couple.partnerAId.trim() && couple.partnerBId.trim())
        .map((couple) => ({
          partners: [couple.partnerAId.trim(), couple.partnerBId.trim()],
          context: couple.context.trim() || null,
          metadata: {},
        })),
    };

    const runCreate = async (overwrite: boolean) => {
      const url = overwrite ? '/ped/manual?overwrite=true' : '/ped/manual';
      return api.post<PedUploadResult>(url, payload);
    };

    await submitFamily(runCreate, {
      createdVerb: 'Created',
      noFamily: 'Family creation returned no family. Please try again.',
      failed: 'Family creation failed.',
      cancelled: 'Family creation cancelled.',
      reset: () => {
        setFamilyId('');
        setMonogenicNipt(false);
        setMembers([createDraftMember({ isProband: true, affected: true })]);
        setCouples([]);
      },
    });
  };

  const validationErrors = useMemo(
    () => [
      ...validateManualFamily(familyId, members, couples),
      ...(monogenicNipt ? pregnancyIdErrors(pregnancyId) : []),
    ],
    [familyId, members, couples, monogenicNipt, pregnancyId],
  );
  // Memoize the pedigree-derived arrays so unrelated panel state (status, ROI
  // query, mode, …) changing on a keystroke doesn't hand <Pedigree> fresh array
  // references and force a full D3 re-layout + SVG redraw.
  const pedigreeRows = useMemo(() => pedigreeRowsFor(familyId, members), [familyId, members]);
  const pedPreview = useMemo(() => pedPreviewFor(pedigreeRows), [pedigreeRows]);
  const pedigreeMembers = useMemo(() => pedigreeMembersFor(members), [members]);
  const pedigreeRelationships = useMemo(() => pedigreeRelationshipsFor(couples), [couples]);
  const selectableMembers = members.filter((member) => member.sampleId.trim());
  const namedMembersCount = selectableMembers.length;
  const affectedCount = members.filter((member) => member.affected).length;

  return (
    <section className="surface-card intake-panel">
      <div className="grid gap-4 border-b border-(--color-border) pb-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(320px,0.8fr)]">
        <div className="space-y-3">
          <p className="page-kicker">Pedigree intake</p>
          <h2 className="section-title">Family builder</h2>
          <p className="page-subtitle">
            Build a pedigree manually. The workspace keeps parent assignments consistent, shows the
            PED rows that will be saved, and draws the family structure as you edit.
          </p>
        </div>
        <div className="surface-card-flat">
          <div className="intake-summary-grid">
            <div className="stat-card">
              <span className="stat-label">Mode</span>
              <span className="stat-value">
                {mode === 'manual' ? 'Manual' : 'PED upload'}
              </span>
            </div>
            <div className="stat-card">
              <span className="stat-label">Members</span>
              <span className="stat-value">{namedMembersCount}</span>
            </div>
            <div className="stat-card">
              <span className="stat-label">Affected</span>
              <span className="stat-value">{affectedCount}</span>
            </div>
          </div>
          <div className="mt-5 flex flex-wrap gap-3">
            <button
              type="button"
              className={`pill-toggle ${mode === 'manual' ? 'pill-toggle--active' : ''}`}
              aria-pressed={mode === 'manual'}
              onClick={() => setMode('manual')}
            >
              Manual builder
            </button>
            {userIsAdmin ? (
              <button
                type="button"
                className={`pill-toggle ${mode === 'upload' ? 'pill-toggle--active' : ''}`}
                aria-pressed={mode === 'upload'}
                onClick={() => setMode('upload')}
              >
                Upload PED
              </button>
            ) : null}
          </div>
          <label className="field-label mt-5" htmlFor="dashboard-family-project">
            Project
            <select
              id="dashboard-family-project"
              value={selectedProjectId}
              disabled={loading || projectsLoading || projectOptions.length === 0}
              onChange={(event) => setSelectedProjectId(event.target.value)}
            >
              {projectOptions.length === 0 ? (
                <option value="">
                  {projectsLoading ? 'Loading projects...' : 'No accessible projects'}
                </option>
              ) : (
                projectOptions.map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))
              )}
            </select>
          </label>
          {projectsError && (
            <p className="status-note status-note--error mt-3">Project list could not be loaded.</p>
          )}
          {!projectsLoading && !projectsError && projectOptions.length === 0 && (
            <p className="status-note status-note--error mt-3">
              {readerOnly
                ? 'You have read-only access (reader) to each of your projects, so you cannot add a family.'
                : 'No projects are available for this account.'}
            </p>
          )}
        </div>
      </div>

      {mode === 'upload' ? (
        <PedUploadForm
          importDisabled={loading || projectsLoading || projectOptions.length === 0}
          loading={loading}
          onSubmit={submitPedUpload}
          pedInheritanceModel={pedInheritanceModel}
          pedObligateCarriers={pedObligateCarriers}
          pedProvenCarriers={pedProvenCarriers}
          pedRoiQuery={pedRoiQuery}
          setPedFile={setPedFile}
          setPedInheritanceModel={setPedInheritanceModel}
          setPedObligateCarriers={setPedObligateCarriers}
          setPedProvenCarriers={setPedProvenCarriers}
          setPedRoiQuery={setPedRoiQuery}
          userIsAdmin={userIsAdmin}
        />
      ) : (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1.55fr)_minmax(320px,1fr)]">
          <div className="space-y-4">
            <div className="surface-card-muted space-y-4">
              <div className="flex flex-col gap-4 xl:flex-row xl:items-end xl:justify-between">
                <label className="field-label flex-1" htmlFor="dashboard-family-id">
                  Family ID
                  <input
                    id="dashboard-family-id"
                    value={familyId}
                    onChange={(event) => setFamilyId(event.target.value)}
                    placeholder="FAM-001"
                  />
                </label>
                <div className="member-card-tags">
                  <span className="badge-chip">{members.length} draft members</span>
                  <span className="badge-chip">{pedigreeRows.length} PED row(s)</span>
                  <span className="badge-chip">
                    {validationErrors.length === 0 ? 'Ready to submit' : `${validationErrors.length} issue(s)`}
                  </span>
                </div>
              </div>
              <p className="text-sm leading-7 text-(--color-text-muted)">
                Start with a proband, then add parents, siblings, children, or relatives.
              </p>
              <label className="inline-flex items-center gap-2 text-sm text-(--color-text-muted)">
                <input
                  type="checkbox"
                  checked={monogenicNipt}
                  onChange={(event) => setMonogenicNipt(event.target.checked)}
                />
                Monogenic NIPT (cfDNA from maternal plasma)
              </label>
              {monogenicNipt && (
                <>
                  <p className="text-sm leading-7 text-(--color-text-muted)">
                    Mark the maternal-plasma cfDNA sample below. Add the father, the cfDNA sample as
                    the mother, and the fetus as the proband: CoGA records it as the pregnancy&apos;s
                    fetus.
                  </p>
                  <label className="field-label" htmlFor="manual-family-pregnancy-id">
                    Pregnancy ID
                  </label>
                  <input
                    id="manual-family-pregnancy-id"
                    className="field-input"
                    value={pregnancyId}
                    onChange={(event) => setPregnancyId(event.target.value)}
                    placeholder="The laboratory's ID of the pregnancy"
                  />
                </>
              )}
              <div className="action-row">
                <button
                  type="button"
                  className="button-secondary"
                  onClick={() => addMember('proband')}
                >
                  Add proband
                </button>
                <button
                  type="button"
                  className="button-secondary"
                  onClick={() => addMember('father')}
                >
                  Add father
                </button>
                <button
                  type="button"
                  className="button-secondary"
                  onClick={() => addMember('mother')}
                >
                  Add mother
                </button>
                <button
                  type="button"
                  className="button-secondary"
                  onClick={() => addMember('child')}
                >
                  Add child
                </button>
                <button
                  type="button"
                  className="button-secondary"
                  onClick={() => addMember('relative')}
                >
                  Add relative
                </button>
              </div>
            </div>

            <div className="space-y-4">
              {members.map((member, index) => {
                const memberTitle = member.sampleId.trim() || `Member ${index + 1}`;
                const fatherOptions = members.filter(
                  (candidate) =>
                    candidate.localId !== member.localId &&
                    candidate.sampleId.trim() &&
                    (candidate.sex === 'male' || candidate.sampleId === member.fatherId)
                );
                const motherOptions = members.filter(
                  (candidate) =>
                    candidate.localId !== member.localId &&
                    candidate.sampleId.trim() &&
                    (candidate.sex === 'female' || candidate.sampleId === member.motherId)
                );
                const children = members.filter(
                  (candidate) =>
                    candidate.fatherId === member.sampleId || candidate.motherId === member.sampleId
                );

                return (
                  <article key={member.localId} className="surface-card-flat member-card">
                    <div className="member-card-header">
                      <div className="space-y-1">
                        <h3 className="section-title">{memberTitle}</h3>
                        <p className="text-sm text-(--color-text-muted)">
                          Role preview: {rolePreviewFor(member, members)}
                        </p>
                        <div className="member-card-tags">
                          <span className="badge-chip">{member.sex}</span>
                          {member.isProband && <span className="badge-chip">Proband</span>}
                          {member.affected && <span className="badge-chip">Affected</span>}
                          {member.carrierStatus && (
                            <span className="badge-chip">
                              Carrier {member.carrierType === 'obligate' ? 'obligate' : 'proven'}
                            </span>
                          )}
                        </div>
                        {children.length > 0 && (
                          <p className="text-xs text-(--color-text-muted)">
                            Children: {children.map((child) => child.sampleId || 'Unnamed').join(', ')}
                          </p>
                        )}
                      </div>
                      <button
                        type="button"
                        className="button-ghost"
                        onClick={() => removeMember(member.localId)}
                      >
                        Remove
                      </button>
                    </div>

                    <div className="grid gap-4 md:grid-cols-2">
                      <label className="field-label">
                        Sample ID
                        <input
                          value={member.sampleId}
                          onChange={(event) =>
                            updateMember(member.localId, { sampleId: event.target.value })
                          }
                          placeholder={`S${index + 1}`}
                        />
                      </label>
                      <label className="field-label">
                        Sex
                        <select
                          value={member.sex}
                          onChange={(event) =>
                            updateMember(member.localId, { sex: event.target.value as Sex })
                          }
                        >
                          <option value="und">Unknown</option>
                          <option value="male">Male</option>
                          <option value="female">Female</option>
                        </select>
                      </label>
                      <label className="field-label">
                        Father
                        <select
                          value={member.fatherId}
                          onChange={(event) =>
                            updateMember(member.localId, { fatherId: event.target.value })
                          }
                        >
                          <option value="">Unknown</option>
                          {fatherOptions.map((candidate) => (
                            <option key={candidate.localId} value={candidate.sampleId}>
                              {candidate.sampleId}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="field-label">
                        Mother
                        <select
                          value={member.motherId}
                          onChange={(event) =>
                            updateMember(member.localId, { motherId: event.target.value })
                          }
                        >
                          <option value="">Unknown</option>
                          {motherOptions.map((candidate) => (
                            <option key={candidate.localId} value={candidate.sampleId}>
                              {candidate.sampleId}
                            </option>
                          ))}
                        </select>
                      </label>
                    </div>

                    <div className="flex flex-wrap gap-5 text-sm text-(--color-text-muted)">
                      <label className="inline-flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={member.affected}
                          onChange={(event) =>
                            updateMember(member.localId, { affected: event.target.checked })
                          }
                        />
                        Affected
                      </label>
                      <label className="inline-flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={member.isProband}
                          onChange={(event) =>
                            updateMember(member.localId, { isProband: event.target.checked })
                          }
                        />
                        Proband
                      </label>
                      <label className="inline-flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={member.carrierStatus}
                          onChange={(event) =>
                            updateMember(member.localId, { carrierStatus: event.target.checked })
                          }
                        />
                        Carrier
                      </label>
                      {monogenicNipt && (
                        <label className="inline-flex items-center gap-2">
                          <input
                            type="checkbox"
                            checked={member.isCfdna}
                            onChange={(event) =>
                              updateMember(member.localId, { isCfdna: event.target.checked })
                            }
                          />
                          cfDNA (maternal plasma)
                        </label>
                      )}
                      <label className="field-label min-w-[12rem]">
                        Carrier type
                        <select
                          value={member.carrierType}
                          disabled={!member.carrierStatus}
                          onChange={(event) =>
                            updateMember(member.localId, {
                              carrierType: event.target.value as CarrierType,
                            })
                          }
                        >
                          <option value="proven">Proven</option>
                          <option value="obligate">Obligate</option>
                        </select>
                      </label>
                    </div>
                  </article>
                );
              })}
            </div>

            <div className="surface-card-muted space-y-4">
              <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                <div className="space-y-1">
                  <h3 className="section-title">Couple relationships</h3>
                  <p className="text-sm leading-7 text-(--color-text-muted)">
                    Link two partners directly, also when they do not have children in this family.
                  </p>
                </div>
                <button
                  type="button"
                  className="button-secondary"
                  onClick={addCouple}
                  disabled={selectableMembers.length < 2}
                >
                  Add couple
                </button>
              </div>
              {couples.length === 0 ? (
                <p className="status-note status-note--info">
                  No explicit partner relationship has been added.
                </p>
              ) : (
                <div className="space-y-3">
                  {couples.map((couple, index) => (
                    <article key={couple.localId} className="surface-card-flat member-card">
                      <div className="member-card-header">
                        <div className="space-y-1">
                          <h4 className="eyebrow-label">Couple {index + 1}</h4>
                          <p className="text-sm text-(--color-text-muted)">
                            {couple.partnerAId || 'Partner 1'} + {couple.partnerBId || 'Partner 2'}
                          </p>
                        </div>
                        <button
                          type="button"
                          className="button-ghost"
                          onClick={() => removeCouple(couple.localId)}
                        >
                          Remove
                        </button>
                      </div>
                      <div className="grid gap-4 md:grid-cols-3">
                        <label className="field-label">
                          Partner 1
                          <select
                            value={couple.partnerAId}
                            onChange={(event) =>
                              updateCouple(couple.localId, { partnerAId: event.target.value })
                            }
                          >
                            <option value="">Select partner</option>
                            {selectableMembers.map((member) => (
                              <option key={member.localId} value={member.sampleId.trim()}>
                                {member.sampleId.trim()}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="field-label">
                          Partner 2
                          <select
                            value={couple.partnerBId}
                            onChange={(event) =>
                              updateCouple(couple.localId, { partnerBId: event.target.value })
                            }
                          >
                            <option value="">Select partner</option>
                            {selectableMembers.map((member) => (
                              <option key={member.localId} value={member.sampleId.trim()}>
                                {member.sampleId.trim()}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="field-label">
                          Context
                          <input
                            value={couple.context}
                            onChange={(event) =>
                              updateCouple(couple.localId, { context: event.target.value })
                            }
                            placeholder="reproductive, ECS, planning"
                          />
                        </label>
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </div>

            <div className="action-row">
              <button
                type="button"
                className="form-button"
                disabled={loading || projectsLoading || projectOptions.length === 0}
                onClick={submitManualFamily}
              >
                {loading ? 'Saving...' : 'Create family'}
              </button>
              {userIsAdmin ? (
                <Link to="/upload-data" className="subtle-link">
                  Upload variant or BED data afterwards
                </Link>
              ) : null}
            </div>
          </div>

          <aside className="space-y-3">
            <div className="surface-card-muted">
              <div className="flex items-center justify-between gap-3">
                <h3 className="eyebrow-label">Validation</h3>
                <span className="badge-chip">
                  {validationErrors.length === 0 ? 'Consistent' : 'Needs review'}
                </span>
              </div>
              {validationErrors.length === 0 ? (
                <p className="status-note status-note--success mt-4">
                  Form is consistent and ready to submit.
                </p>
              ) : (
                <ul className="mt-4 space-y-2 text-sm text-(--color-variant-del)">
                  {validationErrors.map((error) => (
                    <li key={error}>{error}</li>
                  ))}
                </ul>
              )}
            </div>

            <div className="surface-card-muted">
              <div className="flex items-center justify-between gap-3">
                <h3 className="eyebrow-label">Pedigree sketch</h3>
                <span className="text-xs text-(--color-text-muted)">
                  Black fill = affected
                </span>
              </div>
              {pedigreeRows.length > 0 ? (
                <div
                  className="mono-panel mt-4 overflow-x-auto bg-[rgba(255,255,255,0.92)]!"
                  data-testid="pedigree-sketch"
                >
                  <Pedigree
                    rows={pedigreeRows}
                    members={pedigreeMembers}
                    relationships={pedigreeRelationships}
                  />
                </div>
              ) : (
                <p className="mt-4 text-sm text-(--color-text-muted)">
                  Add sample IDs to render the pedigree sketch.
                </p>
              )}
            </div>

            <div className="surface-card-muted">
              <h3 className="eyebrow-label">PED preview</h3>
              <textarea readOnly value={pedPreview} className="mono-panel mt-4 !h-64 !text-xs" />
            </div>
          </aside>
        </div>
      )}

      {status && (
        <p
          className={`status-note ${statusTone === 'success' ? 'status-note--success' : 'status-note--error'}`}
          aria-live="polite"
        >
          {status}
        </p>
      )}
    </section>
  );
};

export default FamilyIntakePanel;
