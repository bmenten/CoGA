import { describe, expect, it } from 'vitest';

import { SIGNED_COVERAGE_METRIC } from '../../../test/signedAnalysisFixture';
import { describeBreachedMetric, describeSignedQcMetric, relatednessMessage } from '../signedQcWording';

// A sequencing-QC metric as the signed view words it: outside its cut-offs with its value and
// limits, as the members table's QC chip writes them; any other as its value.
describe('the QC metrics as worded', () => {
  it('names a metric outside its cut-offs with its value and limits', () => {
    expect(describeBreachedMetric(SIGNED_COVERAGE_METRIC)).toBe('Mean coverage 18 × (Warning; warning 20 ×, fail 10 ×)');
  });

  // The signed version writes the value as the members table's QC chip does ("18.6x"), not
  // as measured ("18.57 x").
  it('writes the value and its limits as the QC chip writes them', () => {
    const metric = { ...SIGNED_COVERAGE_METRIC, metric_key: 'mean_depth', label: 'Mean depth', unit: 'x' };
    expect(describeBreachedMetric({ ...metric, value: 18.57 })).toBe('Mean depth 18.6x (Warning; warning 20x, fail 10x)');
    // Rounded onto its limit it would not read as the breach it is: 19.96 is not "20.0x".
    expect(describeBreachedMetric({ ...metric, value: 19.96 })).toBe('Mean depth 19.96x (Warning; warning 20x, fail 10x)');
    expect(
      describeBreachedMetric({
        metric_key: 'pgt.allele_dropout_rate',
        label: 'Allele drop-out (ADO)',
        value: 32.14,
        unit: '%',
        verdict: 'fail',
        warn_value: 20,
        error_value: 30,
        direction: 'higher_is_worse',
        warn_profile_key: 'pgt',
        error_profile_key: 'pgt',
      }),
    ).toBe('Allele drop-out (ADO) 32.1% (Fail; warning 20%, fail 30%)');
    // A passing metric with cut-offs shows its verdict and cut-offs; an unjudged value shows its value alone.
    expect(
      describeSignedQcMetric({
        ...metric,
        value: 35.0,
        verdict: 'pass',
      }),
    ).toBe('Mean depth 35.0x (Pass; warning 20x, fail 10x)');
    // A value without a cut-off: shown as frozen, not judged.
    expect(
      describeSignedQcMetric({
        ...metric,
        label: 'Allele drop-out (ADO)',
        unit: '%',
        value: 17.46,
        warn_value: null,
        error_value: null,
        verdict: 'skip',
      }),
    ).toBe('Allele drop-out (ADO) 17.5%');
  });
});

describe('a relatedness check beside the PGT pipeline’s kinship', () => {
  const pipeline = { kinship: 0.24, ibs0_rate: 0.0002, sites: 5000, degree: 'first-degree', note: null };

  it('gives the pipeline’s value, or how it differs from CoGA’s', () => {
    expect(relatednessMessage({ message: 'As recorded.', pipeline_kinship: null })).toBe('As recorded.');
    expect(relatednessMessage({ message: 'As recorded.', pipeline_kinship: pipeline })).toBe(
      "As recorded. The PGT pipeline's KING: kinship 0.240 (first-degree).",
    );
    expect(
      relatednessMessage({ message: 'As recorded.', pipeline_kinship: { ...pipeline, note: 'They differ.' } }),
    ).toBe('As recorded. They differ.');
  });
});
