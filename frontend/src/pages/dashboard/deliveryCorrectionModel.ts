import type { ImportDeliveryChange } from '../../lib/apiSchema.generated';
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
// form edits each one's region, model, affected parents and indexes; its label and its members'
// statuses are kept.
interface PackageIndication {
  label?: string | null;
  roi?: string | null;
  inheritance_model?: string | null;
  affected_parents?: string[];
  indexes?: string[];
  members?: Record<string, Record<string, string>>;
}

export interface PackageDocument {
  project?: string | null;
  analysis_type?: string | null;
  // The pregnancy a monogenic or a conventional NIPT is of (backend coga_package.pregnancy_id).
  pregnancy_id?: string | null;
  family?: { family_id?: string; indications?: PackageIndication[] };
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

interface IndicationForm {
  roi: string;
  inheritance_model: string;
  affected_parents: string[];
  indexes: string[];
}

export type MemberTextField = Exclude<keyof MemberForm, 'related_to'>;

export interface CorrectionForm {
  project: string;
  analysis_type: string;
  pregnancy_id: string;
  // Never empty: a package that names no indication is offered its first.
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

const toIndicationForm = (indication: PackageIndication): IndicationForm => ({
  roi: text(indication.roi),
  inheritance_model: text(indication.inheritance_model),
  affected_parents: [...(indication.affected_parents ?? [])],
  indexes: [...(indication.indexes ?? [])],
});

/** The form a package is corrected in, filled from the package as the import would read it. */
export const toForm = (pkg: PackageDocument): CorrectionForm => ({
  project: text(pkg.project),
  analysis_type: text(pkg.analysis_type),
  pregnancy_id: text(pkg.pregnancy_id),
  indications: (pkg.family?.indications?.length
    ? pkg.family.indications
    : [{}]
  ).map(toIndicationForm),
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

/** An indication as the format reads it: the fields it leaves unset left out, its lists sorted. */
const setFields = (indication: PackageIndication): PackageIndication =>
  Object.fromEntries(
    Object.entries(indication)
      .filter(([, value]) => !isUnset(value))
      .map(([key, value]) => [key, Array.isArray(value) ? sorted(value) : value])
  );

/** Indications as the format reads them, one that holds nothing left out. */
const statedIndications = (
  indications: PackageIndication[]
): PackageIndication[] =>
  indications.map(setFields).filter((indication) => !isUnset(indication));

/** The package's indications as the form gives them, each with its label and with its members'
 * statuses, but those of a member the form removes. */
const indicationsAfter = (
  pkg: PackageDocument,
  form: CorrectionForm
): PackageIndication[] => {
  const kept = new Set(form.members.map((member) => member.sample_id));
  const removed = new Set(
    (pkg.members ?? [])
      .map((member) => member.sample_id)
      .filter((sampleId) => !kept.has(sampleId))
  );
  return statedIndications(
    form.indications.map((edited, index) => {
      const indication = pkg.family?.indications?.[index];
      return {
        ...indication,
        ...edited,
        roi: edited.roi.trim(),
        members: Object.fromEntries(
          Object.entries(indication?.members ?? {}).filter(
            ([sampleId]) => !removed.has(sampleId)
          )
        ),
      };
    })
  );
};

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
  const after = indicationsAfter(pkg, form);
  if (!same(statedIndications(pkg.family?.indications ?? []), after)) {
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
