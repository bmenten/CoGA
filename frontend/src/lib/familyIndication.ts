import type {
  FamilyIndicationMemberUpdate,
  FamilyIndicationOut,
  FamilyIndicationsUpdate,
  FamilyIndicationUpdate,
} from './apiSchema.generated';
import type { ApiFamilyIndication, ApiFamilyMember, ApiFamilyRecord, ApiFamilyRegionOfInterest } from './apiTypes';
import {
  causalVariantDrafts,
  causalVariantProblem,
  savedCausalVariants,
  type CausalVariantDraft,
} from './causalVariants';

export type InheritanceModel = NonNullable<FamilyIndicationOut['inheritance_model']>;
export type IndicationMemberStatuses = Required<Omit<FamilyIndicationMemberUpdate, 'sample_id'>>;

export const INHERITANCE_MODELS: readonly InheritanceModel[] = ['AD', 'AR', 'XLD', 'XLR', 'mitochondrial'];

/** Whether the haplotypes trace a disorder of this model: without one the PGT analysis looks for no disease
 * haplotype and calls no embryo (`indication_lacks` in pgt_analysis.py), and none is assumed. */
export const tracedByHaplotypes = (model: InheritanceModel | null): boolean => model !== null && model !== 'mitochondrial';

/** The embryos' donor an X-linked recessive indication states to be without its disease: an egg donor
 * who is not a carrier, or a sperm donor who is unaffected. */
export type ClearDonor = NonNullable<FamilyIndicationOut['clear_donor']>;

/** What an indication states of the embryos' donor, who is no member: that she or he is without its
 * disease. An X-linked recessive one only (`takes_clear_donor` in family_indications.py). */
export const CLEAR_DONOR_LABELS: Record<ClearDonor, string> = {
  egg: 'Egg donor: not a carrier',
  sperm: 'Sperm donor: unaffected',
};

export const takesClearDonor = (inheritanceModel: string): boolean => inheritanceModel === 'XLR';

/** The most indications a family has (`family_indications.MAX_INDICATIONS`). */
export const MAX_INDICATIONS = 5;

/**
 * What names an indication beside its region's coordinates, each name once: its `label`, and the
 * `genes` its region names or lies in (the region's own name, `roi_gene_lookup`) where the label
 * is not already them. A name that is only the region as written is null: the coordinates show it.
 */
export const indicationNames = (
  label: string,
  roi: ApiFamilyRegionOfInterest | null,
): { label: string | null; genes: string | null } => {
  const named = (name: string | undefined) => (name && !(roi?.source === 'region' && name === roi.query) ? name : null);
  const shown = named(label);
  const genes = named(roi?.label);
  return { label: shown, genes: genes === shown ? null : genes };
};

/**
 * The members with their statuses for the indication's disorder in place of their own, as the
 * PGT calls read them (`pgt_analysis`): a member the indication does not list is unknown.
 */
export const membersForIndication = (
  members: ApiFamilyMember[],
  indication: ApiFamilyIndication,
): ApiFamilyMember[] => {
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

/** An indication's statuses for its disorder, its members' and the donor's it states, as the
 * confirmation of indication 1's lists them: "PROBAND: affected, proven carrier, index; MOTHER:
 * unknown; Sperm donor: unaffected". */
export const describeIndicationStatuses = (indication: ApiFamilyIndication): string =>
  [
    describeMemberStatuses(indication),
    ...(indication.clear_donor ? [CLEAR_DONOR_LABELS[indication.clear_donor]] : []),
  ].join('; ');

const describeMemberStatuses = (indication: ApiFamilyIndication): string =>
  indication.members.length
    ? indication.members
        .map((member) => {
          const statuses = [
            member.clinical_status === 'unknown' ? null : member.clinical_status,
            member.carrier_status === 'carrier'
              ? `${member.carrier_type ? `${member.carrier_type} ` : ''}carrier`
              : member.carrier_status === 'not_carrier'
                ? 'not a carrier'
                : null,
            member.pgt_role === 'affected_parent' ? 'affected parent' : member.pgt_role,
          ].filter((status): status is string => Boolean(status));
          return `${member.sample_id}: ${statuses.length ? statuses.join(', ') : 'unknown'}`;
        })
        .join('; ')
    : 'no member listed';

/** The indication editor's form: the indication it edits (`position`, null for a new one), its
 * label, region, model, the donor's status, a row for each causal variant it may have, and each
 * member's statuses and carrier test. The donor's status is kept while the model takes none
 * (`takesClearDonor`), and a test while its member has no carrier status: the save leaves them out. */
export interface IndicationDraft {
  position: number | null;
  label: string;
  roiQuery: string;
  inheritanceModel: InheritanceModel | '';
  clearDonor: ClearDonor | '';
  causalVariants: CausalVariantDraft[];
  members: Record<string, IndicationMemberStatuses>;
}

const statusesOf = (
  member: Pick<ApiFamilyMember, 'clinical_status' | 'carrier_status' | 'carrier_type'>,
  listed?: Pick<IndicationMemberStatuses, 'pgt_role' | 'carrier_test'>,
): IndicationMemberStatuses => ({
  clinical_status: member.clinical_status,
  carrier_status: member.carrier_status,
  carrier_type: member.carrier_type,
  carrier_test: listed?.carrier_test ?? null,
  pgt_role: listed?.pgt_role ?? null,
});

const UNKNOWN_STATUSES: IndicationMemberStatuses = {
  clinical_status: 'unknown',
  carrier_status: 'unknown',
  carrier_type: null,
  carrier_test: null,
  pgt_role: null,
};

/** The label a save gives an indication its label leaves blank: its region's name, else the
 * region as written (`indication_label`). */
const regionLabel = (indication: ApiFamilyIndication): string =>
  indication.roi?.label || indication.roi_query || 'Indication';

/** The editor's form for one of the family's indications, from its own statuses. A label that is
 * the one its region gave it starts blank, so that the save names the indication by its region
 * again, the one the form gives it when it changes. */
export const indicationDraft = (members: ApiFamilyMember[], indication: ApiFamilyIndication): IndicationDraft => ({
  position: indication.position,
  label: indication.label === regionLabel(indication) ? '' : indication.label,
  roiQuery: indication.roi_query ?? '',
  inheritanceModel: indication.inheritance_model ?? '',
  clearDonor: indication.clear_donor ?? '',
  causalVariants: causalVariantDrafts(indication.causal_variants),
  members: Object.fromEntries(
    membersForIndication(members, indication).map((member) => [
      member.sample_id,
      statusesOf(member, indication.members.find((listed) => listed.sample_id === member.sample_id)),
    ]),
  ),
});

/**
 * The editor's form for a new indication. The family's only indication starts from the members'
 * own statuses, as a PED upload's takes them (the owner's decision B9). One beside others starts
 * with every status unknown: a member's own statuses need not be those of its disorder, and with
 * more than one indication none takes them (the owner's decision of 2026-12-18).
 */
export const newIndicationDraft = (members: ApiFamilyMember[], held: number): IndicationDraft => ({
  position: null,
  label: '',
  roiQuery: '',
  inheritanceModel: '',
  clearDonor: '',
  causalVariants: causalVariantDrafts([]),
  members: Object.fromEntries(
    members.map((member) => [member.sample_id, held ? UNKNOWN_STATUSES : statusesOf(member)]),
  ),
});

/** What to do before the form can be saved, or null: a causal variant without its whole place or a
 * name, or a carrier test without its report's number. */
export const indicationDraftProblem = (draft: IndicationDraft): string | null => {
  for (const [index, variant] of draft.causalVariants.entries()) {
    const problem = causalVariantProblem(variant);
    if (problem) return `Causal variant ${index + 1}: ${problem}.`;
  }
  const [unreported] =
    Object.entries(draft.members).find(
      ([, { carrier_status: status, carrier_test: test }]) => status !== 'unknown' && test && !test.report.trim(),
    ) ?? [];
  return unreported ? `${unreported}: give the report number of the carrier test.` : null;
};

/** An indication of the family as a save keeps it, unchanged. */
const heldEntry = (indication: ApiFamilyIndication): FamilyIndicationUpdate => ({
  position: indication.position,
  label: indication.label,
  roi_query: indication.roi_query,
  inheritance_model: indication.inheritance_model,
  clear_donor: indication.clear_donor,
  causal_variants: indication.causal_variants,
  members: indication.members.map(
    ({ sample_id, clinical_status, carrier_status, carrier_type, carrier_test, pgt_role }) => ({
      sample_id,
      clinical_status,
      carrier_status,
      carrier_type,
      carrier_test,
      pgt_role,
    }),
  ),
});

/** The draft as a save gives it: the trimmed label and region (an unlabelled indication is named
 * by its region's name when it is saved, `indication_label`), no donor's status under a model that
 * takes none, the causal variants without the blank rows, no carrier type for a member who is no
 * carrier, and no carrier test for one without a carrier status. A test names each variant by the
 * number it is saved under, and none that is taken away. */
const draftEntry = (draft: IndicationDraft): FamilyIndicationUpdate => {
  const roiQuery = draft.roiQuery.trim();
  const { variants, numberOf } = savedCausalVariants(draft.causalVariants);
  return {
    position: draft.position,
    label: draft.label.trim(),
    roi_query: roiQuery || null,
    inheritance_model: draft.inheritanceModel || null,
    clear_donor: (takesClearDonor(draft.inheritanceModel) && draft.clearDonor) || null,
    causal_variants: variants,
    members: Object.entries(draft.members).map(([sampleId, statuses]) => ({
      sample_id: sampleId,
      ...statuses,
      carrier_type: statuses.carrier_status === 'carrier' ? statuses.carrier_type : null,
      carrier_test:
        statuses.carrier_status !== 'unknown' && statuses.carrier_test
          ? {
              variants: (statuses.carrier_test.variants ?? []).flatMap((row) => numberOf.get(row) ?? []),
              report: statuses.carrier_test.report.trim(),
            }
          : null,
    })),
  };
};

/** The family's indications as the family page read them, and their version: a save names the
 * version it was made from, and is refused when another save or an import changed them since. */
type HeldIndications = Pick<ApiFamilyRecord, 'indications' | 'indications_version'>;

/** What `PUT /families/{id}/indications` saves: the family's whole list, with `draft` in place of
 * the indication it edits, or after the others for a new one. */
export const indicationsWith = (
  { indications, indications_version }: HeldIndications,
  draft: IndicationDraft,
  projectId: string | undefined,
): FamilyIndicationsUpdate => ({
  project_id: projectId ?? null,
  indications_version,
  indications:
    draft.position === null
      ? [...indications.map(heldEntry), draftEntry(draft)]
      : indications.map((indication) =>
          indication.position === draft.position ? draftEntry(draft) : heldEntry(indication),
        ),
});

/** The family's whole list without the indication at `position`: the later ones move up. */
export const indicationsWithout = (
  { indications, indications_version }: HeldIndications,
  position: number,
  projectId: string | undefined,
): FamilyIndicationsUpdate => ({
  project_id: projectId ?? null,
  indications_version,
  indications: indications.filter((indication) => indication.position !== position).map(heldEntry),
});
