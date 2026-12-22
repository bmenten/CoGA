import React from 'react';

import type {
  SnapshotMitochondrial,
  SnapshotMitoLevel,
  SnapshotMitoSample,
  SnapshotMitoStructuralVariant,
  SnapshotMitoVariant,
} from '../../lib/apiSchema.generated';
import { formatQcLimit } from '../../lib/qcMetricValue';
import { tissueLabel } from '../../lib/sampleTissue';
import { formatDepth, formatNumber, formatPercent, transmissionLabel, zygosityLabel } from './mitoVariantFormat';
import { qcStatusLabel } from './signedQcWording';
import RecordSectionBlock from './SignedRecordSectionBlock';
import type { SignedRecordSection } from './signedReportRecord';

const joined = (parts: Array<string | null | false>): string => parts.filter(Boolean).join('; ');

/** "muscle; haplogroup H1a1; mean depth 1,840.5x (coverage BED), 100% of chrM read; Pass". */
const describeSample = (sample: SnapshotMitoSample): string =>
  joined([
    tissueLabel(sample.tissue) || 'tissue not recorded',
    sample.haplogroup ? `haplogroup ${sample.haplogroup}` : 'no haplogroup',
    sample.mean_depth === null
      ? 'no depth'
      : `mean depth ${formatDepth(sample.mean_depth)}${sample.depth_source ? ` (${sample.depth_source})` : ''}${
          sample.breadth === null ? '' : `, ${formatPercent(sample.breadth, 0)} of chrM read`
        }`,
    sample.contamination === null ? 'no contamination estimate' : `contamination ${formatPercent(sample.contamination, 2)}`,
    `QC ${qcStatusLabel(sample.qc_status)}${sample.qc_notes.length ? ` (${sample.qc_notes.join(' ')})` : ''}`,
  ]);

const LIMITS = [
  { metric: 'mtdna.mean_depth', label: 'the mean depth', write: (limit: number) => formatQcLimit('x', limit) },
  // Written as the contamination itself is, in per cent.
  { metric: 'mtdna.contamination', label: 'the contamination', write: (limit: number) => formatPercent(limit, 2) },
];

/** The limits the verdicts were given by: "the mean depth (warning 50x, fail 10x)". */
const describeLimits = (limits: SnapshotMitochondrial['limits']): string =>
  LIMITS.map(({ metric, label, write }) => {
    const { warn_value: warn = null, error_value: fail = null } = limits[metric] ?? {};
    const bounds = [warn !== null && `warning ${write(warn)}`, fail !== null && `fail ${write(fail)}`].filter(Boolean);
    return `${label} (${bounds.join(', ') || 'no limit set'})`;
  }).join(' and ');

/** "62.0% (95% interval 59.0%–65.0%; 744 of 1,200 reads), heteroplasmic". */
const describeLevel = (level: SnapshotMitoLevel | undefined): string => {
  if (!level) return 'not called';
  const evidence = joined([
    level.interval && `95% interval ${formatPercent(level.interval.low)}–${formatPercent(level.interval.high)}`,
    level.alt_depth !== null && level.depth !== null
      ? `${formatNumber(level.alt_depth)} of ${formatNumber(level.depth)} reads`
      : level.depth !== null && `depth ${formatNumber(level.depth)}x`,
  ]);
  return `${level.heteroplasmy === null ? 'no level' : formatPercent(level.heteroplasmy)}${
    evidence ? ` (${evidence})` : ''
  }, ${zygosityLabel(level.zygosity).toLowerCase()}`;
};

/** The variant's level in each sample read, and what the levels say between them. */
const describeVariant = (variant: SnapshotMitoVariant, samples: SnapshotMitoSample[]): string =>
  joined([
    ...samples.map(
      ({ sample_id }) => `${sample_id} ${describeLevel(variant.levels.find((level) => level.sample_id === sample_id))}`,
    ),
    transmissionLabel(variant.maternal_transmission).toLowerCase(),
    variant.differs_between_tissues && 'differs between tissues',
    variant.rises_from_mother && 'rises from mother to child',
  ]);

const describeStructuralVariant = (sv: SnapshotMitoStructuralVariant): string =>
  joined([
    sv.length !== null && `${formatNumber(sv.length)} bp`,
    sv.genes.length ? sv.genes.join(', ') : 'no gene',
    ...sv.calls.map(
      (call) =>
        `${call.sample_id} ${call.heteroplasmy === null ? `genotype ${call.genotype}` : formatPercent(call.heteroplasmy)}${
          call.read_support === null ? '' : ` (${formatNumber(call.read_support)} reads)`
        }`,
    ),
    sv.source && `called by ${sv.source}`,
    sv.filters.length > 0 && sv.filters.join(', '),
  ]);

/**
 * The mtDNA analysis as the record froze it: each sample with its tissue, depth and QC, the level
 * of each reported variant in every sample, and the structural variants of chrM.
 */
const SignedMitoSection: React.FC<{ section: SignedRecordSection<SnapshotMitochondrial>; version: number }> = ({
  section,
  version,
}) => (
  <RecordSectionBlock title="Mitochondrial DNA" what="the mitochondrial analysis" section={section} version={version}>
    {(mito) =>
      mito.samples.length ? (
        <>
          <p className="report-paragraph">
            Each sample’s mtDNA, with its QC on {describeLimits(mito.limits)}. A variant’s level is the share of the reads
            that carry it: heteroplasmic from {formatPercent(mito.heteroplasmy_threshold, 0)}, homoplasmic from{' '}
            {formatPercent(mito.homoplasmy_threshold, 0)}.
          </p>
          <ul className="report-signed-list">
            {mito.samples.map((sample) => (
              <li key={sample.sample_id}>
                <strong>{sample.sample_id}</strong> — {describeSample(sample)}
              </li>
            ))}
          </ul>
          <p className="report-paragraph">
            {formatNumber(mito.small_variant_count)} mtDNA small{' '}
            {mito.small_variant_count === 1 ? 'variant was' : 'variants were'} read;{' '}
            {mito.reported_variants.length ? 'reported:' : 'none was reported.'}
          </p>
          {mito.reported_variants.length ? (
            <ul className="report-signed-list">
              {mito.reported_variants.map((variant) => (
                <li key={variant.variant_id}>
                  <strong>{variant.label}</strong> — {describeVariant(variant, mito.samples)}
                </li>
              ))}
            </ul>
          ) : null}
          <p className="report-paragraph">
            {mito.structural_variants.length
              ? 'The structural variants of chrM, reported or not:'
              : 'No structural variant of chrM was read.'}
          </p>
          {mito.structural_variants.length ? (
            <ul className="report-signed-list">
              {mito.structural_variants.map((sv) => (
                <li key={sv.variant_id}>
                  <strong>
                    {sv.sv_type} m.{sv.start}-{sv.end}
                  </strong>{' '}
                  — {describeStructuralVariant(sv)}
                </li>
              ))}
            </ul>
          ) : null}
        </>
      ) : (
        <p className="report-paragraph">The analysis held no mtDNA data.</p>
      )
    }
  </RecordSectionBlock>
);

export default SignedMitoSection;
