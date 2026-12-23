import React, { useEffect, useMemo, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router';
import { useInfiniteQuery, useQueries, useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import PageState from '../../components/PageState';
import FamilyCaseHeader from './FamilyCaseHeader';
import SignedFamilyReport from './SignedFamilyReport';
import CniptReportSummary from './CniptReportSummary';
import AnalysisSignouts from './AnalysisSignouts';
import SignoutHandover from './SignoutHandover';
import { analysisManifest, useAnnotationManifest } from './AnnotationProvenanceSummary';
import type { ApiClassificationDrift, ApiClinicalAudit } from '../../lib/apiTypes';
import type { HpoAnnotationOut, ReportSignoutListOut } from '../../lib/apiSchema.generated';
import { latestSignoutOf, useReportSignouts, useSignedVersionDownload } from './reportSignoutQueries';
import { useLiveReportSignOut } from './useLiveReportSignOut';
import {
  ANALYSIS_PARAM,
  analysisLabel,
  analysisQuery,
  analysisTypeOf,
  pregnancyAnalyses,
  pregnancyAnalysisOf,
  reportPageAnalyses,
  separatelySignedAnalyses,
  soleAnalysis,
  variantAnalysisOf,
  withAnalysisParam,
} from '../../lib/familyAnalyses';
import {
  describeModuleVersions,
  describeReportSections,
  LIVE_REPORT_SIGN_OFF_STATEMENT,
  parseSignedVersionParam,
  reportViewSearch,
} from './signedReportRecord';
import { splitNotedDrift } from './signedDriftWording';
import { formatResolvedReferenceLabel, useFamilyReference } from '../../lib/reference';
import type {
  FamilyMember,
  FamilySmallVariantPage,
  SmallVariantPage,
} from './smallVariantTypes';
import { REPORT_TAG_KEY } from './smallVariantTags';
import type { StructuralVariantPage } from './structuralVariantSearch';
import { PipelineRunsPanels } from './PipelineSettingsPanel';
import ReportSoftwareIdentity from './ReportSoftwareIdentity';
import { useReportBuild } from '../../lib/appVersion';
import { apiPath, raw } from '../../lib/apiPath';
import { memberLabel, sortFamilyMembersProbandFirst } from '../../lib/familyMembers';
import { formatUtcMinute, joinWithAnd } from '../../lib/format';
import { REPORT_LIST_PAGE_SIZE, reportedListNotice } from './reportedListCompleteness';
import { auditTrailPrintNotice, auditTrailShownNotice, clinicalAuditTrail } from './clinicalAuditTrail';
import { routePath } from '../../lib/routePath';
import type { ApiFamilyParaphaseTable, ApiFamilyRepeatExpansionTable } from '../../lib/apiTypes';
import ReportedFindings, { reportedParaphaseFinding, reportedRepeatFinding } from './ReportedFindings';
import { useFamilyRecord } from '../../lib/useFamilyRecord';
import ReportAuditTrail from './LiveReportAuditTrail';
import ReportDrift from './LiveReportDrift';
import ReviewedVariantChanges from './ReviewedVariantChanges';
import { ReportedSmallVariants, ReportedStructuralVariants } from './LiveReportVariants';
import { uniqueGeneSymbols, type FamilyHpoAnnotation, type GeneProfileResponse } from './liveReportGeneContext';

/**
 * The signed version the Report page opens on: the latest of the analyses it signs out
 * (`reportPageAnalyses`) of a family that holds several, else that of the family's only analysis,
 * or of no analysis for a family that holds none.
 */
const reportPageLatest = (list: ReportSignoutListOut | undefined, metadata: unknown) => {
  const analyses = reportPageAnalyses(metadata);
  if (!analyses.length) return latestSignoutOf(list, soleAnalysis(metadata));
  return (
    analyses
      .map((analysisType) => latestSignoutOf(list, analysisType))
      .filter((entry) => entry !== null)
      .sort((left, right) => right.version - left.version)[0] ?? null
  );
};

/**
 * The live report: current data, and where the case is signed out. Labelled on screen and in
 * print as not the signed version.
 */
const LiveFamilyReport: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const preferredProjectId = useMemo(
    () => new URLSearchParams(location.search).get('project_id') || undefined,
    [location.search],
  );

  const {
    data: family,
    isLoading: familyLoading,
    isError: familyFailed,
    refetch: refetchFamily,
  } = useFamilyRecord(familyId);
  // A reader in the family's projects reads and prints the report and its signed versions,
  // but signs nothing out and does not see the audit trail.
  const readOnly = Boolean(family?.read_only);

  const members = useMemo<FamilyMember[]>(
    () => ((family?.members as FamilyMember[] | undefined) ?? []).filter((m) => m.active !== false),
    [family],
  );

  const {
    speciesName,
    assemblyName,
    assemblyValidated,
    projectId,
    isLoading: referenceLoading,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(family?.projects as string[] | undefined, preferredProjectId);

  const referenceLabel = formatResolvedReferenceLabel(
    { speciesName, assemblyName, isError: referenceFailed },
    'Reference not linked',
  );

  // A family holding several analyses signs each out on its own (the owner's decision of
  // 2026-11-19): this page signs out every one but the monogenic NIPT, which the NIPT report
  // signs out, the analyst choosing which when there are several; a family of one analysis or
  // none is signed out whole (null).
  const heldAnalyses = useMemo(() => separatelySignedAnalyses(family?.metadata), [family]);
  const pageAnalyses = useMemo(() => reportPageAnalyses(family?.metadata), [family]);
  const [chosenAnalysis, setChosenAnalysis] = useState<string | null>(null);

  useEffect(() => {
    setChosenAnalysis(null);
  }, [familyId]);
  // The analysis chosen here, else the one the link names (the sign-out queue's), else the first.
  const signOutAnalysis =
    [chosenAnalysis, new URLSearchParams(location.search).get(ANALYSIS_PARAM), ...pageAnalyses].find(
      (key) => key !== null && pageAnalyses.includes(key),
    ) ?? null;
  const signOutAnalysisLabel = analysisLabel(signOutAnalysis);
  // The analysis whose reported variants and evidence drift the page reads: the one it signs
  // out; of a family whose analyses are all signed out elsewhere (the monogenic NIPTs of several
  // pregnancies), the one its variant pages read (the URL's, else the one imported last). A family
  // with several analyses with variants of their own is never read across them; one of a single
  // analysis, or none, is read whole (null).
  // A family whose analyses are all monogenic NIPTs signs each out on the NIPT report, not here.
  const niptOnlyMultiAnalysis = heldAnalyses.length > 1 && pageAnalyses.length === 0;
  const contentAnalysis =
    signOutAnalysis ??
    (niptOnlyMultiAnalysis
      ? pregnancyAnalysisOf(family?.metadata, 'monogenic_nipt', location.search)
      : variantAnalysisOf(family?.metadata, location.search));

  const variantQueryReady = Boolean(
    familyId && family && (!family.projects?.length || projectId),
  );

  const reportQueryString = useMemo(() => {
    const params = new URLSearchParams();
    params.set('review_tag', REPORT_TAG_KEY);
    // Every reported variant, up to the API's page maximum; a list holding more says so
    // (reportedListNotice) instead of ending without a trace at the page size.
    params.set('page_size', String(REPORT_LIST_PAGE_SIZE));
    if (projectId) params.set('project_id', projectId);
    withAnalysisParam(params, contentAnalysis);
    return params.toString();
  }, [projectId, contentAnalysis]);

  const {
    data: reportPage,
    isLoading: variantsLoading,
    isError,
    refetch: refetchReportVariants,
  } = useQuery<SmallVariantPage>({
    queryKey: ['family', familyId, 'report-variants', reportQueryString],
    enabled: variantQueryReady,
    // Read again each time the report opens: a cached list could predate a review saved on
    // another page, and the sign-out freezes the current one.
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/small-variants?${raw(reportQueryString)}`);
      return res.data as FamilySmallVariantPage;
    },
  });

  const variants = useMemo(() => reportPage?.variants ?? [], [reportPage]);

  const {
    data: structuralReportPage,
    isLoading: structuralLoading,
    isError: structuralFailed,
    refetch: refetchStructural,
  } = useQuery<StructuralVariantPage>({
    queryKey: ['family', familyId, 'report-structural-variants', reportQueryString],
    enabled: variantQueryReady,
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/structural-variants?${raw(reportQueryString)}`);
      return res.data as StructuralVariantPage;
    },
  });
  const structuralVariants = useMemo(
    () => structuralReportPage?.variants ?? [],
    [structuralReportPage],
  );

  // The repeat loci and Paraphase regions marked Report, from the tables their pages read (and
  // share the cache of): their reviews come with the calls.
  const tableParams = projectId ? { project_id: projectId } : undefined;
  const { data: repeatTable, isError: repeatsFailed, refetch: refetchRepeats } = useQuery<ApiFamilyRepeatExpansionTable>({
    queryKey: ['family', familyId, 'repeat-expansions', projectId],
    enabled: variantQueryReady,
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/repeat-expansions`, { params: tableParams }))
        .data as ApiFamilyRepeatExpansionTable,
  });
  const { data: paraphaseTable, isError: paraphaseFailed, refetch: refetchParaphase } = useQuery<ApiFamilyParaphaseTable>({
    queryKey: ['family', familyId, 'paraphase', projectId],
    enabled: variantQueryReady,
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/paraphase`, { params: tableParams }))
        .data as ApiFamilyParaphaseTable,
  });
  const reportedFindings = useMemo(() => {
    // Proband first, as the cards list the calls.
    const order = sortFamilyMembersProbandFirst(members).map((member) => member.sample_id);
    return [
      ...(repeatTable?.loci ?? []).map((row) => reportedRepeatFinding(row, order)),
      ...(paraphaseTable?.genes ?? []).map((gene) => reportedParaphaseFinding(gene, order)),
    ].filter((finding) => finding !== null);
  }, [members, paraphaseTable, repeatTable]);

  const geneSymbols = useMemo(() => {
    const symbols = new Set(uniqueGeneSymbols(variants));
    structuralVariants.forEach((variant) => {
      if (variant.gene?.trim()) symbols.add(variant.gene.trim());
    });
    return Array.from(symbols);
  }, [variants, structuralVariants]);

  const geneProfileQueries = useQueries({
    queries: geneSymbols.map((symbol) => ({
      queryKey: ['gene-profile', symbol, familyId, projectId || null],
      queryFn: async () => {
        const res = await api.get('/genes/profile', {
          params: { symbol, family_id: familyId, project_id: projectId },
        });
        return res.data as GeneProfileResponse;
      },
      staleTime: 5 * 60 * 1000,
    })),
  });

  const geneProfiles = useMemo(() => {
    const map = new Map<string, GeneProfileResponse>();
    geneProfileQueries.forEach((query, index) => {
      if (!query.data) return;
      const requested = geneSymbols[index];
      if (requested) map.set(requested, query.data);
      map.set(query.data.symbol, query.data);
    });
    return map;
  }, [geneProfileQueries, geneSymbols]);
  // A gene whose profile could not be loaded has no description on record as far as this
  // page knows: said as such, not as "no curated description".
  const failedGeneProfiles = useMemo(
    () => new Set(geneSymbols.filter((_symbol, index) => geneProfileQueries[index]?.isError)),
    [geneSymbols, geneProfileQueries],
  );

  const {
    data: hpoAnnotations = [],
    isError: hpoFailed,
    refetch: refetchHpo,
  } = useQuery<FamilyHpoAnnotation[]>({
    queryKey: ['family', familyId, 'hpo'],
    enabled: Boolean(familyId),
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/hpo`);
      return res.data as HpoAnnotationOut[];
    },
  });

  // Provenance footer: which annotation/reference modules + versions backed the report, per
  // analysis (each analysis's data was built with its own).
  const { data: manifest, isError: manifestFailed, refetch: refetchManifest } =
    useAnnotationManifest(familyId);
  const analysisManifests = manifest?.analyses ?? [];
  // The moment the report was produced.
  const generatedAt = useMemo(() => new Date(), []);
  // The build that renders the report, named in its footer (TF-15 §1).
  const reportBuild = useReportBuild();


  // Immutable clinical audit trail (who classified / tagged / annotated what, when), read a
  // page at a time, most recent first. The page says when it shows only the most recent
  // events, on screen and in print, and reads the older ones on request.
  const auditQuery = useInfiniteQuery({
    queryKey: ['family', familyId, 'clinical-audit'],
    // Read once the family says whose it is: the server refuses the trail to a reader.
    enabled: Boolean(familyId && family && !readOnly),
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }) =>
      (
        await api.get(
          apiPath`/families/${familyId}/clinical-audit${raw(
            pageParam ? `?${new URLSearchParams({ before: pageParam })}` : '',
          )}`,
        )
      ).data as ApiClinicalAudit,
    // The next page holds the events recorded before the last one shown.
    getNextPageParam: (lastPage) => {
      const events = lastPage?.events ?? [];
      return lastPage?.has_more && events.length ? events[events.length - 1].id : undefined;
    },
  });
  const auditTrail = useMemo(() => clinicalAuditTrail(auditQuery.data?.pages), [auditQuery.data]);
  // The trail could not be read. An older page that could not be read leaves the events
  // already shown in place, and says so where they are.
  const auditFailed = auditQuery.isError && !auditQuery.isFetchNextPageError;
  const refetchAudit = auditQuery.refetch;

  // Case sign-out: the frozen, versioned, content-hashed report record. This page is never
  // it; a signed version is rendered from its record by SignedFamilyReport. Does the live content
  // below still match the latest signed version of the analysis this page signs out? It says so,
  // and what changed, but even a match does not make this page the signed report. The sign-out and
  // its gates' dialogs are shared with the NIPT report (`useLiveReportSignOut`).
  const {
    signouts,
    signoutsFailed,
    signoutsPending,
    refetchSignouts,
    latestSignout,
    signoutCheck,
    signedState,
    signedNotice,
    signOut: handleSignOut,
    signOutPending,
    signOutError,
    signOutDialogs,
    signOutBlocked,
    handover,
  } = useLiveReportSignOut({
    familyId,
    family,
    signOutAnalysis,
    recordAnalysisOverride: niptOnlyMultiAnalysis ? contentAnalysis : undefined,
    extraSignOutRefusal: niptOnlyMultiAnalysis
      ? 'Monogenic NIPT analyses are signed out on the NIPT report'
      : null,
    signoutsEnabled: true,
    assemblyValidated,
    subject: 'report',
    onSigned: (version) =>
      navigate(
        { search: reportViewSearch(location.search, { version }) },
        { state: { signedOut: { version } } },
      ),
  });

  // The conventional NIPT whose result the report shows: the one signed out, or of a family signed
  // out whole its only one; none for the sign-out of another analysis.
  const cniptAnalysis =
    signOutAnalysis !== null
      ? analysisTypeOf(signOutAnalysis) === 'conventional_nipt'
        ? signOutAnalysis
        : null
      : (pregnancyAnalyses(family?.metadata, 'conventional_nipt')[0] ?? null);

  // Evidence drift: classifications whose backing annotation changed since they
  // were made — a sign-out guardrail against stale interpretations. Of a family with several
  // analyses, each variant's evidence now is read from the callsets of the analysis read.
  const { data: drift, isError: driftFailed, refetch: refetchDrift } = useQuery<ApiClassificationDrift>({
    queryKey: ['family', familyId, 'classification-drift', contentAnalysis],
    enabled: Boolean(familyId) && Boolean(family),
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () =>
      (
        await api.get(apiPath`/families/${familyId}/classification-drift${raw(analysisQuery(contentAnalysis))}`)
      ).data as ApiClassificationDrift,
  });
  // The small variants' drift and the structural variants' / CNVs' drift, in one banner; a
  // ClinVar review status or stars that moved on the same classification apart, as the
  // sign-out does not count it.
  const { counted: smallDrift, noted: notedDrift } = splitNotedDrift(drift?.drifted ?? []);
  const structuralDrift = drift?.structural?.drifted ?? [];
  const driftCount = (drift?.drifted_count ?? 0) + (drift?.structural?.drifted_count ?? 0);

  // Every printout of this page says it is not the signed report: even content that matches
  // the latest signed version is drawn from current data, the gene and phenotype context
  // included, which the signed record does not hold (`signedNotice`).
  // The parts of the report that could not be loaded. Each says so where it belongs, and
  // together they head every printed page, so a printout never reads as complete with
  // those sections as "none".
  const failedParts = [
    failedGeneProfiles.size
      ? `the description${failedGeneProfiles.size === 1 ? '' : 's'} of ${joinWithAnd(Array.from(failedGeneProfiles))}`
      : null,
    hpoFailed ? 'the family’s HPO terms' : null,
    driftFailed ? 'the evidence-drift check' : null,
    auditFailed ? 'the audit trail' : null,
    manifestFailed ? 'the annotation provenance' : null,
    repeatsFailed ? 'the repeat locus calls' : null,
    paraphaseFailed ? 'the Paraphase results' : null,
    // A printout that cannot name the build that produced it is not complete either.
    reportBuild.failed ? 'the software version' : null,
  ].filter((part): part is string => Boolean(part));
  const retryFailedParts = () => {
    geneProfileQueries.forEach((query) => {
      if (query.isError) void query.refetch();
    });
    if (hpoFailed) void refetchHpo();
    if (driftFailed) void refetchDrift();
    if (auditFailed) void refetchAudit();
    if (manifestFailed) void refetchManifest();
    if (reportBuild.failed) reportBuild.retry();
    if (repeatsFailed) void refetchRepeats();
    if (paraphaseFailed) void refetchParaphase();
  };
  const incompleteNotice = failedParts.length
    ? `Incomplete — ${joinWithAnd(failedParts)} could not be loaded, so this printout does not show the whole report.`
    : null;
  // A list of reported variants is not the whole list when the search behind it read a
  // capped candidate window, or when it holds more variants than the page it came in:
  // said on screen and in print, so a printed report cannot pass for the whole list.
  const reportListNotice = reportedListNotice([
    { label: 'small variants', page: reportPage },
    { label: 'structural variants', page: structuralReportPage },
  ]);
  // Nor can a printed audit trail that shows only its most recent events: it says so in
  // place, and at the top of every printed page.
  const auditShownNotice = auditTrailShownNotice(auditTrail);
  const auditListNotice = auditTrailPrintNotice(auditTrail);
  const printNotice =
    [incompleteNotice, reportListNotice, auditListNotice, signedNotice].filter(Boolean).join(' ') || null;

  // The frozen record itself, as stored at sign-out.
  const { download: downloadSignedVersion, error: downloadError } = useSignedVersionDownload(
    familyId ?? '',
  );

  const presentHpoTerms = useMemo(() => {
    const byId = new Map<string, string>();
    hpoAnnotations
      .filter((annotation) => annotation.status === 'present')
      .forEach((annotation) => byId.set(annotation.hpo_id, annotation.label));
    return byId;
  }, [hpoAnnotations]);

  if (!familyId) {
    return <PageState kicker="Report" title="Family not specified" />;
  }

  if (
    familyLoading ||
    (variantQueryReady && (variantsLoading || structuralLoading)) ||
    referenceLoading
  ) {
    return (
      <PageState
        loading
        kicker="Report"
        title="Preparing the family report"
        message="Gathering reported variants, gene context and phenotype data."
      />
    );
  }

  // Without the family the report queries never run: the page says so, never a report of
  // 0 small and 0 structural variants.
  if (familyFailed) {
    return (
      <PageState
        kicker="Report"
        title="Report could not be loaded"
        message="The family could not be loaded, so the report cannot be prepared. This is not a report without variants."
        action={
          <button type="button" className="button-secondary" onClick={() => void refetchFamily()}>
            Retry
          </button>
        }
      />
    );
  }

  // The project catalogue failed. The reported variants are read within the family's
  // project, so without it the report would render with none.
  if (referenceFailed || !variantQueryReady) {
    return (
      <PageState
        kicker="Report"
        title="Report could not be prepared"
        message="The family's project, and with it the reference assembly, could not be loaded, so the reported variants cannot be retrieved. This is not a report without variants."
        action={
          <div className="inline-actions">
            <button type="button" className="button-secondary" onClick={retryReference}>
              Retry
            </button>
            <Link to={routePath`/families/${familyId}`} className="button-secondary">
              Back to family
            </Link>
          </div>
        }
      />
    );
  }

  // Either list of reported variants that failed stops the report: the SVs never drop out of
  // it unnoticed, nor does the introduction count none.
  if (isError || structuralFailed) {
    return (
      <PageState
        kicker="Report"
        title="Report could not be loaded"
        message={`The reported ${isError ? 'small' : 'structural'} variants for this family could not be retrieved. This is not a report without them.`}
        action={
          <div className="inline-actions">
            <button
              type="button"
              className="button-secondary"
              onClick={() => {
                if (isError) void refetchReportVariants();
                if (structuralFailed) void refetchStructural();
              }}
            >
              Retry
            </button>
            <Link to={routePath`/families/${familyId}`} className="button-secondary">
              Back to family
            </Link>
          </div>
        }
      />
    );
  }

  return (
    <div className="page-shell report-page space-y-6">
      {printNotice ? (
        // Printed at the top of every page that is not the verified signed record, so a
        // printout can never pass for the signed report.
        <p className="report-print-notice print-only">{printNotice}</p>
      ) : null}
      <FamilyCaseHeader
        assemblyScope={{
          name: assemblyName,
          validated: assemblyValidated,
          unavailable: referenceFailed,
          onRetry: retryReference,
        }}
        kicker={
          latestSignout
            ? 'Clinical report — live, not the signed version'
            : signoutsFailed || signoutsPending
              ? 'Clinical report — live'
              : 'Clinical report — draft, not signed'
        }
        familyId={familyId ?? ''}
        family={family}
        projectId={projectId}
        // The species too: the printed report names the reference it was read against, and
        // this line is the only place it says the species.
        assemblyLabel={referenceLabel}
        current="report"
        className="report-header"
        actions={
          <div className="report-header-actions no-print">
            <button type="button" className="form-button" onClick={() => window.print()}>
              Print report
            </button>
            {pageAnalyses.length > 1 ? (
              <span className="report-header-label" aria-hidden="true">
                Analysis to sign out
              </span>
            ) : null}
            {pageAnalyses.length > 1 ? (
              <select
                aria-label="Analysis to sign out"
                value={signOutAnalysis ?? ''}
                // The answer of a sign-out is shown for the analysis chosen: it stays chosen meanwhile.
                disabled={signOutPending}
                onChange={(event) => setChosenAnalysis(event.target.value)}
              >
                {pageAnalyses.map((analysisType) => (
                  <option key={analysisType} value={analysisType}>
                    {analysisLabel(analysisType) ?? analysisType}
                  </option>
                ))}
              </select>
            ) : null}
            <button
              type="button"
              className="form-button"
              onClick={handleSignOut}
              // Not to a reader, nor off the validated scope, nor while the
              // sign-out record is unknown: the rule the NIPT page offers it by too.
              disabled={signOutPending || signOutBlocked !== null}
              title={signOutBlocked ?? undefined}
            >
              {signOutPending
                ? 'Signing out…'
                : signOutAnalysisLabel
                  ? latestSignout
                    ? `Amend sign-out of the ${signOutAnalysisLabel}`
                    : `Sign out the ${signOutAnalysisLabel}`
                  : latestSignout
                    ? 'Amend sign-out'
                    : 'Sign out report'}
            </button>
            {niptOnlyMultiAnalysis ? (
              <Link
                to={routePath`/families/${familyId}/nipt/report${raw(analysisQuery(contentAnalysis))}`}
                className="button-secondary"
              >
                Open NIPT report
              </Link>
            ) : null}
          </div>
        }
      />

      {signOutError ? (
        <section className="surface-card report-signout-error no-print" role="alert">
          <p className="report-paragraph">
            <strong>Not signed out.</strong> {signOutError}
          </p>
        </section>
      ) : null}

      {signOutDialogs}

      {familyId && handover ? <SignoutHandover key={handover.analysis} familyId={familyId} {...handover} /> : null}

      {signoutsFailed ? (
        <section className="surface-card report-signout report-signout-unknown" role="alert">
          <p className="report-signout-line">
            <strong>The sign-out record could not be loaded,</strong> so it is not known whether this
            report has been signed out. Do not treat this page as a draft or as the signed report.{' '}
            <button type="button" className="button-link no-print" onClick={() => void refetchSignouts()}>
              Retry
            </button>
          </p>
        </section>
      ) : null}

      {reportListNotice ? (
        <section className="surface-card report-incomplete no-print" role="alert">
          <p className="report-paragraph">{reportListNotice}</p>
        </section>
      ) : null}

      {failedParts.length ? (
        <section className="surface-card report-incomplete no-print" role="alert">
          <p className="report-paragraph">
            <strong>Parts of this report could not be loaded:</strong> {joinWithAnd(failedParts)}.
            Each is marked where it belongs, and a printout says the report is incomplete.{' '}
            <button type="button" className="button-link" onClick={retryFailedParts}>
              Retry
            </button>
          </p>
        </section>
      ) : null}

      {latestSignout ? (
        // The latest signed version, next to what this page is: never that version, only a
        // comparison with it. The version itself is rendered from its record.
        <section
          className={`surface-card report-signout report-signout-${
            signedState === 'matches' ? 'live' : signedState
          }`}
          role={signedState === 'changed' || signedState === 'unverified' ? 'alert' : undefined}
        >
          <p className="report-signout-line">
            This is the live report, not signed version {latestSignout.version}
            {signOutAnalysisLabel ? ` of the ${signOutAnalysisLabel}` : ''}.
          </p>
          <p className="report-signout-status">
            Signed version {latestSignout.version}
            {latestSignout.report_code ? ` (report code ${latestSignout.report_code})` : ''} was
            signed out by <strong>{latestSignout.signed_out_by}</strong> on{' '}
            {formatUtcMinute(latestSignout.signed_out_at)}.{' '}
            {signedState === 'checking'
              ? `Checking this page against signed version ${latestSignout.version}…`
              : null}
            {signedState === 'matches'
              ? heldAnalyses.length > 1 && signOutAnalysisLabel
                ? // The page shows every analysis's data; the record holds the one analysis's only.
                  `The ${signOutAnalysisLabel} data on this page still match signed version ${latestSignout.version}, ` +
                  `which holds the ${signOutAnalysisLabel} data only: the other analyses’ data this page shows are not part of it.`
                : `This page still matches signed version ${latestSignout.version}.`
              : null}
            {signedState === 'changed' ? (
              <>
                <strong>⚠ Changed since sign-out:</strong>{' '}
                {describeReportSections(signoutCheck)}. This page shows the current state, not
                signed version {latestSignout.version} — sign out again to issue a new version.
              </>
            ) : null}
            {signedState === 'unverified'
              ? `This page could not be checked against signed version ${latestSignout.version} — treat it as unsigned.`
              : null}
          </p>
          <p className="report-signout-actions no-print">
            <Link
              to={{ search: reportViewSearch(location.search, { version: latestSignout.version }) }}
              className="button-secondary"
            >
              View signed version {latestSignout.version}
            </Link>{' '}
            <button
              type="button"
              className="button-secondary"
              onClick={() => void downloadSignedVersion(latestSignout.version)}
            >
              Download signed version {latestSignout.version} (JSON)
            </button>
            {downloadError ? (
              <span className="report-signout-download-error" role="alert">
                {' '}
                {downloadError.message}
              </span>
            ) : null}
          </p>
        </section>
      ) : null}

      {familyId && heldAnalyses.length ? (
        <AnalysisSignouts
          familyId={familyId}
          analyses={heldAnalyses}
          signouts={signouts}
          versionLink={(version) => ({ search: reportViewSearch(location.search, { version }) })}
          signedOutOn={(analysis) =>
            analysisTypeOf(analysis) === 'monogenic_nipt' ? (
              <>
                It is signed out on the{' '}
                <Link
                  to={{
                    pathname: routePath`/families/${familyId}/nipt/report`,
                    search: withAnalysisParam(new URLSearchParams(location.search), analysis).toString(),
                  }}
                >
                  NIPT report
                </Link>
                .
              </>
            ) : null
          }
        />
      ) : null}

      <section className="surface-card report-intro">
        <p className="report-paragraph">
          This report summarises {variants.length} small variant
          {variants.length === 1 ? '' : 's'} and {structuralVariants.length} structural variant
          {structuralVariants.length === 1 ? '' : 's'} selected for reporting (tagged{' '}
          <strong>report</strong>) in family <strong>{familyId}</strong>
          {members.length ? `, comprising ${members.map(memberLabel).join(', ')}` : ''}. Each variant
          is described together with its consequence and the ACMG/AMP criteria that motivated its
          selection.
        </p>
        <p className="report-disclaimer">
          ACMG/AMP classifications are decision support and must be confirmed by a qualified clinical
          scientist before clinical use.
        </p>
        <p className="report-disclaimer">{LIVE_REPORT_SIGN_OFF_STATEMENT}</p>
      </section>

      {familyId && cniptAnalysis !== null ? (
        <CniptReportSummary
          familyId={familyId}
          projectId={projectId}
          analysis={pregnancyAnalyses(family?.metadata, 'conventional_nipt').length > 1 ? cniptAnalysis : null}
        />
      ) : null}

      <ReportDrift
        failed={driftFailed}
        drift={drift}
        count={driftCount}
        small={smallDrift}
        noted={notedDrift}
        structural={structuralDrift}
      />

      {familyId ? <ReviewedVariantChanges familyId={familyId} analysis={contentAnalysis} /> : null}

      {variants.length === 0 && structuralVariants.length === 0 ? (
        <section className="surface-card report-empty">
          <p className="report-paragraph">
            No variants are currently tagged for reporting. Tag variants with the{' '}
            <strong>Report</strong> chip on the small-variant or structural-variant table to
            include them here.
          </p>
        </section>
      ) : (
        <>
        <ReportedSmallVariants
          variants={variants}
          members={members}
          geneProfiles={geneProfiles}
          failedGeneProfiles={failedGeneProfiles}
          presentHpoTerms={presentHpoTerms}
          hpoFailed={hpoFailed}
        />
        <ReportedStructuralVariants
          variants={structuralVariants}
          geneProfiles={geneProfiles}
          failedGeneProfiles={failedGeneProfiles}
          presentHpoTerms={presentHpoTerms}
          hpoFailed={hpoFailed}
        />
        </>
      )}

      <ReportedFindings
        findings={reportedFindings}
        unavailable={[
          ...(repeatsFailed ? ['the repeat locus calls'] : []),
          ...(paraphaseFailed ? ['the Paraphase results'] : []),
        ]}
      />

      <ReportAuditTrail
        readOnly={readOnly}
        failed={auditFailed}
        trail={auditTrail}
        shownNotice={auditShownNotice}
        query={auditQuery}
      />

      <PipelineRunsPanels familyId={familyId} metadata={family?.metadata} variant="report" analysis={signOutAnalysis} />

      <footer className="surface-card report-footer">
        <p className="report-footer-timestamp">
          Report generated {generatedAt.toISOString().replace('T', ' ').slice(0, 16)} UTC
        </p>
        <ReportSoftwareIdentity reportBuild={reportBuild} />
        {manifestFailed || analysisManifests.length <= 1 ? (
          <p className="report-footer-versions">
            <span className="report-footer-label">Modules &amp; versions:</span>{' '}
            {manifestFailed
              ? 'could not be loaded'
              : (describeModuleVersions(analysisManifest(manifest, null)?.modules ?? []) ??
                'not recorded for this family')}
          </p>
        ) : (
          // Each analysis's own versions: the page shows every analysis's data, each built with its
          // own, and a sign-out of one freezes that analysis's.
          analysisManifests.map((entry) => (
            <p key={entry.analysis_type ?? ''} className="report-footer-versions">
              <span className="report-footer-label">
                Modules &amp; versions ({analysisLabel(entry.analysis_type) ?? entry.analysis_type}):
              </span>{' '}
              {describeModuleVersions(entry.modules) ?? 'not recorded for this analysis'}
            </p>
          ))
        )}
      </footer>
    </div>
  );
};

/**
 * The family report. A case that has been signed out opens on its latest signed version,
 * rendered from the frozen record; `?version=N` opens signed version N and `?view=live` the
 * live report, which is where the case is signed out. A case never signed out opens on the
 * live report, a draft.
 */
const FamilyReportPage: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const location = useLocation();
  const params = useMemo(() => new URLSearchParams(location.search), [location.search]);
  const signouts = useReportSignouts(familyId);
  // Which analyses this page signs out: the latest signed version it opens on is theirs.
  const familyRecord = useFamilyRecord(familyId);

  if (!familyId) {
    return <PageState kicker="Report" title="Family not specified" />;
  }
  const projectId = params.get('project_id') || undefined;
  const versionParam = params.get('version');
  if (versionParam !== null) {
    const version = parseSignedVersionParam(versionParam);
    if (version === null) {
      return (
        <PageState
          kicker="Report"
          title="Not a signed version"
          message={`“${versionParam}” is not the number of a signed version.`}
          action={
            <Link to={{ search: reportViewSearch(location.search, 'live') }} className="button-secondary">
              Open the live report
            </Link>
          }
        />
      );
    }
    return <SignedFamilyReport familyId={familyId} version={version} projectId={projectId} />;
  }
  if (params.get('view') !== 'live') {
    // Only until the first answer. A refetch (the live report's own, after a failure) must not
    // swap the page back to this state: it would unmount the report that asked, over and over.
    if (!signouts.isFetched || !familyRecord.isFetched) {
      return (
        <PageState
          loading
          kicker="Report"
          title="Preparing the family report"
          message="Looking up the signed versions."
        />
      );
    }
    const latest = reportPageLatest(signouts.data, familyRecord.data?.metadata);
    if (latest) {
      return <SignedFamilyReport familyId={familyId} version={latest.version} projectId={projectId} />;
    }
  }
  // Never signed out, or the sign-out record could not be loaded: the live report says which.
  return <LiveFamilyReport />;
};

export default FamilyReportPage;
