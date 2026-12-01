import React from 'react';
import ReportedFindings, { signedReportedFinding } from './ReportedFindings';
import { Link, useLocation } from 'react-router';
import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type {
  CniptFindingOut,
  ReportSignoutDetail,
  SnapshotCniptSample,
  SnapshotIntakeChange,
  SnapshotIntakeDelivery,
  SnapshotNipt,
  SnapshotNiptDiagnosticCandidate,
  SnapshotPackageSourceChange,
  SnapshotVariantDescriptions,
} from '../../lib/apiSchema.generated';
import { formatSoftwareVersion, useReportBuild } from '../../lib/appVersion';
import { formatCnvPoints } from '../../lib/cnvAcmg/format';
import { sexUnknownWarning } from '../../lib/embryoSegregation';
import { repeatStatusLabel } from '../../lib/repeatStatus';
import { isNotFoundError } from '../../lib/errorMessage';
import PageState from '../../components/PageState';
import { memberAddedOrRemoved } from '../../components/IntakeCorrectionsNotice';
import {
  PackageSourceChangePaths,
  describePackageSourceChange,
} from '../../components/PackageSourceChangedBanner';
import FamilyPageHeader from './FamilyPageHeader';
import { ClassificationMotivationSentence, ReportClassificationChip } from './ReportClassification';
import ReportSoftwareIdentity from './ReportSoftwareIdentity';
import { formatCount, joinWithAnd } from '../../lib/format';
import { analysisLabel, pregnancyOf } from '../../lib/familyAnalyses';
import { CATEGORY_LABELS, depth, pct } from './niptClassification';
import {
  boundValue,
  CNIPT_CLAIM_NOTE,
  cniptTargetLabel,
  cniptVerdictLabel,
  HEADLINE_TARGETS,
  OUTSIDE_CLAIM,
  percent,
} from './cniptResult';
import type { ReportedClass } from './reportNarrative';
import { NIPT_QUALITY_FAILURE_LABELS } from './NiptQcPanel';
import { describeDiagnosticCriteria } from './NiptDiagnosticCandidates';
import {
  failedDatasetWords,
  failuresByJob,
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
  useSignedVersionDownload,
} from './reportSignoutQueries';
import {
  ANALYTICAL_SIGN_OFF_STATEMENT,
  coverageTrackCaller,
  describeAlleleRule,
  describeCnvKnowledgebase,
  describeCoverageContent,
  describeCoverageFiles,
  describeAlleleReading,
  describeCoverageTracks,
  describeGenePanel,
  describeGeneReferenceReleases,
  describeModuleVersions,
  describeParaphaseCatalogue,
  describeRepeatCatalogue,
  describeReportSections,
  describeClinvarRelease,
  describeCompoundHetPair,
  describeStatusRule,
  formatReportTime,
  geneReferenceSourceLabel,
  isNiptRecord,
  describeUnreviewedFinding,
  FINDING_DRIFT_WORDS,
  FINDING_NOUN,
  paraphaseStatusWords,
  parseSignedReport,
  reportViewSearch,
  type SignedAcknowledgement,
  type SignedRecordSection,
  type SignedReport,
  type SignedSmallVariant,
  type SignedStructuralVariant,
} from './signedReportRecord';
import { describeSignedDrift, describeSignedStructuralDrift, splitNotedDrift } from './signedDriftWording';
import { describeSignedQcMetric, qcStatusLabel } from './signedQcWording';
import { describeClinvarCoga, describeFrozenEvidenceValues } from './signedSmallVariantEvidence';
import {
  describeCountCorrections,
  describeCountUnitMargin,
  describeRepeatLocusCalls,
  describeRepeatThresholds,
} from './signedRepeatWording';
import {
  describeGenotype,
  describeSmallVariantDescription,
  describeSmallVariantLocus,
  describeStructuralVariantDescription,
  describeStructuralVariantGenes,
  type SignedGenotype,
} from './signedVariantDescriptions';
import {
  categoryCountEntries,
  countEntries,
  describeNiptCoverage,
  describeNiptCoverageNotes,
  describeNiptFetalFraction,
  describeNiptFetalSex,
  describeNiptFunnel,
  describeNiptVariant,
  describeSignedDiagnosticCandidate,
  describeSignedGate,
  describeSignedRecessivePair,
  describeSignedRecessiveStatus,
  NIPT_NOT_CLASSIFIED_REASONS,
} from './signedNiptWording';
import {
  describeDiseaseHaplotypes,
  describeEmbryoCall,
  describeEmbryoQc,
  describeInherited,
  describeMixedHomologsRule,
  describeNoCall,
  describePgtInheritance,
  describePgtInputs,
  describePgtMembers,
  describeQcThresholds,
  describeSignedPhaseCorrections,
  describeSignedQcVerdict,
} from './signedPgtWording';
import MultiplePregnancyNote from './MultiplePregnancyNote';

// What the live report shows around each reported variant and the signed record does not
// hold. The signed view leaves these out and says so; it never fills them in from live data.
const NOT_IN_RECORD: string[] = [
  'the population frequency and the in silico predictions the live report shows',
  'the segregation in the family, and the family’s members',
  'the gene description, its associated conditions and its gene panels',
  'the phenotype (HPO) terms and their overlap with the gene',
  'the clinical audit trail and the analysis pipeline settings',
];
const NOT_IN_RECORD_PER_VARIANT = 'Not in the signed record: the segregation, gene and phenotype.';

/**
 * A section of what the analysis looked at, in each of its states: not captured when it could
 * not be read, else as `children` renders it. Every section of signed_record_sections.py is shown
 * through this, so none drops out of the signed view without a trace.
 */
function RecordSectionBlock<T>({
  title,
  what,
  section,
  version,
  children,
}: {
  title: string;
  /** What the section holds, in the sentence that says it was not captured. */
  what: string;
  section: SignedRecordSection<T>;
  version: number;
  children: (value: T) => React.ReactNode;
}) {
  return (
    <section className="surface-card report-signed-checks">
      <h2 className="report-audit-heading">{title}</h2>
      {section.state === 'unavailable' ? (
        <p className="report-paragraph" role="note">
          Not captured: {what} could not be read when version {version} was signed ({section.reason}).
        </p>
      ) : (
        children(section.value)
      )}
    </section>
  );
}

const GenotypeList: React.FC<{ genotypes: SignedGenotype[] }> = ({ genotypes }) =>
  genotypes.length ? (
    <ul className="report-signed-list">
      {genotypes.map((genotype, index) => (
        <li key={`${genotype.sample}-${index}`}>{describeGenotype(genotype)}</li>
      ))}
    </ul>
  ) : (
    <p className="report-paragraph">No genotypes are recorded for it.</p>
  );

/** A reported variant's description as reviewed, from the record; or why the record has none. */
const VariantDescription: React.FC<{
  variantId: string;
  kind: 'small' | 'structural';
  descriptions: SignedRecordSection<SnapshotVariantDescriptions>;
  version: number;
}> = ({ variantId, kind, descriptions, version }) => {
  // One entry per callset or caller that calls the variant: what it is, a small variant's locus
  // or an SV's genes, and the genotypes the analyst saw.
  const entries =
    descriptions.state !== 'recorded'
      ? []
      : kind === 'small'
        ? descriptions.value.small
            .filter((entry) => entry.variant_id === variantId)
            .map((entry) => ({
              source: entry.source,
              headline: describeSmallVariantDescription(entry),
              detail: describeSmallVariantLocus(entry),
              genotypes: entry.genotypes,
            }))
        : descriptions.value.structural
            .filter((entry) => entry.variant_id === variantId)
            .map((entry) => ({
              source: entry.source,
              headline: describeStructuralVariantDescription(entry),
              detail: describeStructuralVariantGenes(entry),
              genotypes: entry.genotypes,
            }));
  return (
    <div className="report-section">
      <h3 className="report-subheading">Variant description as reviewed</h3>
      {descriptions.state === 'unavailable' ? (
        <p className="report-paragraph" role="note">
          The variant descriptions could not be read when version {version} was signed (
          {descriptions.reason}).
        </p>
      ) : !entries.length ? (
        <p className="report-paragraph">
          The record holds no description of this variant: it was not in the family’s data when
          version {version} was signed.
        </p>
      ) : (
        entries.map((entry, index) => (
          <div key={`${entry.source ?? 'entry'}-${index}`} className="report-signed-description">
            <p className="report-paragraph">
              <strong>{entry.headline}</strong>
            </p>
            <p className="report-variant-locus">{entry.detail}</p>
            <GenotypeList genotypes={entry.genotypes} />
          </div>
        ))
      )}
    </div>
  );
};

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`;

const acknowledgementLine = (acknowledgement: SignedAcknowledgement) =>
  acknowledgement.acknowledged
    ? `Signed out over it, with the reason: ${acknowledgement.reason || 'no reason recorded'}.`
    : null;

/**
 * An import that had begun writing the family and not finished when the version was signed;
 * a single-file upload or a deletion that had not finished, named by its frozen key.
 */
const describeSignedUnfinished = (entry: FamilyImportUnfinished): string => {
  const pending = pendingDatasets(entry);
  const writer = unfinishedWriter(entry.key);
  if (writer !== 'import') {
    return `${WRITER_LABELS[writer]} (begun ${formatReportTime(entry.at)}) had not finished${
      pending.length ? `: ${joinWithAnd(pending)} may have been partly written or missing` : ''
    }.`;
  }
  if (entry.wholeFamily) {
    // A failed overwrite whose restore did not finish, as the record froze it.
    return `An import${importedAnalysisWords(entry.analysisType)} (begun ${formatReportTime(entry.at)})${
      entry.jobId ? `, import job ${entry.jobId},` : ''
    } had failed, and putting the family’s data back had not finished${
      pending.length
        ? `: ${joinWithAnd(pending)} may have been partly written or missing, whichever import or upload wrote ${
            pending.length === 1 ? 'it' : 'them'
          }`
        : ''
    }.`;
  }
  return `An import${importedAnalysisWords(entry.analysisType)} (begun ${formatReportTime(entry.at)})${
    entry.jobId ? `, import job ${entry.jobId},` : ''
  } had begun writing the family’s data and had not finished${
    pending.length
      ? `: ${joinWithAnd(pending)} may have been partly written or missing${
          entry.finishedDatasets.length ? ` (${joinWithAnd(entry.finishedDatasets)} had finished)` : ''
        }`
      : ''
  }.`;
};

type CardContext = {
  descriptions: SignedRecordSection<SnapshotVariantDescriptions>;
  version: number;
};

// A reported variant's class as its record holds it: the class shown, the score beside
// it when the record holds another, and the scoring's points.
const smallVariantClass = (variant: SignedSmallVariant): ReportedClass => ({
  shown: variant.classification,
  score: variant.score,
  points: variant.pointTotal !== null ? String(variant.pointTotal) : null,
});
const structuralVariantClass = (variant: SignedStructuralVariant): ReportedClass => ({
  shown: variant.classification,
  score: variant.score,
  points: variant.pointTotal !== null ? formatCnvPoints(variant.pointTotal) : null,
});

const SmallVariantCard: React.FC<{ variant: SignedSmallVariant } & CardContext> = ({
  variant,
  descriptions,
  version,
}) => (
  <article className="surface-card report-variant">
    <div className="report-variant-head">
      <h2 className="section-title">{variant.variantId}</h2>
      <ReportClassificationChip value={smallVariantClass(variant)} scoring="acmg" />
    </div>
    <VariantDescription
      variantId={variant.variantId}
      kind="small"
      descriptions={descriptions}
      version={version}
    />
    <div className="report-section">
      <h3 className="report-subheading">Classification motivation</h3>
      {variant.criteria.length ? (
        <>
          <ClassificationMotivationSentence
            value={smallVariantClass(variant)}
            scoring="acmg"
            codes={variant.criteria.map((criterion) => criterion.code)}
          />
          <ul className="report-criteria-list">
            {variant.criteria.map((criterion) => (
              <li
                key={criterion.code}
                className={`report-criterion report-criterion--${criterion.direction}`}
              >
                <span className="report-criterion-code">{criterion.code}</span>
                <span className="report-criterion-strength">{criterion.strengthLabel}</span>
                <span className="report-criterion-text">
                  <strong>{criterion.name}.</strong> {criterion.description}
                  {criterion.evidence ? ` Evidence: ${criterion.evidence}` : ''}
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="report-paragraph">
          The signed record holds no ACMG/AMP criteria for this variant.
        </p>
      )}
    </div>
    <div className="report-section">
      <h3 className="report-subheading">Evidence when classified</h3>
      {variant.evidence ? (
        <p className="report-paragraph">
          The evidence was frozen when the variant was classified
          {variant.evidence.capturedAt ? ` (${formatReportTime(variant.evidence.capturedAt)})` : ''}
          {variant.evidence.annotationVersion
            ? `, with annotation version ${variant.evidence.annotationVersion}`
            : ''}
          .
        </p>
      ) : (
        <p className="report-paragraph">
          No evidence was frozen for this classification: it was not saved through ACMG
          classify.
        </p>
      )}
      {variant.evidence && describeClinvarCoga(variant.evidence.clinvarCoga) ? (
        <p className="report-paragraph">{describeClinvarCoga(variant.evidence.clinvarCoga)}.</p>
      ) : null}
      {variant.evidence && describeFrozenEvidenceValues(variant.evidence) ? (
        <p className="report-paragraph">{describeFrozenEvidenceValues(variant.evidence)}</p>
      ) : null}
    </div>
    {variant.note ? (
      <div className="report-section">
        <h3 className="report-subheading">Analyst note</h3>
        <p className="report-paragraph report-note">{variant.note}</p>
      </div>
    ) : null}
    {variant.compoundHet ? (
      // The pair review whose report tag reports the variant, whatever its own tags.
      <div className="report-section">
        <h3 className="report-subheading">Compound-het pair</h3>
        <p className="report-paragraph">{describeCompoundHetPair(variant.compoundHet)}</p>
        {variant.compoundHet.note ? (
          <p className="report-paragraph report-note">{variant.compoundHet.note}</p>
        ) : null}
      </div>
    ) : null}
    <p className="report-variant-locus">Tags: {variant.tags.join(', ') || 'none'}</p>
    <p className="report-signed-absent-line">{NOT_IN_RECORD_PER_VARIANT}</p>
  </article>
);

const StructuralVariantCard: React.FC<{ variant: SignedStructuralVariant } & CardContext> = ({
  variant,
  descriptions,
  version,
}) => (
  <article className="surface-card report-variant">
    <div className="report-variant-head">
      <h2 className="section-title">Structural variant {variant.variantId}</h2>
      <ReportClassificationChip value={structuralVariantClass(variant)} scoring="cnv" />
    </div>
    <VariantDescription variantId={variant.variantId} kind="structural" descriptions={descriptions} version={version} />
    <div className="report-section">
      <h3 className="report-subheading">Classification motivation</h3>
      {variant.criteria.length ? (
        <>
          <ClassificationMotivationSentence
            value={structuralVariantClass(variant)}
            scoring="cnv"
            codes={variant.criteria.map((criterion) => criterion.code)}
          />
          <ul className="report-criteria-list">
            {variant.criteria.map((criterion) => (
              <li key={criterion.code} className="report-criterion">
                <span className="report-criterion-code">{criterion.code}</span>
                <span className="report-criterion-strength">
                  {criterion.points !== null ? `${formatCnvPoints(criterion.points)} pts` : 'points not recorded'}
                </span>
                <span className="report-criterion-text">
                  <strong>{criterion.name}.</strong>
                  {criterion.evidence ? ` Evidence: ${criterion.evidence}` : ''}
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="report-paragraph">
          The signed record holds no ClinGen CNV criteria for this variant.
        </p>
      )}
    </div>
    {variant.note ? (
      <div className="report-section">
        <h3 className="report-subheading">Analyst note</h3>
        <p className="report-paragraph report-note">{variant.note}</p>
      </div>
    ) : null}
    <p className="report-variant-locus">Tags: {variant.tags.join(', ') || 'none'}</p>
    <p className="report-signed-absent-line">{NOT_IN_RECORD_PER_VARIANT}</p>
  </article>
);

/** The reference-data releases in one line, beside the modules in the footer. */
const describeReferenceDataLine = (record: SignedReport | null): string => {
  if (!record) return 'not in the signed record';
  const { geneReference, clinicalCnvs, clinvarCoga } = record.referenceData;
  const genes =
    geneReference.state === 'recorded'
      ? `gene reference ${describeGeneReferenceReleases(geneReference.value) ?? 'with no release recorded'}`
      : 'gene reference not captured';
  const cnvs =
    clinicalCnvs.state === 'recorded'
      ? `clinical CNV knowledgebase ${describeCnvKnowledgebase(clinicalCnvs.value)}`
      : 'clinical CNV knowledgebase not captured';
  const clinvar =
    clinvarCoga.state === 'recorded'
      ? `ClinVar ${describeClinvarRelease(clinvarCoga.value)}`
      : 'ClinVar not captured';
  const panelApp =
    record.genePanels.state === 'recorded'
      ? record.genePanels.value.applied
          .filter((panel) => panel.source === 'panelapp')
          .map((panel) => `${panel.name ?? panel.external_id} ${panel.external_version ?? 'version not stated'}`)
      : [];
  return [genes, cnvs, clinvar, panelApp.length ? `PanelApp ${panelApp.join(', ')}` : null]
    .filter((part): part is string => Boolean(part))
    .join('; ');
};

/** The coverage tracks as the footer lists them, or why the record has none to list. */
const describeCoverageTracksLine = (record: SignedReport | null): string => {
  const coverage = record?.coverageTracks;
  if (!coverage) return 'not in the signed record';
  if (coverage.state === 'unavailable') return `not captured (${coverage.reason})`;
  return describeCoverageTracks(coverage.value.tracks);
};

/**
 * What each coverage track of the family's samples held when the version was signed, as the
 * depth readers read it (owner decision of 2026-10-20), with the files each was loaded
 * from: which kind of coverage a depth check rested on.
 */
const CoverageTracksSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => {
  // The checks that read a coverage track as depth; a family that is no NIPT family hears nothing
  // of NIPT.
  const depthReaders = isNiptRecord(record)
    ? 'by the mtDNA coverage and by the NIPT coverage check without a per-target table'
    : 'by the mtDNA coverage and its depth verdict';
  return (
    <RecordSectionBlock
      title="Coverage tracks"
      what="what each coverage track holds"
      section={record.coverageTracks}
      version={version}
    >
      {({ tracks }) =>
        tracks.length ? (
          <>
            <p className="report-paragraph">
              What each coverage track of the family’s samples held when this version was signed, as CoGA
              read it: read depth, a log2 ratio, or unknown. A coverage BED holds what it declared when it
              was loaded; another caller’s track what its import recorded. Only a track of read depth is
              read as depth, {depthReaders}.
            </p>
            <ul className="report-signed-list">
              {tracks.map((track, index) => (
                <li key={`${track.sample}-${track.source}-${index}`}>
                  <strong>{track.sample}</strong> {coverageTrackCaller(track.source)}:{' '}
                  {describeCoverageContent(track)}. {describeCoverageFiles(track)}.
                </li>
              ))}
            </ul>
          </>
        ) : (
          <p className="report-paragraph">The family’s samples had no coverage track.</p>
        )
      }
    </RecordSectionBlock>
  );
};

/** A value of a corrected field as the record lists it: "not set", the text, or its JSON. */
const intakeValue = (value: unknown): string =>
  value === null || value === undefined ? 'not set' : typeof value === 'string' ? value : JSON.stringify(value);

const IntakeChangeLine: React.FC<{ change: SnapshotIntakeChange }> = ({ change }) => {
  const member = memberAddedOrRemoved(change);
  return (
    <li>
      <code>{change.path ?? 'a field'}</code>: {intakeValue(change.before)} → {intakeValue(change.after)}
      {change.kind === 'pipeline_used' ? <strong> (the pipeline used it)</strong> : null}
      {member ? <strong> (a member {member})</strong> : null}
    </li>
  );
};

/**
 * The delivered package the family's data came from, and each correction made to it in CoGA
 * before the import (owner decision of 2026-11-10): what changed, why, by whom and when, a change
 * to a member's sex or parents (which the pipeline used) marked. A family whose last import was
 * no delivery's says so.
 */
const PackageIntakeSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => (
  <RecordSectionBlock
    title="Package intake"
    what="the delivered package and its corrections"
    section={record.packageIntake}
    version={version}
  >
    {(intake) =>
      intake.deliveries.length ? (
        intake.deliveries.map((delivery) => (
          <IntakeDeliveryLines key={delivery.analysis_type} delivery={delivery} />
        ))
      ) : (
        <p className="report-paragraph">
          The family’s last package import was not from a delivered package file: nothing was corrected at
          intake.
        </p>
      )
    }
  </RecordSectionBlock>
);

/** One analysis's delivered package and its corrections, as the record froze them. */
const IntakeDeliveryLines: React.FC<{ delivery: SnapshotIntakeDelivery }> = ({ delivery }) => {
  const label = analysisLabel(delivery.analysis_type);
  return (
    <>
      <p className="report-paragraph">
        The family’s {label ? `${label} ` : ''}data came from a delivered package
        {delivery.run_id ? ` of pipeline run ${delivery.run_id}` : ''}
        {delivery.package_file_sha256 ? ` (package file ${delivery.package_file_sha256.slice(0, 12)})` : ''}, imported{' '}
        {delivery.revision ? `as revision ${delivery.revision}, corrected in CoGA before its import` : 'as delivered'}
        {delivery.package_sha256 ? ` (package ${delivery.package_sha256.slice(0, 12)})` : ''}. The pipeline’s file
        itself was never changed.
      </p>
      {delivery.corrections.length ? (
        <ol className="report-signed-list">
          {delivery.corrections.map((correction, index) => (
            <li key={`${correction.revision ?? 'r'}-${index}`}>
              <strong>Revision {correction.revision ?? '?'}</strong>
              {correction.by ? ` by ${correction.by}` : ''}
              {correction.at ? `, ${formatReportTime(correction.at)}` : ''}: {correction.reason ?? 'no reason recorded'}
              <ul>
                {correction.changes.map((change, changeIndex) => (
                  <IntakeChangeLine key={`${change.path}-${changeIndex}`} change={change} />
                ))}
              </ul>
            </li>
          ))}
        </ol>
      ) : null}
    </>
  );
};

// A NIPT check that could not run reads "Not run", as on the NIPT page.
const niptStatusLabel = (status: string | null): string =>
  qcStatusLabel(status === 'unknown' ? 'skip' : status);

/**
 * The notes of the coverage check without a per-target table, as the record froze them:
 * nothing with a per-target table, whose targets the check reads.
 */
const NiptCoverageNotesLine: React.FC<{ nipt: SnapshotNipt }> = ({ nipt }) =>
  nipt.coverage_notes ? <li>Coverage tracks not read as depth: {describeNiptCoverageNotes(nipt.coverage_notes)}</li> : null;

const NiptResultsBody: React.FC<{ nipt: SnapshotNipt }> = ({ nipt }) => {
  const { fetal_fraction: ff, target_coverage: coverage, diagnostic_panel: panel, panel_target_coverage: panelCoverage } = nipt;
  const { expected_fetal_reads: gate, paternity, fetal_sex: sex, plasma_sample: plasma } = nipt.checks;
  const candidates = nipt.diagnostic_candidates;
  const artifacts = nipt.inputs.artifact_list;
  const qualityFailures = countEntries(nipt.quality_failures);
  const categoryCounts = categoryCountEntries(nipt.category_counts);
  return (
    <>
      <p className="report-paragraph">
        The monogenic NIPT analysis of the maternal plasma {nipt.samples.maternal_plasma} against the
        father {nipt.samples.father}
        {nipt.samples.fetuses.length
          ? `, for ${nipt.samples.fetuses.length === 1 ? 'fetus' : 'fetuses'} ${nipt.samples.fetuses.join(' and ')}`
          : ''}
        {pregnancyOf(nipt.analysis) !== null ? ` of pregnancy ${pregnancyOf(nipt.analysis)}` : ''}, as CoGA computed it
        when this version was signed.
      </p>
      <MultiplePregnancyNote note={nipt.multiple_pregnancy_note} />
      <div className="report-section">
        <h3 className="report-subheading">Fetal fraction and quality checks</h3>
        <ul className="report-signed-list">
          <li>
            Fetal fraction: {describeNiptFetalFraction(ff)} — {niptStatusLabel(ff.status)}
            {ff.low_confidence && ff.ff_computed !== null ? ' (low confidence: too few sites or a wide interval)' : ''}
            {nipt.de_novo_window && nipt.de_novo_window.strict_min !== null && nipt.de_novo_window.strict_max !== null
              ? `; fetal window for de novo alleles ${pct(nipt.de_novo_window.strict_min)}–${pct(nipt.de_novo_window.strict_max)}`
              : ''}
          </li>
          <li>
            Expected fetal reads: {niptStatusLabel(gate.status)} — {describeSignedGate(gate)}
          </li>
          <li>
            Paternity: {niptStatusLabel(paternity.status)}
            {paternity.message ? ` — ${paternity.message}` : ''}
          </li>
          <li>
            Fetal sex: {describeNiptFetalSex(sex)} — {niptStatusLabel(sex.status)}
            {sex.status === 'fail' && sex.message ? ` — ${sex.message}` : ''}
          </li>
          <li>
            Maternal plasma sample: {niptStatusLabel(plasma.status)}
            {plasma.message ? ` — ${plasma.message}` : ''}
          </li>
          <li>
            Target coverage:{' '}
            {coverage
              ? `${describeNiptCoverage(coverage)}${
                  coverage.fetal_read_depth !== null && coverage.below_fetal_read_depth !== null
                    ? `; ${formatCount(coverage.below_fetal_read_depth)} below ${depth(coverage.fetal_read_depth)}, too thin for the expected fetal reads`
                    : ''
                }${
                  coverage.genes.length
                    ? `; genes with a weak target: ${coverage.genes
                        .map((gene) => `${gene.gene} (${gene.weak_targets} of ${gene.targets}, lowest mean ${depth(gene.min_mean)})`)
                        .join(', ')}`
                    : ''
                }`
              : 'no per-target coverage table'}
          </li>
          <li>
            Diagnostic gene panel:{' '}
            {panel
              ? `${panel.name} (version ${panel.version}, ${formatCount(panel.gene_count)} genes, gene list digest ${panel.genes_digest.slice(0, 12)})`
              : 'none was set: the analysis stated no scope'}
          </li>
          {panelCoverage ? (
            <li>
              Coverage of the panel&rsquo;s targets: {formatCount(panelCoverage.targets)} targets of{' '}
              {formatCount(panelCoverage.panel_genes)} genes, {formatCount(panelCoverage.below_critical)} below{' '}
              {depth(panelCoverage.critical_mean_depth)}
              {panelCoverage.genes_without_target.length
                ? `; not tested (no capture target): ${panelCoverage.genes_without_target.join(', ')}`
                : ''}
              {panelCoverage.genes_with_weak_target.length
                ? `; genes with a weak target: ${panelCoverage.genes_with_weak_target
                    .map((gene) => `${gene.gene} (${gene.weak_targets} of ${gene.targets}, lowest mean ${depth(gene.min_mean)})`)
                    .join(', ')}`
                : ''}
              {panelCoverage.fetal_read_depth !== null
                ? `; genes with a target below ${depth(panelCoverage.fetal_read_depth)}, too thin for the expected fetal reads: ${
                    panelCoverage.genes_below_fetal_read_depth.length
                      ? panelCoverage.genes_below_fetal_read_depth
                          .map((gene) => `${gene.gene} (${gene.below_fetal_read_depth ?? '?'} of ${gene.targets})`)
                          .join(', ')
                      : 'none'
                  }`
                : ''}
            </li>
          ) : null}
          <li>
            Diagnostic candidates:{' '}
            {candidates ? (
              <>
                {describeDiagnosticCriteria(candidates.criteria)}
                {candidates.capped
                  ? ' The scope held more variants than the analysis classifies at once: the lists may be incomplete.'
                  : ''}
                <ul className="report-signed-list">
                  {(
                    [
                      ['De novo', candidates.de_novo],
                      ['Paternal', candidates.paternal],
                      ['Maternal', candidates.maternal],
                    ] as [string, SnapshotNiptDiagnosticCandidate[]][]
                  ).map(([label, list]) => (
                    <li key={label}>
                      {label}: {list.length ? list.map(describeSignedDiagnosticCandidate).join('; ') : 'none'}
                    </li>
                  ))}
                  <li>
                    Recessive genes:{' '}
                    {candidates.recessive_genes.length
                      ? candidates.recessive_genes
                          .map((gene) => `${gene.gene} (${describeSignedRecessiveStatus(gene)})${describeSignedRecessivePair(gene)}`)
                          .join('; ')
                      : 'none'}
                    {candidates.recessive_variants.length
                      ? `; their qualifying alleles: ${candidates.recessive_variants.map(describeSignedDiagnosticCandidate).join('; ')}`
                      : ''}
                  </li>
                </ul>
              </>
            ) : (
              'not in the record'
            )}
          </li>
          <NiptCoverageNotesLine nipt={nipt} />
          <li>
            Filters: {describeNiptFunnel(nipt.filter_counts)}
            {qualityFailures.length
              ? `; quality-filter failures: ${qualityFailures
                  .map(([reason, count]) => `${count} ${NIPT_QUALITY_FAILURE_LABELS[reason] ?? reason}`)
                  .join(', ')}`
              : ''}
          </li>
          <li>
            Categories:{' '}
            {categoryCounts.length
              ? categoryCounts
                  .map(([category, count]) => `${CATEGORY_LABELS[category] ?? `Category ${category}`}: ${count}`)
                  .join('; ')
              : 'none recorded'}
          </li>
        </ul>
      </div>
      <div className="report-section">
        <h3 className="report-subheading">Reported variants in the NIPT analysis</h3>
        {nipt.variants.length || nipt.not_classified.length ? (
          <ul className="report-signed-list">
            {nipt.variants.map((variant, index) => (
              <li key={`${variant.variant_id}-${variant.source ?? ''}-${index}`}>
                <strong>{variant.variant_id}</strong>
                {variant.genes.length ? ` (${variant.genes.join(', ')})` : ''}: {describeNiptVariant(variant)}
                {variant.flags.length ? ` Flags: ${variant.flags.join(', ')}.` : ''}
              </li>
            ))}
            {nipt.not_classified.map((entry) => (
              <li key={`not-classified-${entry.variant_id}`}>
                <strong>{entry.variant_id}</strong>: not classified — {NIPT_NOT_CLASSIFIED_REASONS[entry.reason] ?? entry.reason}.
              </li>
            ))}
          </ul>
        ) : (
          <p className="report-paragraph">No variant was tagged for reporting.</p>
        )}
        {nipt.recessive_genes.length ? (
          <>
            <p className="report-paragraph">
              Fetal status of the genes in which the reported variants make both parents carriers, and of the
              X-linked genes in which they make a son&rsquo;s mother, one parent of a daughter, or either parent of a
              fetus whose sex is not known a carrier:
            </p>
            <ul className="report-signed-list">
              {nipt.recessive_genes.map((gene, index) => (
                <li key={`${gene.gene}-${index}`}>
                  <strong>{gene.gene}</strong>: {describeSignedRecessiveStatus(gene)}
                  {describeSignedRecessivePair(gene)}
                  {gene.risk_uses_prior ? '; an inheritance the cfDNA did not tell is read at its Mendelian prior' : ''}
                </li>
              ))}
            </ul>
          </>
        ) : null}
      </div>
      <div className="report-section">
        <h3 className="report-subheading">What the analysis ran with</h3>
        <ul className="report-signed-list">
          <li>
            Per-target coverage:{' '}
            {nipt.inputs.target_tables.length
              ? nipt.inputs.target_tables
                  .map(
                    (table) =>
                      `${table.sample}: ${table.file ?? 'file not named'}${
                        table.targets !== null ? `, ${formatCount(table.targets)} targets` : ''
                      }${table.loaded_at ? `, loaded ${formatReportTime(table.loaded_at)}` : ''}`,
                  )
                  .join('; ')
              : 'no table was loaded'}
          </li>
          <li>
            Artifact list: {artifacts.assay_key}, {formatCount(artifacts.entries)} alleles, digest{' '}
            {artifacts.digest.slice(0, 12)}; {formatCount(artifacts.removed)} left out of this analysis
            {artifacts.kept.length
              ? `; kept in for this family: ${artifacts.kept.map((entry) => `${entry.variant_id} (${entry.reason})`).join(', ')}`
              : ''}
          </li>
          <li>Model: {nipt.model.reference}.</li>
        </ul>
      </div>
    </>
  );
};

/**
 * Whose calls a record's repeat and Paraphase sections hold: those of the analysis it closes (a
 * family's analysis holds the calls stored under its own sources, signout_scope.py), or the
 * family's samples' for a record of a family that holds no analysis.
 */
const callsOfTheRecord = (record: SignedReport): string => {
  const label = analysisLabel(record.analysisType);
  return label ? `The ${label}` : 'The family’s samples';
};

/**
 * A monogenic NIPT family's NIPT results, as its record froze them. Any other family's record
 * holds none, and nothing is said of them.
 */
const NiptResults: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) =>
  record.nipt.state !== 'absent' ? (
    <RecordSectionBlock title="NIPT results" what="the NIPT results" section={record.nipt} version={version}>
      {(nipt) => <NiptResultsBody nipt={nipt} />}
    </RecordSectionBlock>
  ) : null;

/** A finding as the record froze it: where, how large, ccnv's values and its verdict. */
const describeCniptFinding = (finding: CniptFindingOut): string => {
  const where = `chr${finding.chrom}:${formatCount(finding.start)}–${formatCount(finding.end)}`;
  const kind = finding.kind === 'chromosome' ? `aneuploidy (${finding.direction})` : `segmental ${finding.direction}`;
  const values = [
    `${finding.size_mb} Mb`,
    kind,
    `log2 ratio ${Number(finding.ratio.toPrecision(3))}`,
    finding.zscore !== null ? `z ${Number(finding.zscore.toPrecision(3))}` : null,
    finding.implied_ff !== null
      ? `implied FF ${percent(finding.implied_ff)}${finding.implied_ff_ratio !== null ? ` (${finding.implied_ff_ratio} × FF)` : ''}`
      : null,
    finding.discordant ? 'discordant by ccnv' : null,
    finding.origin_call ? `origin ${finding.origin_call}` : null,
  ].filter((part): part is string => part !== null);
  return `${where} (${values.join(', ')}): ${cniptVerdictLabel(finding.verdict)}${
    finding.reasons.length ? ` — ${finding.reasons.join('; ')}` : ''
  }`;
};

const CniptSampleBody: React.FC<{ sample: SnapshotCniptSample }> = ({ sample }) => {
  const headline = new Set<string>(HEADLINE_TARGETS);
  const ordered = [
    ...HEADLINE_TARGETS.map((key) => sample.targets.find((target) => target.target === key)).filter(
      (target): target is SnapshotCniptSample['targets'][number] => target !== undefined,
    ),
    ...sample.targets.filter((target) => !headline.has(target.target) && target.verdict !== 'low_risk'),
  ];
  const otherLowRisk = sample.targets.filter((target) => !headline.has(target.target) && target.verdict === 'low_risk');
  const ff = sample.fetal_fraction;
  const estimates = [
    `active ${percent(ff.active)}${ff.active_se !== null ? ` ± ${percent(ff.active_se)}` : ''}${ff.active_source ? ` (${ff.active_source})` : ''}`,
    ff.ffy !== null ? `FFY ${percent(ff.ffy)}` : null,
    ff.ffx !== null ? `FFX ${percent(ff.ffx)}` : null,
    ff.ffa !== null ? `FFA ${percent(ff.ffa)}` : null,
    ff.ff_size !== null ? `from fragment sizes ${percent(ff.ff_size)}` : null,
  ].filter((part): part is string => part !== null);
  const provisional = sample.bounds.filter((bound) => bound.provisional);
  return (
    <div className="report-section">
      <h3 className="report-subheading">Maternal plasma {sample.sample_id}</h3>
      {sample.status === 'no_result' ? (
        <p className="report-paragraph">
          No result: {sample.no_result_reasons.length ? sample.no_result_reasons.join('; ') : 'no reason in the record'}.
        </p>
      ) : null}
      <ul className="report-signed-list" aria-label={`Result of ${sample.sample_id}`}>
        {ordered.map((target) => (
          <li key={target.target}>
            {cniptTargetLabel(target.target)}
            {target.claimed ? '' : ` (${OUTSIDE_CLAIM})`}: {cniptVerdictLabel(target.verdict)}
            {target.reasons.length ? ` — ${target.reasons.join('; ')}` : ''}
          </li>
        ))}
        {otherLowRisk.length ? (
          <li>
            {otherLowRisk.length === 1 ? cniptTargetLabel(otherLowRisk[0].target) : `The ${otherLowRisk.length} other autosomes`}
            {` (${OUTSIDE_CLAIM})`}:{' '}Low risk
          </li>
        ) : null}
      </ul>
      <p className="report-paragraph">{CNIPT_CLAIM_NOTE}</p>
      <ul className="report-signed-list">
        <li>
          Fetal fraction: {percent(ff.effective)} (effective); {estimates.join(', ')}
        </li>
        <li>
          Fetal sex: {sample.fetal_sex}; sex chromosomes {sample.sca.call}
          {sample.sca.confidence !== null ? ` (confidence ${percent(sample.sca.confidence, 2)})` : ''}
          {sample.gestation ? `; pregnancy ${sample.gestation}` : ''}
        </li>
        <li>Resolution: {sample.limits_of_detection.statement}</li>
        {sample.warnings.length ? <li>Warnings: {sample.warnings.join('; ')}</li> : null}
      </ul>
      <h4 className="report-subheading">Findings ({sample.findings.length})</h4>
      {sample.findings.length ? (
        <ul className="report-signed-list" aria-label={`Findings of ${sample.sample_id}`}>
          {sample.findings.map((finding, index) => (
            <li key={`${finding.chrom}:${finding.start}:${index}`}>{describeCniptFinding(finding)}</li>
          ))}
        </ul>
      ) : (
        <p className="report-paragraph">No segment reached the grey zone, and ccnv called none.</p>
      )}
      <h4 className="report-subheading">Bounds of the rule</h4>
      {provisional.length ? (
        <p className="report-paragraph" role="note">
          The result rests on provisional bounds, which QA had not set when this version was signed:{' '}
          {provisional.map((bound) => bound.label.replace(/^cNIPT: /, '')).join('; ')}.
        </p>
      ) : null}
      <ul className="report-signed-list">
        {sample.bounds.map((bound) => (
          <li key={bound.key}>
            {bound.label}: {bound.warn_value !== null ? `warning ${boundValue(bound.warn_value, bound.unit)}, ` : ''}
            error {boundValue(bound.error_value, bound.unit)} ({bound.provisional ? 'provisional' : 'QA'})
          </li>
        ))}
      </ul>
      <h4 className="report-subheading">Inputs</h4>
      <ul className="report-signed-list">
        <li>
          ccnv QC file: {sample.qc_file} (as kept, digest {sample.inputs.qc_digest.slice(0, 12)})
        </li>
        <li>
          Segments read: {sample.inputs.segments} (digest {sample.inputs.segments_digest.slice(0, 12)})
          {sample.inputs.segment_files.length
            ? `, loaded from ${sample.inputs.segment_files
                .map(
                  (file) =>
                    `${file.file} (${file.rows !== null ? `${formatCount(file.rows)} rows` : 'rows not recorded'}${
                      file.loaded_at ? `, ${formatReportTime(file.loaded_at)}` : ''
                    })`,
                )
                .join(', ')}`
            : ''}
        </li>
      </ul>
    </div>
  );
};

/**
 * A conventional NIPT family's results, as the record froze them: each maternal plasma's result
 * per target, the findings, the fetal fractions, the bounds the rule applied and its inputs. The
 * record of a family without ccnv output has no such section.
 */
const CniptResults: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) =>
  record.cnipt.state !== 'absent' ? (
    <RecordSectionBlock
      title="Conventional NIPT results"
      what="the conventional NIPT results"
      section={record.cnipt}
      version={version}
    >
      {(cnipt) => (
        <>
          <p className="report-paragraph">
            The conventional NIPT screening result of each maternal plasma
            {pregnancyOf(cnipt.analysis) !== null ? ` of pregnancy ${pregnancyOf(cnipt.analysis)}` : ''}, by the rule of
            z-score and fetal-fraction concordance, as CoGA computed it from ccnv&rsquo;s output when this version was
            signed.
          </p>
          <MultiplePregnancyNote note={cnipt.multiple_pregnancy_note} fetuses={cnipt.fetuses} />
          {cnipt.samples.length ? (
            cnipt.samples.map((sample) => <CniptSampleBody key={sample.sample_id} sample={sample} />)
          ) : (
            <p className="report-paragraph">The record holds no maternal plasma.</p>
          )}
        </>
      )}
    </RecordSectionBlock>
  ) : null;

/**
 * A PGT family's embryo calls at the ROI, as the record froze them: the calls the family page
 * showed, each with what it rests on. The record of any other family has no such section.
 */
const PgtAnalysisSection: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => {
  const section = record.pgtAnalysis;
  if (section.state === 'absent') return null;
  return (
    <RecordSectionBlock
      title="PGT embryo results"
      what="the PGT embryo results"
      section={section}
      version={version}
    >
      {(analysis) => {
        const roi = analysis.region_of_interest;
        const disease = describeDiseaseHaplotypes(analysis);
        const phaseCorrections = describeSignedPhaseCorrections(analysis);
        const members = describePgtMembers(analysis.members);
        return (
          <>
            {roi ? (
              <p className="report-paragraph">
                Each embryo’s call at the region of interest <strong>{roi.label}</strong> ({roi.chrom}:
                {roi.start.toLocaleString()}–{roi.end.toLocaleString()}), as the family page showed it when version{' '}
                {version} was signed. Inheritance model: {describePgtInheritance(analysis)}.{' '}
                {analysis.inputs.blocks_outdated
                  ? 'The haplotype blocks were built for another pedigree or other sexes than the family’s, so no embryo was called from them.'
                  : disease
                    ? `Disease haplotype at the ROI: ${disease}.`
                    : 'No disease haplotype could be resolved at the ROI, so no embryo could be called.'}
              </p>
            ) : (
              <p className="report-paragraph">
                The family had no region of interest when version {version} was signed, so no embryo was called.
              </p>
            )}
            {phaseCorrections ? (
              <p className="report-paragraph" role="note">
                {phaseCorrections}
              </p>
            ) : null}
            {analysis.embryos.some((embryo) => embryo.qc_verdict) ? (
              <p className="report-paragraph">
                Each embryo’s phasing QC at the ROI was checked against these thresholds:{' '}
                {describeQcThresholds(analysis.rules.qc_thresholds)}. A call that did not meet them carries a warning
                and stands as called. {describeMixedHomologsRule(analysis.rules.qc_thresholds)}
              </p>
            ) : null}
            {analysis.embryos.length ? (
              <ul className="report-signed-list">
                {analysis.embryos.map((embryo, index) => {
                  const inherited = describeInherited(embryo.inherited);
                  const warning = embryo.sex_dependent
                    ? sexUnknownWarning({ ifMale: embryo.sex_dependent.if_male, ifFemale: embryo.sex_dependent.if_female })
                    : describeNoCall(embryo, analysis);
                  return (
                    <li key={`${embryo.sample}-${index}`}>
                      <strong>{embryo.sample}</strong>
                      {embryo.sex ? ` (${embryo.sex})` : ''}: <strong>{describeEmbryoCall(embryo)}</strong>.
                      {inherited ? ` Inherited at the ROI: ${inherited}.` : ''}
                      {warning ? ` ${warning}` : ''}
                      {embryo.recombinations.length
                        ? ` ⚠ Recombination inside the ROI or within ${analysis.rules.recombination_flank.toLocaleString()} bp of it, at ${embryo.recombinations
                            .map((at) => at.toLocaleString())
                            .join(', ')}.`
                        : ''}
                      {embryo.qc
                        ? ` QC at the ROI: ${describeEmbryoQc(embryo.qc)}.`
                        : embryo.call && !analysis.inputs.blocks_outdated
                          ? ` QC at the ROI: not counted (${
                              analysis.inputs.markers_truncated
                                ? 'the ROI and its flanks hold more sites than the marker review reads'
                                : 'the embryo is not recorded as a child of the couple'
                            }).`
                          : ''}
                      {embryo.qc_verdict ? ` ${describeSignedQcVerdict(embryo.qc_verdict)}` : ''}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="report-paragraph">The record lists no embryo.</p>
            )}
            {members ? (
              <p className="report-paragraph">The members’ roles and statuses as the analysis read them: {members}.</p>
            ) : null}
            <p className="report-paragraph">Read from {describePgtInputs(analysis)}.</p>
          </>
        );
      }}
    </RecordSectionBlock>
  );
};

/**
 * What the analysis looked at beyond the reported variants, as the record froze it: a PGT
 * family's embryo calls, the gene panels its searches applied, the repeat expansions and
 * Paraphase results of the family's samples, what each of their coverage tracks held, and the
 * reference-data releases.
 */
const AnalysisSections: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => (
  <>
    <PgtAnalysisSection record={record} version={version} />

    <RecordSectionBlock
      title="Gene panels applied"
      what="the gene panels the analysis applied"
      section={record.genePanels}
      version={version}
    >
      {({ applied: panels }) =>
        panels.length ? (
          <>
            <p className="report-paragraph">
              The family’s searches applied {panels.length === 1 ? 'this gene-panel version' : 'these gene-panel versions'}:
            </p>
            <ul className="report-signed-list">
              {panels.map((panel) => (
                <li key={`${panel.panel_id}-${panel.version}-${panel.external_version ?? ''}`}>{describeGenePanel(panel)}</li>
              ))}
            </ul>
          </>
        ) : (
          <p className="report-paragraph">No search of the family applied a gene panel.</p>
        )
      }
    </RecordSectionBlock>

    <RecordSectionBlock
      title="Repeat expansions"
      what="the repeat-expansion calls"
      section={record.repeatExpansions}
      version={version}
    >
      {(repeats) => (
        <>
          <p className="report-paragraph">
            Each call’s status as CoGA classified it when this version was signed, against the
            repeat catalogue of {describeRepeatCatalogue(repeats.catalogue)}.
          </p>
          <p className="report-paragraph">{describeCountUnitMargin(repeats.count_unit_margin)}</p>
          {/* Only where a count correction was frozen. */}
          {describeCountCorrections(repeats) ? (
            <p className="report-paragraph">{describeCountCorrections(repeats)}</p>
          ) : null}
          {repeats.loci.length ? (
            <ul className="report-signed-list">
              {repeats.loci.map((locus, index) => (
                <li key={`${locus.locus_id}-${index}`}>
                  <strong>
                    {locus.gene ?? locus.locus_id}
                    {locus.locus_id !== locus.gene ? ` (${locus.locus_id})` : ''}
                  </strong>
                  {locus.disease ? `, ${locus.disease}` : ''}: {repeatStatusLabel(locus.status)} ({describeRepeatThresholds(locus)}
                  {locus.motif ? `; motif ${locus.motif}` : ''}).{' '}
                  {describeRepeatLocusCalls(locus)}
                </li>
              ))}
            </ul>
          ) : (
            <p className="report-paragraph">{callsOfTheRecord(record)} had no repeat-expansion calls.</p>
          )}
        </>
      )}
    </RecordSectionBlock>

    <RecordSectionBlock
      title="Paraphase"
      what="the Paraphase results"
      section={record.paraphase}
      version={version}
    >
      {(paraphase) => (
        <>
          <p className="report-paragraph">
            Each result’s status as CoGA read it when this version was signed, by the catalogue of{' '}
            {describeParaphaseCatalogue(paraphase.catalogue)}.
          </p>
          {paraphase.genes.length ? (
            <ul className="report-signed-list">
              {paraphase.genes.map((gene, index) => {
                const rules = [describeStatusRule(gene.status_rule), describeAlleleRule(gene.allele_rule)].filter(
                  (rule): rule is string => rule !== null,
                );
                return (
                  <li key={`${gene.gene}-${index}`}>
                    <strong>{gene.gene}</strong>
                    {gene.region ? ` (${gene.region})` : ''}
                    {rules.length ? ` — ${rules.join('; ')}` : ' — no automatic call'}.{' '}
                    {gene.samples
                      .map(
                        (sample) =>
                          `${sample.sample}: ${paraphaseStatusWords(sample.status)}${
                            sample.copy_number.length
                              ? ` (${sample.copy_number.map((metric) => `${metric.label} ${metric.value ?? 'no call'}`).join(', ')})`
                              : ''
                          }${sample.copy_number_signal ? ', copy-number change' : ''}${
                            sample.allele_reading ? `, ${describeAlleleReading(sample.allele_reading)}` : ''
                          }`,
                      )
                      .join('; ') || 'No sample has a result.'}
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="report-paragraph">{callsOfTheRecord(record)} had no Paraphase results.</p>
          )}
        </>
      )}
    </RecordSectionBlock>

    <CoverageTracksSection record={record} version={version} />

    <PackageIntakeSection record={record} version={version} />

    <ReferenceDataSection record={record} />
  </>
);

/** The reference-data releases the analysis read, each part as the record froze it. */
const ReferenceDataSection: React.FC<{ record: SignedReport }> = ({ record }) => {
  const { geneReference, clinicalCnvs, clinvarCoga } = record.referenceData;
  return (
    <section className="surface-card report-signed-checks">
      <h2 className="report-audit-heading">Reference-data releases</h2>
      <ul className="report-signed-list">
        <li>
          Gene reference, for the reported variants’ genes:{' '}
          {geneReference.state === 'recorded' ? (
            <>
              {describeGeneReferenceReleases(geneReference.value) ?? 'no release recorded'}
              {geneReference.value.sources.length ? (
                <ul className="report-signed-list">
                  {geneReference.value.sources.map((source, index) => (
                    <li key={`${source.source}-${index}`}>
                      {geneReferenceSourceLabel(source.source)} {source.release ?? '(no release)'}
                      {source.status ? ` — ${source.status}` : ''}: {source.genes.join(', ')}
                    </li>
                  ))}
                </ul>
              ) : null}
              {geneReference.value.not_in_reference.length
                ? ` Not in the gene reference: ${geneReference.value.not_in_reference.join(', ')}.`
                : ''}
            </>
          ) : (
            `not captured (${geneReference.reason})`
          )}
        </li>
        <li>
          Clinical CNV knowledgebase:{' '}
          {clinicalCnvs.state === 'recorded'
            ? describeCnvKnowledgebase(clinicalCnvs.value)
            : `not captured (${clinicalCnvs.reason})`}
        </li>
        <li>
          ClinVar:{' '}
          {clinvarCoga.state === 'recorded' ? describeClinvarRelease(clinvarCoga.value) : `not captured (${clinvarCoga.reason})`}
        </li>
        <li>
          PanelApp: each PanelApp panel’s version is listed with the panel, under Gene panels
          applied.
        </li>
      </ul>
    </section>
  );
};

/** One package folder's change as the record froze it, in the words of its analysis. */
const SignedPackageSourceChangeLines: React.FC<{ change: SnapshotPackageSourceChange }> = ({ change }) => {
  const label = analysisLabel(change.analysis_type);
  const whose = `The package folder the family’s ${label ? `${label} ` : ''}data came from (${change.folder})`;
  if (change.kind === 'gone' && change.archived) {
    const { archived_at: archivedAt, archived_by: archivedBy, reason } = change.archived;
    return (
      <>
        <p className="report-paragraph">
          {`${whose} was gone since its import, and had been confirmed as archived by ${archivedBy} on ${formatReportTime(
            archivedAt,
          )}. Its source files (the read files IGV shows, the signal tracks and the QC report) were archived and no longer available; no acknowledgement was needed.`}
        </p>
        {reason ? <p className="report-paragraph">Reason: {reason}</p> : null}
      </>
    );
  }
  return (
    <>
      <p className="report-paragraph">
        {change.kind === 'gone'
          ? `${whose} was gone, or could not be read, since its import: the source files (the read files IGV shows, the signal tracks and the QC report) were no longer available.`
          : `${whose} had ${describePackageSourceChange(change)} since its import${
              change.fingerprint ? ` (fingerprint ${change.fingerprint.slice(0, 12)}` : ''
            }${change.fingerprint && change.imported_fingerprint ? `, imported as ${change.imported_fingerprint.slice(0, 12)})` : change.fingerprint ? ')' : ''}.`}
        {change.detected_at ? ` Found ${formatReportTime(change.detected_at)}.` : ''}
        {change.found_at_sign_out ? ' Found by the sign-out’s own check of the folder.' : ''}
      </p>
      <PackageSourceChangePaths change={change} />
    </>
  );
};

/**
 * Whether each package folder the family's data came from (one per analysis it was imported for)
 * had changed, or gone, since its import when this version was signed (owner decision of
 * 2026-11-11): what changed, or that the source files were no longer available, and the
 * acknowledgement that let the sign-out through.
 */
const SignedPackageSource: React.FC<{ record: SignedReport }> = ({ record }) => {
  const changes = record.packageSourceChanges;
  if (!changes.length) {
    return (
      <p className="report-paragraph">
        The package folder the family’s data came from was as it was imported (or the family was not
        imported from a delivered package), by the import watcher and the sign-out’s own check.
      </p>
    );
  }
  const acknowledged = changes.some((change) => !(change.kind === 'gone' && change.archived));
  return (
    <>
      {changes.map((change) => (
        <SignedPackageSourceChangeLines key={change.analysis_type} change={change} />
      ))}
      {acknowledged ? (
        <p className="report-paragraph">
          {acknowledgementLine(record.packageSourceAcknowledgement) ?? 'No acknowledgement is recorded.'}
        </p>
      ) : null}
    </>
  );
};

/** The checks frozen at sign-out: Sample QC, sequencing QC and the import's completeness. */
const SignedChecks: React.FC<{ record: SignedReport }> = ({ record }) => {
  const { sampleQc, sequencingQc, importIncomplete: failedImport, importUnfinished: unfinished } = record;
  return (
    <section className="surface-card report-signed-checks">
      <h2 className="report-audit-heading">Checks at sign-out</h2>
      <div className="report-section">
        <h3 className="report-subheading">Sample QC</h3>
        <p className="report-paragraph">
          Overall: <strong>{qcStatusLabel(sampleQc.overallStatus)}</strong>
          {sampleQc.applicationLabel ? ` (${sampleQc.applicationLabel})` : ''}.
        </p>
        {sampleQc.checks.length ? (
          <ul className="report-signed-list">
            {sampleQc.checks.map((check, index) => (
              <li key={`${check.label}-${index}`}>
                {check.label}: {qcStatusLabel(check.status)}
                {check.message ? ` — ${check.message}` : ''}
              </li>
            ))}
          </ul>
        ) : null}
        {sampleQc.notes.map((note, index) => (
          <p key={index} className="report-paragraph">
            {note}
          </p>
        ))}
        {acknowledgementLine(record.qcAcknowledgement) ? (
          <p className="report-paragraph">{acknowledgementLine(record.qcAcknowledgement)}</p>
        ) : null}
      </div>
      <div className="report-section">
        <h3 className="report-subheading">Sequencing QC</h3>
        {sequencingQc.unavailable ? (
          <p className="report-paragraph">
            The QC cut-offs could not be resolved when this version was signed (
            {sequencingQc.unavailable}), so the record holds no sequencing-QC verdicts.
          </p>
        ) : !sequencingQc.analyses.some((entry) => entry.samples.length) ? (
          <p className="report-paragraph">No sequencing-QC values were recorded for the family’s samples.</p>
        ) : (
          // Each analysis's QC, judged against its own cut-offs: named when there are several.
          sequencingQc.analyses.map((entry) => (
            <React.Fragment key={entry.analysis}>
              <p className="report-paragraph">
                {sequencingQc.analyses.length > 1 ? `${analysisLabel(entry.analysis) ?? entry.analysis}: ` : ''}
                {entry.profileLabels.length
                  ? `judged against the cut-offs of ${entry.profileLabels.join(', else ')}, each warning and error cut-off on its own.`
                  : 'no QC profile applied.'}
              </p>
              <ul className="report-signed-list">
                {entry.samples.map((sample) => (
                  <li key={sample.sampleId}>
                    {sample.sampleId}: {qcStatusLabel(sample.verdict)}
                    {sample.metrics.length ? ` — ${sample.metrics.map(describeSignedQcMetric).join('; ')}` : ''}
                  </li>
                ))}
              </ul>
            </React.Fragment>
          ))
        )}
      </div>
      <div className="report-section">
        <h3 className="report-subheading">Repeat and Paraphase calls without a review</h3>
        {!record.findingReviews.unreviewed.length ? (
          <p className="report-paragraph">Every abnormal repeat and Paraphase call had a review.</p>
        ) : (
          <>
            <ul className="report-signed-list">
              {record.findingReviews.unreviewed.map((finding, index) => (
                <li key={`${finding.kind}-${finding.key ?? 'unreadable'}-${index}`}>
                  {describeUnreviewedFinding(finding)}
                </li>
              ))}
            </ul>
            <p className="report-paragraph">
              {acknowledgementLine(record.unreviewedAcknowledgement) ?? 'No acknowledgement is recorded.'}
            </p>
          </>
        )}
      </div>
      <div className="report-section">
        <h3 className="report-subheading">Package folder after its import</h3>
        <SignedPackageSource record={record} />
      </div>
      <div className="report-section">
        <h3 className="report-subheading">Data import</h3>
        {!failedImport && !unfinished.length ? (
          <p className="report-paragraph">The family’s data had imported completely.</p>
        ) : (
          <p className="report-paragraph">
            {failedImport ? (
              <>
                The family’s data was incomplete:{' '}
                {failedImport.failedDatasets.length
                  ? `${joinWithAnd(
                      failedImport.failedDatasets.map((name) => failedDatasetWords(failedImport, name)),
                    )} failed to import`
                  : 'which datasets failed was not recorded'}
                {failedImport.importedDatasets.length
                  ? `; ${joinWithAnd(failedImport.importedDatasets)} did import`
                  : ''}
                {' '}(import of {formatReportTime(failedImport.at)}).
                {failuresByJob(failedImport)
                  ? ` Import jobs: ${failuresByJob(failedImport)!
                      .map(([job, names]) => `${joinWithAnd(names)} in ${job}`)
                      .join('; ')}.`
                  : failedImport.jobId
                    ? ` Import job ${failedImport.jobId}.`
                    : ''}
                {failedImport.withoutJob.length
                  ? ` No import job records the error of ${joinWithAnd(failedImport.withoutJob)}, which failed in a single-file upload or in an import run outside a job.`
                  : ''}{' '}
              </>
            ) : null}
            {unfinished.map((entry) => (
              <React.Fragment key={entry.key}>{describeSignedUnfinished(entry)} </React.Fragment>
            ))}
            {acknowledgementLine(record.importAcknowledgement) ?? 'No acknowledgement is recorded.'}
          </p>
        )}
      </div>
    </section>
  );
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
  const detailQuery = useQuery<ReportSignoutDetail>({
    queryKey: ['family', familyId, 'report-signout', version],
    queryFn: async () =>
      (await api.get(apiPath`/families/${familyId}/report/sign-outs/${version}`))
        .data as ReportSignoutDetail,
  });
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
  // The repeat and Paraphase reviews whose calls had changed, were gone or could not be compared.
  const findingDrift = (record?.findingReviews.reviews ?? []).filter((review) => review.drift.status !== 'unchanged');
  // The drift at sign-out of the small variants', the SV/CNV classifications and the repeat and
  // Paraphase reviews, counted as one.
  const driftedAtSignout =
    (record?.drift.drifted_count ?? 0) + (record?.structuralDrift.drifted_count ?? 0) + findingDrift.length;
  // The small variants' drift the sign-out counted, and apart the noted entries: a ClinVar review
  // status or stars that moved on the same classification, shown and not counted (B5).
  const { counted: driftAtSignout, noted: notedAtSignout } = splitNotedDrift(record?.drift.drifted ?? []);
  const checkedAtSignout = record
    ? record.drift.checked + record.structuralDrift.checked + record.findingReviews.reviews.length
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

      <section
        className={`surface-card report-signout report-signed-record${
          tampered ? ' report-signed-record--tampered' : superseded ? ' report-signed-record--superseded' : ''
        }`}
        aria-label={`Signed version ${version}`}
      >
        <p className="report-signout-line">
          Signed version {version}
          {analysisWords} — signed out by <strong>{detail.signed_out_by}</strong> on{' '}
          {formatReportTime(detail.signed_out_at)}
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
        {superseded ? (
          <p className="report-signed-warning" role="note">
            <strong>Superseded.</strong> Signed version {superseded.version}, signed out by{' '}
            {superseded.signed_out_by} on {formatReportTime(superseded.signed_out_at)}, is the latest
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
                {describeReportSections(check.data?.changed_sections ?? [])}. This page still shows version {version} as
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
          {downloadError ? (
            <span className="report-signout-download-error" role="alert">
              {' '}
              {downloadError.message}
            </span>
          ) : null}
        </p>
      </section>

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
              <strong>{record.familyId}</strong>.
            </p>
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
                  {findingDrift.map((review) => (
                    <li key={`${review.kind}:${review.key}`}>
                      <strong>{review.gene ?? review.key}</strong> ({FINDING_NOUN[review.kind]} review) —{' '}
                      {FINDING_DRIFT_WORDS[review.drift.status] ?? review.drift.status}
                      {review.drift.changes.length ? `: ${review.drift.changes.join('; ')}` : ''}
                      {review.reviewedBy ? (
                        <span className="report-drift-meta"> (reviewed by {review.reviewedBy})</span>
                      ) : null}
                    </li>
                  ))}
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

          <NiptResults record={record} version={version} />
          <CniptResults record={record} version={version} />

          {record.reportedVariants.map((variant, index) => (
            <SmallVariantCard
              key={`${variant.variantId}-${index}`}
              variant={variant}
              descriptions={record.variantDescriptions}
              version={version}
            />
          ))}
          {record.reportedStructuralVariants.map((variant, index) => (
            <StructuralVariantCard
              key={`sv-${variant.variantId}-${index}`}
              variant={variant}
              descriptions={record.variantDescriptions}
              version={version}
            />
          ))}
          {!record.reportedVariants.length && !record.reportedStructuralVariants.length ? (
            <section className="surface-card report-empty">
              <p className="report-paragraph">No variants were tagged for reporting in this version.</p>
            </section>
          ) : null}

          <ReportedFindings
            findings={record.findingReviews.reviews.map(signedReportedFinding).filter((finding) => finding !== null)}
          />

          <AnalysisSections record={record} version={version} />

          <SignedChecks record={record} />
        </>
      )}

      <footer className="surface-card report-footer">
        <p className="report-footer-timestamp">
          Signed version {version} · signed out {formatReportTime(detail.signed_out_at)}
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
