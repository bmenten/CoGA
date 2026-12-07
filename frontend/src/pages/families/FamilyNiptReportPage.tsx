import React, { useMemo } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router';
import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import FamilyPageBanners from '../../components/FamilyPageBanners';
import PageState from '../../components/PageState';
import { formatResolvedReferenceLabel, useFamilyReference } from '../../lib/reference';
import type { ApiNiptCoverageSummary, ApiNiptSummary, GenePanel, QcStatus } from '../../lib/apiTypes';
import { QC_STATUS_LABEL } from '../../lib/qcStatus';
import { useReportBuild } from '../../lib/appVersion';
import NiptClassificationBlock from './NiptClassificationBlock';
import ReportSoftwareIdentity from './ReportSoftwareIdentity';
import {
  CATEGORY_LABELS,
  isMonogenicNipt as holdsMonogenicNipt,
  NIPT_INHERITANCE_GROUPS,
  depth,
  describeNiptGateBound,
  lowCoverageDetail,
  niptChryProfileLabel,
  niptFetalSexLabel,
  niptGeneTerms,
  pct,
} from './niptClassification';
import { formatLocus } from './smallVariantResultUtils';
import {
  type FamilyMember,
  type NiptSmallVariantPage,
  type SmallVariant,
  type SmallVariantFamily,
  type SmallVariantPage,
} from './smallVariantSearch';
import { apiPath } from '../../lib/apiPath';
import { describeDiagnosticPanel, niptDiagnosticPanelKey } from './NiptDiagnosticPanel';
import type { NiptDiagnosticCandidatesOut, NiptDiagnosticPanelStateOut } from '../../lib/apiSchema.generated';
import NiptDiagnosticCandidatesSection from './NiptDiagnosticCandidates';
import { memberLabel } from '../../lib/familyMembers';
import { formatCount, formatUtcMinute, joinWithAnd } from '../../lib/format';
import { signOutRefusal, useReportSignOut } from './reportSignOut';
import { latestSignoutOf, useReportSignoutCheck, useReportSignouts } from './reportSignoutQueries';
import {
  ANALYSIS_PARAM,
  analysisQuery,
  niptReportAnalysis,
  pregnancyAnalyses,
  pregnancyAnalysisOf,
  pregnancyOf,
  soleAnalysis,
} from '../../lib/familyAnalyses';
import MultiplePregnancyNote from './MultiplePregnancyNote';
import AnalysisSelect, { useAnalysisNavigation } from './AnalysisSelect';
import {
  describeReportSections,
  LIVE_REPORT_SIGN_OFF_STATEMENT,
  liveReportSignedNotice,
  liveReportSignedState,
} from './signedReportRecord';
import { raw, routePath } from '../../lib/routePath';

// A report lists one page of candidates, the first ones in genomic order.
const REPORT_PAGE_SIZE = 500;

// Where a list in genomic order stops: the chromosome and position of its last variant.
const stopLocus = (variant: Pick<SmallVariant, 'chr' | 'start'>): string =>
  `${variant.chr.startsWith('chr') ? variant.chr : `chr${variant.chr}`}:${formatCount(variant.start)}`;

// How much of the scope the candidate list covers. It lists the first REPORT_PAGE_SIZE
// candidates of the scope, and the list behind it classifies only the first variants of
// the scope (count_limit): past either, the list stops part-way through the genome.
interface CandidateListExtent {
  listed: number;
  total: number;
  pastReportLimit: boolean;
  classificationCapped: boolean;
  classificationLimit: number | null;
  stopsAt: string | null;
}

const candidateListExtent = (
  page: SmallVariantPage | undefined,
  listed: number,
): CandidateListExtent => {
  const total = Math.max(page?.total ?? 0, listed);
  const pastReportLimit = total > listed;
  const classificationCapped = Boolean(page?.total_is_estimated);
  const pageVariants = page?.variants ?? [];
  // The page comes in genomic order; the groups below re-sort it by gene.
  const last = pageVariants.length ? pageVariants[pageVariants.length - 1] : undefined;
  return {
    listed,
    total,
    pastReportLimit,
    classificationCapped,
    classificationLimit: typeof page?.count_limit === 'number' ? page.count_limit : null,
    stopsAt: (pastReportLimit || classificationCapped) && last ? stopLocus(last) : null,
  };
};

// Why the list is incomplete, where it stops, and what to do about it.
const incompleteListStatement = (extent: CandidateListExtent): string => {
  const { listed, total, pastReportLimit, classificationCapped, classificationLimit, stopsAt } = extent;
  const sentences: string[] = [];
  if (classificationCapped) {
    const limit = classificationLimit != null ? formatCount(classificationLimit) : null;
    const matched = limit
      ? `More than ${limit} variants matched this scope, and CoGA classifies at most ${limit} at once`
      : 'More variants matched this scope than CoGA classifies at once';
    const atLeast = pastReportLimit
      ? `, so this scope holds at least ${formatCount(total)} candidate variants`
      : '';
    sentences.push(`${matched}, in genomic order${atLeast}.`);
  }
  if (pastReportLimit) {
    const reportLimit = `a report lists at most ${formatCount(REPORT_PAGE_SIZE)}`;
    sentences.push(
      classificationCapped
        ? `It shows ${formatCount(listed)} of them: ${reportLimit}.`
        : `It shows ${formatCount(listed)} of the ${formatCount(total)} candidate variants in this scope: ${reportLimit}, in genomic order.`,
    );
  }
  if (stopsAt) sentences.push(`The list stops at ${stopsAt}.`);
  sentences.push('Narrow the scope with a gene panel or a gene on the NIPT page, then open the report again.');
  return sentences.join(' ');
};

// The same, in the few words that head a printout.
const incompleteListNotice = (extent: CandidateListExtent): string =>
  extent.pastReportLimit
    ? `this report lists ${formatCount(extent.listed)} of ${
        extent.classificationCapped ? 'at least' : 'the'
      } ${formatCount(extent.total)} candidate variants in its scope`
    : 'more variants matched the scope of this report than CoGA classifies at once';

// The filters the report applies: the gene panel and the genes of the NIPT page's search.
const scopeLine = ({
  panelId,
  panel,
  panelFailed,
  geneTerms,
}: {
  panelId?: string;
  panel?: GenePanel;
  panelFailed: boolean;
  geneTerms: string[];
}): string => {
  const genes = geneTerms.length
    ? `${geneTerms.length === 1 ? 'gene' : 'genes'} ${joinWithAnd(geneTerms)}`
    : null;
  if (!panelId) {
    return genes
      ? `${genes.charAt(0).toUpperCase()}${genes.slice(1)}.`
      : 'No gene panel or gene was chosen: the report covers every variant of the family.';
  }
  const panelName = panelFailed
    ? `${panelId} (its name could not be loaded)`
    : `${panel?.name?.trim() || panelId}${
        typeof panel?.version === 'number' ? ` (version ${panel.version})` : ''
      }`;
  return genes
    ? `Gene panel ${panelName} and ${genes}: a variant is listed when it matches both.`
    : `Gene panel ${panelName}.`;
};

// Whether the report's scope is the analysis's diagnostic panel, the one the sign-out freezes with
// the coverage of its capture targets (REQ-NIPT-019).
const DiagnosticPanelLine: React.FC<{
  diagnostic: NiptDiagnosticPanelStateOut['panel'];
  loadFailed: boolean;
  panelId?: string;
  gene?: string;
}> = ({ diagnostic, loadFailed, panelId, gene }) => {
  if (loadFailed) {
    return (
      <p className="report-paragraph" role="alert">
        The analysis&rsquo;s diagnostic panel could not be loaded: whether this scope is the one the sign-out freezes
        is unknown.
      </p>
    );
  }
  if (!diagnostic) {
    return (
      <p className="report-paragraph" role="alert">
        No diagnostic panel is set for this analysis: it states no scope, and the sign-out asks for a reason. Set one on
        the NIPT page.
      </p>
    );
  }
  if (diagnostic.panel_id === panelId) {
    return (
      <p className="report-paragraph">
        This is the analysis&rsquo;s diagnostic panel, {describeDiagnosticPanel(diagnostic)}: the sign-out freezes it,
        with the coverage of its capture targets
        {gene ? `, over all of its genes; this report reads it narrowed to ${gene}` : ''}.
      </p>
    );
  }
  return (
    <p className="report-paragraph" role="alert">
      This is not the analysis&rsquo;s diagnostic panel, {describeDiagnosticPanel(diagnostic)}: the sign-out freezes
      that panel and the coverage of its targets, not this report&rsquo;s scope.
    </p>
  );
};

const variantGeneSort = (a: SmallVariant, b: SmallVariant): number =>
  (a.gene || '').localeCompare(b.gene || '') ||
  (a.nipt?.category ?? 99) - (b.nipt?.category ?? 99);

const ReportVariant: React.FC<{ variant: SmallVariant }> = ({ variant }) => {
  if (!variant.nipt) return null;
  return (
    <article className="surface-card report-variant">
      <div className="report-variant-head">
        <h3 className="section-title">
          {variant.gene || variant.gene_id || 'Intergenic variant'}
          {variant.hgvsc ? ` ${variant.hgvsc}` : ''}
        </h3>
        <span className="table-chip report-classification-chip">
          {variant.nipt.category != null ? `Category ${variant.nipt.category}` : 'Unclassified'}
        </span>
      </div>
      <NiptClassificationBlock nipt={variant.nipt} />
      {variant.review?.note ? (
        <p className="report-paragraph report-note">{variant.review.note}</p>
      ) : null}
      <p className="report-variant-locus">
        {formatLocus(variant)} · {variant.ref || '—'} → {variant.alt || '—'}
      </p>
    </article>
  );
};

const FamilyNiptReportPage: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const searchParams = useMemo(() => new URLSearchParams(location.search), [location.search]);
  const preferredProjectId = searchParams.get('project_id') || undefined;
  // The panel the NIPT page's link names; without one, the analysis's diagnostic panel.
  const linkedPanelId = searchParams.get('panel_id') || undefined;
  const gene = searchParams.get('gene') || undefined;
  const geneTerms = useMemo(() => niptGeneTerms(gene), [gene]);

  const {
    data: family,
    isLoading: familyLoading,
    isError: familyFailed,
    refetch: refetchFamily,
  } = useQuery<SmallVariantFamily>({
    queryKey: ['family', familyId],
    enabled: Boolean(familyId),
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}`);
      return res.data as SmallVariantFamily;
    },
  });

  const isMonogenicNipt = holdsMonogenicNipt(family?.metadata);

  const members = useMemo<FamilyMember[]>(
    () => ((family?.members as FamilyMember[] | undefined) ?? []).filter((m) => m.active !== false),
    [family],
  );

  const {
    speciesName,
    assemblyName,
    assemblyValidated,
    isLoading: referenceLoading,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(family?.projects as string[] | undefined, preferredProjectId);
  const referenceLabel = formatResolvedReferenceLabel(
    { speciesName, assemblyName, isError: referenceFailed },
    'Reference not linked',
  );

  const queryReady = Boolean(familyId && family && isMonogenicNipt);
  // The pregnancy whose monogenic NIPT the report is of (the URL names it, else the last
  // imported): a family holds one per pregnancy, each reported and signed out on its own.
  const niptAnalysis = pregnancyAnalysisOf(family?.metadata, 'monogenic_nipt', location.search);
  const selectAnalysis = useAnalysisNavigation();
  // Named in a request of a family that holds several (backend nipt.nipt_analysis_of).
  const namedNipt = pregnancyAnalyses(family?.metadata, 'monogenic_nipt').length > 1 ? niptAnalysis : null;
  const analysisParams: Record<string, string> = namedNipt ? { [ANALYSIS_PARAM]: namedNipt } : {};

  // The analysis's diagnostic gene panel (REQ-NIPT-019), which the sign-out freezes: the report's
  // scope when the page's link names no panel.
  const {
    data: diagnosticPanel,
    isLoading: diagnosticPanelLoading,
    isError: diagnosticPanelFailed,
  } = useQuery<NiptDiagnosticPanelStateOut>({
    queryKey: niptDiagnosticPanelKey(familyId, niptAnalysis),
    enabled: queryReady,
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/nipt/diagnostic-panel`, { params: analysisParams });
      return res.data as NiptDiagnosticPanelStateOut;
    },
  });
  const diagnostic = diagnosticPanel?.panel ?? null;
  const panelId = linkedPanelId ?? diagnostic?.panel_id ?? undefined;
  // The scope is known once the diagnostic panel is read, unless the link names a panel.
  const scopeReady = queryReady && (Boolean(linkedPanelId) || !diagnosticPanelLoading);

  const {
    data: summary,
    isLoading: summaryLoading,
    isError: summaryFailed,
    refetch: refetchSummary,
  } = useQuery<ApiNiptSummary>({
    queryKey: ['family', familyId, 'nipt', 'summary', niptAnalysis],
    enabled: queryReady,
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/nipt/summary`, { params: analysisParams });
      return res.data as ApiNiptSummary;
    },
  });

  // The depth the QC gate's fetal reads need at the analysis's fetal fraction, from the summary:
  // the coverage endpoint runs no analysis, so it counts the targets below the depth it is given.
  const fetalReadDepth = summary?.qc?.target_coverage?.fetal_read_depth ?? null;
  const {
    data: coverage,
    isLoading: coverageLoading,
    isError: coverageFailed,
    refetch: refetchCoverage,
  } = useQuery<ApiNiptCoverageSummary>({
    queryKey: ['family', familyId, 'nipt', 'coverage', niptAnalysis, panelId ?? null, gene ?? null, fetalReadDepth],
    // After the summary, whose fetal-read depth it reads (without one if the summary failed).
    enabled: scopeReady && !summaryLoading,
    queryFn: async () => {
      const params: Record<string, string> = { ...analysisParams };
      if (panelId) params.panel_id = panelId;
      if (gene) params.gene = gene;
      if (fetalReadDepth != null) params.fetal_read_depth = String(fetalReadDepth);
      const res = await api.get(apiPath`/families/${familyId}/nipt/coverage`, { params });
      return res.data as ApiNiptCoverageSummary;
    },
  });

  const {
    data: variantPage,
    isLoading: variantsLoading,
    isError,
    refetch: refetchVariants,
  } = useQuery<SmallVariantPage>({
    queryKey: ['family', familyId, 'nipt', 'report-variants', niptAnalysis, panelId ?? null, gene ?? null],
    enabled: scopeReady,
    // Read again each time the report opens: a cached list could predate a review saved on
    // another page, and the sign-out freezes the current one.
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () => {
      const params: Record<string, string | number> = { page: 1, page_size: REPORT_PAGE_SIZE, ...analysisParams };
      if (panelId) params.panel_id = panelId;
      if (gene) params.gene = gene;
      const res = await api.get(apiPath`/families/${familyId}/nipt/variants`, { params });
      return res.data as NiptSmallVariantPage;
    },
  });

  // The locked diagnostic candidates (REQ-NIPT-020) over the analysis's diagnostic panel, as the
  // sign-out freezes them: never the list's panel or gene, so the report states what is signed.
  const diagnosticPanelId = diagnostic?.panel_id ?? null;
  const {
    data: diagnosticCandidates,
    isLoading: diagnosticCandidatesLoading,
    isError: diagnosticCandidatesFailed,
    refetch: refetchDiagnosticCandidates,
  } = useQuery<NiptDiagnosticCandidatesOut>({
    queryKey: ['family', familyId, 'nipt', 'diagnostic-candidates', niptAnalysis, diagnosticPanelId],
    // After the summary: each runs the whole-callset analysis, so they do not run side by side.
    enabled: queryReady && !diagnosticPanelLoading && !diagnosticPanelFailed && !summaryLoading,
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () => {
      const params: Record<string, string> = { ...analysisParams };
      if (diagnosticPanelId) params.panel_id = diagnosticPanelId;
      const res = await api.get(apiPath`/families/${familyId}/nipt/diagnostic-candidates`, { params });
      return res.data as NiptDiagnosticCandidatesOut;
    },
  });

  // The report names the gene panel it applies; a name that cannot be loaded is said so.
  const {
    data: panel,
    isLoading: panelLoading,
    isError: panelFailed,
    refetch: refetchPanel,
  } = useQuery<GenePanel>({
    queryKey: ['panel', panelId],
    enabled: Boolean(scopeReady && panelId),
    queryFn: async () => {
      const res = await api.get(apiPath`/panels/${panelId}`);
      return res.data as GenePanel;
    },
  });

  // The NIPT analysis is signed out from this report into the family's signed record. This
  // page is live, never that record: it says so on screen and at the top of every printout,
  // as the family's live report does (TF-06 H9).
  const {
    data: signouts,
    isError: signoutsFailed,
    isPending: signoutsPending,
  } = useReportSignouts(queryReady ? familyId : undefined);
  // A family that holds another analysis too (the conventional NIPT, another pregnancy) signs out
  // each on its own (the owner's decisions of 2026-11-19 and 2026-11-21): this report signs out
  // its pregnancy's monogenic NIPT, and reads its latest signed version and check; a family of
  // that analysis alone is signed out whole.
  const signOutAnalysis = niptReportAnalysis(family?.metadata, niptAnalysis);
  // Read once the family is: until then it is not known which analysis's record is the latest,
  // and a check naming none would be refused for a family of several. A family of the monogenic
  // NIPT alone reads that analysis's record, as the check does.
  const recordAnalysis = signOutAnalysis ?? soleAnalysis(family?.metadata);
  const latestSignout = family ? latestSignoutOf(signouts, recordAnalysis) : null;
  const { data: signoutCheck, isError: signoutCheckFailed } = useReportSignoutCheck(
    familyId,
    latestSignout?.version ?? null,
    signOutAnalysis,
  );
  // Signed out through the family sign-out, its gates and report code: one record per
  // analysis, which holds the NIPT results (signed_record_nipt). The signed version it issues
  // opens on the family's report page, which renders it from its record.
  const signedVersionLink = (version: number) => {
    const params = new URLSearchParams();
    if (preferredProjectId) params.set('project_id', preferredProjectId);
    params.set('version', String(version));
    return { pathname: routePath`/families/${familyId}/report`, search: `?${params.toString()}` };
  };
  const {
    signOut,
    isPending: signOutPending,
    error: signOutError,
    dialogs: signOutDialogs,
  } = useReportSignOut(
    familyId,
    (version) => navigate(signedVersionLink(version), { state: { signedOut: { version } } }),
    // A viewer or a reader in the family's project signs nothing out, nor does a user
    // below supervisor (TF-06 H15).
    {
      readOnly: Boolean(family?.read_only),
      canSignOut: Boolean(family?.can_sign_out),
      analysisType: signOutAnalysis,
    },
  );
  const signOutBlocked = signOutRefusal(
    {
      readOnly: Boolean(family?.read_only),
      canSignOut: Boolean(family?.can_sign_out),
      assemblyValidated,
      signoutsFailed,
      signoutsPending,
    },
    'analysis',
  );

  const candidates = useMemo(
    () => (variantPage?.variants ?? []).filter((variant) => variant.nipt),
    [variantPage],
  );
  const extent = candidateListExtent(variantPage, candidates.length);
  // Fewer candidates listed than the scope holds: said on screen, in the list, and at the
  // top of a printout, so the first page never passes for the whole list.
  const listIncomplete = extent.pastReportLimit || extent.classificationCapped;

  // The moment the report was produced, and the build that renders it (TF-15 §1).
  const generatedAt = useMemo(() => new Date(), []);
  const reportBuild = useReportBuild();

  // Bucket candidates into the actionable inheritance groups; anything left over
  // (categories 2 / 8 / unclassified) goes to the "Other" catch-all.
  const { grouped, other } = useMemo(() => {
    const claimed = new Set<number>(NIPT_INHERITANCE_GROUPS.flatMap((group) => group.categories));
    const groups = NIPT_INHERITANCE_GROUPS.map((group) => ({
      ...group,
      variants: candidates
        .filter((variant) => variant.nipt?.category != null && group.categories.includes(variant.nipt.category))
        .sort(variantGeneSort),
    }));
    const leftover = candidates
      .filter((variant) => variant.nipt?.category == null || !claimed.has(variant.nipt.category))
      .sort(variantGeneSort);
    return { grouped: groups, other: leftover };
  }, [candidates]);

  if (!familyId) {
    return <PageState kicker="NIPT report" title="Family not specified" />;
  }

  if (
    familyLoading ||
    (queryReady &&
      (variantsLoading ||
        summaryLoading ||
        coverageLoading ||
        panelLoading ||
        diagnosticPanelLoading ||
        (!diagnosticPanelFailed && diagnosticCandidatesLoading))) ||
    referenceLoading
  ) {
    return (
      <PageState
        loading
        kicker="NIPT report"
        title="Preparing the NIPT report"
        message="Gathering fetal fraction, coverage QC and classified candidates."
      />
    );
  }

  // Without the family nothing is requested: the page says so, never a report with no fetal
  // fraction, no coverage and no candidates.
  if (familyFailed) {
    return (
      <PageState
        kicker="NIPT report"
        title="Report could not be loaded"
        message="The family could not be loaded, so the report cannot be prepared. This is not a report without candidates."
        action={
          <button type="button" className="button-secondary" onClick={() => void refetchFamily()}>
            Retry
          </button>
        }
      />
    );
  }

  if (family && !isMonogenicNipt) {
    return (
      <PageState
        kicker="NIPT report"
        title="Not a monogenic NIPT family"
        message="This report is only available for families configured for monogenic NIPT analysis."
        action={
          <Link to={routePath`/families/${familyId}`} className="button-secondary">
            Back to family
          </Link>
        }
      />
    );
  }

  if (isError) {
    return (
      <PageState
        kicker="NIPT report"
        title="Report could not be loaded"
        message="The classified candidates for this family could not be retrieved. This is not a report without candidates."
        action={
          <div className="inline-actions">
            <button type="button" className="button-secondary" onClick={() => void refetchVariants()}>
              Retry
            </button>
            <Link to={routePath`/families/${familyId}/nipt`} className="button-secondary">
              Back to NIPT
            </Link>
          </div>
        }
      />
    );
  }

  const ff = summary?.fetal_fraction;
  const qc = summary?.qc;
  const candidatesUnread =
    diagnosticCandidatesFailed || Boolean(diagnosticCandidates && !diagnosticCandidates.criteria);
  const lowCoverage = coverage?.low_coverage_regions ?? [];
  // The fetal fraction and the coverage QC are part of what the report states: when either
  // could not be loaded it is said in its place and heads every printed page, instead of
  // "no estimate" or "no target regions".
  const failedParts = [
    summaryFailed ? 'the fetal-fraction estimate' : null,
    coverageFailed ? 'the coverage QC' : null,
    // The scope names the panel: a printout that cannot name it is not complete.
    panelFailed ? 'the name of the gene panel' : null,
    // The locked candidates are what the sign-out freezes: a printout without them is not complete.
    diagnosticPanelFailed || candidatesUnread ? 'the diagnostic candidates' : null,
    // A printout that cannot name the build that produced it is not complete either.
    reportBuild.failed ? 'the software version' : null,
  ].filter((part): part is string => Boolean(part));
  const printNoticeParts = [
    failedParts.length ? `${joinWithAnd(failedParts)} could not be loaded` : null,
    listIncomplete ? incompleteListNotice(extent) : null,
  ].filter((part): part is string => Boolean(part));
  const incompleteNotice = printNoticeParts.length
    ? `Incomplete — ${printNoticeParts.join(', and ')}, so this printout does not show ${
        failedParts.length ? 'the whole report' : 'every candidate'
      }.`
    : null;
  const signedState = liveReportSignedState({
    signoutsFailed,
    signoutsPending,
    latestVersion: latestSignout?.version ?? null,
    checkFailed: signoutCheckFailed,
    check: signoutCheck,
  });
  const printNotice = [incompleteNotice, liveReportSignedNotice(signedState, latestSignout?.version ?? null)]
    .filter(Boolean)
    .join(' ');
  const signedVersionSearch = (version: number) => {
    const params = new URLSearchParams();
    if (preferredProjectId) params.set('project_id', preferredProjectId);
    params.set('version', String(version));
    return `?${params.toString()}`;
  };
  const variantsWord = (count: number) => `variant${count === 1 ? '' : 's'}`;
  const candidateCountPhrase = extent.pastReportLimit
    ? `${formatCount(extent.listed)} of ${extent.classificationCapped ? 'at least' : 'the'} ${formatCount(
        extent.total,
      )} classified candidate variants in its scope,`
    : `the ${extent.classificationCapped ? 'first ' : ''}${formatCount(extent.listed)} classified candidate ${variantsWord(
        extent.listed,
      )} ${extent.classificationCapped ? 'of' : 'in'} its scope,`;

  return (
    <div className="page-shell report-page space-y-6">
      {printNotice ? <p className="report-print-notice print-only">{printNotice}</p> : null}
      <header className="surface-card report-header">
        <div className="space-y-1">
          <p className="page-kicker">Monogenic NIPT report</p>
          <h1 className="page-state-title">Family {familyId}</h1>
          {pregnancyOf(niptAnalysis) !== null ? (
            <p className="report-header-meta">Pregnancy {pregnancyOf(niptAnalysis)}</p>
          ) : null}
          <p className="report-header-meta">{referenceLabel}</p>
          <MultiplePregnancyNote note={summary?.multiple_pregnancy_note} fetuses={summary?.fetuses} />
          {/* In the header, which prints: the sign-out stops on a partly imported family, but
              this live report prints without one, so the printout itself must say so. */}
          <FamilyPageBanners
            metadata={family?.metadata}
            packageSourceChanges={family?.package_source_changes}
            assemblyScope={{
              name: assemblyName,
              validated: assemblyValidated,
              unavailable: referenceFailed,
              onRetry: retryReference,
            }}
          />
        </div>
        <div className="report-header-actions no-print">
          <AnalysisSelect
            analyses={pregnancyAnalyses(family?.metadata, 'monogenic_nipt')}
            analysis={niptAnalysis}
            onChange={selectAnalysis}
          />
          <Link
            to={routePath`/families/${familyId}/nipt${raw(analysisQuery(namedNipt))}`}
            className="button-secondary hover:no-underline"
          >
            Back to NIPT
          </Link>
          <button type="button" className="button-secondary" onClick={() => window.print()}>
            Print report
          </button>
          <button
            type="button"
            className="form-button"
            onClick={signOut}
            // As on the family report: not to a reader, nor off the validated scope,
            // nor while the sign-out record is unknown (the analysis may be signed already).
            disabled={signOutPending || signOutBlocked !== null}
            title={signOutBlocked ?? undefined}
          >
            {signOutPending ? 'Signing out…' : latestSignout ? 'Amend sign-out' : 'Sign out NIPT analysis'}
          </button>
        </div>
      </header>

      <section
        className={`surface-card report-signout report-signout-${signedState === 'matches' ? 'live' : signedState}`}
        role={
          signedState === 'changed' || signedState === 'unverified' || signedState === 'unknown'
            ? 'alert'
            : undefined
        }
      >
        <p className="report-signout-line">
          {signedState === 'unknown'
            ? 'The sign-out record could not be loaded, so it is not known whether this analysis has been signed out. Do not treat this report as signed.'
            : signedState === 'loading'
              ? 'Looking up the signed versions…'
              : signedState === 'none'
                ? 'Draft: this NIPT analysis has not been signed out. It is signed out from this report, into the family’s signed record.'
                : `This is the live report, not signed version ${latestSignout?.version}.`}
        </p>
        {latestSignout ? (
          <p className="report-signout-status">
            Signed version {latestSignout.version}
            {latestSignout.report_code ? ` (report code ${latestSignout.report_code})` : ''} was signed
            out by <strong>{latestSignout.signed_out_by}</strong> on{' '}
            {formatUtcMinute(latestSignout.signed_out_at)}: it holds the NIPT results.{' '}
            {signedState === 'checking' ? 'Checking the family’s current data against it… ' : null}
            {signedState === 'matches' ? 'The family’s current data still matches it. ' : null}
            {signedState === 'changed'
              ? `Changed since sign-out: ${describeReportSections(signoutCheck?.changed_sections ?? [])}. `
              : null}
            {signedState === 'unverified'
              ? 'Whether the family’s current data still matches it could not be checked. '
              : null}
            <Link
              to={{ pathname: routePath`/families/${familyId}/report`, search: signedVersionSearch(latestSignout.version) }}
              className="no-print"
            >
              View signed version {latestSignout.version}
            </Link>
          </p>
        ) : null}
        <p className="report-signout-status no-print">
          {LIVE_REPORT_SIGN_OFF_STATEMENT} The family has one signed record: signing out here or from
          the family report freezes the same analysis, with its NIPT results (the fetal fraction, the
          quality checks, the target coverage, and each variant tagged report as this analysis
          classifies it).
        </p>
      </section>

      {signOutError ? (
        <section className="surface-card report-signout-error no-print" role="alert">
          <p className="report-paragraph">
            <strong>Not signed out.</strong> {signOutError}
          </p>
        </section>
      ) : null}
      {signOutDialogs}

      {failedParts.length ? (
        <section className="surface-card report-incomplete no-print" role="alert">
          <p className="report-paragraph">
            <strong>Parts of this report could not be loaded:</strong> {joinWithAnd(failedParts)}.
            A printout says the report is incomplete.{' '}
            <button
              type="button"
              className="button-link"
              onClick={() => {
                if (summaryFailed) void refetchSummary();
                if (coverageFailed) void refetchCoverage();
                if (panelFailed) void refetchPanel();
                if (reportBuild.failed) reportBuild.retry();
              }}
            >
              Retry
            </button>
          </p>
        </section>
      ) : null}

      {listIncomplete ? (
        <section className="surface-card report-incomplete no-print" role="alert">
          <p className="report-paragraph">
            <strong>The candidate list is incomplete:</strong> {incompleteListNotice(extent)}.
            The list says why, and a printout says the report is incomplete.
          </p>
        </section>
      ) : null}

      <section className="surface-card report-intro">
        <p className="report-paragraph">
          This report summarises the monogenic NIPT analysis for family <strong>{familyId}</strong>
          {members.length ? `, comprising ${members.map(memberLabel).join(', ')}` : ''}. It reports
          the estimated fetal fraction, the on-target coverage QC for the interrogated panel, and{' '}
          {candidateCountPhrase} grouped by inferred inheritance.
        </p>
        <p className="report-disclaimer">
          Monogenic NIPT classifications are decision support derived from cell-free DNA and must be
          confirmed by an invasive diagnostic test and a qualified clinical scientist before clinical
          use.
        </p>
      </section>

      <section className="surface-card report-section">
        <h2 className="section-title">Scope</h2>
        <p className="report-paragraph">{scopeLine({ panelId, panel, panelFailed, geneTerms })}</p>
        <DiagnosticPanelLine diagnostic={diagnostic} loadFailed={diagnosticPanelFailed} panelId={panelId} gene={gene} />
        <p className="report-paragraph">
          The candidate list holds every variant in this scope with a call in the cfDNA sample or
          the father&apos;s, except the sites on the recurrent-artifact list of the assay. No other
          filter of the NIPT page applies: not the categories, the inheritance view, the
          confidence, the regions, or the frequency and consequence filters. Sites that fail the
          quality filter are listed too, each flagged with the reason (quality:…).
        </p>
      </section>

      <section className="surface-card report-section">
        <h2 className="section-title">Fetal fraction</h2>
        {ff ? (
          <>
            {ff.ff_computed == null ? (
              <p className="report-paragraph report-disclaimer">
                The fetal fraction was <strong>not estimated</strong>: {ff.n_sites} category-7 site
                {ff.n_sites === 1 ? '' : 's'} are too few. Do not interpret the category calls without it.
              </p>
            ) : null}
            <p className="report-paragraph">
              {ff.ff_computed == null ? (
                'Without an estimate'
              ) : (
                <>
                  The estimated fetal fraction is <strong>{pct(ff.ff_computed)}</strong>
                </>
              )}
              {ff.ff_computed != null && ff.ci_low != null && ff.ci_high != null
                ? ` (95% CI ${pct(ff.ci_low)}–${pct(ff.ci_high)})`
                : ''}
              , derived from {ff.n_sites} category-7 site{ff.n_sites === 1 ? '' : 's'} using the{' '}
              {ff.method} method
              {ff.ff_median != null ? `; the per-site median gives ${pct(ff.ff_median)}` : ''}
              {qc?.fetal_sex.chry_fetal_fraction != null
                ? `; chrY coverage suggests about ${pct(qc.fetal_sex.chry_fetal_fraction)} (indicative: one chrY target)`
                : ''}
              .
            </p>
            {ff.low_confidence ? (
              <p className="report-paragraph report-disclaimer">
                The fetal-fraction estimate is flagged low-confidence; interpret category calls with
                caution.
              </p>
            ) : null}
          </>
        ) : summaryFailed ? (
          <p className="report-paragraph" role="alert">
            The fetal-fraction estimate could not be loaded, and with it any low-confidence
            warning. Do not interpret the category calls without it.
          </p>
        ) : (
          <p className="report-paragraph">No fetal-fraction estimate is available for this family.</p>
        )}
      </section>

      {qc ? (
        <section className="surface-card report-section">
          <h2 className="section-title">Quality checks</h2>
          <p
            className={
              qc.expected_fetal_reads.status === 'fail' ? 'report-paragraph report-disclaimer' : 'report-paragraph'
            }
          >
            <strong>Expected fetal reads ({QC_STATUS_LABEL[qc.expected_fetal_reads.status]}).</strong>{' '}
            {qc.expected_fetal_reads.message} {describeNiptGateBound(qc.expected_fetal_reads)}
            {qc.target_coverage?.fetal_read_depth != null && qc.target_coverage.below_fetal_read_depth != null
              ? ` ${qc.target_coverage.below_fetal_read_depth.toLocaleString()} of ${qc.target_coverage.targets.toLocaleString()} capture targets are below ${depth(
                  qc.target_coverage.fetal_read_depth,
                )}, too thin for it at this fetal fraction.`
              : ''}
          </p>
          <p className="report-paragraph">
            {/* The tokens read as the QC panel on screen reads them. */}
            <strong>
              Fetal sex: {niptFetalSexLabel(qc.fetal_sex.call)} ({QC_STATUS_LABEL[qc.fetal_sex.status as QcStatus]}).
            </strong>{' '}
            The father&apos;s X alleles:{' '}
            {qc.fetal_sex.x_transmitted} seen, {qc.fetal_sex.x_not_transmitted} absent (
            {qc.fetal_sex.paternal_x}); chrY coverage: {niptChryProfileLabel(qc.fetal_sex.chry_profile)}
            {qc.fetal_sex.y_ratio != null ? ` (chrY/autosomes ${qc.fetal_sex.y_ratio.toFixed(3)})` : ''}.
          </p>
          <p className="report-paragraph">
            <strong>Paternity ({QC_STATUS_LABEL[qc.paternity.status]}).</strong> {qc.paternity.message}
          </p>
          <p className="report-paragraph">
            <strong>
              Maternal plasma sample (
              {QC_STATUS_LABEL[qc.plasma_profile_status === 'unknown' ? 'skip' : (qc.plasma_profile_status as QcStatus)]}
              ).
            </strong>{' '}
            {qc.plasma_profile_message}
          </p>
          <p className="report-paragraph">Model: {qc.model.reference}.</p>
        </section>
      ) : null}

      <section className="surface-card report-section">
        <h2 className="section-title">Coverage QC</h2>
        {coverage?.targets ? (
          <>
            <p className="report-paragraph">
              The median depth of the {formatCount(coverage.targets.targets)} capture target
              {coverage.targets.targets === 1 ? '' : 's'} in scope is{' '}
              <strong>{depth(coverage.targets.median_mean)}</strong>;{' '}
              {formatCount(coverage.targets.below_critical)} are below {depth(coverage.targets.critical_mean_depth)} and{' '}
              {formatCount(coverage.targets.incomplete)} have bases without coverage.
            </p>
            {coverage.targets.genes.filter((item) => item.weak_targets > 0 || item.targets === 0).length ? (
              <ul className="report-criteria-list">
                {coverage.targets.genes
                  .filter((item) => item.weak_targets > 0 || item.targets === 0)
                  .map((item) => (
                    <li key={item.gene} className="report-paragraph">
                      <strong>{item.gene}</strong> —{' '}
                      {item.targets === 0
                        ? 'not a capture target'
                        : `${item.weak_targets} of ${item.targets} targets weak (lowest mean ${depth(item.min_mean)})`}
                    </li>
                  ))}
              </ul>
            ) : (
              <p className="report-paragraph">Every target in scope was adequately interrogated.</p>
            )}
            {coverage.targets.fetal_read_depth != null && coverage.targets.below_fetal_read_depth != null ? (
              <>
                <p className="report-paragraph">
                  {formatCount(coverage.targets.below_fetal_read_depth)} of {formatCount(coverage.targets.targets)}{' '}
                  are below {depth(coverage.targets.fetal_read_depth)}, the depth that gives the QC gate&rsquo;s
                  expected fetal reads at this fetal fraction: a fetal-specific allele there is less likely to be
                  found.
                </p>
                {coverage.targets.genes.some((item) => (item.below_fetal_read_depth ?? 0) > 0) ? (
                  <ul className="report-criteria-list">
                    {coverage.targets.genes
                      .filter((item) => (item.below_fetal_read_depth ?? 0) > 0)
                      .map((item) => (
                        <li key={`thin-${item.gene}`} className="report-paragraph">
                          <strong>{item.gene}</strong> — {item.below_fetal_read_depth} of {item.targets} targets below{' '}
                          {depth(coverage.targets?.fetal_read_depth)}
                        </li>
                      ))}
                  </ul>
                ) : null}
              </>
            ) : null}
          </>
        ) : coverage && coverage.target_region_count > 0 ? (
          <>
            <p className="report-paragraph">
              Median on-target coverage is <strong>{depth(coverage.overall_median_on_target)}</strong>{' '}
              across {coverage.target_region_count} target region
              {coverage.target_region_count === 1 ? '' : 's'}.
            </p>
            {/* Each coverage track not read as depth, and why. */}
            {(coverage.coverage_notes ?? []).map((note) => (
              <p key={note} className="report-paragraph">
                {note}
              </p>
            ))}
            {lowCoverage.length ? (
              <>
                <p className="report-paragraph">
                  {lowCoverage.length} of {coverage.target_region_count} panel gene
                  {coverage.target_region_count === 1 ? '' : 's'} were not adequately interrogated
                  (median &lt; {depth(coverage.min_depth)} or incomplete coverage):
                </p>
                <ul className="report-criteria-list">
                  {lowCoverage.map((region) => (
                    <li key={`${region.label}:${region.chr}`} className="report-paragraph">
                      <strong>{region.label}</strong> — {lowCoverageDetail(region)}
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <p className="report-paragraph">
                All {coverage.target_region_count} panel gene
                {coverage.target_region_count === 1 ? '' : 's'} met the coverage QC threshold (≥{' '}
                {depth(coverage.min_depth)}).
              </p>
            )}
          </>
        ) : coverageFailed ? (
          <p className="report-paragraph" role="alert">
            The coverage QC could not be loaded, so it is not known which panel genes were
            adequately interrogated.
          </p>
        ) : (
          <p className="report-paragraph">
            No target regions were available for coverage QC — set a family ROI or gene panel.
          </p>
        )}
      </section>

      {diagnosticPanelFailed || candidatesUnread ? (
        <section className="surface-card report-section report-incomplete" role="alert">
          <h2 className="section-title">Diagnostic candidates</h2>
          <p className="report-paragraph">
            The diagnostic candidates could not be loaded. This is not a report without candidates.{' '}
            {candidatesUnread ? (
              <button
                type="button"
                className="button-link no-print"
                onClick={() => void refetchDiagnosticCandidates()}
              >
                Try again
              </button>
            ) : null}
          </p>
        </section>
      ) : diagnosticCandidates ? (
        <NiptDiagnosticCandidatesSection
          data={diagnosticCandidates}
          scope={
            diagnostic
              ? `the analysis’s diagnostic panel, ${describeDiagnosticPanel(diagnostic)}, as the sign-out freezes it, whatever the scope of the list below.`
              : 'no diagnostic panel is set, so every variant of the analysis; the sign-out asks for a reason.'
          }
          renderVariant={(candidate) => <ReportVariant variant={candidate.variant as unknown as SmallVariant} />}
        />
      ) : null}

      <section className="surface-card report-section">
        <h2 className="section-title">Candidate variants by inheritance</h2>
        {/* Printed with the list: a list that stops part-way through the genome says so. */}
        {listIncomplete ? (
          <p className="report-paragraph report-incomplete-list">
            <strong>This list is incomplete.</strong> {incompleteListStatement(extent)}
          </p>
        ) : null}
        {candidates.length === 0 ? (
          listIncomplete ? null : (
            <p className="report-paragraph">
              No classified candidate variants were returned for this scope.
            </p>
          )
        ) : (
          <>
            {grouped.map((group) => (
              <div key={group.key} className="report-section report-nipt-group">
                {/* A group counts what the report lists, not what the scope holds. */}
                <h3 className="report-subheading">
                  {group.label} ({group.variants.length}
                  {listIncomplete ? ' listed' : ''})
                </h3>
                <p className="report-paragraph">{group.description}</p>
                {group.variants.length ? (
                  group.variants.map((variant) => (
                    <ReportVariant key={variant._id} variant={variant} />
                  ))
                ) : (
                  <p className="report-paragraph report-empty">
                    {listIncomplete ? 'None among the listed variants.' : 'No candidates in this group.'}
                  </p>
                )}
              </div>
            ))}
            {other.length ? (
              <div className="report-section report-nipt-group">
                <h3 className="report-subheading">
                  Other categories ({other.length}
                  {listIncomplete ? ' listed' : ''})
                </h3>
                <p className="report-paragraph">
                  Variants in non-candidate categories (
                  {Array.from(
                    new Set(
                      other.map((variant) =>
                        variant.nipt?.category != null
                          ? CATEGORY_LABELS[variant.nipt.category] || `Category ${variant.nipt.category}`
                          : 'Unclassified',
                      ),
                    ),
                  ).join(', ')}
                  ).
                </p>
                {other.map((variant) => (
                  <ReportVariant key={variant._id} variant={variant} />
                ))}
              </div>
            ) : null}
          </>
        )}
      </section>

      <footer className="surface-card report-footer">
        <p className="report-footer-timestamp">
          Report generated {generatedAt.toISOString().replace('T', ' ').slice(0, 16)} UTC
        </p>
        <ReportSoftwareIdentity reportBuild={reportBuild} />
      </footer>
    </div>
  );
};

export default FamilyNiptReportPage;
