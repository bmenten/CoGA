import React from 'react';
import { Link, useLocation, useParams } from 'react-router';
import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { QC_STATUS_CHIP, QC_STATUS_LABEL, worstIntegrityStatus } from '../../lib/qcStatus';
import PageState from '../../components/PageState';
import FamilyLoadFailure from '../../components/FamilyLoadFailure';
import FamilyCaseHeader from './FamilyCaseHeader';
import AnalysisSelect, { useAnalysisNavigation } from './AnalysisSelect';
import { ANALYSIS_PARAM, pregnancyAnalyses, pregnancyAnalysisOf } from '../../lib/familyAnalyses';
import FamilyAncestryPanel from './FamilyAncestryPanel';
import FamilyChromosomeDepthPanel from './FamilyChromosomeDepthPanel';
import FamilyHomozygosityPanel from './FamilyHomozygosityPanel';
import InfoTip from '../../components/InfoTip';
import Pedigree, { type PedigreeQcStatus } from '../../components/visualizations/Pedigree';
import type {
  ApiFamilyRecord,
  ApiSampleIntegrityMendelianCheck,
  ApiSampleIntegrityPaternityCheck,
  ApiSampleIntegrityQc,
  ApiSampleIntegrityRelatednessCheck,
  ApiSampleIntegritySexCheck,
  QcStatus,
} from '../../lib/apiTypes';
import { apiPath } from '../../lib/apiPath';
import { formatResolvedReferenceLabel, useFamilyReference } from '../../lib/reference';
import { parsePedigree } from '../../lib/pedigree';
import { routePath } from '../../lib/routePath';
import { SequencingQcCell, sequencingQcColumns, sequencingQcNote } from './sequencingQcColumns';
import { analysisLabel } from '../../lib/familyAnalyses';
import type { ApiSampleSequencingQcEvaluation } from '../../lib/apiTypes';
import { useFamilyRecord } from '../../lib/useFamilyRecord';
import { relatednessMessage } from './signedQcWording';

/** A member's sequencing QC verdicts, one per analysis, in the analyses' order. */
const sequencingEntries = (
  member: ApiFamilyRecord['members'][number],
): [string, ApiSampleSequencingQcEvaluation][] =>
  Object.entries(member.sequencing_qc ?? {}).sort(([left], [right]) => left.localeCompare(right));

// A check that could not run makes the overall a warning, so "skip" means no check ran.
const OVERALL_COPY: Record<QcStatus, string> = {
  pass: 'All sample-integrity checks passed. No swaps or mislabelled relationships detected.',
  warn: 'Some checks need attention — review the warnings before interpretation.',
  fail: 'A check failed. Resolve possible sample swaps or pedigree errors before interpretation.',
  skip: 'No sample-integrity check could run for this family.',
};

const StatusChip: React.FC<{ status: QcStatus }> = ({ status }) => (
  <span className={QC_STATUS_CHIP[status]}>{QC_STATUS_LABEL[status]}</span>
);

const sexGlyph = (sex?: string | null): string => {
  const value = (sex || '').toLowerCase();
  if (value === 'male' || value === '1') return '♂';
  if (value === 'female' || value === '2') return '♀';
  return '◇';
};

const formatSex = (sex?: string | null): string => {
  const value = (sex || '').toLowerCase();
  if (value === 'male' || value === '1') return 'male';
  if (value === 'female' || value === '2') return 'female';
  return value || 'unknown';
};

// The genetic-sex cell's mark for each sex-check verdict. The sex is read from the chrX
// genotypes or, for a sample without them, from the pipeline's ngs-bits read ratio; the
// check's message says which. Only a pass confirms the recorded sex. A warn did not (the
// sex stayed indeterminate, no sex was recorded to compare with, or an embryo has a large
// gain or loss on chrX or chrY), nor did a skip (no chrX genotypes and no ngs-bits call), so
// neither may look like a match: this is a sample-identity check (TF-06 H4).
const SEX_CHECK_MARK: Record<QcStatus, { tone: string; glyph: string }> = {
  pass: { tone: 'match', glyph: '✓' },
  warn: { tone: 'unconfirmed', glyph: '!' },
  fail: { tone: 'mismatch', glyph: '✗' },
  skip: { tone: 'unchecked', glyph: '?' },
};

// The API types the verdict as a string: an unexpected one reads as unconfirmed.
const sexCheckMark = (status: QcStatus) => SEX_CHECK_MARK[status] ?? SEX_CHECK_MARK.warn;

// The ring tooltip's words for a sex check: "(matches record)" for a pass against a recorded
// sex alone. Any other verdict, and an embryo's pass without a recorded sex, gives its own
// message, which says what the sex was read from: the genotypes, or the reads (ngs-bits) for
// a sample without chrX genotypes.
const sexCheckNote = (check: ApiSampleIntegritySexCheck): string =>
  check.status === 'pass' && check.recorded_sex !== 'unknown'
    ? `Sex ${formatSex(check.inferred_sex)} (matches record)`
    : check.message;

// Roll each sample's sex / Mendelian / relatedness checks into one ring status for the
// pedigree, with a tooltip summarising why. As in the overall verdict, a check that could
// not run counts as a warning: a sample whose sex was not checked never shows a passing
// ring. A sample with no check gets no ring.
const buildQcStatusBySample = (
  qc: ApiSampleIntegrityQc,
): Record<string, PedigreeQcStatus> => {
  const byId = new Map<string, { statuses: QcStatus[]; notes: string[] }>();
  const add = (id: string | undefined, status: QcStatus, note?: string) => {
    const key = (id || '').trim();
    if (!key) return;
    const entry = byId.get(key) ?? { statuses: [], notes: [] };
    entry.statuses.push(status);
    if (note) entry.notes.push(note);
    byId.set(key, entry);
  };

  qc.sex_checks.forEach((c) => add(c.sample_id, c.status, sexCheckNote(c)));
  qc.mendelian_checks.forEach((c) =>
    add(
      c.child,
      c.status,
      `Mendelian error rate ${(c.mendel_rate * 100).toFixed(2)}%`,
    ),
  );
  qc.relatedness_checks.forEach((c) => {
    const note =
      c.status === 'fail'
        ? `Relatedness ${c.sample_a}↔${c.sample_b}: expected ${c.expected_relationship}, observed ${c.inferred_relationship}`
        : undefined;
    add(c.sample_a, c.status, note);
    add(c.sample_b, c.status, note);
  });

  const result: Record<string, PedigreeQcStatus> = {};
  byId.forEach((entry, id) => {
    const status = worstIntegrityStatus(entry.statuses);
    if (status === 'skip') return; // no verdict the ring can draw
    result[id] = {
      status,
      label: entry.notes.join(' · ') || undefined,
    };
  });
  return result;
};

// Each inferred relationship gets a distinct hue so the matrix reads at a glance.
const RELATIONSHIP_COLORS: Record<string, string> = {
  duplicate: '#7c3aed', // self (a same-individual pair) / monozygotic twin / sample duplicate
  'parent-child': '#2563eb',
  sibling: '#0d9488',
  'second-degree': '#d97706',
  'third-degree': '#f59e0b',
  unrelated: '#64748b',
  indeterminate: '#cbd5e1',
};

const relationshipColor = (relationship: string): string =>
  RELATIONSHIP_COLORS[relationship] ?? '#64748b';

const RELATIONSHIP_LEGEND: Array<{ key: string; label: string }> = [
  { key: 'duplicate', label: 'Duplicate / same individual / MZ twin' },
  { key: 'parent-child', label: 'Parent–child' },
  { key: 'sibling', label: 'Sibling' },
  { key: 'second-degree', label: '2nd degree' },
  { key: 'third-degree', label: '3rd degree' },
  { key: 'unrelated', label: 'Unrelated' },
];

const QcRingLegend: React.FC = () => (
  <ul className="qc-ring-legend" aria-label="Pedigree QC legend">
    <li>
      <span className="qc-ring-swatch qc-ring-swatch--pass" /> Checks passed
    </li>
    <li>
      <span className="qc-ring-swatch qc-ring-swatch--warn" /> Warning
    </li>
    <li>
      <span className="qc-ring-swatch qc-ring-swatch--fail" /> Failed — possible swap / sex or pedigree error
    </li>
  </ul>
);

// The integrity columns after Sample and Role: recorded and genetic sex, Mendelian errors, status,
// and before the status the contamination estimate, when a member has one.
const INTEGRITY_COLUMNS = 4;

const ContaminationCell: React.FC<{ estimate?: ApiSampleIntegrityQc['contamination'][number] }> = ({ estimate }) =>
  estimate ? (
    <InfoTip label={estimate.message}>
      {estimate.estimate === null ? 'not estimated' : `${(estimate.estimate * 100).toFixed(1)}%`}
      <span className="qc-mendel-sub"> ({estimate.sites.toLocaleString()} sites)</span>
    </InfoTip>
  ) : (
    <span className="dashboard-link-note">-</span>
  );

/**
 * One row per member: its sample-integrity checks and, beside them under their own heading, its
 * sequencing and embryo QC (`sequencingQcColumns`), one column per measure any member has, and
 * its sequencing-QC verdict. The two groups are judged apart: only the integrity checks make the
 * ring and the page's verdict.
 */
const SampleQcTable: React.FC<{
  members: ApiFamilyRecord['members'];
  sexChecks: ApiSampleIntegritySexCheck[];
  mendelianChecks: ApiSampleIntegrityMendelianCheck[];
  contamination: ApiSampleIntegrityQc['contamination'];
  perSample: Record<string, PedigreeQcStatus>;
}> = ({ members, sexChecks, mendelianChecks, contamination, perSample }) => {
  const sexById = new Map(sexChecks.map((c) => [c.sample_id, c]));
  const mendelByChild = new Map(mendelianChecks.map((c) => [c.child, c]));
  const contaminationById = new Map(contamination.map((estimate) => [estimate.sample_id, estimate]));
  const showsContamination = contamination.length > 0;
  const sequencingColumns = sequencingQcColumns(members);

  return (
    <div className="data-table-shell overflow-x-auto">
      <table className="analysis-table family-members-table">
        <thead>
          {sequencingColumns.length ? (
            <tr>
              <th colSpan={2} aria-hidden="true" />
              <th colSpan={INTEGRITY_COLUMNS + (showsContamination ? 1 : 0)} scope="colgroup" className="qc-column-group">
                Sample integrity
              </th>
              <th colSpan={sequencingColumns.length + 1} scope="colgroup" className="qc-column-group">
                Sequencing &amp; embryo QC
              </th>
            </tr>
          ) : null}
          <tr>
            <th>Sample</th>
            <th>Role</th>
            <th>Recorded sex</th>
            <th>Genetic sex</th>
            <th>Mendelian errors</th>
            {showsContamination ? <th>Contamination (estimate)</th> : null}
            <th>Sample status</th>
            {sequencingColumns.map((column) => (
              <th key={column.key} title={column.label} className="qc-column-head--wrap">
                {column.name}
              </th>
            ))}
            {sequencingColumns.length ? <th>Seq. QC</th> : null}
          </tr>
        </thead>
        <tbody>
          {members.map((member) => {
            const sex = sexById.get(member.sample_id);
            const mendel = mendelByChild.get(member.sample_id);
            const ring = perSample[member.sample_id];
            const sexMark = sex ? sexCheckMark(sex.status) : null;
            return (
              <tr key={member.sample_id}>
                <td>
                  <span className="family-member-identity">
                    <span className="family-member-sex" aria-hidden="true">
                      {sexGlyph(member.sex)}
                    </span>
                    <span className="family-member-name-button">{member.sample_id}</span>
                    {member.affected ? (
                      <span className="family-member-affected" title="Affected">
                        *
                      </span>
                    ) : null}
                  </span>
                </td>
                <td>{member.role || '-'}</td>
                <td>{formatSex(member.sex)}</td>
                <td>
                  {sex && sexMark ? (
                    <InfoTip
                      label={sex.message}
                      className={`qc-genotype-sex qc-genotype-sex--${sexMark.tone}`}
                    >
                      {formatSex(sex.inferred_sex)} {sexMark.glyph}
                    </InfoTip>
                  ) : (
                    <span className="dashboard-link-note">-</span>
                  )}
                </td>
                <td>
                  {mendel ? (
                    <InfoTip
                      label={mendel.message}
                      className={`qc-mendel qc-mendel--${mendel.status === 'pass' ? 'ok' : mendel.status}`}
                    >
                      {(mendel.mendel_rate * 100).toFixed(2)}%
                      <span className="qc-mendel-sub">
                        {' '}
                        ({mendel.mendel_errors.toLocaleString()}/{mendel.informative_sites.toLocaleString()})
                      </span>
                    </InfoTip>
                  ) : (
                    <span className="dashboard-link-note">-</span>
                  )}
                </td>
                {showsContamination ? (
                  <td>
                    <ContaminationCell estimate={contaminationById.get(member.sample_id)} />
                  </td>
                ) : null}
                <td>
                  {ring?.label ? (
                    <InfoTip label={ring.label}>
                      <StatusChip status={ring.status} />
                    </InfoTip>
                  ) : (
                    <StatusChip status={ring?.status ?? 'skip'} />
                  )}
                </td>
                {sequencingColumns.map((column) => (
                  <td key={column.key}>
                    {/* Each analysis's value, named when the sample has the QC of more than one. */}
                    {sequencingEntries(member).length > 1 ? (
                      sequencingEntries(member).map(([analysis, evaluation]) => (
                        <div key={analysis}>
                          <span className="dashboard-link-note">{analysisLabel(analysis) ?? analysis}: </span>
                          <SequencingQcCell
                            metric={evaluation.metrics.find((metric) => metric.metric_key === column.key)}
                          />
                        </div>
                      ))
                    ) : (
                      <SequencingQcCell
                        metric={sequencingEntries(member)[0]?.[1].metrics.find((metric) => metric.metric_key === column.key)}
                      />
                    )}
                  </td>
                ))}
                {sequencingColumns.length ? (
                  <td>
                    {sequencingEntries(member).length ? (
                      sequencingEntries(member).map(([analysis, evaluation]) => (
                        <div key={analysis}>
                          {sequencingEntries(member).length > 1 ? (
                            <span className="dashboard-link-note">{analysisLabel(analysis) ?? analysis}: </span>
                          ) : null}
                          <StatusChip status={evaluation.verdict} />
                        </div>
                      ))
                    ) : (
                      <span className="dashboard-link-note">-</span>
                    )}
                  </td>
                ) : null}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};

const RelatednessMatrix: React.FC<{
  samples: string[];
  checks: ApiSampleIntegrityRelatednessCheck[];
}> = ({ samples, checks }) => {
  const byPair = new Map<string, ApiSampleIntegrityRelatednessCheck>();
  checks.forEach((c) => byPair.set([c.sample_a, c.sample_b].sort().join('|'), c));

  return (
    <div className="data-table-shell overflow-x-auto">
      <table className="qc-matrix" aria-label="Relatedness association matrix">
        <thead>
          <tr>
            <th className="qc-matrix-corner" />
            {samples.map((s) => (
              <th key={s} scope="col">
                {s}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {samples.map((rowSample, rowIndex) => (
            <tr key={rowSample}>
              <th scope="row">{rowSample}</th>
              {samples.map((colSample, colIndex) => {
                if (rowIndex === colIndex) {
                  return (
                    <td key={colSample} className="qc-matrix-diag">
                      —
                    </td>
                  );
                }
                // Symmetric matrix → show only the lower-left triangle once.
                if (colIndex > rowIndex) {
                  return <td key={colSample} className="qc-matrix-empty" aria-hidden="true" />;
                }
                const check = byPair.get([rowSample, colSample].sort().join('|'));
                if (!check) {
                  return <td key={colSample} className="qc-matrix-empty" />;
                }
                const emphasis =
                  check.status === 'fail'
                    ? ' qc-matrix-cell--fail'
                    : check.status === 'warn'
                      ? ' qc-matrix-cell--warn'
                      : '';
                const color = relationshipColor(check.inferred_relationship);
                const tooltip = `${check.sample_a} ↔ ${check.sample_b}: expected ${check.expected_relationship}, observed ${check.inferred_relationship}. φ=${check.kinship.toFixed(3)}, IBS0=${check.ibs0_rate.toFixed(3)}. ${relatednessMessage(check)}`;
                return (
                  <td
                    key={colSample}
                    className={`qc-matrix-cell${emphasis}`}
                    style={{ background: `${color}22` }}
                  >
                    <InfoTip label={tooltip} className="qc-matrix-cell-inner">
                      <span className="qc-matrix-rel" style={{ color }}>
                        {check.inferred_relationship}
                      </span>
                      <span className="qc-matrix-metric">φ {check.kinship.toFixed(3)}</span>
                      <span className="qc-matrix-metric">IBS0 {check.ibs0_rate.toFixed(3)}</span>
                      {check.pipeline_kinship ? (
                        <span className="qc-matrix-metric">
                          KING φ {check.pipeline_kinship.kinship.toFixed(3)}
                          {check.pipeline_kinship.note ? ' ≠' : ''}
                        </span>
                      ) : null}
                    </InfoTip>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <ul className="qc-matrix-legend" aria-label="Relationship colours">
        {RELATIONSHIP_LEGEND.map((entry) => (
          <li key={entry.key}>
            <span
              className="qc-matrix-legend-swatch"
              style={{ background: relationshipColor(entry.key) }}
            />
            {entry.label}
          </li>
        ))}
      </ul>
    </div>
  );
};

const PaternityCard: React.FC<{ check: ApiSampleIntegrityPaternityCheck }> = ({ check }) => {
  const homSeen = check.hom_alt_transmitted;
  const homAll = homSeen + check.hom_alt_not_transmitted;
  const hetSeen = check.het_transmitted;
  const hetAll = hetSeen + check.het_not_transmitted;
  return (
    <section className="surface-card space-y-2">
      <h2 className="section-title">Paternity (the father&apos;s alleles in the cfDNA)</h2>
      <div className="qc-check-row">
        <StatusChip status={check.status} />
        <div className="qc-check-body">
          <p className="qc-check-title">
            Father {check.father} — homozygous alleles seen {homSeen} of {homAll} (all expected), het alleles seen{' '}
            {hetSeen} of {hetAll} (half expected)
          </p>
          <p className="table-subtle">{check.message}</p>
        </div>
      </div>
    </section>
  );
};

const FamilySampleQcPage: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const location = useLocation();
  const requestedProject = new URLSearchParams(location.search).get('project_id') || undefined;

  // The pedigree drawing + members table are reused from the family record, which also holds
  // what the header warns of: an import that left the family incomplete.
  const {
    data: family,
    isError: familyFailed,
    error: familyError,
    refetch: refetchFamily,
  } = useFamilyRecord(familyId);
  // The pregnancy whose QC is read, of a family that holds the monogenic NIPT of several (the URL
  // names it, else the last imported); none for any other family, whose QC is the family's.
  const niptAnalyses = pregnancyAnalyses(family?.metadata, 'monogenic_nipt');
  const qcAnalysis =
    niptAnalyses.length > 1 ? pregnancyAnalysisOf(family?.metadata, 'monogenic_nipt', location.search) : null;
  const selectAnalysis = useAnalysisNavigation();

  const {
    data: qc,
    isLoading: qcLoading,
    isError: qcError,
    isFetching: qcFetching,
    refetch: refetchQc,
  } = useQuery<ApiSampleIntegrityQc>({
    queryKey: ['family', familyId, 'sample-integrity-qc', qcAnalysis],
    // Once the family is read: of a family that holds the monogenic NIPT of several pregnancies,
    // the QC is one pregnancy's.
    enabled: Boolean(familyId && family),
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/qc/sample-integrity`, {
        params: qcAnalysis ? { [ANALYSIS_PARAM]: qcAnalysis } : undefined,
      });
      return res.data as ApiSampleIntegrityQc;
    },
  });
  // The family's assembly, for the validated-scope warning every family page carries.
  const {
    assemblyName,
    assemblyValidated,
    projectId,
    isLoading: referenceLoading,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(family?.projects, requestedProject);

  if (!familyId) {
    return <PageState kicker="Sample QC" title="Family not specified" />;
  }

  // Without the family it is not known whether its import is complete, nor whether its
  // assembly is validated: the checks are not shown without those warnings.
  if (familyFailed) {
    return (
      <FamilyLoadFailure
        kicker="Sample QC"
        what="Family"
        error={familyError}
        notFoundMessage="This family could not be found."
        onRetry={() => void refetchFamily()}
      />
    );
  }

  // Nor are they shown before the family and its reference are in, the header with them.
  if (qcLoading || !family || (family.projects?.length && referenceLoading)) {
    return (
      <PageState
        loading
        kicker="Sample QC"
        title="Running sample-integrity checks"
        message="Estimating relatedness, Mendelian-error rate and genetic sex."
      />
    );
  }

  if (qcError || !qc) {
    return (
      <PageState
        kicker="Sample QC"
        title="QC could not be computed"
        message="The genotypes for this family could not be analysed."
        action={
          <>
            {/* The checks run again on a retry, as the family's own failure offers one. */}
            <button type="button" className="button-secondary" disabled={qcFetching} onClick={() => void refetchQc()}>
              {qcFetching ? 'Retrying…' : 'Retry'}
            </button>
            <Link to={routePath`/families/${familyId}`} className="button-secondary">
              Back to family
            </Link>
          </>
        }
      />
    );
  }

  const perSample = buildQcStatusBySample(qc);
  // The backend's verdict: what a sign-out freezes, a check that could not run counted as a warning.
  const overall = qc.overall_status;
  const members = family?.members ?? [];
  const pedRows = parsePedigree(family?.pedigree);
  const hasSequencingQc = sequencingQcColumns(members).length > 0;
  const hasPedigree = members.length > 0 || pedRows.length > 0;

  const relatednessSamples = Array.from(
    new Set(qc.relatedness_checks.flatMap((c) => [c.sample_a, c.sample_b])),
  );
  // Order matrix axes by family-member order where possible, else alphabetically.
  const memberOrder = new Map(members.map((m, index) => [m.sample_id, index]));
  relatednessSamples.sort((a, b) => {
    const oa = memberOrder.get(a);
    const ob = memberOrder.get(b);
    if (oa !== undefined && ob !== undefined) return oa - ob;
    if (oa !== undefined) return -1;
    if (ob !== undefined) return 1;
    return a.localeCompare(b);
  });

  const relatednessTitle =
    qc.application === 'pgt' ? 'Parentage (embryos ↔ parents)' : 'Relatedness vs pedigree';

  return (
    <div className="page-shell space-y-6">
      <FamilyCaseHeader
        assemblyScope={{
          name: assemblyName,
          validated: assemblyValidated,
          unavailable: referenceFailed,
          onRetry: retryReference,
        }}
        assemblyLabel={formatResolvedReferenceLabel(
          { assemblyName, isError: referenceFailed },
          'Not linked',
        )}
        kicker="Sample-integrity QC"
        familyId={familyId}
        family={family}
        projectId={projectId}
        current="qc"
        actions={<AnalysisSelect analyses={niptAnalyses} analysis={qcAnalysis} onChange={selectAnalysis} />}
        facts={
          <div className="family-workspace-stat">
            <span className="stat-label">Read from</span>
            <strong className="family-workspace-stat-copy">
              {qc.genotype_source
                ? `${qc.genotype_source} genotypes · ${qc.autosomal_sites.toLocaleString()} autosomal sites`
                : 'cfDNA classification'}
            </strong>
          </div>
        }
      />

      <section className={`surface-card qc-overall qc-overall--${overall}`}>
        <div className="qc-overall-head">
          <StatusChip status={overall} />
          <p className="report-paragraph">{OVERALL_COPY[overall]}</p>
        </div>
        {qc.application_summary ? <p className="table-subtle">{qc.application_summary}</p> : null}
        {qc.notes.length ? (
          <ul className="report-criteria-list">
            {qc.notes.map((note) => (
              <li key={note} className="table-subtle">
                {note}
              </li>
            ))}
          </ul>
        ) : null}
      </section>

      {hasPedigree ? (
        <section className="surface-card space-y-3">
          <div className="qc-section-head">
            <h2 className="section-title">Pedigree &amp; sample integrity</h2>
            <QcRingLegend />
          </div>
          <p className="table-subtle">
            Each individual&apos;s symbol is outlined by its roll-up QC status — sex concordance and
            Mendelian transmission. Hover a symbol (or a row in the table below) for details.
          </p>
          <div className="qc-pedigree-frame overflow-x-auto">
            <Pedigree
              rows={pedRows}
              members={members}
              relationships={family?.relationships}
              qcStatusBySample={perSample}
            />
          </div>
        </section>
      ) : null}

      {members.length && (qc.sex_checks.length || qc.mendelian_checks.length || hasSequencingQc) ? (
        <section className="surface-card space-y-2">
          <h2 className="section-title">Family members &amp; per-sample checks</h2>
          {hasSequencingQc ? (
            <p className="table-subtle">{sequencingQcNote(members, sequencingQcColumns(members))}</p>
          ) : null}
          {qc.contamination.length ? (
            <p className="table-subtle">
              Contamination is an estimate of how much of a sample&apos;s DNA is someone else&apos;s. It has no cut-off
              yet: no check judges it, and the sample status leaves it out. A low estimate does not rule
              contamination out: much foreign DNA reads low, and so do a sample of few reads and the DNA of a parent or
              child.
            </p>
          ) : null}
          <SampleQcTable
            members={members}
            sexChecks={qc.sex_checks}
            mendelianChecks={qc.mendelian_checks}
            contamination={qc.contamination}
            perSample={perSample}
          />
        </section>
      ) : null}

      {relatednessSamples.length ? (
        <section className="surface-card space-y-2">
          <h2 className="section-title">{relatednessTitle}</h2>
          <p className="table-subtle">
            Pairwise kinship (φ) and IBS0, coloured by the inferred relationship (lower triangle —
            the matrix is symmetric). Pairs whose observed relationship contradicts the pedigree —
            including co-parents who look related (consanguinity) — are outlined: red for a fail,
            amber for a warning.
          </p>
          <RelatednessMatrix samples={relatednessSamples} checks={qc.relatedness_checks} />
          {qc.relatedness_checks.some((check) => check.pipeline_kinship) ? (
            <p className="table-subtle">
              KING φ is the PGT pipeline&apos;s own estimate of the pair, beside CoGA&apos;s. No check judges it.
            </p>
          ) : null}
          {qc.relatedness_checks.map((check) =>
            check.pipeline_kinship?.note ? (
              <p key={`${check.sample_a}|${check.sample_b}`} className="status-note">
                <strong>
                  {check.sample_a} and {check.sample_b}:
                </strong>{' '}
                {check.pipeline_kinship.note}
              </p>
            ) : null,
          )}
        </section>
      ) : null}

      {qc.paternity_check ? <PaternityCard check={qc.paternity_check} /> : null}

      {qc.fetal_sex_check ? (
        <section className="surface-card space-y-2">
          <h2 className="section-title">Fetal sex (paternal X transmission)</h2>
          <div className="qc-check-row">
            <StatusChip status={qc.fetal_sex_check.status} />
            <div className="qc-check-body">
              <p className="qc-check-title">
                Fetus appears {qc.fetal_sex_check.inferred_sex} — {qc.fetal_sex_check.x_transmitted}{' '}
                paternal-X transmitted, {qc.fetal_sex_check.x_not_transmitted} absent
              </p>
              <p className="table-subtle">{qc.fetal_sex_check.message}</p>
            </div>
          </div>
        </section>
      ) : null}

      {qc.category_qc_check ? (
        <section className="surface-card space-y-2">
          <h2 className="section-title">cfDNA category QC</h2>
          <div className="qc-check-row">
            <StatusChip status={qc.category_qc_check.status} />
            <div className="qc-check-body">
              <p className="qc-check-title">
                Maternal transmission {(qc.category_qc_check.maternal_inherited_rate * 100).toFixed(0)}%
                ({qc.category_qc_check.maternal_inherited}/{qc.category_qc_check.maternal_informative}{' '}
                maternal-het sites) · {qc.category_qc_check.denovo} de-novo ·{' '}
                {qc.category_qc_check.paternal_absent} paternal-absent
              </p>
              <p className="table-subtle">{qc.category_qc_check.message}</p>
            </div>
          </div>
        </section>
      ) : null}

      <FamilyChromosomeDepthPanel familyId={familyId} members={members} />

      <FamilyHomozygosityPanel
        familyId={familyId}
        projectId={projectId ?? undefined}
        metadata={family.metadata}
        qcAnalysis={qcAnalysis}
      />

      {/* Exploratory, outside the intended purpose: the individuals' genetic similarity to
          public reference populations, read from the same stored genotypes. Last, after the
          checks the sign-out reads. */}
      <FamilyAncestryPanel
        key={`${familyId}:${projectId ?? ''}`}
        familyId={familyId}
        projectId={projectId ?? undefined}
        enabled={!referenceFailed}
      />
    </div>
  );
};

export default FamilySampleQcPage;
