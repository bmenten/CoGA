import type { PedRow } from '../../lib/pedigree';
import { isAffectedMember, isCarrierStatus } from '../../lib/familyMembers';
import { personOfSamples } from '../../lib/acmg/pedigree';
import { type Tissue } from '../../lib/sampleTissue';

export interface PedigreeMember {
  sample_id: string;
  role?: string | null;
  carrier_status?: 'unknown' | 'not_carrier' | 'carrier' | boolean | null;
  carrier_type?: 'obligate' | 'proven' | 'reported' | 'inferred' | null;
  clinical_status?: string | null;
  sex?: string | null;
  affected?: boolean | null;
  tissue?: Tissue | null;
}

export interface PedigreeRelationship {
  /**
   * `relative`: `sample_id_b` is related through `sample_id_a`, by an unknown degree.
   * `same_individual`: two samples of one person, drawn as one symbol labelled with both IDs.
   */
  relationship_type: 'parent_child' | 'couple' | 'relative' | 'same_individual';
  sample_id_a: string;
  sample_id_b: string;
  role_a?: string | null;
  role_b?: string | null;
  metadata?: Record<string, unknown> | null;
}

export type ParentInfo = {
  father?: string;
  mother?: string;
  others: string[];
};

type FamilyUnit = {
  key: string;
  parents: string[];
  children: string[];
};

export type CoupleEdge = {
  left: string;
  right: string;
  source: 'children' | 'explicit';
  metadata?: Record<string, unknown> | null;
};

/** A member related through another, by an unknown degree: drawn as a dotted arc with a "?". */
type RelativeEdge = {
  anchor: string;
  member: string;
};

export type Position = {
  x: number;
  y: number;
  generation: number;
};

export type LayoutBlock = {
  key: string;
  generation: number;
  members: string[];
  orderedMembers: string[];
  // Each ordered member's offset from the block's centre (the midpoint of its ends).
  offsets: number[];
  // How far the block reaches left and right of its centre, labels included.
  left: number;
  right: number;
  initialOrder: number;
};

export type NormalizedPedigree = {
  rows: PedRow[];
  rowMap: Map<string, PedRow>;
  rowOrder: Map<string, number>;
  memberMap: Map<string, PedigreeMember>;
  parentInfoByChild: Map<string, ParentInfo>;
  childrenByParent: Map<string, string[]>;
  familyUnits: FamilyUnit[];
  coupleEdges: CoupleEdge[];
  relativeEdges: RelativeEdge[];
};

export type LayoutResult = {
  rows: PedRow[];
  memberMap: Map<string, PedigreeMember>;
  /** A symbol's samples, for one that draws several (same-individual links), by its own ID. */
  samplesOf: Map<string, string[]>;
  familyUnits: FamilyUnit[];
  coupleEdges: CoupleEdge[];
  relativeEdges: RelativeEdge[];
  positions: Map<string, Position>;
  generationMembers: string[][];
  generationCount: number;
  width: number;
  height: number;
};

export const NODE_SIZE = 20;

export const GEN_VERTICAL_GAP = 110;

export const SVG_PADDING_X = 60;

export const SVG_PADDING_TOP = 50;

export const SVG_PADDING_BOTTOM = 44;

export const CHILD_HORIZONTAL_GAP = 44;

const COUPLE_GAP = 54;

export const BLOCK_HORIZONTAL_GAP = 42;

export const SIBLING_LINE_OFFSET = 24;

// Sample IDs are drawn under their symbols, an embryo's and a fetus's a size smaller. Neighbouring
// symbols are spaced so that their labels never touch, so a long ID (FATHER_NIPT beside
// CFDNA_NIPT) does not run into the next one.
const LABEL_FONT_SIZE = 8;

const EMBRYO_LABEL_FONT_SIZE = 7;

// The least room between two neighbours' labels.
export const LABEL_GAP = 6;

export const labelFontSize = (member?: PedigreeMember): number =>
  member?.role === 'embryo' || member?.role === 'fetus' ? EMBRYO_LABEL_FONT_SIZE : LABEL_FONT_SIZE;

/**
 * A label's width in drawing units, estimated from its characters with generous widths
 * (capitals and digits are wide in every UI font), so the estimate is never short of what
 * a browser draws. Deterministic: the layout does not wait on fonts, and tests lay out as
 * browsers do.
 */
export const estimateLabelWidth = (text: string, fontSize: number): number => {
  let ems = 0;
  for (const char of text) {
    if ('MW'.includes(char)) ems += 1;
    else if ('mw'.includes(char)) ems += 0.92;
    else if ("Iijl.,:;!'".includes(char)) ems += 0.34;
    else if ('CDGHNOQU'.includes(char)) ems += 0.82;
    else if (/[A-Z]/.test(char)) ems += 0.74;
    else if (/[0-9]/.test(char)) ems += 0.66;
    else ems += 0.62;
  }
  // Whole units, rounded up: the positions stay round numbers.
  return Math.ceil(ems * fontSize);
};

// Half of each member's label: how far it reaches either side of the symbol's centre.
export type LabelHalves = Map<string, number>;

// Spacing set by labels is rounded up to whole, even units, as the fixed gaps are: a
// couple's midpoint, where the line to its children drops, then stays on a whole unit
// and the line is drawn crisp instead of blurred across two pixels.
const evenUnits = (value: number): number => 2 * Math.ceil(value / 2);

/** Two partners' centre distance: the couple gap, or more when their labels would touch. */
export const partnerGap = (left: string, right: string, halves: LabelHalves): number =>
  Math.max(
    COUPLE_GAP,
    evenUnits((halves.get(left) ?? 0) + (halves.get(right) ?? 0) + LABEL_GAP)
  );

/**
 * How far a block's end member reaches outward when blocks are spaced apart: its symbol,
 * or its label less the part that the gap between blocks already keeps clear. Short labels
 * keep the symbols' spacing; a long one pushes the next block away until the labels clear.
 */
export const blockEndReach = (member: string, halves: LabelHalves): number =>
  Math.max(
    NODE_SIZE / 2,
    Math.ceil((halves.get(member) ?? 0) + (LABEL_GAP - BLOCK_HORIZONTAL_GAP) / 2)
  );

export const isAffectedPhenotype = (phenotype: string): boolean => phenotype === '2';

export const trimId = (sampleId?: string | null): string => (sampleId || '').trim();

export const average = (values: number[]): number | undefined => {
  if (!values.length) return undefined;
  return values.reduce((sum, value) => sum + value, 0) / values.length;
};

const sexCodeFromMember = (member?: PedigreeMember): string => {
  if (member?.sex === 'male' || member?.sex === '1') return '1';
  if (member?.sex === 'female' || member?.sex === '2') return '2';
  return '0';
};

const phenotypeFromMember = (member?: PedigreeMember): string => {
  if (member?.clinical_status === 'affected' || member?.affected) return '2';
  if (member?.clinical_status === 'unaffected') return '1';
  return '0';
};

const sexHintFromParentRole = (role?: string | null): string | undefined => {
  const normalizedRole = (role || '').trim().toLowerCase();
  if (normalizedRole === 'father') return '1';
  if (normalizedRole === 'mother') return '2';
  return undefined;
};

const familyKey = (parents: string[]): string => [...parents].sort().join('|');

const pairKey = (left: string, right: string): string =>
  [left, right].sort().join('|');

export const addUnique = (values: string[], value?: string | null) => {
  const cleaned = trimId(value);
  if (cleaned && cleaned !== '0' && !values.includes(cleaned)) {
    values.push(cleaned);
  }
};

export const carrierFillFor = (
  carrierType?: PedigreeMember['carrier_type']
): string => {
  if (carrierType === 'obligate') return '#2563eb';
  if (carrierType === 'reported') return '#7c3aed';
  if (carrierType === 'inferred') return '#0f766e';
  return 'black';
};

export const normalizedSexFor = (row: PedRow, member?: PedigreeMember): string => {
  if (row.sex && row.sex !== '0') return row.sex;
  return sexCodeFromMember(member);
};

export const sampleOrder = (sampleId: string, rowOrder: Map<string, number>): number =>
  rowOrder.get(sampleId) ?? Number.MAX_SAFE_INTEGER;

type MergedPedigreeInput = {
  rows: PedRow[];
  members: PedigreeMember[];
  relationships: PedigreeRelationship[];
  samplesOf: Map<string, string[]>;
};

const isKnownPedCode = (code?: string | null): boolean => code === '1' || code === '2';

/**
 * The PED row of a person drawn as one symbol (`samples`, the samples it stands for): the row of
 * the sample it is drawn as, with the first parent, the known sex and the known phenotype any of
 * its samples' rows records. Its parents are named as they are drawn (`mapped`).
 */
const personRow = (
  row: PedRow,
  samples: string[] | undefined,
  rowsById: Map<string, PedRow>,
  mapped: (id: string) => string,
): PedRow => {
  const group = (samples ?? [row.iid]).map((id) => rowsById.get(id)).filter((held): held is PedRow => !!held);
  const parent = (pick: (held: PedRow) => string): string =>
    group.map((held) => trimId(pick(held))).find((id) => id && id !== '0') ?? '0';
  const phenotypes = group.map((held) => held.phen);
  return {
    ...row,
    pid: parent((held) => held.pid) === '0' ? '0' : mapped(parent((held) => held.pid)),
    mid: parent((held) => held.mid) === '0' ? '0' : mapped(parent((held) => held.mid)),
    sex: group.map((held) => held.sex).find(isKnownPedCode) ?? row.sex,
    phen: phenotypes.includes('2') ? '2' : phenotypes.includes('1') ? '1' : row.phen,
  };
};

/**
 * The member a person drawn as one symbol stands for (`samples`, the samples it stands for): the
 * member it is drawn as, with the known sex, clinical status and carrier status (and its carrier
 * type) of any of its samples.
 */
const personMember = (
  member: PedigreeMember,
  samples: string[] | undefined,
  membersById: Map<string, PedigreeMember>,
): PedigreeMember => {
  if (!samples) return member;
  const group = samples
    .map((id) => membersById.get(id))
    .filter((held): held is PedigreeMember => !!held);
  const affected = group.some((held) => isAffectedMember(held));
  const carrier = group.find((held) => isCarrierStatus(held.carrier_status));
  const notCarrier = group.find((held) => held.carrier_status === 'not_carrier' || held.carrier_status === false);
  return {
    ...member,
    sex: group.find((held) => sexCodeFromMember(held) !== '0')?.sex ?? member.sex,
    affected: affected || member.affected,
    clinical_status: affected
      ? 'affected'
      : group.some((held) => held.clinical_status === 'unaffected')
        ? 'unaffected'
        : member.clinical_status,
    carrier_status: (carrier ?? notCarrier)?.carrier_status ?? member.carrier_status,
    carrier_type: carrier?.carrier_type ?? member.carrier_type,
  };
};

/**
 * One person, one symbol (the owner's decision of 2026-11-20): the samples the same-individual
 * links join are drawn as one, under the sample with the most links in the pedigree (then the
 * first member), its label naming them all. Every other link and PED row that names one of them
 * names that sample instead. The symbol draws what any of its samples records: one sample's
 * unknown sex, status or parents never hides another's known one.
 */
export const mergeSameIndividuals = (
  rows: PedRow[],
  members: PedigreeMember[],
  relationships: PedigreeRelationship[],
): MergedPedigreeInput => {
  const links = relationships.filter((relationship) => relationship.relationship_type === 'same_individual');
  if (!links.length) return { rows, members, relationships, samplesOf: new Map() };
  // The person each linked sample is, by its trimmed ID.
  const personOf = personOfSamples(
    links.map((link) => ({ ...link, sample_id_a: trimId(link.sample_id_a), sample_id_b: trimId(link.sample_id_b) })),
  );
  const weight = new Map<string, number>();
  const bump = (id?: string | null) => {
    const cleaned = trimId(id);
    if (cleaned && cleaned !== '0') weight.set(cleaned, (weight.get(cleaned) ?? 0) + 1);
  };
  relationships.forEach((relationship) => {
    if (relationship.relationship_type === 'same_individual') return;
    bump(relationship.sample_id_a);
    bump(relationship.sample_id_b);
  });
  rows.forEach((row) => {
    [row.pid, row.mid].forEach((parentId) => {
      if (trimId(parentId) && trimId(parentId) !== '0') {
        bump(row.iid);
        bump(parentId);
      }
    });
  });
  const memberOrder = new Map(members.map((member, index) => [trimId(member.sample_id), index]));
  const groups = new Map<string, string[]>();
  Object.entries(personOf).forEach(([id, person]) => groups.set(person, [...(groups.get(person) ?? []), id]));
  const shownAs = new Map<string, string>();
  const samplesOf = new Map<string, string[]>();
  groups.forEach((ids) => {
    const [shown, ...others] = [...ids].sort(
      (left, right) =>
        (weight.get(right) ?? 0) - (weight.get(left) ?? 0) ||
        (memberOrder.get(left) ?? Number.MAX_SAFE_INTEGER) - (memberOrder.get(right) ?? Number.MAX_SAFE_INTEGER) ||
        left.localeCompare(right),
    );
    ids.forEach((id) => shownAs.set(id, shown));
    samplesOf.set(shown, [shown, ...others.sort((left, right) => left.localeCompare(right))]);
  });
  const mapped = (id: string): string => shownAs.get(trimId(id)) ?? id;
  const rowsById = new Map(rows.map((row) => [trimId(row.iid), row]));
  const membersById = new Map(members.map((member) => [trimId(member.sample_id), member]));
  // Each person once, under the sample it is drawn as, with what any of its samples records
  // (two known values never differ: the server refuses such a link).
  const mergedRows: PedRow[] = [];
  rows.forEach((row) => {
    const shown = mapped(trimId(row.iid));
    if (shown !== trimId(row.iid) && rowsById.has(shown)) return;
    if (mergedRows.some((merged) => merged.iid === shown)) return;
    mergedRows.push(personRow({ ...row, iid: shown }, samplesOf.get(shown), rowsById, mapped));
  });
  const mergedMembers: PedigreeMember[] = [];
  members.forEach((member) => {
    const shown = mapped(trimId(member.sample_id));
    if (shown !== trimId(member.sample_id) && membersById.has(shown)) return;
    if (mergedMembers.some((merged) => merged.sample_id === shown)) return;
    mergedMembers.push(personMember({ ...member, sample_id: shown }, samplesOf.get(shown), membersById));
  });
  return {
    rows: mergedRows,
    members: mergedMembers,
    relationships: relationships
      .filter((relationship) => relationship.relationship_type !== 'same_individual')
      .map((relationship) => ({
        ...relationship,
        sample_id_a: mapped(relationship.sample_id_a),
        sample_id_b: mapped(relationship.sample_id_b),
      }))
      .filter((relationship) => trimId(relationship.sample_id_a) !== trimId(relationship.sample_id_b)),
    samplesOf,
  };
};

/** The label of a symbol: its sample, or the samples of the person it draws, joined. */
export const symbolLabel = (samplesOf: Map<string, string[]>, sampleId: string): string =>
  (samplesOf.get(sampleId) ?? [sampleId]).join(' / ');

export const normalizePedigree = (
  rows: PedRow[],
  members: PedigreeMember[],
  relationships: PedigreeRelationship[]
): NormalizedPedigree => {
  const memberMap = new Map(
    members.map((member) => [member.sample_id, member])
  );
  const normalizedRows: PedRow[] = [];
  const rowMap = new Map<string, PedRow>();
  const rowOrder = new Map<string, number>();
  const fallbackFamilyId = rows[0]?.fid || 'FAM';

  const addRow = (sampleId: string, sexHint?: string): PedRow | undefined => {
    const iid = trimId(sampleId);
    if (!iid || iid === '0') return undefined;
    const existing = rowMap.get(iid);
    if (existing) {
      if ((!existing.sex || existing.sex === '0') && sexHint) {
        existing.sex = sexHint;
      }
      return existing;
    }

    const member = memberMap.get(iid);
    const row: PedRow = {
      fid: fallbackFamilyId,
      iid,
      pid: '0',
      mid: '0',
      sex: sexHint || sexCodeFromMember(member),
      phen: phenotypeFromMember(member),
    };
    rowMap.set(iid, row);
    rowOrder.set(iid, rowOrder.size);
    normalizedRows.push(row);
    return row;
  };

  rows.forEach((row) => {
    const iid = trimId(row.iid);
    if (!iid || rowMap.has(iid)) return;
    const member = memberMap.get(iid);
    const normalizedRow: PedRow = {
      fid: row.fid || fallbackFamilyId,
      iid,
      pid: trimId(row.pid) || '0',
      mid: trimId(row.mid) || '0',
      sex: row.sex && row.sex !== '0' ? row.sex : sexCodeFromMember(member),
      phen: row.phen || phenotypeFromMember(member),
    };
    rowMap.set(iid, normalizedRow);
    rowOrder.set(iid, rowOrder.size);
    normalizedRows.push(normalizedRow);
  });

  members.forEach((member) => addRow(member.sample_id));

  [...normalizedRows].forEach((row) => {
    addRow(row.pid, '1');
    addRow(row.mid, '2');
  });

  relationships.forEach((relationship) => {
    if (relationship.relationship_type === 'parent_child') {
      addRow(
        relationship.sample_id_a,
        sexHintFromParentRole(relationship.role_a)
      );
      addRow(relationship.sample_id_b);
    } else if (
      relationship.relationship_type === 'couple' ||
      relationship.relationship_type === 'relative'
    ) {
      addRow(relationship.sample_id_a);
      addRow(relationship.sample_id_b);
    }
  });

  const parentInfoByChild = new Map<string, ParentInfo>();
  const ensureParentInfo = (childId: string): ParentInfo => {
    const existing = parentInfoByChild.get(childId);
    if (existing) return existing;
    const created: ParentInfo = { others: [] };
    parentInfoByChild.set(childId, created);
    return created;
  };

  normalizedRows.forEach((row) => {
    const info = ensureParentInfo(row.iid);
    if (row.pid && row.pid !== '0') info.father = row.pid;
    if (row.mid && row.mid !== '0') info.mother = row.mid;
  });

  relationships.forEach((relationship) => {
    if (relationship.relationship_type !== 'parent_child') return;
    const parentId = trimId(relationship.sample_id_a);
    const childId = trimId(relationship.sample_id_b);
    if (!parentId || !childId || parentId === childId) return;
    const info = ensureParentInfo(childId);
    const role = (relationship.role_a || '').toLowerCase();
    if (role === 'father') {
      info.father = parentId;
    } else if (role === 'mother') {
      info.mother = parentId;
    } else {
      addUnique(info.others, parentId);
    }
  });

  const parentIdsFor = (childId: string): string[] => {
    const info = parentInfoByChild.get(childId);
    if (!info) return [];
    const parents: string[] = [];
    addUnique(parents, info.father);
    addUnique(parents, info.mother);
    info.others.forEach((parentId) => addUnique(parents, parentId));
    return parents;
  };

  const childrenByParent = new Map<string, string[]>();
  parentInfoByChild.forEach((_info, childId) => {
    parentIdsFor(childId).forEach((parentId) => {
      const children = childrenByParent.get(parentId) || [];
      addUnique(children, childId);
      childrenByParent.set(parentId, children);
    });
  });

  const familyUnitsByKey = new Map<string, FamilyUnit>();
  parentInfoByChild.forEach((_info, childId) => {
    const parents = parentIdsFor(childId);
    if (!parents.length) return;
    const key = familyKey(parents);
    if (!familyUnitsByKey.has(key)) {
      familyUnitsByKey.set(key, { key, parents, children: [] });
    }
    addUnique(familyUnitsByKey.get(key)!.children, childId);
  });

  const coupleEdgesByKey = new Map<string, CoupleEdge>();
  const addCoupleEdge = (
    left: string,
    right: string,
    source: CoupleEdge['source'],
    metadata?: Record<string, unknown> | null
  ) => {
    const leftId = trimId(left);
    const rightId = trimId(right);
    if (!leftId || !rightId || leftId === rightId) return;
    const key = pairKey(leftId, rightId);
    const existing = coupleEdgesByKey.get(key);
    if (
      !existing ||
      (existing.source === 'children' && source === 'explicit')
    ) {
      coupleEdgesByKey.set(key, {
        left: leftId,
        right: rightId,
        source,
        metadata,
      });
    }
  };

  familyUnitsByKey.forEach((unit) => {
    for (let i = 0; i < unit.parents.length; i += 1) {
      for (let j = i + 1; j < unit.parents.length; j += 1) {
        addCoupleEdge(unit.parents[i], unit.parents[j], 'children');
      }
    }
    unit.children.sort(
      (left, right) =>
        sampleOrder(left, rowOrder) - sampleOrder(right, rowOrder)
    );
  });

  relationships.forEach((relationship) => {
    if (relationship.relationship_type !== 'couple') return;
    const parents: string[] = [];
    addUnique(parents, relationship.sample_id_a);
    addUnique(parents, relationship.sample_id_b);
    if (parents.length !== 2) return;
    const key = familyKey(parents);
    if (!familyUnitsByKey.has(key)) {
      familyUnitsByKey.set(key, { key, parents, children: [] });
    }
    addCoupleEdge(parents[0], parents[1], 'explicit', relationship.metadata);
  });

  const relativeEdgesByKey = new Map<string, RelativeEdge>();
  relationships.forEach((relationship) => {
    if (relationship.relationship_type !== 'relative') return;
    const anchor = trimId(relationship.sample_id_a);
    const member = trimId(relationship.sample_id_b);
    if (!anchor || !member || anchor === member) return;
    relativeEdgesByKey.set(`${anchor}|${member}`, { anchor, member });
  });

  const familyUnits = [...familyUnitsByKey.values()].sort((left, right) => {
    const leftOrder = Math.min(
      ...left.parents.map((parentId) => sampleOrder(parentId, rowOrder))
    );
    const rightOrder = Math.min(
      ...right.parents.map((parentId) => sampleOrder(parentId, rowOrder))
    );
    if (leftOrder !== rightOrder) return leftOrder - rightOrder;
    return left.key.localeCompare(right.key);
  });

  return {
    rows: normalizedRows,
    rowMap,
    rowOrder,
    memberMap,
    parentInfoByChild,
    childrenByParent,
    familyUnits,
    coupleEdges: [...coupleEdgesByKey.values()],
    relativeEdges: [...relativeEdgesByKey.values()],
  };
};
