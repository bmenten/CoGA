// The QC in a signed record (REQ-QC-004), worded as the Sample QC page and the members table's QC
// chip word it: a verdict's label, a sequencing-QC metric outside its cut-offs with its value and
// limits, and any other metric with its value as frozen. `signedReportRecord.ts` reads the checks.

import type { SnapshotQcMetric } from '../../lib/apiSchema.generated';
import type { ApiSampleIntegrityRelatednessCheck, QcStatus } from '../../lib/apiTypes';
import { formatQcLimit, formatQcMetricValue } from '../../lib/qcMetricValue';
import { QC_STATUS_LABEL } from '../../lib/qcStatus';

/**
 * A relatedness check's message, with the PGT pipeline's own kinship of the pair when its package
 * held one: a value no check judges, and how it differs from CoGA's when it does.
 */
export const relatednessMessage = ({
  message,
  pipeline_kinship: pipeline,
}: Pick<ApiSampleIntegrityRelatednessCheck, 'message' | 'pipeline_kinship'>): string =>
  !pipeline
    ? message
    : `${message} ${
        pipeline.note ?? `The PGT pipeline's KING: kinship ${pipeline.kinship.toFixed(3)} (${pipeline.degree}).`
      }`;

/** A QC verdict in the words the Sample QC page uses. */
export const qcStatusLabel = (status: string | null): string =>
  status ? (QC_STATUS_LABEL[status as QcStatus] ?? status) : 'not recorded';

/** A sequencing-QC metric outside its cut-offs: "Mean depth 18.6x (Warning; warning 20x, fail 10x)". */
export const describeBreachedMetric = (metric: SnapshotQcMetric): string => {
  // Written as the members table's QC chip writes them (`lib/qcMetricValue.ts`): the record
  // keeps the value as measured, which read "18.57 x" beside the chip's "18.6x".
  const limits = [
    metric.warn_value !== null ? `warning ${formatQcLimit(metric.unit, metric.warn_value)}` : null,
    metric.error_value !== null ? `fail ${formatQcLimit(metric.unit, metric.error_value)}` : null,
  ].filter((part): part is string => part !== null);
  return `${metric.label} ${formatQcMetricValue(metric)} (${qcStatusLabel(metric.verdict)}${
    limits.length ? `; ${limits.join(', ')}` : ''
  })`;
};

/**
 * A metric as the record froze it: judged metrics (pass, warn, or fail) include their verdict and
 * frozen cut-offs; unjudged values without cut-offs appear as their value alone.
 */
export const describeSignedQcMetric = (metric: SnapshotQcMetric): string =>
  metric.verdict === 'warn' ||
  metric.verdict === 'fail' ||
  (metric.verdict === 'pass' && (metric.warn_value !== null || metric.error_value !== null))
    ? describeBreachedMetric(metric)
    : `${metric.label} ${formatQcMetricValue(metric)}`;
