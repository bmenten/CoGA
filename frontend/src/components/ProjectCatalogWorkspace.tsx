import React, { useCallback, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router';
import {
  FAMILY_SEARCH_DEBOUNCE_MS,
  type FamilyCatalogFilters,
  type FamilyCatalogScope,
  familyCatalogQuery,
  useDebouncedValue,
  useFamilyCatalogPage,
} from '../lib/familyCatalog';
import { getErrorMessage } from '../lib/errorMessage';
import { assemblyDisplayName, useProjectCatalog } from '../lib/reference';
import FamilyCatalogFilterControls from './FamilyCatalogFilterControls';
import FamilyCatalogTable from './FamilyCatalogTable';
import PageState from './PageState';
import { routePath } from '../lib/routePath';

interface ProjectCatalogWorkspaceProps {
  embedded?: boolean;
  searchTerm?: string;
  onSearchTermChange?: (value: string) => void;
  /**
   * When provided, family names become selection buttons (calling this callback)
   * instead of navigation links. Used by the admin Families page to drive an
   * in-page family workspace while keeping the dashboard grouping/UX.
   */
  onSelectFamily?: (familyId: string) => void;
  /** Highlights the currently selected family when in selection mode. */
  selectedFamilyId?: string | null;
  /**
   * A project shown open, its families in view, when the catalog first shows: the one a
   * family workspace's breadcrumb leads back to.
   */
  openProjectId?: string;
}

type RenderFamilyName = (familyId: string) => React.ReactNode;

// Every list here shows the families last added first.
const NEWEST_FIRST: FamilyCatalogScope = { sort: 'created_at', descending: true };

/** An open project's families, a page at a time, read when the project is opened. */
const ProjectFamilies: React.FC<{ projectId: string; renderFamilyName: RenderFamilyName }> = ({
  projectId,
  renderFamilyName,
}) => {
  const catalog = useFamilyCatalogPage({ projectId, ...NEWEST_FIRST });
  return <FamilyCatalogTable catalog={catalog} renderFamilyName={renderFamilyName} emptyMessage="No families" />;
};

const ProjectCatalogWorkspace: React.FC<ProjectCatalogWorkspaceProps> = ({
  embedded = false,
  searchTerm,
  onSearchTermChange,
  onSelectFamily,
  selectedFamilyId,
  openProjectId,
}) => {
  const { data: projects = [], isLoading: projectsLoading, error: projectsError } = useProjectCatalog();

  const [localSearch, setLocalSearch] = useState('');
  const search = searchTerm ?? localSearch;
  const setSearch = onSearchTermChange ?? setLocalSearch;
  // The search runs on the server, once the user stops typing.
  const serverSearch = useDebouncedValue(search.trim(), FAMILY_SEARCH_DEBOUNCE_MS);
  const [filters, setFilters] = useState<FamilyCatalogFilters>({});
  const narrowed = serverSearch.length > 0 || Object.values(filters).some(Boolean);

  // Searching or filtering, the families that match, every project's together; else the
  // projects, each reading its families when opened, and the families linked to none.
  const matches = useFamilyCatalogPage({ search: serverSearch, ...filters, ...NEWEST_FIRST }, narrowed);
  const unassigned = useFamilyCatalogPage({ unassigned: true, ...NEWEST_FIRST }, !narrowed);
  // The totals of the whole catalogue, from a page of one.
  const { data: overall } = useQuery({ ...familyCatalogQuery({}, 1, 1), enabled: !narrowed });
  const totals = narrowed ? matches.data : overall;

  const [expanded, setExpanded] = useState<Record<string, boolean>>(() =>
    openProjectId ? { [openProjectId]: true } : {},
  );
  // Brought into view once, when its families first show; not again as the user works.
  const openProjectShown = useRef(false);
  const showOpenProject = useCallback((row: HTMLTableRowElement | null) => {
    if (row && !openProjectShown.current) {
      openProjectShown.current = true;
      row.scrollIntoView?.({ block: 'nearest' });
    }
  }, []);
  const projectNames = useMemo(
    () => new Map(projects.map((project) => [project.id, project.name])),
    [projects],
  );

  const toggleProject = (id: string) => {
    setExpanded((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const renderFamilyName: RenderFamilyName = (familyId) => {
    if (onSelectFamily) {
      const active = familyId === selectedFamilyId;
      return (
        <button
          type="button"
          className={`table-link family-select-link${active ? ' family-select-link--active' : ''}`}
          onClick={() => onSelectFamily(familyId)}
          aria-pressed={active}
        >
          {familyId}
        </button>
      );
    }
    return (
      <Link to={routePath`/families/${familyId}`} className="table-link">
        {familyId}
      </Link>
    );
  };

  if (projectsLoading) {
    if (embedded) {
      return (
        <div className="dashboard-catalog-inline-state">
          <p className="page-kicker">Catalog</p>
          <h2 className="section-title">Loading projects and families</h2>
          <p className="section-copy">
            Preparing the project overview and family catalog for the dashboard.
          </p>
        </div>
      );
    }

    return (
      <PageState
        loading
        kicker="Collections"
        title="Loading projects and families"
        message="Preparing the family catalog and project structure."
      />
    );
  }

  if (projectsError) {
    const detail = getErrorMessage(projectsError, 'The family catalog could not be loaded.');
    if (embedded) {
      return (
        <div className="dashboard-catalog-inline-state">
          <p className="page-kicker">Catalog</p>
          <h2 className="section-title">Could not load project catalog</h2>
          <p className="section-copy">{detail}</p>
        </div>
      );
    }

    return <PageState kicker="Collections" title="Could not load families" message={detail} />;
  }

  const filtersAndTotals = (
    <>
      <FamilyCatalogFilterControls filters={filters} onChange={setFilters} />
      <div className="family-catalog-summary">
        <span className="badge-chip">Projects {projects.length}</span>
        <span className="badge-chip">Families {totals?.total ?? '—'}</span>
        <span className="badge-chip">Samples {totals?.sample_total ?? '—'}</span>
      </div>
    </>
  );

  return (
    <>
      {embedded ? (
        <section className="family-catalog-toolbar family-catalog-toolbar--embedded">{filtersAndTotals}</section>
      ) : (
        <section className="surface-card-flat family-catalog-toolbar">
          <label className="field-label family-catalog-search">
            Search projects, families, or samples
            <input
              type="text"
              placeholder="Search projects, families, or samples..."
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
          </label>
          {filtersAndTotals}
        </section>
      )}

      {narrowed ? (
        <section className="data-table-shell" aria-label="Matching families">
          <FamilyCatalogTable
            catalog={matches}
            renderFamilyName={renderFamilyName}
            projectNames={projectNames}
            emptyMessage="No families match the current search and filters."
          />
        </section>
      ) : (
        <div className="data-table-shell overflow-x-auto">
          <table className="analysis-table family-catalog-table">
            <thead>
              <tr>
                <th>Project catalog</th>
                <th>Reference</th>
              </tr>
            </thead>
            <tbody>
              {projects.length === 0 && (
                <tr>
                  <td colSpan={2}>
                    <p className="table-empty">No projects yet.</p>
                  </td>
                </tr>
              )}
              {projects.map((project) => {
                const projectExpanded = Boolean(expanded[project.id]);
                return (
                  <React.Fragment key={project.id}>
                    <tr>
                      <td className="family-catalog-project-cell">
                        <button
                          onClick={() => toggleProject(project.id)}
                          className="project-toggle project-toggle--compact"
                          aria-expanded={projectExpanded ? 'true' : 'false'}
                        >
                          <span>
                            <span className="project-toggle-title">{project.name}</span>
                            <span className="project-toggle-meta">
                              {project.family_count} {project.family_count === 1 ? 'family' : 'families'},{' '}
                              {project.sample_count} {project.sample_count === 1 ? 'sample' : 'samples'}
                            </span>
                          </span>
                        </button>
                      </td>
                      <td className="family-catalog-reference-cell">
                        {`${project.species_name} • ${assemblyDisplayName(project.assembly_name)}`}
                      </td>
                    </tr>
                    {projectExpanded && (
                      <tr
                        className="family-catalog-detail-row"
                        ref={project.id === openProjectId ? showOpenProject : undefined}
                      >
                        <td colSpan={2}>
                          <ProjectFamilies projectId={project.id} renderFamilyName={renderFamilyName} />
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {!narrowed && (unassigned.data?.total ?? 0) > 0 && (
        <section data-testid="unassigned-families" className="surface-card-flat space-y-4">
          <div>
            <h2 className="section-title">Unassigned families</h2>
            <p className="section-copy">
              Families that exist in the catalog but are not linked to a project yet.
            </p>
          </div>
          <div className="data-table-shell">
            <FamilyCatalogTable
              catalog={unassigned}
              renderFamilyName={renderFamilyName}
              emptyMessage="No unassigned families."
            />
          </div>
        </section>
      )}
    </>
  );
};

export default ProjectCatalogWorkspace;
