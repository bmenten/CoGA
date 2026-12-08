// The NIPT quality checks a reader confirms before reading any variant (REQ-UI-001,
// risks H4/H6): the fetal fraction, the QC gate on the expected fetal reads, the fetal sex from
// two signals, paternity, the plasma sample and the target coverage.

import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { NiptQcOut } from '../../../lib/apiSchema.generated';
import NiptQcPanel from '../NiptQcPanel';

const qc: NiptQcOut = {
  de_novo_window: { strict_min: 0.08, strict_max: 0.14, loose_min: 0.06, loose_max: 0.175 },
  paternity: {
    hom_alt_transmitted: 480,
    hom_alt_not_transmitted: 20,
    het_transmitted: 1000,
    het_not_transmitted: 1000,
    hom_alt_rate: 0.96,
    het_rate: 0.5,
    status: 'pass',
    message: 'Paternity supported.',
  },
  fetal_fraction_status: 'pass',
  expected_fetal_reads: {
    status: 'pass',
    message: '72 expected fetal reads (median target depth 800x times half the fetal fraction of 18.0%), at least 40.',
    expected_reads: 72,
    median_depth: 800,
    fetal_fraction: 0.18,
    warn_value: null,
    error_value: 40,
    provisional: false,
  },
  fetal_sex: {
    call: 'female',
    status: 'pass',
    paternal_x: 'female',
    x_transmitted: 40,
    x_not_transmitted: 0,
    informative_sites: 40,
    chry_profile: 'female_no_chrY_signal',
    y_ratio: 0,
    x_ratio: 1.25,
    chry_fetal_fraction: null,
  },
  plasma_profile_status: 'pass',
  plasma_profile_message: 'Female plasma; no chrY signal.',
  target_coverage: {
    targets: 60000,
    median_mean: 800,
    q05_mean: 350,
    below_critical: 1500,
    below_advisory: 40000,
    zero_mean: 500,
    incomplete: 1000,
    critical_mean_depth: 300,
    advisory_mean_depth: 1000,
    genes: [],
    fetal_read_depth: 444.4,
    below_fetal_read_depth: 2500,
  },
  quality_failures: { low_quality: 1200, few_alt_reads: 900 },
  model: {
    reference: 'R NIPT-M v0.5.1 validation',
    overdispersion: 0.0037,
    maternal_het_bias: -0.0112,
    min_quality: 20,
    min_alt_reads: 5,
    min_vaf: 0.01,
    vaf_ff_fraction: 0.25,
    max_strand_bias_fs: 20,
    father_het_min_vaf: 0.2,
    father_hom_alt_min_vaf: 0.8,
    min_father_depth: 20,
  },
};

const ff = {
  ff: 0.18,
  ff_computed: 0.18,
  ff_median: 0.179,
  ci_low: 0.178,
  ci_high: 0.182,
  n_sites: 2000,
  method: 'category7_pooled',
  low_confidence: false,
  vaf_q05: null,
  vaf_q95: null,
};

// The checks' own verdicts, under the summary's overall one.
const details = () => within(document.querySelector('.nipt-qc-details') as HTMLElement);
const overall = () => screen.getByLabelText(/^Overall: /);

describe('NiptQcPanel', () => {
  // Folded on open to its title and one verdict; a click unfolds the checks.
  it('opens folded, with one overall verdict, and unfolds on a click', () => {
    const { container } = render(<NiptQcPanel qc={qc} fetalFraction={ff} />);
    const panel = container.querySelector('details') as HTMLDetailsElement;
    expect(panel).not.toHaveAttribute('open');
    expect(overall()).toHaveTextContent('Pass');
    fireEvent.click(screen.getByText('Quality checks'));
    expect(panel).toHaveAttribute('open');
  });

  it.each([
    ['Fail as soon as one check failed', { paternity: { ...qc.paternity, status: 'fail' } }, 'Fail'],
    ['Warning on a warning', { fetal_fraction_status: 'warn' }, 'Warning'],
    [
      'Fail on too few expected fetal reads',
      { expected_fetal_reads: { ...qc.expected_fetal_reads, status: 'fail' } },
      'Fail',
    ],
    // A check that could not run confirmed nothing: never Pass beside the others.
    ['Warning when a check could not run', { plasma_profile_status: 'unknown' }, 'Warning'],
  ])('rolls the checks up: %s', (_case, change, verdict) => {
    render(<NiptQcPanel qc={{ ...qc, ...change } as typeof qc} fetalFraction={ff} />);
    expect(overall()).toHaveTextContent(verdict);
  });

  it('shows each check with its verdict', () => {
    render(<NiptQcPanel qc={qc} fetalFraction={ff} />);
    expect(screen.getByText('Fetal fraction 18.0% (95% CI 17.8%–18.2%)')).toBeInTheDocument();
    expect(screen.getByText(/Fetal window for de novo alleles 8.0%–14.0%/)).toBeInTheDocument();
    expect(screen.getByText('Fetal sex: Female')).toBeInTheDocument();
    expect(screen.getByText(/40 of the father's X alleles seen/)).toBeInTheDocument();
    expect(screen.getByText(/Homozygous paternal alleles seen 480 of 500 \(96.0%; all expected\)/)).toBeInTheDocument();
    expect(screen.getByText(/Het paternal alleles seen 1000 of 2000 \(50.0%; half expected\)/)).toBeInTheDocument();
    expect(screen.getByText('Target coverage: median 800x over 60,000 targets')).toBeInTheDocument();
    expect(screen.getByText(/1,200 quality \(TLOD\) below the minimum; 900 too few alt reads/)).toBeInTheDocument();
    // The QC gate, with the bound it applied, and the targets too thin for it.
    expect(screen.getByText('Expected fetal reads: 72')).toBeInTheDocument();
    expect(screen.getByText(/Bound: at least 40 \(set by QA\)\./)).toBeInTheDocument();
    expect(
      screen.getByText(/2,500 \(4.2%\) below 444x, too thin at this fetal fraction for the gate's expected fetal reads/),
    ).toBeInTheDocument();
    expect(details().getAllByText('Pass').length).toBe(5);
  });

  it('fails a discordant fetal sex and a failed paternity', () => {
    render(
      <NiptQcPanel
        qc={{
          ...qc,
          fetal_sex: { ...qc.fetal_sex, call: 'discordant', status: 'fail' },
          paternity: { ...qc.paternity, status: 'fail', message: 'Another father.' },
        }}
        fetalFraction={ff}
      />,
    );
    expect(screen.getByText('Fetal sex: Discordant')).toBeInTheDocument();
    expect(screen.getByText(/The two signals disagree/)).toBeInTheDocument();
    expect(details().getAllByText('Fail').length).toBe(2);
  });

  it('fails a gate it could not assess and says a provisional bound is provisional', () => {
    render(
      <NiptQcPanel
        qc={{
          ...qc,
          expected_fetal_reads: {
            ...qc.expected_fetal_reads,
            status: 'fail',
            expected_reads: null,
            median_depth: null,
            message: 'Not assessed: the plasma has no per-target coverage table.',
            provisional: true,
          },
        }}
        fetalFraction={ff}
      />,
    );
    expect(screen.getByText('Expected fetal reads: not assessed')).toBeInTheDocument();
    expect(screen.getByText(/Not assessed: the plasma has no per-target coverage table/)).toBeInTheDocument();
    expect(screen.getByText(/Bound: at least 40 \(provisional: QA has not set it\)\./)).toBeInTheDocument();
    expect(details().getByText('Fail')).toBeInTheDocument();
    expect(overall()).toHaveTextContent('Fail');
  });

  it('warns on a low-confidence fetal fraction', () => {
    render(
      <NiptQcPanel qc={{ ...qc, fetal_fraction_status: 'warn' }} fetalFraction={{ ...ff, low_confidence: true }} />,
    );
    expect(screen.getByText(/Low confidence: too few sites or a wide interval/)).toBeInTheDocument();
    expect(details().getByText('Warning')).toBeInTheDocument();
  });

  // A fetal fraction the analysis could not estimate is said so, never written as a value; one
  // without an interval is written without one.
  it('says a fetal fraction it could not estimate is not estimated', () => {
    const { unmount } = render(
      <NiptQcPanel qc={{ ...qc, fetal_fraction_status: 'fail' }} fetalFraction={{ ...ff, ff_computed: null, ci_low: null, ci_high: null }} />,
    );
    expect(screen.getByText('Fetal fraction: not estimated')).toBeInTheDocument();
    expect(screen.queryByText(/^Fetal fraction \d/)).not.toBeInTheDocument();
    expect(overall()).toHaveTextContent('Fail');
    unmount();

    render(<NiptQcPanel qc={qc} fetalFraction={{ ...ff, ff_computed: 0.05, ci_low: 0.04, ci_high: null }} />);
    expect(screen.getByText('Fetal fraction 5.0%')).toBeInTheDocument();
  });

  // What the analysis did not measure is left out, never written as zero, and a quality filter
  // that left no call out says so.
  it('leaves out what the analysis did not measure', () => {
    const { container } = render(
      <NiptQcPanel
        qc={{
          ...qc,
          de_novo_window: null,
          fetal_sex: { ...qc.fetal_sex, y_ratio: null, x_ratio: null, chry_fetal_fraction: 0.061 },
          paternity: {
            ...qc.paternity,
            hom_alt_transmitted: 0,
            hom_alt_not_transmitted: 0,
            het_transmitted: 0,
            het_not_transmitted: 0,
            status: 'warn',
            message: 'Too few paternal-informative sites.',
          },
          target_coverage: null,
          quality_failures: { low_quality: 0 },
        }}
        fetalFraction={ff}
      />,
    );
    const text = container.textContent ?? '';
    expect(text).toContain('chrY coverage suggests about 6.1% (indicative: one chrY target).');
    expect(text).not.toContain('Fetal window for de novo alleles');
    expect(text).toContain('chrY coverage: no chrY signal.');
    expect(text).not.toContain('chrY/autosomes');
    expect(text).not.toContain('chrX/autosomes');
    expect(text).not.toContain('paternal alleles seen');
    expect(text).toContain('Too few paternal-informative sites.');
    expect(screen.queryByText(/^Target coverage/)).not.toBeInTheDocument();
    expect(text).toContain('No cfDNA call failed the quality filter.');
    expect(text).not.toContain('Calls left out');
  });

  it('names a quality failure it has no words for as the backend wrote it, and a share of no targets as unknown', () => {
    const { container } = render(
      <NiptQcPanel
        qc={{
          ...qc,
          quality_failures: { new_reason: 3 },
          target_coverage: { ...qc.target_coverage!, targets: 0, below_critical: 0 },
        }}
        fetalFraction={ff}
      />,
    );
    expect(container.textContent).toContain('Calls left out: 3 new_reason.');
    expect(container.textContent).toContain('0 (—) below 300x');
  });

  // The signed record freezes the backend's verdicts (nipt_quality_checks): the panel shows
  // those, never one of its own.
  it("shows the backend's verdicts on the fetal fraction and the fetal sex", () => {
    render(
      <NiptQcPanel
        qc={{
          ...qc,
          fetal_fraction_status: 'fail',
          fetal_sex: { ...qc.fetal_sex, call: 'female', status: 'warn' },
        }}
        fetalFraction={ff}
      />,
    );
    expect(screen.getByText('Fetal fraction 18.0% (95% CI 17.8%–18.2%)')).toBeInTheDocument();
    expect(details().getAllByText('Fail').length).toBe(1);
    expect(screen.getByText('Fetal sex: Female')).toBeInTheDocument();
    expect(details().getAllByText('Warning').length).toBe(1);
  });
});
