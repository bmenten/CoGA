import type { PedRow } from '../../lib/pedigree';

export type Sex = 'male' | 'female' | 'und';

export type CarrierType = 'obligate' | 'proven';

export const INHERITANCE_MODELS = ['', 'AD', 'AR', 'XLD', 'XLR', 'mitochondrial'];

export type DraftMember = {
  localId: string;
  sampleId: string;
  fatherId: string;
  motherId: string;
  sex: Sex;
  affected: boolean;
  isProband: boolean;
  carrierStatus: boolean;
  carrierType: CarrierType;
  isCfdna: boolean;
};

export type DraftCouple = {
  localId: string;
  partnerAId: string;
  partnerBId: string;
  context: string;
};

type PedigreeRelationship = {
  id: string;
  relationship_type: 'couple';
  sample_id_a: string;
  sample_id_b: string;
  role_a: 'partner';
  role_b: 'partner';
  source: 'manual';
  metadata: Record<string, unknown>;
};

let memberSequence = 0;

let coupleSequence = 0;

export const createDraftMember = (overrides: Partial<DraftMember> = {}): DraftMember => ({
  localId: `member-${memberSequence++}`,
  sampleId: '',
  fatherId: '',
  motherId: '',
  sex: 'und',
  affected: false,
  isProband: false,
  carrierStatus: false,
  carrierType: 'proven',
  isCfdna: false,
  ...overrides,
});

export const createDraftCouple = (overrides: Partial<DraftCouple> = {}): DraftCouple => ({
  localId: `couple-${coupleSequence++}`,
  partnerAId: '',
  partnerBId: '',
  context: '',
  ...overrides,
});

/** The carrier status a member is recorded with: unknown where *Carrier* is not ticked, as the member may never
 * have been tested, and *not a carrier* can clear an embryo's haplotype (`isKnownNonCarrier`). */
export const carrierFieldsFor = ({ carrierStatus, carrierType }: DraftMember) =>
  carrierStatus
    ? { carrier_status: 'carrier' as const, carrier_type: carrierType }
    : { carrier_status: 'unknown' as const, carrier_type: null };

export const rolePreviewFor = (member: DraftMember, members: DraftMember[]): string => {
  const fatherIds = new Set(members.map((entry) => entry.fatherId).filter(Boolean));
  const motherIds = new Set(members.map((entry) => entry.motherId).filter(Boolean));

  if (member.sampleId && fatherIds.has(member.sampleId)) {
    return 'Father';
  }
  if (member.sampleId && motherIds.has(member.sampleId)) {
    return 'Mother';
  }
  if (member.isProband) {
    return 'Proband';
  }
  if (member.fatherId || member.motherId) {
    return 'Child / Sibling';
  }
  return 'Relative';
};

export const pedigreeRowsFor = (familyId: string, members: DraftMember[]): PedRow[] => {
  const normalizedFamilyId = familyId.trim() || 'FAMILY_ID';

  return members
    .filter((member) => member.sampleId.trim())
    .map((member) => ({
      fid: normalizedFamilyId,
      iid: member.sampleId.trim(),
      pid: member.fatherId.trim() || '0',
      mid: member.motherId.trim() || '0',
      sex: { male: '1', female: '2', und: '0' }[member.sex],
      phen: member.affected ? '2' : '1',
    }));
};

export const pedPreviewFor = (rows: PedRow[]): string =>
  rows.map((row) => [row.fid, row.iid, row.pid, row.mid, row.sex, row.phen].join(' ')).join('\n');

export const pedigreeMembersFor = (members: DraftMember[]) =>
  members
    .filter((member) => member.sampleId.trim())
    .map((member) => ({
      sample_id: member.sampleId.trim(),
      ...carrierFieldsFor(member),
    }));

export const pedigreeRelationshipsFor = (couples: DraftCouple[]): PedigreeRelationship[] =>
  couples
    .filter((couple) => couple.partnerAId.trim() && couple.partnerBId.trim())
    .map((couple) => ({
      id: couple.localId,
      relationship_type: 'couple',
      sample_id_a: couple.partnerAId.trim(),
      sample_id_b: couple.partnerBId.trim(),
      role_a: 'partner',
      role_b: 'partner',
      source: 'manual',
      metadata: couple.context.trim() ? { context: couple.context.trim() } : {},
    }));

/**
 * What is wrong with a monogenic NIPT family's pregnancy ID, by the rule of a family or sample ID
 * (backend `family_analysis_types.pregnancy_id_problem`): required, printable, no whitespace, no
 * `/` or `\\`, at most 64 characters.
 */
export const pregnancyIdErrors = (value: string): string[] => {
  const id = value.trim();
  if (!id) return ['A monogenic NIPT family names the pregnancy it is of: give its pregnancy ID.'];
  if (/[\s/\\]/.test(id) || id === '.' || id === '..') {
    return ['The pregnancy ID is printable text without spaces, "/" or "\\".'];
  }
  if (id.length > 64) return ['The pregnancy ID is at most 64 characters.'];
  return [];
};

export const validateManualFamily = (
  familyId: string,
  members: DraftMember[],
  couples: DraftCouple[]
): string[] => {
  const errors: string[] = [];
  const normalizedFamilyId = familyId.trim();

  if (!normalizedFamilyId) {
    errors.push('Family ID is required.');
  }

  const normalizedMembers = members.map((member) => ({
    ...member,
    sampleId: member.sampleId.trim(),
    fatherId: member.fatherId.trim(),
    motherId: member.motherId.trim(),
  }));

  const sampleIds = normalizedMembers.map((member) => member.sampleId).filter(Boolean);
  if (sampleIds.length === 0) {
    errors.push('Add at least one family member.');
  }
  if (sampleIds.length !== new Set(sampleIds).size) {
    errors.push('Sample IDs must be unique.');
  }

  const memberBySampleId = new Map(
    normalizedMembers.filter((member) => member.sampleId).map((member) => [member.sampleId, member])
  );
  const probands = normalizedMembers.filter((member) => member.isProband);
  if (probands.length > 1) {
    errors.push('Only one proband can be selected.');
  }

  normalizedMembers.forEach((member, index) => {
    const memberLabel = member.sampleId || `Member ${index + 1}`;

    if (!member.sampleId) {
      errors.push(`${memberLabel}: sample ID is required.`);
      return;
    }
    if (member.fatherId && member.fatherId === member.sampleId) {
      errors.push(`${memberLabel}: father cannot reference the same sample.`);
    }
    if (member.motherId && member.motherId === member.sampleId) {
      errors.push(`${memberLabel}: mother cannot reference the same sample.`);
    }
    if (member.fatherId && member.motherId && member.fatherId === member.motherId) {
      errors.push(`${memberLabel}: father and mother must be different.`);
    }
    if (member.fatherId && !memberBySampleId.has(member.fatherId)) {
      errors.push(`${memberLabel}: father ${member.fatherId} is not present in this form.`);
    }
    if (member.motherId && !memberBySampleId.has(member.motherId)) {
      errors.push(`${memberLabel}: mother ${member.motherId} is not present in this form.`);
    }

    const father = member.fatherId ? memberBySampleId.get(member.fatherId) : undefined;
    const mother = member.motherId ? memberBySampleId.get(member.motherId) : undefined;
    if (father?.sex === 'female') {
      errors.push(`${memberLabel}: selected father has female sex.`);
    }
    if (mother?.sex === 'male') {
      errors.push(`${memberLabel}: selected mother has male sex.`);
    }
  });

  const seenCouples = new Set<string>();
  couples.forEach((couple, index) => {
    const partnerAId = couple.partnerAId.trim();
    const partnerBId = couple.partnerBId.trim();
    const coupleLabel = `Couple ${index + 1}`;
    if (!partnerAId && !partnerBId) {
      return;
    }
    if (!partnerAId || !partnerBId) {
      errors.push(`${coupleLabel}: select two partners.`);
      return;
    }
    if (partnerAId === partnerBId) {
      errors.push(`${coupleLabel}: partners must be different samples.`);
    }
    if (!memberBySampleId.has(partnerAId)) {
      errors.push(`${coupleLabel}: partner ${partnerAId} is not present in this form.`);
    }
    if (!memberBySampleId.has(partnerBId)) {
      errors.push(`${coupleLabel}: partner ${partnerBId} is not present in this form.`);
    }
    const coupleKey = [partnerAId, partnerBId].sort().join('::');
    if (seenCouples.has(coupleKey)) {
      errors.push(`${coupleLabel}: this partner relationship is already listed.`);
    }
    seenCouples.add(coupleKey);
  });

  return Array.from(new Set(errors));
};
