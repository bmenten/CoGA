import React from 'react';
import { Link, useLocation } from 'react-router';
import QueryFailure from '../../components/QueryFailure';
import { ANALYSIS_PARAM } from '../../lib/familyAnalyses';
import { raw, routePath } from '../../lib/routePath';
import type { FamilyDataPresence } from './familyDataPresence';

/** The family's analysis pages, each a key the page it is on passes as `current`. */
export type FamilyModuleKey =
  | 'carrier-couple'
  | 'small-variants'
  | 'structural-variants'
  | 'repeat-expansions'
  | 'paraphase'
  | 'mitochondrial-dna'
  | 'nipt'
  | 'cnipt'
  | 'gene-coverage'
  | 'variant-summary';

/**
 * The family's analyses as one row of equal, tab-like links, on the workspace and on every
 * analysis page, so an analyst moves from one to another without going back to the workspace.
 *
 * A link appears once its data is known to exist (a failed check shows it); the page it
 * is on is always shown, marked as current. The variant summary comes last, at the row's right
 * end: it summarises the analyses' variant data, one section per kind, so it belongs
 * with the analyses, not with the family-level Sample QC and report.
 */
const FamilyModuleNav: React.FC<{
  familyId: string;
  projectId?: string | null;
  presence: FamilyDataPresence;
  isMonogenicNipt: boolean;
  /** A conventional NIPT family (`analysis_type: conventional_nipt`): its cNIPT result page. */
  isConventionalNipt?: boolean;
  /** A carrier screening (`expanded_carrier_screening`): its couple over every data type comes first. */
  isCarrierScreening?: boolean;
  /** The page this is: its link is marked; a page outside the row (the report) marks none. */
  current?: string;
  /** A page's views of the genome (Genome, Circos), after the analyses of the family's own
   *  calls and coverage (Gene coverage last), before the NIPT and the variant summary. */
  views?: React.ReactNode;
}> = ({
  familyId,
  projectId,
  presence,
  isMonogenicNipt,
  isConventionalNipt = false,
  isCarrierScreening = false,
  current,
  views,
}) => {
  // The analysis the page reads, of a family with several (the URL's `analysis`): kept on the
  // links to the pages that read one, so moving between them stays in that analysis. A page for
  // which it names none of its analyses reads its own default.
  const { search } = useLocation();
  const analysis = new URLSearchParams(search).get(ANALYSIS_PARAM);
  const linkSearch = (module: { withProject: boolean; withAnalysis: boolean }) => {
    const params = new URLSearchParams();
    if (module.withProject && projectId) params.set('project_id', projectId);
    if (module.withAnalysis && analysis) params.set(ANALYSIS_PARAM, analysis);
    const query = params.toString();
    return query ? `?${query}` : '';
  };
  const modules: {
    key: FamilyModuleKey;
    label: string;
    available: boolean;
    withProject: boolean;
    withAnalysis: boolean;
  }[] = [
    {
      key: 'carrier-couple',
      label: 'Carrier couple',
      available: isCarrierScreening,
      withProject: true,
      withAnalysis: false,
    },
    {
      key: 'small-variants',
      label: 'Small variants',
      // A monogenic NIPT family reads its plasma and father calls on the NIPT page, never on
      // the small-variant page (the owner's decision of 2026-11-30); a PGT has no small
      // variants to review (`hasSmallVariants`), only the genotypes of its haplotypes.
      available: presence.hasSmallVariants && !isMonogenicNipt,
      withProject: true,
      withAnalysis: true,
    },
    {
      key: 'structural-variants',
      label: 'Structural variants',
      available: presence.hasStructuralVariants,
      withProject: true,
      withAnalysis: true,
    },
    {
      key: 'repeat-expansions',
      label: 'Repeat expansions',
      available: presence.hasRepeatExpansions,
      withProject: false,
      withAnalysis: false,
    },
    {
      key: 'paraphase',
      label: 'Paraphase',
      available: presence.hasParaphase,
      withProject: false,
      withAnalysis: false,
    },
    {
      key: 'mitochondrial-dna',
      label: 'mtDNA analysis',
      available: presence.hasMitoDna,
      withProject: true,
      withAnalysis: false,
    },
    {
      key: 'gene-coverage',
      label: 'Gene coverage',
      available: presence.hasGeneCoverage,
      withProject: true,
      withAnalysis: true,
    },
    {
      key: 'nipt',
      label: 'Monogenic NIPT',
      available: isMonogenicNipt,
      withProject: false,
      withAnalysis: true,
    },
    {
      key: 'cnipt',
      label: 'cNIPT',
      available: isConventionalNipt,
      withProject: true,
      withAnalysis: true,
    },
    {
      key: 'variant-summary',
      label: 'Variant summary',
      available: presence.hasVariantSummary,
      withProject: true,
      withAnalysis: true,
    },
  ];
  const shown = modules.filter(
    (module) => module.available || module.key === current
  );
  const viewsBefore = shown.findIndex(
    (module) => module.key === 'nipt' || module.key === 'cnipt' || module.key === 'variant-summary'
  );
  const viewsGroup = views ? (
    <span
      className="family-case-header-views"
      role="group"
      aria-label="Genome views"
    >
      {views}
    </span>
  ) : null;
  return (
    <div className="family-module-nav-block">
      {shown.length || viewsGroup ? (
        <nav className="family-module-nav" aria-label="Variant analyses">
          {shown.map((module, index) => (
            <React.Fragment key={module.key}>
              {index === viewsBefore ? viewsGroup : null}
              <Link
                to={routePath`/families/${familyId}/${module.key}${raw(linkSearch(module))}`}
                className={`family-module-link hover:no-underline${
                  module.key === 'variant-summary'
                    ? ' family-module-link--end'
                    : ''
                }`}
                aria-current={module.key === current ? 'page' : undefined}
              >
                {module.label}
              </Link>
            </React.Fragment>
          ))}
          {viewsBefore === -1 ? viewsGroup : null}
        </nav>
      ) : null}
      {presence.failedChecks.length ? (
        <QueryFailure
          what={`whether this family has ${presence.failedChecks.join(', ')}`}
          onRetry={presence.retryFailedChecks}
          consequence="Their links are shown, so you can open them."
        />
      ) : null}
    </div>
  );
};

export default FamilyModuleNav;
