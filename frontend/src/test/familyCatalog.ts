import type {
  FamilyCatalogFiltersOut,
  FamilyCatalogPageOut,
  FamilyCatalogRowOut,
  ProjectCatalogOut,
} from '../lib/apiSchema.generated';
import { analysisTypeOf } from '../lib/familyAnalyses';

/** A family's catalogue row (`GET /families`), with synthetic defaults for what a test leaves out. */
export function catalogFamily(
  familyId: string,
  sampleIds: string[],
  projectIds: string[],
  extra: Partial<FamilyCatalogRowOut> = {},
): FamilyCatalogRowOut {
  return {
    family_id: familyId,
    created_at: '2026-01-01T00:00:00Z',
    purpose: 'patient',
    status: null,
    assigned_to: null,
    reviewed_by: null,
    sample_ids: sampleIds,
    project_ids: projectIds,
    analyses: [{ analysis: 'short_read_wgs', request_id: null, signed_version: null, signed_at: null }],
    import_incomplete: false,
    ...extra,
  };
}

/** A project as `GET /projects` serves it, with synthetic defaults for what a test leaves out. */
export function catalogProject(
  id: string,
  name: string,
  extra: Partial<ProjectCatalogOut> = {},
): ProjectCatalogOut {
  return {
    id: id,
    name,
    description: null,
    species_id: 'species-1',
    assembly_id: 'assembly-1',
    user_ids: [],
    reader_user_ids: [],
    read_only: false,
    metadata: {},
    species_name: 'Human',
    assembly_name: 'GRCh38',
    assembly_version: 'p14',
    assembly_validated: true,
    family_count: 0,
    sample_count: 0,
    ...extra,
  };
}

/**
 * The answer `GET /families?…` gives over `families`, as the server finds them: the page asked
 * for of those in the project asked for (or in none), whose family ID, sample ID, request number
 * or project name (`projectNames`) holds the search, that pass the filters asked for (`me` is the user
 * `me`), in the order asked for (family ID by default), family ID breaking ties. Null for any
 * other URL.
 */
export function answerFamilyCatalog(
  url: string,
  families: readonly FamilyCatalogRowOut[],
  projectNames: Readonly<Record<string, string>> = {},
  me: string | null = null,
): FamilyCatalogPageOut | null {
  if (!url.startsWith('/families?')) return null;
  const params = new URLSearchParams(url.slice('/families?'.length));
  const term = (params.get('search') ?? '').toLowerCase();
  const projectId = params.get('project_id');
  const unassigned = params.get('unassigned') === 'true';
  const purpose = params.get('purpose');
  const status = params.get('status');
  const assignedTo = params.get('assigned_to');
  const reviewedBy = params.get('reviewed_by');
  const analysisType = params.get('analysis_type');
  const signout = params.get('signout');
  const importIncomplete = params.get('import_incomplete') === 'true';
  const assigned = (family: FamilyCatalogRowOut) =>
    assignedTo === 'nobody'
      ? !family.assigned_to
      : family.assigned_to?.id === (assignedTo === 'me' ? me : assignedTo);
  const page = Number(params.get('page'));
  const pageSize = Number(params.get('page_size'));
  const holds = (value: string) => value.toLowerCase().includes(term);
  const sort = params.get('sort') ?? 'family_id';
  const direction = params.get('descending') === 'true' ? -1 : 1;
  const sortKey = (family: FamilyCatalogRowOut): string | number =>
    sort === 'created_at'
      ? family.created_at
      : sort === 'samples'
        ? family.sample_ids.length
        : family.family_id.toLowerCase();
  const compare = (left: string | number, right: string | number) => (left < right ? -1 : left > right ? 1 : 0);
  const matched = families
    .filter(
      (family) =>
        (!projectId || family.project_ids.includes(projectId)) &&
        (!unassigned || family.project_ids.length === 0) &&
        (!purpose || family.purpose === purpose) &&
        (!status || family.status?.key === status) &&
        (!assignedTo || assigned(family)) &&
        (!reviewedBy || family.reviewed_by?.id === reviewedBy) &&
        family.analyses.some(
          ({ analysis, signed_version }) =>
            (!analysisType || analysisTypeOf(analysis) === analysisType) &&
            (!signout || (signed_version !== null) === (signout === 'signed')),
        ) &&
        (!importIncomplete || family.import_incomplete) &&
        (!term ||
          holds(family.family_id) ||
          family.sample_ids.some(holds) ||
          family.analyses.some(({ request_id }) => holds(request_id ?? '')) ||
          family.project_ids.some((id) => holds(projectNames[id] ?? ''))),
    )
    .sort(
      (left, right) =>
        direction *
        (compare(sortKey(left), sortKey(right)) || compare(left.family_id, right.family_id)),
    );
  return {
    total: matched.length,
    sample_total: new Set(matched.flatMap((family) => family.sample_ids)).size,
    page,
    page_size: pageSize,
    items: matched.slice((page - 1) * pageSize, page * pageSize),
  };
}

/**
 * The answer `GET /family-catalog/filters` gives over `families`: each purpose, status, assignee
 * and reviewer of one of them and each analysis type, once. Null for any other URL.
 */
export function answerFamilyCatalogFilters(
  url: string,
  families: readonly FamilyCatalogRowOut[],
): FamilyCatalogFiltersOut | null {
  if (url !== '/family-catalog/filters') return null;
  const unique = <T>(values: (T | null | undefined)[], key: (value: T) => string): T[] => [
    ...new Map(values.filter((value): value is T => value != null).map((value) => [key(value), value])).values(),
  ];
  return {
    purposes: unique(families.map((family) => family.purpose), (purpose) => purpose),
    statuses: unique(families.map((family) => family.status), (status) => status.key),
    assigned_to: unique(families.map((family) => family.assigned_to), (user) => user.id),
    reviewed_by: unique(families.map((family) => family.reviewed_by), (user) => user.id),
    analysis_types: unique(
      families.flatMap((family) => family.analyses.map(({ analysis }) => analysis && analysisTypeOf(analysis))),
      (type) => type,
    ),
  };
}
