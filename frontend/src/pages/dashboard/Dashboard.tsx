import React from 'react';
import { Link, useSearchParams } from 'react-router';
import { hasSuperuserRights, isAdmin } from '../../lib/auth';
import { useFamilyCatalogView } from '../../lib/familyCatalogView';
import ProjectCatalogWorkspace from '../../components/ProjectCatalogWorkspace';

const Dashboard: React.FC = () => {
  const userIsAdmin = isAdmin();
  // A superuser has the admin dashboard too, with its own workspaces there.
  const userHasAdminDashboard = hasSuperuserRights();
  const catalogView = useFamilyCatalogView();
  // A family's breadcrumb leads back here with its project (`?project_id=`) shown open.
  const [searchParams] = useSearchParams();
  const openProjectId = searchParams.get('project_id') || undefined;

  return (
    <div className="page-shell space-y-8 dashboard-page">
      <section className="surface-card page-top-card dashboard-top-card">
        <div className="dashboard-catalog-header">
          <div className="dashboard-catalog-intro">
            <p className="page-kicker">Workspace</p>
            <h1 className="catalog-card-title">Project catalog</h1>
            <p className="catalog-card-copy">
              Review projects, linked families, and available samples from one dashboard workspace.
            </p>
          </div>
          <label className="field-label family-catalog-search dashboard-catalog-search">
            Search projects, families, samples, or requests
            <input
              type="text"
              placeholder="Search projects, families, samples, or requests..."
              value={catalogView.searchText}
              onChange={(event) => catalogView.setSearchText(event.target.value)}
            />
          </label>
        </div>
        <div className="compact-toolbar dashboard-toolbar dashboard-top-card-actions">
          <Link to="/sign-out-queue" className="button-secondary hover:no-underline">
            Sign-out queue
          </Link>
          <Link to="/genes" className="button-secondary hover:no-underline">
            Gene explorer
          </Link>
          <Link to="/variant-explorer" className="button-secondary hover:no-underline">
            Variant explorer
          </Link>
          <Link to="/cnv-explorer" className="button-secondary hover:no-underline">
            Clinical CNV explorer
          </Link>
          <Link to="/panels" className="button-secondary hover:no-underline">
            Panel catalog
          </Link>
          <Link to="/family-builder" className="button-secondary hover:no-underline">
            Family builder
          </Link>
          <Link to="/docs" className="button-grey hover:no-underline">
            User guide
          </Link>
        </div>
        <div className="dashboard-top-card-catalog">
          <ProjectCatalogWorkspace embedded openProjectId={openProjectId} view={catalogView} />
        </div>
      </section>

      {userHasAdminDashboard && (
        <section className="surface-card-flat catalog-card dashboard-admin-card">
          <div className="catalog-card-header">
            <div>
              <p className="page-kicker">Administration</p>
              <h2 className="catalog-card-title">Operational controls and setup</h2>
            </div>
            <span className="badge-chip badge-chip--signature">{userIsAdmin ? 'Admin' : 'Superuser'}</span>
          </div>
          <div className="compact-toolbar dashboard-toolbar">
            {/* The task an admin comes here for most: first, and the one primary button. */}
            <Link to="/package-import" className="form-button hover:no-underline">
              Package import
            </Link>
            <Link to="/admin" className="button-secondary hover:no-underline">
              Open admin dashboard
            </Link>
            {userIsAdmin && (
              <Link to="/admin/data/families" className="button-secondary hover:no-underline">
                Family & sample data
              </Link>
            )}
            {userIsAdmin && (
              <Link to="/admin/monitoring/audit-logs" className="button-secondary hover:no-underline">
                Audit logs
              </Link>
            )}
          </div>
        </section>
      )}
    </div>
  );
};

export default Dashboard;
