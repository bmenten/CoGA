import React from 'react';
import ReportedFindings, { signedCallStatus, signedReportedFinding } from './ReportedFindings';
import { Link, useLocation } from 'react-router';
import { formatSoftwareVersion, useReportBuild } from '../../lib/appVersion';
import { isNotFoundError } from '../../lib/errorMessage';
import PageState from '../../components/PageState';
import FamilyPageHeader from './FamilyPageHeader';
import SignedMembersSection from './SignedMembersSection';
import SignedQuestionSection from './SignedQuestionSection';
import SignedVersionChanges from './SignedVersionChanges';
import { describeAmendment } from './amendment';
import SignedKnownPathogenicSection from './SignedKnownPathogenicSection';
import SignedRequestedPanelsSection from './SignedRequestedPanelsSection';
import SignedSearchesSection from './SignedSearchesSection';
import SignedSecondHitsSection from './SignedSecondHitsSection';
import SignedUnreportedSection from './SignedUnreportedSection';
import ReportSoftwareIdentity from './ReportSoftwareIdentity';
import { plural } from '../../lib/countOf';
import { formatUtcMinute, joinWithAnd } from '../../lib/format';
import { analysisLabel } from '../../lib/familyAnalyses';
import { NOT_A_PATIENT } from '../../lib/familyPurpose';
import {
  importedAnalysisWords,
  pendingDatasets,
  unfinishedWriter,
  WRITER_LABELS,
  type FamilyImportUnfinished,
} from '../../components/ImportIncompleteBanner';
import {
  latestSignoutOf,
  useReportSignoutCheck,
  useReportSignouts,
  useSignedVersion,
  useSignedVersionDownload,
} from './reportSignoutQueries';
import { describeReportSections } from './reportContentSections';
import { reportViewSearch } from './reportViews';
import { FINDING_DRIFT_WORDS, FINDING_NOUN } from './signedFindingWording';
import { describeModuleVersions } from './signedReferenceWording';
import {
  ANALYTICAL_SIGN_OFF_STATEMENT,
  parseSignedReport,
  type SignedAcknowledgement,
} from './signedReportRecord';
import {
  describeSignedDrift,
  describeSignedStructuralDrift,
  splitNotedDrift,
} from './signedDriftWording';
import { qcStatusLabel } from './signedQcWording';
import {
  AnalysisSections,
  SignedChecks,
  describeCoverageTracksLine,
  describeReferenceDataLine,
} from './SignedAnalysisSections';
import { CniptResults, NiptResults, SignedPregnancy } from './SignedNiptSections';
import { SmallVariantCard, StructuralVariantCard } from './SignedVariantCards';

// What the live report shows around each reported variant and the signed record does not
// hold. The signed view leaves these out and says so; it never fills them in from live data.
const NOT_IN_RECORD: string[] = [
  'the population frequency and the in silico predictions the live report shows',
  'the segregation in the family',
  'the gene description, its associated conditions and its gene panels',
  'the overlap of the phenotype (HPO) terms with the gene',
  'the clinical audit trail and the analysis pipeline settings',
];

export const acknowledgementLine = (acknowledgement: SignedAcknowledgement) =>
  acknowledgement.acknowledged
    ? `Signed out over it, with the reason: ${acknowledgement.reason || 'no reason recorded'}.`
    : null;

/**
 * An import that had begun writing the family and not finished when the version was signed;
 * a single-file upload or a deletion that had not finished, named by its frozen key.
 */
export const describeSignedUnfinished = (entry: FamilyImportUnfinished): string => {
  const pending = pendingDatasets(entry);
  const writer = unfinishedWriter(entry.key);
  if (writer !== 'import') {
    return `${WRITER_LABELS[writer]} (begun ${formatUtcMinute(entry.at)}) had not finished${
      pending.length ? `: ${joinWithAnd(pending)} may have been partly written or missing` : ''
    }.`;
  }
  if (entry.wholeFamily) {
    // A failed overwrite whose restore did not finish, as the record froze it.
    return `An import${importedAnalysisWords(entry.analysisType)} (begun ${formatUtcMinute(entry.at)})${
      entry.jobId ? `, import job ${entry.jobId},` : ''
    } had failed, and putting the family’s data back had not finished${
      pending.length
        ? `: ${joinWithAnd(pending)} may have been partly written or missing, whichever import or upload wrote ${
            pending.length === 1 ? 'it' : 'them'
          }`
        : ''
    }.`;
  }
  return `An import${importedAnalysisWords(entry.analysisType)} (begun ${formatUtcMinute(entry.at)})${
    entry.jobId ? `, import job ${entry.jobId},` : ''
  } had begun writing the family’s data and had not finished${
    pending.length
      ? `: ${joinWithAnd(pending)} may have been partly written or missing${
          entry.finishedDatasets.length ? ` (${joinWithAnd(entry.finishedDatasets)} had finished)` : ''
        }`
      : ''
  }.`;
};

/**
 * A signed version of the family report, rendered from its frozen record alone (REQ-TRACE-007,
 * TF-06 H9): what was signed, with its version, date, signer and content hash. Where the
 * record lacks something the live report shows, the page says so; nothing is read from the
 * family's current data, and Print prints this view.
 */
const SignedFamilyReport: React.FC<{ familyId: string; version: number; projectId?: string }> = ({
  familyId,
  version,
  projectId,
}) => {
  const location = useLocation();
  const signouts = useReportSignouts(familyId);
  const detailQuery = useSignedVersion(familyId, version);
  // The analysis the record closes: each analysis of a family that holds several is signed out on
  // its own, so the latest version is that analysis's, and the check compares that analysis's
  // data (the owner's decision of 2026-11-19).
  const analysisType = detailQuery.data?.analysis_type ?? null;
  const analysisWords = analysisLabel(analysisType) ? ` of the ${analysisLabel(analysisType)}` : '';
  const latest = detailQuery.data ? latestSignoutOf(signouts.data, analysisType) : null;
  const isLatest = latest ? latest.version === version : null;
  // Only the latest version can be compared with the family's current data.
  const check = useReportSignoutCheck(familyId, isLatest ? version : null, analysisType);
  const reportBuild = useReportBuild();
  const { download, error: downloadError } = useSignedVersionDownload(familyId);
  const liveLink = { search: reportViewSearch(location.search, 'live') };
  const versionLink = (target: number) => ({
    search: reportViewSearch(location.search, { version: target }),
  });

  if (detailQuery.isLoading) {
    return (
      <PageState
        kicker="Signed report"
        title={`Loading signed version ${version}`}
        message="Reading the record frozen at sign-out."
        loading
      />
    );
  }

  const detail = detailQuery.data;
  const readable =
    !detailQuery.isError &&
    typeof detail === 'object' &&
    detail !== null &&
    detail.version === version &&
    typeof detail.signed_out_at === 'string';
  if (!readable) {
    const missing = detailQuery.isError && isNotFoundError(detailQuery.error);
    return (
      <PageState
        kicker="Signed report"
        title={
          missing
            ? `There is no signed version ${version}`
            : `Signed version ${version} could not be loaded`
        }
        message={
          missing
            ? 'This family has no signed version with that number.'
            : 'The signed record could not be retrieved or read, so it is not shown. Nothing is shown in its place.'
        }
        action={
          <div className="inline-actions">
            {missing ? null : (
              <button
                type="button"
                className="button-secondary"
                onClick={() => void detailQuery.refetch()}
              >
                Retry
              </button>
            )}
            {/* A version that cannot be read names no analysis: the family's latest. */}
            {signouts.data?.latest && signouts.data.latest.version !== version ? (
              <Link to={versionLink(signouts.data.latest.version)} className="button-secondary">
                View signed version {signouts.data.latest.version}
              </Link>
            ) : null}
            <Link to={liveLink} className="button-secondary">
              Open the live report
            </Link>
          </div>
        }
      />
    );
  }

  const record = detail.snapshot ? parseSignedReport(detail.snapshot) : null;
  const reportCode = detail.report_code ?? null;
  // Straight after the sign-out: the page that signed it says so, with the code (once).
  const justSigned = (location.state as { signedOut?: { version?: unknown } } | null)?.signedOut;
  const confirmation = justSigned?.version === version;
  const tampered = detail.verified === false;
  const superseded = latest && latest.version > version ? latest : null;
  const signedWith = detail.software_version
    ? formatSoftwareVersion(detail.software_version, detail.git_sha)
    : null;
  const gaps = detail.not_captured ?? [];
  const versions = signouts.data?.signouts ?? [];
  // The versions of this analysis signed before this one, the last first.
  const earlierVersions = versions
    .filter((entry) => entry.analysis_type === analysisType && entry.version < version)
    .map((entry) => entry.version);
  // The family's versions close more than one analysis: each is named in the list.
  const severalAnalyses = new Set(versions.map((entry) => entry.analysis_type)).size > 1;
  const checkState = !isLatest
    ? null
    : check.isError
      ? 'unverified'
      : !check.data
        ? 'checking'
        : check.data.version !== version || typeof check.data.matches !== 'boolean'
          ? 'unverified'
          : check.data.matches
            ? 'matches'
            : 'changed';
  // Heads the printout whenever it is not simply the latest, intact signed record.
  const printNotice =
    [
      tampered
        ? `Do not use — the stored record of signed version ${version} does not match its content hash.`
        : null,
      superseded
        ? `Superseded — signed version ${superseded.version} replaces signed version ${version}.`
        : null,
      signouts.isError
        ? 'Not confirmed as the latest signed version — the signed versions could not be listed.'
        : null,
      record ? null : `The record of signed version ${version} could not be read.`,
      reportBuild.failed
        ? 'Incomplete — the software version that rendered this printout could not be loaded.'
        : null,
    ]
      .filter(Boolean)
      .join(' ') || null;
  // The repeat and Paraphase reviews whose calls had changed, were gone or could not be compared,
  // read directly from the frozen finding_review_drift summary.
  const reviewByKey = new Map(
    (record?.findingReviews.reviews ?? []).map((review) => [`${review.kind}:${review.key}`, review]),
  );
  const findingDrift = record?.findingReviewDrift.drifted ?? [];
  const otherFindingReviews = (record?.findingReviews.reviews ?? []).filter((review) => !review.reported);
  // The drift at sign-out of the small variants', the SV/CNV classifications and the repeat and
  // Paraphase reviews, counted as one.
  const driftedAtSignout =
    (record?.drift.drifted_count ?? 0) +
    (record?.structuralDrift.drifted_count ?? 0) +
    (record?.findingReviewDrift.drifted_count ?? 0);
  // The small variants' drift the sign-out counted, and apart the noted entries: a ClinVar review
  // status or stars that moved on the same classification, shown and not counted.
  const { counted: driftAtSignout, noted: notedAtSignout } = splitNotedDrift(record?.drift.drifted ?? []);
  const checkedAtSignout = record
    ? record.drift.checked + record.structuralDrift.checked + record.findingReviewDrift.checked
    : null;

  return (
    <div className="page-shell report-page report-page--signed space-y-6">
      {printNotice ? <p className="report-print-notice print-only">{printNotice}</p> : null}
      <FamilyPageHeader
        kicker={`Clinical report — signed version ${version}${analysisWords}`}
        familyId={familyId}
        projectId={projectId}
        className="report-header"
        actions={
          <div className="report-header-actions no-print">
            <button type="button" className="form-button" onClick={() => window.print()}>
              Print signed version {version}
            </button>
            <Link to={liveLink} className="button-secondary">
              Open the live report
            </Link>
          </div>
        }
      >
        <p className="report-header-meta">
          Reference assembly as signed: {record?.assembly ?? 'not in the signed record'}
        </p>
        {versions.length > 1 ? (
          <nav className="report-version-nav no-print" aria-label="Signed versions">
            <span className="report-footer-label">Signed versions</span>{' '}
            {versions.map((entry, index) => (
              <React.Fragment key={entry.version}>
                {index ? ' · ' : null}
                {entry.version === version ? (
                  <strong aria-current="page">version {entry.version}</strong>
                ) : (
                  <Link to={versionLink(entry.version)}>version {entry.version}</Link>
                )}
                {severalAnalyses && analysisLabel(entry.analysis_type) ? ` (${analysisLabel(entry.analysis_type)})` : ''}
                {entry.version === latest?.version ? ' (latest)' : ''}
              </React.Fragment>
            ))}
          </nav>
        ) : null}
      </FamilyPageHeader>

      {record ? <SignedPregnancy pregnancy={record.pregnancy} /> : null}

      <section
        className={`surface-card report-signout report-signed-record${
          tampered ? ' report-signed-record--tampered' : superseded ? ' report-signed-record--superseded' : ''
        }`}
        aria-label={`Signed version ${version}`}
      >
        {record?.outcome ? (
          <>
            <p className="report-signout-outcome">
              <span className="report-footer-label">Analytical outcome</span> <strong>{record.outcome.label}</strong>
            </p>
            {record.outcome.contradicted_by.length ? (
              <p className="report-signed-warning">Signed although: {record.outcome.contradicted_by.join(' ')}</p>
            ) : null}
            {record.outcome.reason ? (
              <p className="report-signout-status">
                <span className="report-footer-label">Reason for this outcome</span> {record.outcome.reason}
              </p>
            ) : null}
          </>
        ) : null}
        <p className="report-signout-line">
          Signed version {version}
          {analysisWords} — signed out by <strong>{detail.signed_out_by}</strong> on{' '}
          {formatUtcMinute(detail.signed_out_at)}
        </p>
        {confirmation ? (
          <p className="report-signout-confirmation no-print" role="status">
            <strong>Signed out as version {version}.</strong>{' '}
            {reportCode
              ? `Report code ${reportCode}: the EPD report refers to this record by it.`
              : 'This record has no report code.'}
          </p>
        ) : null}
        <p className="report-signout-code">
          <span className="report-footer-label">Report code</span>{' '}
          <strong>{reportCode ?? 'none: the record’s fields cannot make one'}</strong>
        </p>
        {record?.amendment ? (
          <p className="report-signout-amendment">
            <span className="report-footer-label">Amends</span> signed version {record.amendment.version}
            {record.amendment.report_code ? ` (report code ${record.amendment.report_code})` : ''} —{' '}
            {describeAmendment(record.amendment)}
          </p>
        ) : null}
        <p className="report-signout-status">
          {record?.statement ?? ANALYTICAL_SIGN_OFF_STATEMENT}
        </p>
        <p className="report-signout-status">
          This is the record frozen when version {version} was signed. Nothing on this page is read
          from the family’s current data.
        </p>
        {tampered ? (
          <p className="report-signed-warning" role="alert">
            <strong>⚠ The stored record does not match its content hash.</strong> It may have been
            changed after it was signed. Do not use it as the signed report, and report it.
          </p>
        ) : detail.verified === true ? (
          <p className="report-signout-status">The stored record matches its content hash.</p>
        ) : (
          <p className="report-signout-status">
            The stored record was not checked against its content hash.
          </p>
        )}
        <p className="report-signout-hash">
          <span className="report-footer-label">Content hash</span> {detail.content_hash}
        </p>
        <p className="report-signout-software">
          <span className="report-footer-label">Signed with</span>{' '}
          {signedWith ?? 'not in the signed record'}
        </p>
        {detail.qc_status ? (
          <p className="report-signout-qc">
            <span className="report-footer-label">Sample QC</span> {qcStatusLabel(detail.qc_status)}
            {detail.qc_acknowledged ? (
              <> — override acknowledged: {detail.qc_acknowledgement_reason}</>
            ) : null}
          </p>
        ) : null}
        {detail.drift_acknowledged ? (
          <p className="report-signout-qc">
            <span className="report-footer-label">Evidence drift</span> override acknowledged:{' '}
            {detail.drift_acknowledgement_reason || 'no reason recorded'}
          </p>
        ) : null}
        {detail.import_incomplete_acknowledged ? (
          <p className="report-signout-qc">
            <span className="report-footer-label">Incomplete import</span>{' '}
            {detail.import_incomplete_failed_datasets?.length
              ? `${joinWithAnd(detail.import_incomplete_failed_datasets)} not imported `
              : ''}
            {detail.import_incomplete_job_id ? `(import job ${detail.import_incomplete_job_id}) ` : ''}
            {detail.import_incomplete_failed_datasets?.length || detail.import_incomplete_job_id
              ? '— '
              : ''}
            override acknowledged:{' '}
            {detail.import_incomplete_acknowledgement_reason || 'no reason recorded'}
          </p>
        ) : null}
        {record?.packageSourceAcknowledgement.acknowledged ? (
          <p className="report-signout-qc">
            <span className="report-footer-label">Package folder</span> override acknowledged:{' '}
            {record.packageSourceAcknowledgement.reason || 'no reason recorded'}
          </p>
        ) : null}
        {detail.unreviewed_findings_acknowledged || record?.unreviewedAcknowledgement.acknowledged ? (
          <p className="report-signout-qc">
            <span className="report-footer-label">Unreviewed findings</span> override acknowledged:{' '}
            {detail.unreviewed_findings_acknowledgement_reason ||
              record?.unreviewedAcknowledgement.reason ||
              'no reason recorded'}
          </p>
        ) : null}
        {superseded ? (
          <p className="report-signed-warning" role="note">
            <strong>Superseded.</strong> Signed version {superseded.version}, signed out by{' '}
            {superseded.signed_out_by} on {formatUtcMinute(superseded.signed_out_at)}, is the latest
            {analysisWords}.{' '}
            <Link to={versionLink(superseded.version)} className="no-print">
              View signed version {superseded.version}
            </Link>
          </p>
        ) : isLatest ? (
          <p className="report-signout-status">This is the latest signed version{analysisWords}.</p>
        ) : signouts.isError ? (
          <p className="report-signed-warning" role="note">
            Whether a later signed version exists could not be checked: the signed versions could
            not be listed.
          </p>
        ) : null}
        {gaps.length > 0 ? (
          <p className="report-signout-gaps" role="note">
            <strong>Not captured in signed version {version}:</strong>{' '}
            {gaps.map((gap) => `${gap.item} (${gap.reason})`).join('; ')}.
          </p>
        ) : null}
        {checkState ? (
          // About the present, not the record, so it stays off the printout.
          <p
            className={`report-signed-current report-signed-current--${checkState} no-print`}
            role={checkState === 'changed' ? 'alert' : undefined}
          >
            {checkState === 'checking' ? 'Checking the family’s current data against this version…' : null}
            {checkState === 'matches' ? 'The family’s current data still matches this signed version.' : null}
            {checkState === 'changed' ? (
              <>
                <strong>⚠ Changed since this version was signed:</strong>{' '}
                {describeReportSections(check.data)}. This page still shows version {version} as
                it was signed. Open the live report to review the changes, and sign out again to
                issue a new version.
              </>
            ) : null}
            {checkState === 'unverified'
              ? 'Whether the family’s current data still matches this version could not be checked.'
              : null}
          </p>
        ) : null}
        <p className="report-signout-actions no-print">
          <button type="button" className="button-secondary" onClick={() => void download(version)}>
            Download signed version {version} (JSON)
          </button>
          {record ? <span className="table-subtle"> in the format {record.format}</span> : null}
          {downloadError ? (
            <span className="report-signout-download-error" role="alert">
              {' '}
              {downloadError.message}
            </span>
          ) : null}
        </p>
      </section>

      {detail.snapshot && earlierVersions.length ? (
        <SignedVersionChanges
          key={version}
          familyId={familyId}
          version={version}
          snapshot={detail.snapshot}
          earlier={earlierVersions}
        />
      ) : null}

      {!record ? (
        <section className="surface-card report-incomplete" role="alert">
          <p className="report-paragraph">
            <strong>The signed record of version {version} cannot be read here.</strong> Download it
            to see the record as it is stored.
          </p>
        </section>
      ) : (
        <>
          <section className="surface-card report-intro">
            <p className="report-paragraph">
              Signed version {version} records {plural(record.reportedVariants.length, 'reported small variant')} and{' '}
              {plural(record.reportedStructuralVariants.length, 'reported structural variant')} in family{' '}
              <strong>{record.familyId}</strong>
              {record.requestId === null ? (
                ', whose analysis had no request number.'
              ) : (
                <>
                  , for request <strong>{record.requestId}</strong>.
                </>
              )}
            </p>
            {record.purpose === 'patient' ? null : (
              <p className="report-paragraph" role="note">
                <strong>{NOT_A_PATIENT[record.purpose]}</strong> This record is of no patient.
              </p>
            )}
            <p className="report-disclaimer">
              ACMG/AMP classifications are decision support and must be confirmed by a qualified
              clinical scientist before clinical use.
            </p>
          </section>

          <section className="surface-card report-signed-absent" role="note">
            <h2 className="report-audit-heading">Not in the signed record</h2>
            <p className="report-paragraph">
              The record holds each reported variant’s classification, criteria, tags and note, its
              description as the analyst reviewed it, and the evidence frozen when it was classified. It does not hold the rest of what
              the live report shows, so this page leaves it out:
            </p>
            <ul className="report-signed-list">
              {NOT_IN_RECORD.map((item, index, items) => (
                <li key={item}>
                  {item}
                  {index === items.length - 1 ? '.' : ';'}
                </li>
              ))}
            </ul>
            <p className="report-paragraph no-print">
              The <Link to={liveLink}>live report</Link> shows them from current data. It is not the
              signed version.
            </p>
          </section>

          <section className="surface-card report-signed-drift">
            <h2 className="report-audit-heading">Evidence drift at sign-out</h2>
            {driftedAtSignout === 0 ? (
              <p className="report-paragraph">
                No reported classification had changed evidence when this version was signed
                {checkedAtSignout !== null ? ` (${checkedAtSignout} checked)` : ''}.
              </p>
            ) : (
              <>
                <p className="report-paragraph">
                  {plural(driftedAtSignout, 'classification')} had evidence that changed, or could not
                  be verified, when this version was signed:
                </p>
                <ul className="report-drift-list">
                  {driftAtSignout.map((item, index) => (
                    <li key={`${item.variant_id}-${index}`}>
                      <strong>{item.variant_id}</strong> — {describeSignedDrift(item)}
                      {item.classified_by ? (
                        <span className="report-drift-meta"> (classified by {item.classified_by})</span>
                      ) : null}
                    </li>
                  ))}
                  {record.structuralDrift.drifted.map((item, index) => (
                    <li key={`sv:${item.variant_id}-${index}`}>
                      <strong>{item.variant_id}</strong> (structural variant) —{' '}
                      {describeSignedStructuralDrift(item)}
                      {item.classified_by ? (
                        <span className="report-drift-meta"> (classified by {item.classified_by})</span>
                      ) : null}
                    </li>
                  ))}
                  {findingDrift.map((item) => {
                    const review = reviewByKey.get(`${item.kind}:${item.key}`);
                    return (
                      <li key={`${item.kind}:${item.key}`}>
                        <strong>{review?.gene ?? item.key}</strong> ({FINDING_NOUN[item.kind]} review) —{' '}
                        {FINDING_DRIFT_WORDS[item.status] ?? item.status}
                        {item.changes.length ? `: ${item.changes.join('; ')}` : ''}
                        {review?.reviewedBy ? (
                          <span className="report-drift-meta"> (reviewed by {review.reviewedBy})</span>
                        ) : null}
                      </li>
                    );
                  })}
                </ul>
                <p className="report-paragraph">
                  {acknowledgementLine(record.driftAcknowledgement) ?? 'No acknowledgement is recorded.'}
                </p>
              </>
            )}
            {notedAtSignout.length ? (
              <>
                <p className="report-paragraph">
                  Noted, not counted: the review status or the stars of the same ClinVar
                  classification had changed:
                </p>
                <ul className="report-drift-list">
                  {notedAtSignout.map((item, index) => (
                    <li key={`noted:${item.variant_id}-${index}`}>
                      <strong>{item.variant_id}</strong> — {describeSignedDrift(item)}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </section>

          <SignedMembersSection record={record} version={version} />
          <SignedQuestionSection record={record} version={version} />
          <NiptResults record={record} version={version} />
          <CniptResults record={record} version={version} />

          {record.reportedVariants.map((variant, index) => (
            <SmallVariantCard
              key={`${variant.variantId}-${index}`}
              variant={variant}
              descriptions={record.variantDescriptions}
              version={version}
              signedBy={detail.signed_out_by}
            />
          ))}
          {record.reportedStructuralVariants.map((variant, index) => (
            <StructuralVariantCard
              key={`sv-${variant.variantId}-${index}`}
              variant={variant}
              descriptions={record.variantDescriptions}
              version={version}
              signedBy={detail.signed_out_by}
            />
          ))}
          {!record.reportedVariants.length && !record.reportedStructuralVariants.length ? (
            <section className="surface-card report-empty">
              <p className="report-paragraph">No variants were tagged for reporting in this version.</p>
            </section>
          ) : null}

          <SignedSecondHitsSection record={record} version={version} />

          <ReportedFindings
            findings={record.findingReviews.reviews.map(signedReportedFinding).filter((finding) => finding !== null)}
          />

          <SignedUnreportedSection record={record} version={version} />
          <SignedSearchesSection record={record} version={version} />
          <SignedRequestedPanelsSection record={record} version={version} />
          <SignedKnownPathogenicSection record={record} version={version} />

          {otherFindingReviews.length ? (
            <section
              className="surface-card report-signed-checks"
              aria-label="Other reviewed repeat and Paraphase findings"
            >
              <h2 className="report-audit-heading">Other reviewed repeat and Paraphase findings</h2>
              <p className="report-paragraph">
                Classified or reviewed repeat loci and Paraphase regions not tagged for reporting when version{' '}
                {version} was signed:
              </p>
              <ul className="report-signed-list">
                {otherFindingReviews.map((review) => (
                  <li key={`other:${review.kind}:${review.key}`}>
                    <strong>{review.gene ?? review.key}</strong> ({FINDING_NOUN[review.kind]})
                    {review.classificationLabel || review.classification
                      ? ` — ${review.classificationLabel ?? review.classification}`
                      : ''}
                    {review.tags.length ? ` · tags: ${review.tags.join(', ')}` : ''}
                    {review.note ? ` · note: ${review.note}` : ''}
                    {review.reviewedBy || review.reviewedAt
                      ? ` (${[review.reviewedBy, review.reviewedAt ? formatUtcMinute(review.reviewedAt) : null]
                          .filter(Boolean)
                          .join(', ')})`
                      : ''}
                    {review.calls.map((call, index) => (
                      <React.Fragment key={call.sample}>
                        {index ? '; ' : ': '}
                        {call.sample}
                        {call.call ? `: ${call.call}` : ''} — {signedCallStatus(review.kind, call)}
                      </React.Fragment>
                    ))}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          <AnalysisSections record={record} version={version} signedBy={detail.signed_out_by} />

          <SignedChecks record={record} />
        </>
      )}

      <footer className="surface-card report-footer">
        <p className="report-footer-timestamp">
          Signed version {version} · signed out {formatUtcMinute(detail.signed_out_at)}
          {reportCode ? ` · report code ${reportCode}` : ''}
        </p>
        <p className="report-footer-software">
          <span className="report-footer-label">Signed with:</span>{' '}
          {signedWith ?? 'not in the signed record'}
        </p>
        <ReportSoftwareIdentity reportBuild={reportBuild} label="Rendered by:" />
        <p className="report-footer-versions">
          <span className="report-footer-label">Modules &amp; versions as signed:</span>{' '}
          {record ? (describeModuleVersions(record.modules) ?? 'none recorded') : 'not in the signed record'}
        </p>
        <p className="report-footer-versions">
          <span className="report-footer-label">Reference data as signed:</span>{' '}
          {describeReferenceDataLine(record)}
        </p>
        <p className="report-footer-versions">
          <span className="report-footer-label">Coverage tracks as signed:</span>{' '}
          {describeCoverageTracksLine(record)}
        </p>
      </footer>
    </div>
  );
};

export default SignedFamilyReport;
