import React from 'react';
import type {
  SnapshotIntakeChange,
  SnapshotIntakeDelivery,
  SnapshotPackageSourceChange,
} from '../../lib/apiSchema.generated';
import { sexUnknownWarning } from '../../lib/embryoSegregation';
import { repeatStatusLabel } from '../../lib/repeatStatus';
import { memberAddedOrRemoved } from '../../components/IntakeCorrectionsNotice';
import {
  PackageSourceChangePaths,
  describePackageSourceChange,
} from '../../components/PackageSourceChangedBanner';
import RecordSectionBlock from './SignedRecordSectionBlock';
import { formatUtcMinute, joinWithAnd } from '../../lib/format';
import { analysisLabel } from '../../lib/familyAnalyses';
import { failedDatasetWords, failuresByJob } from '../../components/ImportIncompleteBanner';
import {
  coverageTrackCaller,
  describeAlleleRule,
  describeCnvKnowledgebase,
  describeCoverageContent,
  describeCoverageFiles,
  describeAlleleReading,
  describeCoverageTracks,
  describeGenePanel,
  describeGeneReferenceReleases,
  describeParaphaseCatalogue,
  describeRepeatCatalogue,
  describeClinvarRelease,
  describeStatusRule,
  geneReferenceSourceLabel,
  isNiptRecord,
  describeUnreviewedFinding,
  paraphaseStatusWords,
  type SignedReport,
} from './signedReportRecord';
import { describeSignedQcMetric, qcStatusLabel } from './signedQcWording';
import {
  describeCountCorrections,
  describeCountUnitMargin,
  describeRepeatLocusCalls,
  describeRepeatThresholds,
} from './signedRepeatWording';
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
import { callsOfTheRecord } from './SignedNiptSections';
import { acknowledgementLine, describeSignedUnfinished } from './SignedFamilyReport';

/** The reference-data releases in one line, beside the modules in the footer. */
export const describeReferenceDataLine = (record: SignedReport | null): string => {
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
export const describeCoverageTracksLine = (record: SignedReport | null): string => {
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
              {correction.at ? `, ${formatUtcMinute(correction.at)}` : ''}: {correction.reason ?? 'no reason recorded'}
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
export const AnalysisSections: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) => (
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
                            sample.fusion_count !== null
                              ? `, ${sample.fusion_count} fusion ${sample.fusion_count === 1 ? 'read' : 'reads'}`
                              : ''
                          }${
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
          {`${whose} was gone since its import, and had been confirmed as archived by ${archivedBy} on ${formatUtcMinute(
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
        {change.detected_at ? ` Found ${formatUtcMinute(change.detected_at)}.` : ''}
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
export const SignedChecks: React.FC<{ record: SignedReport }> = ({ record }) => {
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
                {' '}(import of {formatUtcMinute(failedImport.at)}).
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
