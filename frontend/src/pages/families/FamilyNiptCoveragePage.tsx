import React, { useMemo, useState } from 'react';
import { Link, useLocation, useParams } from 'react-router';
import { ANALYSIS_PARAM, pregnancyAnalysisOf } from '../../lib/familyAnalyses';
import { useQuery } from '@tanstack/react-query';
import api from '../../lib/api';
import { usePanels } from '../../lib/panels';
import { apiPath } from '../../lib/apiPath';
import type { ApiNiptCoverageRegion, ApiNiptCoverageSummary } from '../../lib/apiTypes';
import type { NiptGeneTargetsOut, NiptTargetCoverageGeneOut } from '../../lib/apiSchema.generated';
import { useFamilyReference } from '../../lib/reference';
import FamilyLoadFailure from '../../components/FamilyLoadFailure';
import FamilyPageBanners from '../../components/FamilyPageBanners';
import PageState from '../../components/PageState';
import GeneNameNotes from '../../components/GeneNameNotes';
import QueryFailure from '../../components/QueryFailure';
import {
  depth,
  isMonogenicNipt,
  lowCoverageChipClass,
  lowCoverageDetail,
  niptGeneTerms,
  targetExon,
} from './niptClassification';
import NiptCoverageNotes from './NiptCoverageNotes';
import { routePath } from '../../lib/routePath';
import { useFamilyRecord } from '../../lib/useFamilyRecord';
import { useNiptSummary } from './useNiptSummary';

// A whole panel holds thousands of genes: the first are drawn, the rest on request.
const GENE_ROWS_SHOWN = 300;

const coveredPercent = (value?: number | null): string =>
  value == null ? '—' : `${value.toFixed(value >= 99.95 ? 0 : 1)}%`;

/** Why a target is weak, in the words of the NIPT page's count. */
const weakReason = (target: NiptGeneTargetsOut['targets'][number], critical: number): string => {
  if (target.mean == null || target.mean === 0) return 'no coverage';
  if (target.mean < critical) return `mean below ${depth(critical)}`;
  return `${coveredPercent(target.proportion_covered)} covered`;
};

/** What a target falls short of, in the words of the page's sections; null for one above target.
 *  A target that passes the target depth is too thin when its mean is below `thinDepth`, the depth
 *  this plasma's fetal reads need, as the endpoint counts it (`below_fetal_read_depth`). */
const targetShortfall = (
  target: NiptGeneTargetsOut['targets'][number],
  critical: number,
  thinDepth: number | null,
): string | null => {
  if (target.weak) return `below · ${weakReason(target, critical)}`;
  if (thinDepth != null && (target.mean == null || target.mean < thinDepth)) {
    return `below ${depth(thinDepth)} · too thin at this fetal fraction`;
  }
  return null;
};

/** One gene's targets, read when its row is opened. */
const GeneTargets: React.FC<{
  familyId: string;
  gene: string;
  projectId?: string;
  analysis?: string;
  thinDepth: number | null;
}> = ({ familyId, gene, projectId, analysis, thinDepth }) => {
  const { data, isLoading, isError, error, refetch } = useQuery<NiptGeneTargetsOut>({
    queryKey: ['family', familyId, 'nipt', 'coverage', 'targets', gene, projectId ?? null, analysis ?? null],
    queryFn: async () => {
      const params: Record<string, string> = { gene };
      if (projectId) params.project_id = projectId;
      if (analysis) params[ANALYSIS_PARAM] = analysis;
      const res = await api.get(apiPath`/families/${familyId}/nipt/coverage/targets`, { params });
      return res.data as NiptGeneTargetsOut;
    },
  });
  if (isLoading) {
    return (
      <p className="table-subtle" role="status">
        <span className="viz-loading-spinner" aria-hidden="true" /> Loading the targets of {gene}…
      </p>
    );
  }
  if (isError || !data) {
    return <QueryFailure what={`the targets of ${gene}`} error={error} onRetry={() => void refetch()} />;
  }
  if (!data.targets.length) {
    return <p className="table-subtle">The panel has no target in {gene}.</p>;
  }
  return (
    <table className="analysis-table nipt-coverage-target-table" aria-label={`Targets of ${gene}`}>
      <thead>
        <tr>
          <th>Exon</th>
          <th>Locus</th>
          <th>Mean</th>
          <th>Median</th>
          <th>Min</th>
          <th>Covered</th>
          <th>Target</th>
        </tr>
      </thead>
      <tbody>
        {data.targets.map((target) => {
          const shortfall = targetShortfall(target, data.critical_mean_depth, thinDepth);
          return (
            <tr key={`${target.chr}:${target.start}-${target.end}`}>
              <td>{targetExon(target.attribute) || '—'}</td>
              {/* BED coordinates: the first base is start + 1. */}
              <td className="table-mono">
                {target.chr}:{(target.start + 1).toLocaleString()}-{target.end.toLocaleString()}
              </td>
              <td className="table-mono">{depth(target.mean)}</td>
              <td className="table-mono">{depth(target.median)}</td>
              <td className="table-mono">{depth(target.min)}</td>
              <td className="table-mono">{coveredPercent(target.proportion_covered)}</td>
              <td>
                {shortfall ? (
                  <span className="table-chip table-chip--warning">{shortfall}</span>
                ) : (
                  <span className="table-subtle">above</span>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
};

interface GeneTableProps {
  genes: NiptTargetCoverageGeneOut[];
  familyId: string;
  projectId?: string;
  /** The pregnancy's monogenic NIPT whose targets are read (`monogenic_nipt:ZW1`). */
  analysis?: string;
  /** The below-target table counts each gene's weak targets. */
  weakColumn: boolean;
  /** The depth this plasma's fetal reads need, where the table counts each gene's targets below it. */
  thinDepth: number | null;
  label: string;
}

/** A gene per row: its targets, how many are weak, and their depth; open a row for its targets. */
const CoverageGeneTable: React.FC<GeneTableProps> = ({
  genes,
  familyId,
  projectId,
  analysis,
  weakColumn,
  thinDepth,
  label,
}) => {
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const [showAll, setShowAll] = useState(false);
  const shown = showAll ? genes : genes.slice(0, GENE_ROWS_SHOWN);
  const columns = 4 + (weakColumn ? 1 : 0) + (thinDepth != null ? 1 : 0);
  const toggle = (gene: string) =>
    setOpen((current) => {
      const next = new Set(current);
      if (next.has(gene)) next.delete(gene);
      else next.add(gene);
      return next;
    });
  return (
    <>
      <div className="data-table-shell data-table-shell--fit">
        <table className="analysis-table nipt-coverage-table" aria-label={label}>
          <thead>
            <tr>
              <th>Gene</th>
              <th>Targets</th>
              {weakColumn ? <th>Below target</th> : null}
              {thinDepth != null ? <th>Below {depth(thinDepth)}</th> : null}
              <th>Lowest mean</th>
              <th>Mean of the targets</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((gene) => {
              const isOpen = open.has(gene.gene);
              return (
                <React.Fragment key={gene.gene}>
                  <tr>
                    <td>
                      {gene.targets > 0 ? (
                        <button
                          type="button"
                          className="button-link nipt-coverage-gene"
                          aria-expanded={isOpen}
                          onClick={() => toggle(gene.gene)}
                        >
                          <svg className="nipt-coverage-caret" viewBox="0 0 6 10" aria-hidden="true">
                            <path d="M1 1l4 4-4 4" />
                          </svg>
                          {gene.gene}
                        </button>
                      ) : (
                        <span className="nipt-coverage-gene">{gene.gene}</span>
                      )}
                    </td>
                    <td>
                      {gene.targets > 0 ? (
                        gene.targets.toLocaleString()
                      ) : (
                        <span className="table-chip table-chip--critical">not a target</span>
                      )}
                    </td>
                    {weakColumn ? <td>{gene.targets > 0 ? gene.weak_targets.toLocaleString() : '—'}</td> : null}
                    {thinDepth != null ? (
                      <td>{gene.targets > 0 ? (gene.below_fetal_read_depth ?? 0).toLocaleString() : '—'}</td>
                    ) : null}
                    <td className="table-mono">{depth(gene.min_mean)}</td>
                    <td className="table-mono">{depth(gene.mean_of_means)}</td>
                  </tr>
                  {isOpen ? (
                    <tr className="nipt-coverage-targets-row">
                      <td colSpan={columns}>
                        <GeneTargets
                          familyId={familyId}
                          gene={gene.gene}
                          projectId={projectId}
                          analysis={analysis}
                          thinDepth={thinDepth}
                        />
                      </td>
                    </tr>
                  ) : null}
                </React.Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      {genes.length > shown.length ? (
        <button type="button" className="button-secondary" onClick={() => setShowAll(true)}>
          Show all {genes.length.toLocaleString()} genes
        </button>
      ) : null}
    </>
  );
};

/** Without a target table: the coverage track over each gene or region of the panel. */
const CoverageRegionTable: React.FC<{ regions: ApiNiptCoverageRegion[]; coverage: ApiNiptCoverageSummary; label: string }> = ({
  regions,
  coverage,
  label,
}) => {
  const lowByLabel = new Map(
    (coverage.low_coverage_regions ?? []).map((region) => [`${region.label}:${region.chr}`, region]),
  );
  return (
    <div className="data-table-shell data-table-shell--fit">
      <table className="analysis-table nipt-coverage-table" aria-label={label}>
        <thead>
          <tr>
            <th>Region</th>
            <th>Locus</th>
            <th>Median</th>
            <th>Covered</th>
            <th>Target</th>
          </tr>
        </thead>
        <tbody>
          {regions.map((region) => {
            const low = lowByLabel.get(`${region.label}:${region.chr}`);
            const covered = region.target_bases > 0 ? (100 * region.covered_bases) / region.target_bases : null;
            return (
              <tr key={`${region.label}:${region.chr}:${region.start}`}>
                <td>{region.label}</td>
                <td className="table-mono">
                  {region.chr}:{(region.start + 1).toLocaleString()}-{region.end.toLocaleString()}
                </td>
                <td className="table-mono">{depth(region.median_coverage)}</td>
                <td className="table-mono">{coveredPercent(covered)}</td>
                <td>
                  {low ? (
                    <span className={lowCoverageChipClass(low.reason)}>below · {lowCoverageDetail(low)}</span>
                  ) : (
                    <span className="table-subtle">above</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};

/**
 * The plasma's on-target coverage in full, opened from the NIPT page: the genes below the
 * target depth -- a target with a mean below the critical depth, or a base without coverage,
 * where a fetal variant can be missed -- and those above it, each with its targets
 * (REQ-NIPT-006). Of the genes that pass, those with a target below the depth this plasma's
 * fetal reads need (the summary's `fetal_read_depth`) are listed apart. It reads the genes of
 * the NIPT page's search: its panel and genes.
 */
const FamilyNiptCoveragePage: React.FC = () => {
  const { familyId = '' } = useParams<{ familyId: string }>();
  const location = useLocation();
  const searchParams = useMemo(() => new URLSearchParams(location.search), [location.search]);
  const projectId = searchParams.get('project_id') || undefined;
  const panelId = searchParams.get('panel_id') || undefined;
  const gene = searchParams.get('gene') || undefined;
  // The pregnancy's monogenic NIPT the NIPT page read, which names it in the link here.
  const analysis = searchParams.get(ANALYSIS_PARAM) || undefined;
  const geneTerms = useMemo(() => niptGeneTerms(gene), [gene]);
  // Back to the NIPT page as it was left: its filters live in its URL.
  const backTo = (location.state as { from?: string } | null)?.from || routePath`/families/${familyId}/nipt`;
  const [filter, setFilter] = useState('');

  // The family record, for what every family page warns of: an import of the family that
  // partly failed or has not finished, and an assembly outside the validated scope.
  const {
    data: family,
    isLoading: familyLoading,
    isError: familyFailed,
    error: familyError,
    refetch: refetchFamily,
  } = useFamilyRecord(familyId);
  const {
    assemblyName,
    assemblyValidated,
    isLoading: referenceLoading,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(family?.projects, projectId);

  // The depth the QC gate's fetal reads need at this plasma's fetal fraction, from the summary of
  // the pregnancy's NIPT: the coverage endpoint runs no analysis, so it counts the targets below
  // the depth it is given, as it does for the report.
  const {
    data: summary,
    isLoading: summaryLoading,
    isError: summaryFailed,
    error: summaryError,
    refetch: refetchSummary,
  } = useNiptSummary(
    familyId,
    pregnancyAnalysisOf(family?.metadata, 'monogenic_nipt', location.search),
    analysis ? { [ANALYSIS_PARAM]: analysis } : {},
    Boolean(familyId && isMonogenicNipt(family?.metadata)),
  );
  const fetalReadDepth = summary?.qc?.target_coverage?.fetal_read_depth ?? null;

  const {
    data: coverage,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery<ApiNiptCoverageSummary>({
    queryKey: ['family', familyId, 'nipt', 'coverage', 'all-genes', analysis ?? null, panelId ?? null, gene ?? null, projectId ?? null, fetalReadDepth],
    // After the family and the summary, whose fetal-read depth it reads (without one if the
    // summary failed).
    enabled: Boolean(familyId) && !familyLoading && !summaryLoading,
    queryFn: async () => {
      const params: Record<string, string> = { all_genes: 'true' };
      if (analysis) params[ANALYSIS_PARAM] = analysis;
      if (projectId) params.project_id = projectId;
      if (panelId) params.panel_id = panelId;
      if (gene) params.gene = gene;
      if (fetalReadDepth != null) params.fetal_read_depth = String(fetalReadDepth);
      const res = await api.get(apiPath`/families/${familyId}/nipt/coverage`, { params });
      return res.data as ApiNiptCoverageSummary;
    },
  });

  const { data: panels, isError: panelsFailed } = usePanels(Boolean(panelId));

  const header = (body?: React.ReactNode) => {
    const panel = panelId ? panels?.find((item) => item.id === panelId) : undefined;
    const panelName = panelId
      ? panelsFailed || !panels
        ? panelId
        : `${panel?.name?.trim() || panelId}${typeof panel?.version === 'number' ? ` (version ${panel.version})` : ''}`
      : null;
    const scope = [
      panelName ? `gene panel ${panelName}` : null,
      geneTerms.length ? `${geneTerms.length === 1 ? 'gene' : 'genes'} ${geneTerms.join(', ')}` : null,
    ]
      .filter(Boolean)
      .join(' and ');
    return (
      <section className="surface-card page-top-card">
        <div className="page-header">
          <div className="space-y-1">
            <p className="page-kicker">Monogenic NIPT</p>
            <h1 className="catalog-card-title">On-target coverage · Family {familyId}</h1>
            <p className="catalog-card-copy">
              {scope
                ? `The genes of the NIPT search: ${scope}.`
                : 'Every gene of the capture panel: no gene panel or gene was chosen on the NIPT page.'}
            </p>
          </div>
          <div className="inline-actions">
            <Link className="button-secondary" to={backTo}>
              Back to NIPT
            </Link>
          </div>
        </div>
        <GeneNameNotes notes={coverage?.gene_name_notes} />
        <FamilyPageBanners
          metadata={family?.metadata}
          purpose={family?.purpose}
          packageSourceChanges={family?.package_source_changes}
          assemblyScope={{
            name: assemblyName,
            validated: assemblyValidated,
            unavailable: referenceFailed,
            onRetry: retryReference,
          }}
        />
        {body}
      </section>
    );
  };

  // The project's reference too: the assembly-scope warning shows nothing while it loads,
  // and the coverage is never shown without "Not validated for clinical use".
  if (isLoading || familyLoading || referenceLoading || summaryLoading) {
    return (
      <PageState
        loading
        kicker="Monogenic NIPT"
        title="Loading coverage"
        message="Reading the plasma's coverage of the capture targets."
      />
    );
  }
  // Without the family it is not known whether its import is complete: the coverage is not
  // shown as if it were.
  if (familyFailed) {
    return (
      <FamilyLoadFailure
        kicker="Monogenic NIPT"
        what="Family"
        error={familyError}
        notFoundMessage="This family could not be found."
        onRetry={() => void refetchFamily()}
        action={
          <Link className="button-secondary" to={backTo}>
            Back to NIPT
          </Link>
        }
      />
    );
  }
  if (isError || !coverage) {
    return (
      <div className="page-shell analysis-shell">
        {header()}
        <QueryFailure what="the coverage" error={error} onRetry={() => void refetch()} />
      </div>
    );
  }

  const term = filter.trim().toUpperCase();
  const matches = (name: string) => !term || name.toUpperCase().includes(term);
  const filterField = (
    <label className="field-label nipt-coverage-filter">
      Find a gene
      <input
        type="search"
        value={filter}
        placeholder="Gene symbol"
        onChange={(event) => setFilter(event.target.value)}
      />
    </label>
  );

  const targets = coverage.targets;
  if (targets) {
    // The depth this plasma's fetal reads need, when the summary gave one: the genes that pass the
    // target depth with a target below it are listed apart, never as above target.
    const thinDepth = targets.fetal_read_depth;
    const isBelow = (item: NiptTargetCoverageGeneOut) => item.weak_targets > 0 || item.targets === 0;
    const isThin = (item: NiptTargetCoverageGeneOut) => (item.below_fetal_read_depth ?? 0) > 0;
    const byName = (a: NiptTargetCoverageGeneOut, b: NiptTargetCoverageGeneOut) => a.gene.localeCompare(b.gene);
    const passing = targets.genes.filter((item) => !isBelow(item)).sort(byName);
    const sections = [
      {
        id: 'below',
        title: 'Below target',
        genes: targets.genes.filter(isBelow),
        weakColumn: true,
        thinDepth,
        copy: `Genes with a target whose mean depth is below ${depth(targets.critical_mean_depth)}, or with a base without coverage: a fetal variant there can be missed. A selected gene the panel does not capture is listed as not a target.`,
      },
      ...(thinDepth != null
        ? [
            {
              id: 'thin',
              title: 'Too thin at this fetal fraction',
              genes: passing.filter(isThin),
              weakColumn: false,
              thinDepth,
              copy: `Genes whose every target passes, with a target below ${depth(thinDepth)}, the depth that gives the QC gate's expected fetal reads at this fetal fraction: a fetal-specific allele there is less likely to be found.`,
            },
          ]
        : []),
      {
        id: 'above',
        title: 'Above target',
        genes: passing.filter((item) => !isThin(item)),
        weakColumn: false,
        thinDepth: null,
        copy: `Genes whose every target reaches ${depth(Math.max(targets.critical_mean_depth, thinDepth ?? 0))} and is covered over its whole length.`,
      },
    ];
    return (
      <div className="page-shell analysis-shell">
        {header(
          <div className="page-top-card-body">
            <div className="family-workspace-summary">
              <div className="family-workspace-stat">
                <span className="family-workspace-stat-value">{depth(targets.median_mean)}</span>
                <span className="family-workspace-stat-copy">
                  Median target depth ({targets.targets.toLocaleString()} target{targets.targets === 1 ? '' : 's'})
                </span>
              </div>
              <div className="family-workspace-stat">
                <span className="family-workspace-stat-value">{targets.below_critical.toLocaleString()}</span>
                <span className="family-workspace-stat-copy">targets below {depth(targets.critical_mean_depth)}</span>
              </div>
              <div className="family-workspace-stat">
                <span className="family-workspace-stat-value">{targets.incomplete.toLocaleString()}</span>
                <span className="family-workspace-stat-copy">targets with uncovered bases</span>
              </div>
              <div className="family-workspace-stat">
                <span className="family-workspace-stat-value">{targets.below_advisory.toLocaleString()}</span>
                <span className="family-workspace-stat-copy">targets below {depth(targets.advisory_mean_depth)}</span>
              </div>
              {thinDepth != null && targets.below_fetal_read_depth != null ? (
                <div className="family-workspace-stat">
                  <span className="family-workspace-stat-value">{targets.below_fetal_read_depth.toLocaleString()}</span>
                  <span className="family-workspace-stat-copy">
                    targets below {depth(thinDepth)}, too thin at this fetal fraction
                  </span>
                </div>
              ) : null}
            </div>
            {summaryFailed && !summary ? (
              <QueryFailure
                what="the depth this plasma's fetal reads need"
                error={summaryError}
                onRetry={() => void refetchSummary()}
                consequence="The targets too thin at this fetal fraction are not counted."
              />
            ) : null}
            {filterField}
          </div>,
        )}

        {sections.map((section) => {
          const shown = section.genes.filter((item) => matches(item.gene));
          const what = section.title.toLowerCase();
          return (
            <section
              key={section.id}
              className="surface-card space-y-2"
              aria-labelledby={`nipt-coverage-${section.id}`}
            >
              <h2 id={`nipt-coverage-${section.id}`} className="section-title">
                {section.title} <span className="badge-chip">{section.genes.length.toLocaleString()}</span>
              </h2>
              <p className="section-copy">{section.copy}</p>
              {shown.length ? (
                <CoverageGeneTable
                  analysis={analysis}
                  key={`${section.id}:${term}`}
                  genes={shown}
                  familyId={familyId}
                  projectId={projectId}
                  weakColumn={section.weakColumn}
                  thinDepth={section.thinDepth}
                  label={`Genes ${what}`}
                />
              ) : (
                <p className="table-empty">
                  No gene {what}
                  {section.genes.length ? ' matches the search' : ''}.
                </p>
              )}
            </section>
          );
        })}
      </div>
    );
  }

  // No target table: the coverage track over the panel's genes or the family ROI.
  if (coverage.target_region_count === 0) {
    return (
      <div className="page-shell analysis-shell">
        {header(
          <p className="table-subtle page-top-card-body">
            No target regions — set a family ROI or gene panel to report coverage.
          </p>,
        )}
      </div>
    );
  }
  const lowKeys = new Set((coverage.low_coverage_regions ?? []).map((region) => `${region.label}:${region.chr}`));
  const belowRegions = coverage.per_region.filter((region) => lowKeys.has(`${region.label}:${region.chr}`));
  const aboveRegions = coverage.per_region.filter((region) => !lowKeys.has(`${region.label}:${region.chr}`));
  const regionMatches = (region: ApiNiptCoverageRegion) => matches(region.label);
  return (
    <div className="page-shell analysis-shell">
      {header(
        <div className="page-top-card-body">
          <div className="family-workspace-summary">
            <div className="family-workspace-stat">
              <span className="family-workspace-stat-value">{depth(coverage.overall_median_on_target)}</span>
              <span className="family-workspace-stat-copy">
                Median on-target ({coverage.target_region_count} region{coverage.target_region_count === 1 ? '' : 's'})
              </span>
            </div>
            <div className="family-workspace-stat">
              <span className="family-workspace-stat-value">{belowRegions.length.toLocaleString()}</span>
              <span className="family-workspace-stat-copy">below QC</span>
            </div>
          </div>
          <NiptCoverageNotes notes={coverage.coverage_notes} />
          {filterField}
        </div>,
      )}
      <section className="surface-card space-y-2" aria-labelledby="nipt-coverage-below">
        <h2 id="nipt-coverage-below" className="section-title">
          Below target <span className="badge-chip">{belowRegions.length.toLocaleString()}</span>
        </h2>
        <p className="section-copy">
          Regions with a median depth below {depth(coverage.min_depth)}, no coverage, or less than{' '}
          {Math.round(coverage.min_covered_fraction * 100)}% of their bases covered.
        </p>
        {belowRegions.filter(regionMatches).length ? (
          <CoverageRegionTable regions={belowRegions.filter(regionMatches)} coverage={coverage} label="Regions below target" />
        ) : (
          <p className="table-empty">No region below target{belowRegions.length ? ' matches the search' : ''}.</p>
        )}
      </section>
      <section className="surface-card space-y-2" aria-labelledby="nipt-coverage-above">
        <h2 id="nipt-coverage-above" className="section-title">
          Above target <span className="badge-chip">{aboveRegions.length.toLocaleString()}</span>
        </h2>
        {aboveRegions.filter(regionMatches).length ? (
          <CoverageRegionTable regions={aboveRegions.filter(regionMatches)} coverage={coverage} label="Regions above target" />
        ) : (
          <p className="table-empty">No region above target{aboveRegions.length ? ' matches the search' : ''}.</p>
        )}
      </section>
    </div>
  );
};

export default FamilyNiptCoveragePage;
