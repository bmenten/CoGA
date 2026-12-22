import React from 'react';
import { Link } from 'react-router';
import FamilyPageBanners, { type FamilyAssemblyScope } from '../../components/FamilyPageBanners';
import type { FamilyIndicationOut, FamilyPackageSourceChangeOut } from '../../lib/apiSchema.generated';
import Pedigree from '../../components/visualizations/Pedigree';
import type { FamilyPurpose } from '../../lib/familyPurpose';
import { parsePedigree } from '../../lib/pedigree';
import { READ_ONLY_HINT } from '../../lib/familyAccess';
import { raw, routePath } from '../../lib/routePath';

/**
 * The top card every family-scoped page opens with.
 *
 * Every family page draws its header from here: it is one thing seen from different pages.
 *
 * The title is the way back to the workspace — a page does not also need a button to the
 * same destination — except on the workspace itself, where `isWorkspace` leaves it as
 * plain text rather than a link to the page you are already on.
 */
/**
 * Only what the header needs. Each page fetches its own family shape — the members carry
 * page-specific extras — so this stays deliberately loose rather than forcing every
 * caller onto one record type.
 */
export interface FamilyPageHeaderFamily {
  family_id?: string;
  pedigree?: string | null;
  members?: readonly unknown[];
  relationships?: readonly unknown[];
  metadata?: Record<string, unknown> | null | unknown;
  /** What the family is in CoGA for (FamilyPageBanners). */
  purpose?: FamilyPurpose;
  /** What the family is analysed for: the pedigree marks carriers by its first's model. */
  indications?: readonly Pick<FamilyIndicationOut, 'inheritance_model'>[];
  /** The caller is a reader in the family's projects. */
  read_only?: boolean;
  /** Its package folder changed, or went, after its import (FamilyPageBanners). */
  package_source_changes?: FamilyPackageSourceChangeOut[];
}

const FamilyPageHeader: React.FC<{
  /** Small caps label above the title — what this page is. */
  kicker: string;
  familyId?: string;
  family?: FamilyPageHeaderFamily | null;
  /** The workspace itself: the title stays plain rather than linking to this page. */
  isWorkspace?: boolean;
  projectId?: string | null;
  /** Extra classes on the section, for pages that style their own top card. */
  className?: string;
  /** Actions on the right of the header row. */
  actions?: React.ReactNode;
  /** Page-specific summary content under the title. */
  children?: React.ReactNode;
  /** Rendered inside the card, below the grid (filter bars and the like). */
  footer?: React.ReactNode;
  /** Samples whose phenotype ring the pedigree should draw (workspace only). */
  phenotypeSampleIds?: string[];
  /** The family's reference assembly and whether it is inside the validated scope. */
  assemblyScope?: FamilyAssemblyScope;
}> = ({
  kicker,
  familyId,
  family,
  isWorkspace = false,
  projectId,
  className,
  actions,
  children,
  footer,
  phenotypeSampleIds,
  assemblyScope,
}) => {
  const label = familyId || family?.family_id || '';
  const pedRows = parsePedigree(family?.pedigree);
  const hasPedigree = pedRows.length > 0;
  const workspaceHref = routePath`/families/${label}${raw(projectId ? `?project_id=${encodeURIComponent(projectId)}` : '')}`;
  const title = `Family ${label}`;

  return (
    <section className={`surface-card page-top-card${className ? ` ${className}` : ''}`}>
      <div className={`page-top-card-grid${hasPedigree ? ' page-top-card-grid--with-visual' : ''}`}>
        <div className="page-top-card-copy">
          <div className="page-header">
            <div className="space-y-1">
              <p className="page-kicker">{kicker}</p>
              <h1 className="catalog-card-title">
                {isWorkspace || !label ? (
                  title
                ) : (
                  <Link to={workspaceHref} className="page-title-link">
                    {title}
                  </Link>
                )}
              </h1>
              {/* On every family page, so a viewer or a reader knows why nothing can be changed. */}
              {family?.read_only ? (
                <span className="badge-chip" title={READ_ONLY_HINT}>
                  Read-only access
                </span>
              ) : null}
            </div>
            {actions ? <div className="inline-actions">{actions}</div> : null}
          </div>
          {/* A sibling of the header row, not a child of it: above 768px `.page-header`
              is a flex row, so anything nested inside it shrinks to its own content and
              a `repeat(auto-fit, …)` stat grid collapses to a single column. */}
          {children ? <div className="page-top-card-body">{children}</div> : null}
          {/* An assembly off the validated scope, and an import that partly failed or has
              not finished: on every family page, so the data is never read as complete. */}
          <FamilyPageBanners
            metadata={family?.metadata}
            purpose={family?.purpose}
            packageSourceChanges={family?.package_source_changes}
            assemblyScope={assemblyScope}
          />
        </div>
        {hasPedigree && (
          <div className="page-top-card-visual">
            <div className="page-top-card-pedigree">
              <p className="analysis-section-title">Pedigree</p>
              <Pedigree
                rows={pedRows}
                members={family?.members as never}
                relationships={family?.relationships as never}
                phenotypeSampleIds={phenotypeSampleIds}
                inheritanceModel={family?.indications?.[0]?.inheritance_model}
              />
            </div>
          </div>
        )}
      </div>
      {footer}
    </section>
  );
};

export default FamilyPageHeader;
