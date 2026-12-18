import type {
  FamilyIndicationMemberUpdate,
  FamilyIndicationOut,
  FamilyIndicationsUpdate,
} from './apiSchema.generated';
import type { ApiFamilyIndication, ApiFamilyMember, ApiFamilyRecord } from './apiTypes';

export type InheritanceModel = NonNullable<FamilyIndicationOut['inheritance_model']>;
export type IndicationMemberStatuses = Required<Omit<FamilyIndicationMemberUpdate, 'sample_id'>>;

export const INHERITANCE_MODELS: readonly InheritanceModel[] = ['AD', 'AR', 'XLD', 'XLR', 'mitochondrial'];

/**
 * The family's first indication (`family_indications`): the one the indication card shows and
 * edits, a family having at most one (`family_indications.MAX_INDICATIONS`). Null while it has none.
 */
export const firstIndication = (
  family: Pick<ApiFamilyRecord, 'indications'> | null | undefined,
): ApiFamilyIndication | null => family?.indications[0] ?? null;

/**
 * The members with their statuses for the indication's disorder in place of their own, as the
 * PGT calls read them (`pgt_analysis`): a member the indication does not list is unknown. Without
 * an indication, the members' own statuses.
 */
export const membersForIndication = (
  members: ApiFamilyMember[],
  indication: ApiFamilyIndication | null,
): ApiFamilyMember[] => {
  if (!indication) return members;
  const listed = new Map(indication.members.map((member) => [member.sample_id, member]));
  return members.map((member) => {
    const status = listed.get(member.sample_id);
    return {
      ...member,
      clinical_status: status?.clinical_status ?? 'unknown',
      affected: status?.clinical_status === 'affected',
      carrier_status: status?.carrier_status ?? 'unknown',
      carrier_type: status?.carrier_type ?? null,
      carrier_evidence: status?.carrier_evidence ?? {},
    };
  });
};

/** The indication editor's form: its label, region, model and each member's statuses. */
export interface IndicationDraft {
  label: string;
  roiQuery: string;
  inheritanceModel: InheritanceModel | '';
  members: Record<string, IndicationMemberStatuses>;
}

/**
 * The editor's form for the family's indication, or, for a family without one, a new one whose
 * members start from their own statuses (as a PED upload's indication takes them).
 */
export const indicationDraft = (
  members: ApiFamilyMember[],
  indication: ApiFamilyIndication | null,
): IndicationDraft => ({
  label: indication?.label ?? '',
  roiQuery: indication?.roi_query ?? '',
  inheritanceModel: indication?.inheritance_model ?? '',
  members: Object.fromEntries(
    membersForIndication(members, indication).map((member) => [
      member.sample_id,
      {
        clinical_status: member.clinical_status,
        carrier_status: member.carrier_status,
        carrier_type: member.carrier_type,
        pgt_role: indication?.members.find((listed) => listed.sample_id === member.sample_id)?.pgt_role ?? null,
      },
    ]),
  ),
});

/** What `PUT /families/{id}/indications` saves of the draft: the one indication, named by its
 * region when no label is given. */
export const indicationUpdate = (draft: IndicationDraft, projectId: string | undefined): FamilyIndicationsUpdate => {
  const roiQuery = draft.roiQuery.trim();
  return {
    project_id: projectId ?? null,
    indications: [
      {
        label: draft.label.trim() || roiQuery || 'Indication',
        roi_query: roiQuery || null,
        inheritance_model: draft.inheritanceModel || null,
        members: Object.entries(draft.members).map(([sampleId, statuses]) => ({
          sample_id: sampleId,
          ...statuses,
          carrier_type: statuses.carrier_status === 'carrier' ? statuses.carrier_type : null,
        })),
      },
    ],
  };
};
