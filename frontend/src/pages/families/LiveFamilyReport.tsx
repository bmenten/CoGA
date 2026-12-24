import React, { useMemo } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';
import { useQuery } from '@tanstack/react-query';

import PageState from '../../components/PageState';
import api from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import type { ApiClassificationDrift } from '../../lib/apiTypes';
import { useReportBuild } from '../../lib/appVersion';
import {
  analysisLabel,
  analysisQuery,
  analysisTypeOf,
  pregnancyAnalyses,
  soleAnalysis,
  withAnalysisParam,
} from '../../lib/familyAnalyses';
import { memberLabel } from '../../lib/familyMembers';
import { joinWithAnd } from '../../lib/format';
import { formatResolvedReferenceLabel, useFamilyReference } from '../../lib/reference';
import { requestedPanelAnalyses } from '../../lib/requestedPanels';
import { routePath } from '../../lib/routePath';
import { useFamilyRecord } from '../../lib/useFamilyRecord';
import AnalysisSignouts from './AnalysisSignouts';
import { useAnnotationManifest } from './AnnotationProvenanceSummary';
import { auditTrailPrintNotice } from './clinicalAuditTrail';
import CniptReportSummary from './CniptReportSummary';
import EmbryoResultsCard from './EmbryoResultsCard';
import FamilyCaseHeader from './FamilyCaseHeader';
import LiveReportActions from './LiveReportActions';
import ReportAuditTrail from './LiveReportAuditTrail';
import ReportDrift from './LiveReportDrift';
import LiveReportFooter from './LiveReportFooter';
import { failedPart } from './liveReportParts';
import { LIVE_REPORT_SIGN_OFF_STATEMENT } from './liveReportSignedState';
import LiveReportSignedVersion from './LiveReportSignedVersion';
import { ReportedSmallVariants, ReportedStructuralVariants } from './LiveReportVariants';
import { PipelineRunsPanels } from './PipelineSettingsPanel';
import PregnancyLine from './PregnancyLine';
import ReportedFindings from './ReportedFindings';
import { reportedListNotice } from './reportedListCompleteness';
import { useSignedVersionDownload } from './reportSignoutQueries';
import { reportViewSearch } from './reportViews';
import { ReportMarkedSearches } from './MarkedSearchPanels';
import ReportRequestedPanels from './ReportRequestedPanels';
import ReviewedVariantChanges from './ReviewedVariantChanges';
import SignoutHandover from './SignoutHandover';
import type { FamilyMember } from './smallVariantTypes';
import UnansweredLoci from './UnansweredLoci';
import { useAnalysisPregnancy } from './useAnalysisPregnancy';
import { useClinicalAuditTrail } from './useClinicalAuditTrail';
import { useLiveReportSignOut } from './useLiveReportSignOut';
import { useReportEmbryoResults } from './useReportEmbryoResults';
import { useReportedFindings } from './useReportedFindings';
import { useReportedVariants } from './useReportedVariants';
import { useReportGeneContext } from './useReportGeneContext';
import { useReportPageAnalysis } from './useReportPageAnalysis';

/**
 * The live report: current data, and where the case is signed out. Labelled on screen and in
 * print as not the signed version.
 */
const LiveFamilyReport: React.FC<{ familyId: string }> = ({ familyId }) => {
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

  const {
    heldAnalyses,
    pageAnalyses,
    signOutAnalysis,
    chooseAnalysis,
    contentAnalysis,
    reportAnalysis,
    niptOnlyMultiAnalysis,
    cniptAnalysis,
    holdsEmbryoResults,
  } = useReportPageAnalysis(familyId, family?.metadata, location.search);
  const pregnancy = useAnalysisPregnancy(familyId, reportAnalysis);

  const variantQueryReady = Boolean(family && (!family.projects?.length || projectId));
  const { small, structural } = useReportedVariants({
    familyId,
    projectId,
    analysis: contentAnalysis,
    enabled: variantQueryReady,
  });
  const variants = useMemo(() => small.data?.variants ?? [], [small.data]);
  const structuralVariants = useMemo(() => structural.data?.variants ?? [], [structural.data]);
  const reportedFindings = useReportedFindings({ familyId, projectId, members, enabled: variantQueryReady });
  const embryoResults = useReportEmbryoResults(family, holdsEmbryoResults);
  const geneContext = useReportGeneContext({ familyId, projectId, variants, structuralVariants });

  // Provenance footer: which annotation/reference modules + versions backed the report, per
  // analysis (each analysis's data was built with its own).
  const manifest = useAnnotationManifest(familyId);
  // The moment the report was produced.
  const generatedAt = useMemo(() => new Date(), []);
  // The build that renders the report, named in its footer (TF-15 §1).
  const reportBuild = useReportBuild();

  // Read once the family says whose it is: the server refuses the trail to a reader.
  const audit = useClinicalAuditTrail(familyId, Boolean(family && !readOnly));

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
    signOut,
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

  // Evidence drift: classifications whose backing annotation changed since they
  // were made — a sign-out guardrail against stale interpretations. Of a family with several
  // analyses, each variant's evidence now is read from the callsets of the analysis read.
  const drift = useQuery<ApiClassificationDrift>({
    queryKey: ['family', familyId, 'classification-drift', contentAnalysis],
    enabled: Boolean(family),
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async () =>
      (
        await api.get(apiPath`/families/${familyId}/classification-drift${raw(analysisQuery(contentAnalysis))}`)
      ).data as ApiClassificationDrift,
  });

  const failedParts = [
    ...failedPart('what is stated of the pregnancy', pregnancy),
    ...geneContext.failedParts,
    ...failedPart('the evidence-drift check', drift),
    ...failedPart('the audit trail', { isError: audit.failed, refetch: audit.query.refetch }),
    ...failedPart('the annotation provenance', manifest),
    ...reportedFindings.failedParts,
    ...embryoResults.failedParts,
    // A printout that cannot name the build that produced it is not complete either.
    ...failedPart('the software version', { isError: reportBuild.failed, refetch: reportBuild.retry }),
  ];
  const failedPartNames = joinWithAnd(failedParts.map((part) => part.name));
  const incompleteNotice = failedParts.length
    ? `Incomplete — ${failedPartNames} could not be loaded, so this printout does not show the whole report.`
    : null;
  // A list of reported variants is not the whole list when the search behind it read a
  // capped candidate window, or when it holds more variants than the page it came in:
  // said on screen and in print, so a printed report cannot pass for the whole list.
  const reportListNotice = reportedListNotice([
    { label: 'small variants', page: small.data },
    { label: 'structural variants', page: structural.data },
  ]);
  // Every printout of this page says it is not the signed report: even content that matches
  // the latest signed version is drawn from current data, the gene and phenotype context
  // included, which the signed record does not hold (`signedNotice`). Nor can a printed audit
  // trail that shows only its most recent events pass for the whole: it says so in place, and
  // at the top of every printed page.
  const printNotice =
    [incompleteNotice, reportListNotice, auditTrailPrintNotice(audit.trail), signedNotice].filter(Boolean).join(' ') ||
    null;

  // The frozen record itself, as stored at sign-out.
  const { download: downloadSignedVersion, error: downloadError } = useSignedVersionDownload(familyId);

  if (
    familyLoading ||
    (variantQueryReady && (small.isLoading || structural.isLoading)) ||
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
  if (small.isError || structural.isError) {
    return (
      <PageState
        kicker="Report"
        title="Report could not be loaded"
        message={`The reported ${small.isError ? 'small' : 'structural'} variants for this family could not be retrieved. This is not a report without them.`}
        action={
          <div className="inline-actions">
            <button
              type="button"
              className="button-secondary"
              onClick={() => {
                if (small.isError) void small.refetch();
                if (structural.isError) void structural.refetch();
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
        familyId={familyId}
        family={family}
        projectId={projectId}
        // The species too: the printed report names the reference it was read against, and
        // this line is the only place it says the species.
        assemblyLabel={referenceLabel}
        current="report"
        className="report-header"
        actions={
          <LiveReportActions
            analyses={pageAnalyses}
            signOutAnalysis={signOutAnalysis}
            onChooseAnalysis={chooseAnalysis}
            signed={latestSignout !== null}
            onSignOut={signOut}
            signOutPending={signOutPending}
            signOutBlocked={signOutBlocked}
            niptReportRoute={
              niptOnlyMultiAnalysis
                ? routePath`/families/${familyId}/nipt/report${raw(analysisQuery(contentAnalysis))}`
                : null
            }
          />
        }
      />

      <PregnancyLine familyId={familyId} analysis={reportAnalysis} readOnly={readOnly} />

      {signOutError ? (
        <section className="surface-card report-signout-error no-print" role="alert">
          <p className="report-paragraph">
            <strong>Not signed out.</strong> {signOutError}
          </p>
        </section>
      ) : null}

      {signOutDialogs}

      {handover ? <SignoutHandover key={handover.analysis} familyId={familyId} {...handover} /> : null}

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
            <strong>Parts of this report could not be loaded:</strong> {failedPartNames}.
            Each is marked where it belongs, and a printout says the report is incomplete.{' '}
            <button
              type="button"
              className="button-link"
              onClick={() => failedParts.forEach((part) => part.retry())}
            >
              Retry
            </button>
          </p>
        </section>
      ) : null}

      {latestSignout ? (
        <LiveReportSignedVersion
          signout={latestSignout}
          state={signedState}
          check={signoutCheck}
          analysisLabel={analysisLabel(signOutAnalysis)}
          severalAnalyses={heldAnalyses.length > 1}
          onDownload={(version) => void downloadSignedVersion(version)}
          downloadError={downloadError?.message ?? null}
        />
      ) : null}

      {heldAnalyses.length ? (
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

      {cniptAnalysis !== null ? (
        <CniptReportSummary
          familyId={familyId}
          projectId={projectId}
          analysis={pregnancyAnalyses(family?.metadata, 'conventional_nipt').length > 1 ? cniptAnalysis : null}
        />
      ) : null}

      {/* The answer a sign-out freezes, with the calls of its own page. */}
      {family && embryoResults.shown ? <EmbryoResultsCard family={family} readOnly /> : null}

      <ReportDrift failed={drift.isError} drift={drift.data} />

      <ReviewedVariantChanges familyId={familyId} analysis={contentAnalysis} />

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
          <ReportedSmallVariants variants={variants} members={members} {...geneContext.context} />
          <ReportedStructuralVariants variants={structuralVariants} {...geneContext.context} />
        </>
      )}

      <ReportedFindings
        findings={reportedFindings.findings}
        unavailable={reportedFindings.failedParts.map((part) => part.name)}
      >
        {reportedFindings.repeatTable ? (
          <UnansweredLoci kind="repeat" unanswered={reportedFindings.repeatTable.unanswered ?? null} />
        ) : null}
        {reportedFindings.paraphaseTable ? (
          <UnansweredLoci kind="paraphase" unanswered={reportedFindings.paraphaseTable.unanswered ?? null} />
        ) : null}
      </ReportedFindings>

      <ReportMarkedSearches familyId={familyId} analysis={contentAnalysis} projectId={projectId} readOnly={readOnly} />

      {family && requestedPanelAnalyses(family).includes(contentAnalysis ?? soleAnalysis(family.metadata)) ? (
        <ReportRequestedPanels familyId={familyId} analysis={contentAnalysis} projectId={projectId} />
      ) : null}

      <ReportAuditTrail readOnly={readOnly} {...audit} />

      <PipelineRunsPanels familyId={familyId} metadata={family?.metadata} variant="report" analysis={signOutAnalysis} />

      <LiveReportFooter
        generatedAt={generatedAt}
        reportBuild={reportBuild}
        manifest={manifest.data}
        manifestFailed={manifest.isError}
      />
    </div>
  );
};

export default LiveFamilyReport;
