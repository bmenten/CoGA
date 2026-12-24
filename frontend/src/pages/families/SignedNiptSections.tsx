import React from 'react';
import type {
  CniptFindingOut,
  SnapshotCniptSample,
  SnapshotNipt,
  SnapshotNiptDiagnosticCandidate,
} from '../../lib/apiSchema.generated';
import RecordSectionBlock from './SignedRecordSectionBlock';
import { formatCount, formatUtcMinute } from '../../lib/format';
import { analysisLabel, pregnancyOf } from '../../lib/familyAnalyses';
import { CATEGORY_LABELS, depth, pct } from './niptClassification';
import {
  boundValue,
  CNIPT_CLAIM_NOTE,
  cniptTargetLabel,
  cniptVerdictLabel,
  describeCniptFindingContents,
  describeCniptAssessment,
  orderCniptTargets,
  OUTSIDE_CLAIM,
  percent,
} from './cniptResult';
import { NIPT_QUALITY_FAILURE_LABELS } from './NiptQcPanel';
import { describeDiagnosticCriteria } from './NiptDiagnosticCandidates';
import { type SignedReport } from './signedReportRecord';
import { qcStatusLabel } from './signedQcWording';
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
import MultiplePregnancyNote from './MultiplePregnancyNote';
import PregnancyStatement from './PregnancyStatement';

/** The line on top of a signed NIPT: whether its pregnancy lay within the validated population, from
 * the facts stated when the version was signed. Nothing in the record of another analysis. */
export const SignedPregnancy: React.FC<{ pregnancy: SignedReport['pregnancy'] }> = ({ pregnancy }) =>
  pregnancy.state === 'recorded' ? (
    <PregnancyStatement pregnancy={pregnancy.value} />
  ) : pregnancy.state === 'unavailable' ? (
    <p className="status-note status-note--warning" role="note" data-testid="pregnancy-statement">
      {pregnancy.reason}
    </p>
  ) : null;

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
                      }${table.loaded_at ? `, loaded ${formatUtcMinute(table.loaded_at)}` : ''}`,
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
export const callsOfTheRecord = (record: SignedReport): string => {
  const label = analysisLabel(record.analysisType);
  return label ? `The ${label}` : 'The family’s samples';
};

/**
 * A monogenic NIPT family's NIPT results, as its record froze them. Any other family's record
 * holds none, and nothing is said of them.
 */
export const NiptResults: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) =>
  record.nipt.state !== 'absent' ? (
    <RecordSectionBlock title="NIPT results" what="the NIPT results" section={record.nipt} version={version}>
      {(nipt) => <NiptResultsBody nipt={nipt} />}
    </RecordSectionBlock>
  ) : null;

/** The releases of ClinGen's dosage file a finding's genes were looked up in. */
const dosageReleases = ({ genes }: CniptFindingOut): string[] =>
  genes?.dosage_releases.length
    ? [
        `ClinGen dosage file: ${genes.dosage_releases
          .map(({ release, checksum }) => `${release ?? 'release not stated'} (SHA-256 ${checksum ?? 'not stated'})`)
          .join('; ')}`,
      ]
    : [];

/** A finding as the record froze it: where, how large, ccnv's values, its verdict and its names. */
const describeCniptFinding = (finding: CniptFindingOut): string => {
  const where = `chr${finding.chrom}:${formatCount(finding.start)}–${formatCount(finding.end)}`;
  const kind = finding.kind === 'chromosome' ? `aneuploidy (${finding.direction})` : `segmental ${finding.direction}`;
  const values = [
    finding.cytoband,
    `${finding.size_mb} Mb`,
    kind,
    `log2 ratio ${Number(finding.ratio.toPrecision(3))}`,
    finding.zscore !== null ? `z ${Number(finding.zscore.toPrecision(3))}` : null,
    finding.implied_ff !== null
      ? `implied FF ${percent(finding.implied_ff)}${finding.implied_ff_ratio !== null ? ` (${finding.implied_ff_ratio} × FF)` : ''}`
      : null,
    finding.discordant
      ? `discordant by ccnv${finding.discordance_reason ? ` (${finding.discordance_reason})` : ''}`
      : null,
    finding.origin_call ? `origin ${finding.origin_call}` : null,
  ].filter((part): part is string => part !== null);
  return `${where} (${values.join(', ')}): ${cniptVerdictLabel(finding.verdict)}${
    finding.reasons.length ? ` — ${finding.reasons.join('; ')}` : ''
  }${['', ...describeCniptFindingContents(finding), ...dosageReleases(finding)].join(' · ')}`;
};

const CniptSampleBody: React.FC<{ sample: SnapshotCniptSample }> = ({ sample }) => {
  const { listed, lowRisk } = orderCniptTargets(sample.targets);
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
        {listed.map((target) => {
          const assessment = describeCniptAssessment(sample, target);
          return (
            <li key={target.target}>
              {cniptTargetLabel(target.target)}
              {target.claimed ? '' : ` (${OUTSIDE_CLAIM})`}: {cniptVerdictLabel(target.verdict)}
              {target.reasons.length ? ` — ${target.reasons.join('; ')}` : ''}
              {assessment ? <div>Assessment: {assessment}</div> : null}
            </li>
          );
        })}
        {lowRisk.length ? (
          <li>
            {lowRisk.length === 1 ? cniptTargetLabel(lowRisk[0].target) : `The ${lowRisk.length} other autosomes`}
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
          {sample.gestation ? `; read by ccnv as a ${sample.gestation} pregnancy` : ''}
        </li>
        <li>Resolution: {sample.limits_of_detection.statement}</li>
        {Object.keys(sample.read_metrics).length ? (
          <li>
            Read metrics:{' '}
            {Object.entries(sample.read_metrics)
              .map(([key, value]) => `${key.replace(/_/g, ' ')} ${value.toLocaleString()}`)
              .join(', ')}
          </li>
        ) : null}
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
      <p className="report-paragraph">
        Rule: profile {sample.rule.threshold_profile}, whole-chromosome share{' '}
        {percent(sample.rule.whole_chromosome_share)}
        {sample.rule.maternal_or_mosaic_origins.length
          ? `, maternal or mosaic origins: ${sample.rule.maternal_or_mosaic_origins.join(', ')}`
          : ''}
        .
      </p>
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
                      file.loaded_at ? `, ${formatUtcMinute(file.loaded_at)}` : ''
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
export const CniptResults: React.FC<{ record: SignedReport; version: number }> = ({ record, version }) =>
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
