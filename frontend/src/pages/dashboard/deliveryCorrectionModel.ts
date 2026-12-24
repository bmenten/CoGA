import type { CausalVariant, ImportDeliveryChange, PregnancyFacts } from '../../lib/apiSchema.generated';
import type { FamilyPurpose } from '../../lib/familyPurpose';
import { saveBlob } from '../../lib/saveBlob';
import { ANALYSIS_TYPES } from './analysisTypes';

// The package as CoGA keeps it (docs/coga-package.md): only the parts the form shows.
interface PackageHpo {
  present?: string[];
  absent?: string[];
}

interface PackageMember {
  sample_id: string;
  sex: string;
  father?: string | null;
  mother?: string | null;
  role?: string | null;
  clinical_status?: string | null;
  carrier_status?: string | null;
  carrier_type?: string | null;
  tissue?: string | null;
  hpo?: PackageHpo | null;
  related_to?: string[] | null;
  // Another sample of the same person; corrected in the package's JSON (it may name a member of
  // another analysis's package, which the form's choices do not hold).
  same_individual_as?: string[] | null;
}

// One indication: what the family is analysed for (backend coga_package.PackageIndication). The
// form adds and removes one, and edits its region, model, donor, affected parents and indexes; its
// label, its causal variants and its members' statuses and carrier tests are kept.
interface PackageIndication {
  label?: string | null;
  roi?: string | null;
  inheritance_model?: string | null;
  clear_donor?: string | null;
  causal_variants?: CausalVariant[];
  affected_parents?: string[];
  indexes?: string[];
  members?: Record<string, object>;
}

export interface PackageDocument {
  project?: string | null;
  analysis_type?: string | null;
  // The pregnancy a monogenic or a conventional NIPT is of (backend coga_package.pregnancy_id).
  pregnancy_id?: string | null;
  // What the laboratory states of it: a fact left out is not stated.
  pregnancy_facts?: Partial<PregnancyFacts> | null;
  family?: { family_id?: string; purpose?: FamilyPurpose | null; indications?: PackageIndication[] };
  members?: PackageMember[] | null;
  datasets?: Record<string, Record<string, unknown>> | null;
  pipeline_used_pedigree?: string[];
}

interface MemberForm {
  sample_id: string;
  sex: string;
  father: string;
  mother: string;
  role: string;
  clinical_status: string;
  carrier_status: string;
  carrier_type: string;
  tissue: string;
  hpo_present: string;
  hpo_absent: string;
  related_to: string[];
}

interface IndicationForm extends PackageIndication {
  // Which one it is while others are added and removed.
  key: number;
  roi: string;
  inheritance_model: string;
  clear_donor: string;
  affected_parents: string[];
  indexes: string[];
}

export type MemberTextField = Exclude<keyof MemberForm, 'related_to'>;

export interface CorrectionForm {
  project: string;
  analysis_type: string;
  pregnancy_id: string;
  pregnancy_facts: PregnancyFacts;
  purpose: string;
  indications: IndicationForm[];
  members: MemberForm[];
  enabled: Record<string, boolean>;
}

export const ANALYSIS_TYPE_VALUES = ANALYSIS_TYPES.map(([value]) => value);

export const ROLES = ['proband', 'father', 'mother', 'sibling', 'embryo', 'fetus', 'relative'];

export const CLINICAL_STATUSES = ['affected', 'unaffected', 'unknown'];

export const CARRIER_STATUSES = ['carrier', 'not_carrier', 'unknown'];

export const CARRIER_TYPES = ['obligate', 'proven', 'reported', 'inferred'];

export const text = (value: unknown) => (typeof value === 'string' ? value : '');

export const terms = (value: string) =>
  value
    .split(/[\s,;]+/)
    .map((term) => term.trim())
    .filter(Boolean);

const sorted = (values: string[]) => [...values].sort();

const same = (left: unknown, right: unknown) =>
  JSON.stringify(left) === JSON.stringify(right);

const isEnabled = (entry: Record<string, unknown>) => entry.enabled !== false;

const toIndicationForm = (
  indication: PackageIndication,
  key: number
): IndicationForm => ({
  ...indication,
  key,
  roi: text(indication.roi),
  inheritance_model: text(indication.inheritance_model),
  clear_donor: text(indication.clear_donor),
  affected_parents: [...(indication.affected_parents ?? [])],
  indexes: [...(indication.indexes ?? [])],
});

/** An indication the form adds to those it holds. */
export const newIndication = (held: IndicationForm[]): IndicationForm =>
  toIndicationForm({}, Math.max(0, ...held.map(({ key }) => key + 1)));

/** The form a package is corrected in, filled from the package as the import would read it. */
export const toForm = (pkg: PackageDocument): CorrectionForm => ({
  project: text(pkg.project),
  analysis_type: text(pkg.analysis_type),
  pregnancy_id: text(pkg.pregnancy_id),
  pregnancy_facts: {
    gestational_age: pkg.pregnancy_facts?.gestational_age ?? null,
    circumstances: pkg.pregnancy_facts?.circumstances ?? null,
  },
  purpose: text(pkg.family?.purpose),
  indications: (pkg.family?.indications ?? []).map(toIndicationForm),
  members: (pkg.members ?? []).map((member) => ({
    sample_id: member.sample_id,
    sex: member.sex,
    father: text(member.father),
    mother: text(member.mother),
    role: text(member.role),
    clinical_status: text(member.clinical_status),
    carrier_status: text(member.carrier_status),
    carrier_type: text(member.carrier_type),
    tissue: text(member.tissue),
    hpo_present: (member.hpo?.present ?? []).join(', '),
    hpo_absent: (member.hpo?.absent ?? []).join(', '),
    related_to: [...(member.related_to ?? [])],
  })),
  enabled: Object.fromEntries(
    Object.entries(pkg.datasets ?? {}).map(([name, entry]) => [
      name,
      isEnabled(entry),
    ])
  ),
});

const isUnset = (value: unknown) =>
  value === null ||
  value === undefined ||
  value === '' ||
  (typeof value === 'object' && !Object.keys(value).length);

/** The facts of a pregnancy as the package holds them: those stated, null when none is. */
export const packagePregnancyFacts = ({ gestational_age, circumstances }: PregnancyFacts): Partial<PregnancyFacts> | null =>
  gestational_age === null && circumstances === null
    ? null
    : {
        ...(gestational_age === null ? {} : { gestational_age }),
        ...(circumstances === null ? {} : { circumstances }),
      };

/** An indication of the form as the package holds it: the fields it leaves unset left out, its lists
 * of members sorted (its causal variants are numbered by their order). */
const packageIndication = (edited: IndicationForm): PackageIndication =>
  Object.fromEntries(
    Object.entries({
      ...edited,
      key: null,
      roi: edited.roi.trim(),
      affected_parents: sorted(edited.affected_parents),
      indexes: sorted(edited.indexes),
    }).filter(([, value]) => !isUnset(value))
  );

/** An indication that no longer names a sample, in its lists or with a status. */
export const withoutName = (
  indication: IndicationForm,
  sampleId: string
): IndicationForm => ({
  ...indication,
  affected_parents: indication.affected_parents.filter((id) => id !== sampleId),
  indexes: indication.indexes.filter((id) => id !== sampleId),
  members: Object.fromEntries(
    Object.entries(indication.members ?? {}).filter(([id]) => id !== sampleId)
  ),
});

/** The package's members the form removed. */
const removedMembers = (pkg: PackageDocument, form: CorrectionForm): string[] =>
  (pkg.members ?? [])
    .map((member) => member.sample_id)
    .filter((id) => !form.members.some((member) => member.sample_id === id));

/** Whom an indication names that is a member of neither the package nor the form. A package
 * without members takes them from its files, so there none is known to be wrong. */
export const strangersIn = (
  indication: IndicationForm,
  pkg: PackageDocument,
  form: CorrectionForm
): string[] => {
  if (!pkg.members) return [];
  const known = new Set(
    [...pkg.members, ...form.members].map((member) => member.sample_id)
  );
  return [
    ...new Set([
      ...indication.affected_parents,
      ...indication.indexes,
      ...Object.keys(indication.members ?? {}),
    ]),
  ].filter((id) => !known.has(id));
};

/** The form without a member, and without every choice that names it. The statuses the indications
 * state for it are not shown: they go when the correction is made (``changesBetween``), so a member
 * added back has them again. */
export const withoutMember = (
  form: CorrectionForm,
  sampleId: string
): CorrectionForm => ({
  ...form,
  members: form.members
    .filter((member) => member.sample_id !== sampleId)
    .map((member) => ({
      ...member,
      father: member.father === sampleId ? '' : member.father,
      mother: member.mother === sampleId ? '' : member.mother,
      related_to: member.related_to.filter((id) => id !== sampleId),
    })),
  indications: form.indications.map((indication) => ({
    ...withoutName(indication, sampleId),
    members: indication.members,
  })),
});

const hpoValue = (present: string[], absent: string[]) =>
  present.length || absent.length ? { present, absent } : null;

const MEMBER_TEXT_FIELDS = [
  'father',
  'mother',
  'role',
  'clinical_status',
  'carrier_status',
  'carrier_type',
  'tissue',
] as const;

/** A member the form adds: with no field set but its sex, a relative. */
export const newMember = (sampleId: string): MemberForm => ({
  sample_id: sampleId,
  sex: 'unknown',
  father: '',
  mother: '',
  role: 'relative',
  clinical_status: '',
  carrier_status: '',
  carrier_type: '',
  tissue: '',
  hpo_present: '',
  hpo_absent: '',
  related_to: [],
});

/** A member the form adds, as the package holds it: the fields set. */
const memberValue = (member: MemberForm): Record<string, unknown> => {
  const value: Record<string, unknown> = { sex: member.sex };
  for (const name of MEMBER_TEXT_FIELDS) {
    if (member[name]) value[name] = member[name];
  }
  const hpo = hpoValue(terms(member.hpo_present), terms(member.hpo_absent));
  if (hpo) value.hpo = hpo;
  if (member.related_to.length) value.related_to = sorted(member.related_to);
  return value;
};

/** What the form changes in the package, as the correction the API takes: each field changed,
 * set to its new value or removed (null). */
export const changesBetween = (
  pkg: PackageDocument,
  form: CorrectionForm
): ImportDeliveryChange[] => {
  const changes: ImportDeliveryChange[] = [];
  const field = (path: string[], before: unknown, after: unknown) => {
    if (!same(before ?? null, after ?? null)) {
      changes.push({ path, value: after ?? null });
    }
  };
  field(['project'], pkg.project, form.project.trim() || null);
  field(['analysis_type'], pkg.analysis_type, form.analysis_type || null);
  field(['pregnancy_id'], pkg.pregnancy_id, form.pregnancy_id.trim() || null);
  field(
    ['pregnancy_facts'],
    packagePregnancyFacts(toForm(pkg).pregnancy_facts),
    packagePregnancyFacts(form.pregnancy_facts)
  );
  field(['family', 'purpose'], pkg.family?.purpose, form.purpose || null);
  const before = toForm(pkg).indications.map(packageIndication);
  const removed = removedMembers(pkg, form);
  const edited = form.indications.map((indication) =>
    packageIndication(removed.reduce(withoutName, indication))
  );
  // A list the form changes holds no indication left with nothing.
  const after = same(before, edited)
    ? before
    : edited.filter((indication) => !isUnset(indication));
  if (!same(before, after)) {
    changes.push({
      path: ['family', 'indications'],
      value: after.length ? after : null,
    });
  }
  const editedMembers = new Map(
    form.members.map((member) => [member.sample_id, member])
  );
  for (const member of pkg.members ?? []) {
    const edited = editedMembers.get(member.sample_id);
    if (!edited) {
      changes.push({ path: ['members', member.sample_id], value: null });
      continue;
    }
    const path = (name: string) => ['members', member.sample_id, name];
    field(path('sex'), member.sex, edited.sex);
    for (const name of MEMBER_TEXT_FIELDS) {
      field(path(name), member[name], edited[name] || null);
    }
    field(
      path('hpo'),
      hpoValue(member.hpo?.present ?? [], member.hpo?.absent ?? []),
      hpoValue(terms(edited.hpo_present), terms(edited.hpo_absent))
    );
    const relatedBefore = sorted(member.related_to ?? []);
    const relatedAfter = sorted(edited.related_to);
    if (!same(relatedBefore, relatedAfter)) {
      changes.push({
        path: path('related_to'),
        value: relatedAfter.length ? relatedAfter : null,
      });
    }
  }
  const delivered = new Set(
    (pkg.members ?? []).map((member) => member.sample_id)
  );
  for (const member of form.members) {
    if (!delivered.has(member.sample_id)) {
      changes.push({
        path: ['members', member.sample_id],
        value: memberValue(member),
      });
    }
  }
  for (const [name, entry] of Object.entries(pkg.datasets ?? {})) {
    if (form.enabled[name] === isEnabled(entry)) continue;
    const next: Record<string, unknown> = { ...entry };
    if (form.enabled[name]) delete next.enabled;
    else next.enabled = false;
    changes.push({ path: ['datasets', name], value: next });
  }
  return changes;
};

export const showValue = (value: unknown) =>
  value === null || value === undefined
    ? 'not set'
    : typeof value === 'string'
      ? value
      : JSON.stringify(value);

// The order the format lists a package's fields and a member's in (docs/coga-package.md): the
// package is shown and saved in it, whatever order it was kept in.
const PACKAGE_FIELD_ORDER = [
  'schema',
  'status',
  'written_at',
  'pipeline',
  'project',
  'assembly',
  'analysis_type',
  'pregnancy_id',
  'pregnancy_facts',
  'family',
  'members',
  'couples',
  'datasets',
  'pipeline_used_pedigree',
  'files',
  'qc',
  'request_id',
  'reference',
  'notes',
  'extra',
];

const MEMBER_FIELD_ORDER = [
  'sample_id',
  'sex',
  'father',
  'mother',
  'role',
  'clinical_status',
  'carrier_status',
  'carrier_type',
  'assay',
  'assay_panel',
  'tissue',
  'hpo',
  'related_to',
  'same_individual_as',
];

const inOrder = (
  value: Record<string, unknown>,
  order: string[]
): Record<string, unknown> =>
  Object.fromEntries(
    Object.entries(value).sort(([left], [right]) => {
      const rank = (key: string) =>
        order.includes(key) ? order.indexOf(key) : order.length;
      return rank(left) - rank(right) || left.localeCompare(right);
    })
  );

/** The package as coga-package.json: its fields in the format's order, two spaces deep. */
export const packageJson = (pkg: PackageDocument): string => {
  const ordered = inOrder(pkg as Record<string, unknown>, PACKAGE_FIELD_ORDER);
  if (Array.isArray(ordered.members)) {
    ordered.members = ordered.members.map((member) =>
      member && typeof member === 'object'
        ? inOrder(member as Record<string, unknown>, MEMBER_FIELD_ORDER)
        : member
    );
  }
  return JSON.stringify(ordered, null, 2);
};

/** Saves the package as coga-package.json. */
export const downloadPackage = (pkg: PackageDocument) => {
  saveBlob(
    new Blob([`${packageJson(pkg)}\n`], { type: 'application/json' }),
    'coga-package.json'
  );
};

/** The edited JSON as a package, or why it is not one. */
export const parsePackage = (
  value: string
): { package: Record<string, unknown> } | { error: string } => {
  try {
    const parsed: unknown = JSON.parse(value);
    if (
      typeof parsed !== 'object' ||
      parsed === null ||
      Array.isArray(parsed)
    ) {
      return { error: 'The package is one JSON object.' };
    }
    return { package: parsed as Record<string, unknown> };
  } catch (error) {
    return {
      error: `This is no JSON: ${error instanceof Error ? error.message : 'it cannot be read'}.`,
    };
  }
};
